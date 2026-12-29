"""Cross-check solvable endgames, early fights and resource pressure."""
from collections import Counter
from dataclasses import asdict, replace
from types import SimpleNamespace

from runner.policy import planner
from pgst_mcp.card_rules import public_triple, visible_glasses
from runner.policy.advice import Recommendation, recommend, validate
from sim99.data import require
from sim99.economy import Run, offer_cost
from sim99.engine import View
from runner.policy.first import eligible, menus, table
from runner.policy.pressure import guard_stack, improve, reserve
from sim99.resolve import Context, branches, raw_worlds


def context(s, rules=()):
    me, foe = s["player"], s["bartender"]
    return Context(me["alcohol"], foe["alcohol"], me["limit"], foe["limit"], rules=tuple(rules))


def first_view(s, catalog, *, proposal=False, rolls=0, worlds=None, opened=()):
    """Use the table only on the loadout on which it was fitted."""
    if (s.get("game_level") != 5 or s.get("run_round") != 1 or s.get("level_wins") != 0
            or s.get("player_level") != 1 or type(s.get("xp")) is not int
            or not 0 <= s["xp"] < 33 or s.get("lp") != 0
            or s["rule_context"].get("base_hand_limit") != 2
            or {d["id"] for d in catalog["drinks"] if d.get("unlocked")} != {10, 20}
            or any(c.get("sealed") or c.get("face_down") or c.get("passive")
                   or c["id"] not in (1, 2, 3) for c in s["tricks"])):
        return None
    pending = dict(s, fam_offer=None, bartender_tricks=[]) if proposal else s
    rules = validate(pending)
    gauge = s.get("fam_rule_gauge")
    if type(gauge) is not int or not 0 <= gauge <= 3:
        return None
    if proposal:
        gauge = 3
    elif rules:
        # No clock or gauge overflow is possible before the first shop.
        gauge = 0
    elif gauge >= 3:
        return None
    hand = tuple(c["id"] for c in s["tricks"])
    game = Run(xp=s["xp"], coins=s["coins"])
    v = View(game, s["turn"], context(s, rules), hand, (), s["coins"], gauge, 0, rolls=rolls)
    if not eligible(v):
        return None
    if proposal:
        return v
    if any(planner.level(c) != v.ranks.get(c["id"], 0) for c in s["tricks"] if c["id"] in (1, 2)):
        return None
    if worlds is None:
        price = planner.change_price(s)
        if price != offer_cost(1, rolls, 1, rules):
            return None
        offer = public_triple(s["offered_drinks"])
        if offer not in {row for row, amount, p in menus(rules)}:
            return None
        return replace(v, offer=offer, worlds=raw_worlds(offer), price=price)
    if not worlds or len(worlds) > 6 or any(len(w) != 3 for w in worlds):
        return None
    offer = tuple(sorted(worlds[0]))
    if offer not in {row for row, amount, p in menus(rules)} or any(tuple(sorted(w)) != offer for w in worlds):
        return None
    seen = visible_glasses(s["glasses"])
    if set(seen) != {j + 1 for j in opened}:
        return None
    expected = tuple(row for row in raw_worlds(offer)
                   if all(row[j - 1] == pair for j, pair in seen.items()))
    require(Counter(expected) == Counter(worlds), "unverified first-battle observations")
    return replace(v, worlds=worlds, opened=opened, offer=offer)


def rule_reason(s, catalog, changes, old):
    proposal = s["fam_offer"]
    ids = tuple(r["id"] for r in proposal["rules"])
    price = proposal.get("change_cost")
    if not proposal.get("identified") or type(price) is not int or price < 0:
        return old
    validate(dict(s, fam_offer=None, bartender_tricks=proposal["rules"]))
    opening = first_view(s, catalog, proposal=True)
    if opening and ids in ((1,), (3,), (4,)):
        return "第一战比较换梵诡后的所有报价" if table().change(opening, ids, price, changes) else None
    if s["run_round"] == 1:
        return old
    v = SimpleNamespace(ctx=context(s), hand=tuple(c["id"] for c in s["tricks"]), coins=s["coins"])
    return "保留应急金币，优先更换威胁上限的规则" if reserve(v, ids, price) else None


def menu(s, catalog, rolls):
    opening = first_view(s, catalog, rolls=rolls)
    if opening is None:
        return None
    decision, pick = table().offer(opening)
    return decision, pick


def board(s, catalog, worlds, opened, base):
    """Only replace an incumbent win/draw with its own original certificate."""
    if base.win >= 1. - 1e-8 or base.forced_draw:
        return base, None
    opening = first_view(s, catalog, worlds=worlds, opened=opened)
    if opening:
        p = table().board(opening)
        rec = Recommendation(p, dict(first=True, score=asdict(p.score), move=asdict(p.move),
                                  exhaustive=p.exhaustive, nodes=p.nodes))
        if p.score.safe:
            return rec.plan(), rec
    player, foe = s["player"], s["bartender"]
    close = player["limit"] - player["alcohol"] <= 5 and foe["limit"] - foe["alcohol"] <= 12
    if base.bust or close and len(s["tricks"]) <= 4:
        q = recommend(s, worlds, opened)
        if q.pick.score.safe and (base.bust or q.pick.score.decided):
            return q.plan(), q
        if base.bust and allows_risk(s, worlds, opened, q):
            return q.plan(), q
    if not base.bust:
        due = s.get("fam_rule_gauge", 3)
        public = dict(s, fam_due=due is None or due >= 2)
        protected = guard_stack(public, worlds, opened, base)
        if protected.steps != base.steps:
            return protected, None
        if foe["limit"] - foe["alcohol"] >= 64:
            return improve(public, worlds, opened, base), None
    return base, None


def allows_risk(s, worlds, opened, rec):
    """Never bypass an actual safety or over-intoxication check.

    Only a complete public risk certificate can authorize this fallback.
    An exhausted search may recommend a safe path but cannot prove its absence.
    """
    if not rec or not rec.pick.exhaustive or rec.pick.score.safe or rec.pick.score.fatal:
        return False
    rules = validate(s)
    if 17 in rules or 13 in rules or any(c.get("passive") for c in s["tricks"]):
        return False
    proof = planner.solve(s, worlds, opened, symmetric=True)
    if not proof.bust or proof.forced_draw:
        return False
    move = rec.pick.move
    if move.skill in (1, 4, 8, -8):
        return True  # Recompute after the result. Never send a blind suffix.
    if move.skill not in (0, 2, 5):
        return False
    if rec.pick.score.loss >= 1. - 1e-9 and move.skill:
        return False
    rank = next((planner.level(c) for c in s["tricks"] if c["id"] == move.skill
               and planner.usable([c])), 0)
    if move.skill and not rank:
        return False
    distribution = branches(context(s, rules), worlds, move.skill, move.target, rank)
    return all(r.state != "overloss" and r.mine < r.limit + 10 for r, ds in distribution)
