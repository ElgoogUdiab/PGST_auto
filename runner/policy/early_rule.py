"""A public one-turn model for buying a new Fam proposal before the first LP.

It prices a proposal *before* its drink menu exists. The terminal objective is
the probability of losing this turn, including ordinary loss. A draw survives.
This is an estimate of the cost of choosing a rule, not a campaign win rate.
"""
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
from itertools import combinations_with_replacement, permutations
from math import factorial, fsum, prod

from sim99.drink_math import capped, halved
from sim99.data import require
from sim99.deck import offers, materialize
from sim99.partner_rules import distribution as proposals
from sim99.economy import DRINK, ROUNDS, SKILL, offer_cost, stage
from sim99.resolve import rank_at, trigger_chance


@dataclass(frozen=True, slots=True)
class Profile:
    n: int
    room: int
    gap: int
    pool: tuple
    levels: tuple
    hand: tuple
    free: int


def capability(levels, hand):
    counts = Counter(hand)
    lv = {k: v for k, v in levels if counts[k] and v}
    if lv.keys() & {6, 8, 9}:
        return None
    return (min(2, counts[1]) if 1 in lv else 0, lv.get(1, 0), lv.get(2, 0),
            counts[4] if 4 in lv else 0, lv.get(4, 0), lv.get(5, 0))


@lru_cache(1024)
def random_hands(levels, count):
    """Rule 7 independently replaces the hand, then that hand is observable."""
    pool = tuple(k for k, _ in levels)
    require(pool and 0 <= count <= 4, "unknown reset pool")
    law = Counter()
    for hand in combinations_with_replacement(pool, count):
        mass = factorial(count) // prod(factorial(j) for j in Counter(hand).values())
        law[capability(levels, hand)] += mass / len(pool)**count
    require(abs(fsum(law.values()) - 1) < 1.e-10, "lost replacement probability")
    return tuple(law.items())


@lru_cache(16384)
def lose(offer, room, gap, tools):
    """Integrate unknown positions before taking any maximum.

    The supported rules have no tax, inversion, cap change or terminal reset.
    Bottles of equal strength are equivalent for the *immediate* loss only.
    This equivalence does not extend to the next hand or shop.
    """
    if tools is None or room > max(offer) or min(offer) >= gap:
        return 0.
    num, check, double, boosts, power, clock = tools
    halve = trigger_chance(2, double) if double else 0.
    both = trigger_chance(5, clock) if clock else 0.
    second = SKILL[1]["effects"][check - 1]["extra_check"] / 100 if num else 0.
    factor = SKILL[4]["effects"][power - 1]["multiply"] if boosts else 1

    @lru_cache(None)
    def best(ws, known, checks, left):
        base = 1.
        for i in range(3):
            single = bell = two = 0.
            for row in ws:
                x = row[i]
                a, b = row[(i + 1) % 3], row[(i + 2) % 3]
                if x >= room:
                    single += .5 * ((a < gap) + (b < gap))
                    bell += a + b < gap
                if double and x < gap and a + b >= room:
                    two += 1. - halve * int(halved(a + b) < room)
            base = min(base, single / len(ws))
            if clock:
                base = min(base, ((1. - both) * single + both * bell) / len(ws))
            if double:
                base = min(base, two / len(ws))
            if base == 0.:
                return 0.
        if checks and len(ws) > 1:
            # An extra flip opens two out of three, so the remaining degree
            # is also determined. A free first check can never hurt.
            hidden = [j for j in range(3) if not known & (1 << j)]
            for i in hidden:
                if len({w[i] for w in ws}) < 2:
                    continue
                partial = 0.
                for d in sorted({w[i] for w in ws}):
                    subset = tuple(w for w in ws if w[i] == d)
                    partial += len(subset) * best(subset, known | 1 << i, checks - 1, left)
                full = fsum(best((w,), 7, 0, left) for w in ws) if second else 0.
                base = min(base, ((1 - second) * partial + second * full) / len(ws))
                break
        if left and base:
            seen_unknown = False
            for i in range(3):
                if not known & (1 << i):
                    if seen_unknown:
                        continue
                    seen_unknown = True
                if all(w[i] <= 0 or w[i] >= 99 for w in ws):
                    continue
                groups = {}
                for w in ws:
                    value = capped(w[i] * factor)
                    # The original degree is determined in this domain.
                    groups.setdefault(value, []).append(w[:i] + (value,) + w[i + 1:])
                trial = fsum(len(v) * best(tuple(v), known | 1 << i, checks, left - 1)
                           for v in groups.values()) / len(ws)
                base = min(base, trial)
        return base

    ws = tuple(sorted(set(permutations(offer))))
    return best(ws, 0, num, boosts)


@lru_cache(512)
def degree_law(pool, rule):
    law = Counter()
    for ids, p in offers(pool, (), (rule,)):
        values = tuple(sorted(v for _, v in materialize(ids, (rule,), 0)))
        law[values] += p
    return tuple(law.items())


