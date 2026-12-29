"""Public risk of rolling into triple strength + locked skills.

This analysis refers to the proposal *before* a paid replacement. It does
not use, predict or inspect the game's actual next shuffled deck.
"""
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
from math import fsum

from sim99.data import require
from sim99.deck import offers, strength
from sim99.partner_rules import distribution as proposals
from sim99.economy import ROUNDS, SKILL, offer_cost, stage
from sim99.resolve import Context, delta, raw_worlds
from runner.policy.tactics import search


@dataclass(frozen=True, slots=True)
class Threat:
    replacement: float
    forced: float
    minimal_loss: float
    choices: int
    lock: tuple
    per_lock: tuple
    exhaustive: bool


def locked(hand, levels):
    """Distribution over kept skill types, including the independent redraw."""
    keys = sorted({k for k in hand if levels.get(k, 0) > 0}) or sorted({k for k in hand if k in SKILL})
    if not keys:
        return ((0, 1.),)
    p = 1. / len(keys)
    return tuple((k, p if 1 not in keys else p + p * p / 3 - (p / 3 if k == 1 else 0)) for k in keys)


@lru_cache(8192)
def per_menu(room, gap, limit, goal, counts, rank, skill, strong, bonus):
    """Triple + limit has no tax. A turn's possible outcomes depend only on degrees."""
    world = ((20, 15),) * strong + ((10, 3),) * (3 - strong)
    ctx = Context(limit - room, goal - gap, limit, goal, bonus, (2, 12))
    pick = search(ctx, raw_worlds(world), (), (skill,) * counts, {skill: rank}, 0, max_nodes=2048)
    return pick.score.fatal, pick.exhaustive


def probability(pool, boosts=()):
    masses = Counter()
    for row, p in offers(tuple(pool), tuple(boosts), (2, 12)):
        masses[sum(map(strength, row))] += p
    return tuple(masses[j] for j in range(4))


def threat(n, ctx, hand, pool, levels, cash, price, free, boosts=(), *, last_replacement=False):
    """Lower bound from just one next proposal. Rejected when another swap can still be afforded."""
    require(1 <= n <= 99 and ctx.goal == ROUNDS[n - 1]["limit"] and 0 <= price <= cash <= 999, "not a legal proposal")
    left = cash - price
    p = fsum(prob for ids, cost, prob in proposals(stage(n), tuple(pool), ctx.b, ctx.goal)
           if set(ids) == {2, 12} and (cost > left or last_replacement))
    if not p:
        return Threat(0., 0., 0., 0, (), (), True)
    # Even a hypothetical player spending the whole balance can only
    # replace the menu this many times before needing to drink.
    quotes = 1
    while quotes <= 7:
        fee = offer_cost(n, quotes - 1, free, (2, 12))
        if fee > left:
            break
        quotes += 1
        left -= fee
    kept = locked(hand, levels)
    dist = probability(pool, boosts)
    details = []
    exact = True
    forced = minimum = 0.
    for k, weight in kept:
        results = [per_menu(ctx.limit - ctx.a, ctx.goal - ctx.b, ctx.limit, ctx.goal, hand.count(k),
                          levels.get(k, 0), k, j, delta(hand)) for j in range(4)]
        if not all(valid for _, valid in results):
            exact = False
            continue
        risks = tuple(v for v, _ in results)
        stuck = fsum(q for v, q in zip(risks, dist) if v > 1e-10)**quotes
        future = 1.
        for _ in range(quotes):
            future = fsum(min(v, future) * q for v, q in zip(risks, dist))
        forced += weight * stuck
        minimum += weight * future
        details.append((k, risks, stuck, future))
    return Threat(p, p * forced, p * minimum, quotes, kept, tuple(details), exact)


def public_guard(s, catalog, changes):
    """Refuse only the discretionary 13 -> unknown swap, never add a purchase.

    Use the most generous seven menu changes for the lower bound. Even
    these cannot remove the possibility of a run of mixed 3/15 quotes.
    This needs no observation of an unrevealed boost or future pair.
    """
    from runner.policy import planner
    p = s.get("fam_offer") or {}
    if (not p.get("identified") or [r["id"] for r in p.get("rules", ())] != [13]
            or s.get("game_level") != 5 or not s.get("active")
            or s.get("inspection") != "ok" or not s.get("state_id") or s.get("event_scene")
            or type(s.get("run_round")) is not int or not 1 <= s["run_round"] <= 99):
        return None
    me, foe = s["player"], s["bartender"]
    n = s["run_round"]
    price = p.get("change_cost")
    if (type(price) is not int or type(s.get("coins")) is not int or
            not 0 < price <= s["coins"] <= 999 or s["coins"] - price >= 210
            or not 0 <= changes < 4 or not 1 <= me["limit"] - me["alcohol"] <= 5
            or foe["limit"] != ROUNDS[n - 1]["limit"] or not 0 <= foe["alcohol"] < foe["limit"]):
        return None
    cards = s["tricks"]
    if any(c.get("passive") or c.get("sealed") or c.get("face_down")
           or c.get("id") not in range(1, 11) for c in cards):
        return None
    pool = tuple(sorted(d["id"] for d in catalog.get("drinks", ()) if d.get("unlocked")))
    if not {10, 20} <= set(pool) <= {10, 20, 50, 60, 70, 80, 90, 100, 110}:
        return None
    h = tuple(c["id"] for c in cards)
    levels = {c["id"]: planner.level(c) for c in cards}
    ctx = Context(me["alcohol"], foe["alcohol"], me["limit"], foe["limit"])
    q = threat(n, ctx, h, pool, levels, s["coins"], price, 7, last_replacement=changes == 3)
    if not q.exhaustive or not q.forced:
        return None
    return dict(room=me["limit"] - me["alcohol"], rule=13, price=price,
                after=s["coins"] - price, one_pair_lower_bound=q.forced,
                choice_ceiling=q.choices, keep_single_max=5)
