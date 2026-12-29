"""Public-only adapter for a joint fallback after the original guard would stop."""
from dataclasses import asdict
from types import SimpleNamespace

from runner.policy import planner
from pgst_mcp.card_rules import public_drink, public_triple, visible_glasses
from runner.policy.advice import Recommendation, validate
from sim99.data import require
from sim99.economy import CONST, deck_income
from sim99.resolve import Context, delta, raw_worlds, modifiers
from runner.policy.shared17 import plan
from runner.policy.tactics import Pick


def joint(s, worlds=None, opened=()):
    """Return one action and both verdicts. Any setup must be followed by a fresh review."""
    rules = validate(s)
    require(17 in rules and 18 not in rules, "unexpected shared fallback")
    me, foe = s["player"], s["bartender"]
    cash = s["coins"]
    if worlds is None:
        require(not opened and not s.get("glasses"), "not at a fresh offer")
        offer = public_triple(s.get("offered_drinks"))
        worlds = raw_worlds(offer)
        # No unobserved income soul is assumed. A board is always reassessed
        # with actual money before a card can be sent.
        cash = min(CONST["max_coins"], cash + deck_income(offer, 3 if 2 in rules else 2 if 1 in rules else 1))
    else:
        glasses = s.get("glasses", [])
        require(len(glasses) == 3 and sorted(g.get("slot") for g in glasses) == [1, 2, 3]
                and all(g.get("opened") or (not g.get("drink") and g.get("modified_alcohol") is None)
                        for g in glasses), "unknown public glass identity")
        seen = visible_glasses(glasses)
        require(1 <= len(worlds) <= 6 and set(seen) == {j + 1 for j in opened}
                and all(len(row) == 3 and all(row[j - 1] == val for j, val in seen.items()) for row in worlds),
                "unconfirmed public history")
        worlds = tuple(tuple(public_drink(k, a) for k, a in w) for w in worlds)
    hand = tuple(c["id"] for c in s["tricks"])
    ranks = {}
    sealed = []
    for i, card in enumerate(s["tricks"]):
        if not planner.usable([card], s.get("coin_stop_supported", False)):
            sealed.append(i)
            continue
        k = card["id"]
        rank = planner.level(card)
        require(ranks.setdefault(k, rank) == rank, "unequal active ranks for the same card")
    ctx = Context(me["alcohol"], foe["alcohol"], me["limit"], foe["limit"], delta(hand), rules, effects=modifiers(hand))
    earned = me.get("total_consumed")
    if type(earned) is not int or earned < 0:
        earned = s.get("xp") or 0
    staged = SimpleNamespace(ctx=ctx, hand=hand, ranks=ranks, sealed=tuple(sealed), coins=cash,
                           opened=tuple(opened), worlds=worlds, positive=0,
                           run=SimpleNamespace(lp=s["lp"], xp=earned, banked=0))
    q = plan(staged)
    if not q.acceptable or q.result.unsafe:
        return None
    protection = q.result.conservative
    proof = dict(shared_response=True, rules=rules, worlds=len(worlds), nodes=q.nodes,
               exhaustive=q.exhaustive, lp=s["lp"], move=asdict(q.move), normal=asdict(q.result.normal),
               conservative=asdict(protection), unsafe=q.result.unsafe, credit=cash, last_chance=True)
    return Recommendation(Pick(q.move, protection, q.nodes, q.exhaustive), proof)