@lru_cache(65536)
def after_offers(pool, room, gap, tools, rule, count):
    if tools is None:
        return 0.
    distribution = [(lose(ds, room, gap, tools), p) for ds, p in degree_law(pool, rule)]
    cost = 1.
    for _ in range(count):
        cost = fsum(min(v, cost) * p for v, p in distribution)
    return cost


def keep(profile, rule, coins):
    remaining = coins
    count = 1
    for j in range(7):
        price = offer_cost(profile.n, j, profile.free, (rule,))
        if price and (price > 60 or remaining - price < 150):
            break
        count += 1
        remaining -= price
    hands = (random_hands(profile.levels, len(profile.hand)) if rule == 7 else
           ((capability(profile.levels, profile.hand), 1.),))
    return fsum(p * after_offers(profile.pool, profile.room, profile.gap, key, rule, count)
                for key, p in hands)


def decide(profile, rule, price, coins, changes, *, rate=.015):
    """At most four paid rule changes. Preserve actual money for drink rerolls."""
    n = profile.n
    require(2 <= n <= 8 and 0 < profile.room <= 10 and 0 < profile.gap <= ROUNDS[n - 1]["limit"]
            and type(changes) is int and 0 <= changes < 4 and 0 < price <= coins <= 999
            and profile.free >= 1 and rate >= 0, "out-of-domain early proposal")
    row = ROUNDS[n - 1]
    prob = proposals(stage(n), profile.pool, row["limit"] - profile.gap, row["limit"])
    require(all(ids in ((1,), (3,), (4,), (7,)) for ids, c, p in prob)
            and any(ids == (rule,) and c == price for ids, c, p in prob), "different proposal table")
    @lru_cache(None)
    def wait(wallet, slots):
        value = 0.
        for (r,), fee, p in prob:
            current = keep(profile, r, wallet)
            if slots and fee <= wallet:
                current = min(current, rate * fee / 100 + wait(wallet - fee, slots - 1))
            value += p * current
        return value
    now = keep(profile, rule, coins)
    other = wait(coins - price, 3 - changes)
    threshold = other + rate * price / 100
    # Intervene only where there is a material chance of dying now.
    recommendation = None
    if now > threshold + 1.e-10:
        recommendation = True
    elif other > now + .01:
        recommendation = False
    return dict(keep_loss=now, replace_cost=threshold, fee=price, remaining=coins - price,
                change=recommendation, rule=rule, room=profile.room, gap=profile.gap)


def public_policy(s, catalog, changes):
    n = s.get("run_round")
    proposal = s.get("fam_offer") or {}
    ids = tuple(r["id"] for r in proposal.get("rules", ()))
    price = proposal.get("change_cost")
    if (type(n) is not int or not 2 <= n <= 8 or s.get("game_level") != 5 or
            s.get("level_wins") != n - 1 or not s.get("active") or not s.get("state_id")
            or s.get("inspection") != "ok" or s.get("lp") != 0 or s.get("event_scene")
            or s.get("coin_flip") or s.get("reverse_selection") or not proposal.get("identified")
            or ids not in ((1,), (3,), (4,), (7,)) or type(price) is not int
            or type(s.get("coins")) is not int or not 0 < price <= s["coins"] <= 999
            or type(changes) is not int or not 0 <= changes < 4):
        return None
    me, foe = s["player"], s["bartender"]
    room = me["limit"] - me["alcohol"]
    gap = foe["limit"] - foe["alcohol"]
    cards = s["tricks"]
    pool = tuple(sorted(d["id"] for d in catalog["drinks"] if d.get("unlocked")))
    if (not 1 <= room <= 10 or not 1 <= gap <= foe["limit"] or foe["limit"] != ROUNDS[n - 1]["limit"]
            or me.get("busted") or foe.get("busted") or len(cards) > 4 or
            not {10, 20} <= set(pool) <= {10, 20, 50, 60, 70, 80, 90, 100, 110}
            or any(c.get("passive") or c.get("sealed") or c.get("face_down")
                   or c.get("id") not in SKILL for c in cards)):
        return None
    ctx = s["rule_context"]
    active = ctx.get("active_round") or {}
    free = 1 + (ctx.get("cached_totals") or {}).get("free_changes", 0) + active.get("free_changes", 0)
    offset = active.get("required_alcohol_offset", 0)
    ranks = {c["id"]: c.get("rank") for c in catalog["tricks"] if c.get("unlocked")}
    if (set(ranks) != {1, 2, 3} | {DRINK[k]["gift"] for k in pool if DRINK[k]["gift"]} or
            not s.get("coin_stop_supported") and 8 in ranks or
            any(type(v) is not int or not 0 <= v <= 3 for v in ranks.values()) or
            type(offset) is not int or type(free) is not int or not 1 <= free <= 5):
        return None
    levels = tuple(sorted((k, rank_at(k, me["alcohol"], me["limit"], rank, offset)) for k, rank in ranks.items()))
    from runner.policy import planner
    if any(planner.level(c) != dict(levels).get(c["id"]) for c in cards):
        return None
    profile = Profile(n, room, gap, pool, levels, tuple(sorted(c["id"] for c in cards)), free)
    return decide(profile, ids[0], price, s["coins"], changes)
