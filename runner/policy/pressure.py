"""Additional long-battle objective for comparing legal, safe commitments.

This module never sees a shuffled drink. The public solver supplies joint
probabilities of both meters, acquired drinks and spent cards, including
checks. The continuation score is in degrees, not a probability of winning.
"""
from collections import Counter
from dataclasses import replace
from functools import lru_cache
from math import isclose

from runner.policy import planner
from runner.policy.race import RaceEstimate
from runner.policy.survival import exposure
from sim99.economy import DRINK


def relevant(s, worlds):
    me, foe = s["player"], s["bartender"]
    if (s["game_level"] != 5 or me["limit"] < 39 or foe["limit"] - foe["alcohol"] < 64
            or s.get("event_scene") or s.get("coin_flip") or s.get("reverse_selection")
            or any(r["id"] in (13, 16, 17) for r in s["bartender_tricks"])):
        return False
    can = planner.usable(s["tricks"], s.get("coin_stop_supported", False))
    elevated = any(v >= 16 for k, v in worlds[0])
    return (bool(can[4] or elevated) and bool(can[2] or can[5] or can[9] or elevated)
            and me["alcohol"] >= 20)


def forecast(s, worlds, opened):
    me, foe = s["player"], s["bartender"]
    a, limit = me["alcohol"], me["limit"]
    b, goal = foe["alcohol"], foe["limit"]
    gap = goal - b
    hand = Counter(c["id"] for c in s["tricks"])
    fee = planner.skill_tax(x["id"] for x in s["bartender_tricks"])
    next_rule = s.get("fam_due", False)

    @lru_cache(None)
    def after(own, enemy, used, ids, wipe):
        now = max(0, a + own)
        room = limit - now
        left = s["coins"] - len(used) * fee
        if room <= 0 or left < 0:
            raise ValueError("unsafe pressure branch")
        if enemy >= gap:
            return 200. + min(10, enemy - gap) * .4, 0
        if wipe:
            future = Counter({1: wipe - 1})
        else:
            future = hand.copy()
            future.subtract(used)
            future.update(DRINK[k]["gift"] for k in ids if DRINK[k]["gift"])
        margin = 16 if next_rule else 12
        saves = future[6] + future[8] + (future[9] if room <= 4 else 0)
        guard = min(1, saves)
        # An extra few degrees at low intoxication improve the next clock,
        # double and blessing. Intoxication past the last tier is a cost.
        tier = min(46, limit - 14)
        progress = .7 * (min(tier, now) - min(tier, a))
        risk = 1.25 * max(0, now - tier)
        exposure_cost = max(0, margin - room)
        risk += exposure_cost**1.55 * (.45 if guard else 1.35)
        if room <= 1 and not guard:
            risk += 160
        if next_rule and room < 15 and left < 300 and not guard:
            risk += 24
        reward = 0.
        # Diminishing returns for duplicates except the second blessing.
        for card, values in ((4, (19, 18, 6, 2)), (5, (11, 4)), (2, (4, 1.5)), (8, (9, 4)),
                            (6, (5, 2)), (1, (3., .8)), (9, (4.,))):
            reward += sum(values[:max(0, future[card])])
        pairing = bool(future[2] or future[5])
        reward += 5 * bool(future[4] and pairing)
        # A strong opponent hit should be worth more than reducing the
        # player's meter from an already comfortable level to zero.
        spent = fee * len(used)
        outlay = .035 * spent + .09 * max(0, min(351, s["coins"]) - left)
        return (min(gap, enemy) + progress + reward - risk - outlay -
                1.5 * len(used) + 1.2 * len(ids)), float(room <= 1 and not guard)

    def evaluate(plan, checks=0):
        value = risk = mass = 0.
        for p, own, enemy, used, ids, wipe in plan.paths:
            utility, danger = after(own, enemy, (1,) * checks + tuple(sorted(used)), ids, wipe)
            value += p * utility
            risk += p * danger
            mass += p
        if not isclose(mass, 1., abs_tol=1e-7):
            raise ValueError("incomplete attack branches")
        waste = exposure(plan, s, worlds, opened)
        return RaceEstimate(value - 40 * waste, risk)
    return evaluate


def improve(s, worlds, opened, base):
    if (base.win >= 1 - 1e-8 or base.bust or base.forced_draw or not relevant(s, worlds)):
        return base
    me = s["player"]
    room = me["limit"] - me["alcohol"]
    # Leave access to the existing emergency water policy. A long
    # opponent gap makes spending the last pair particularly expensive.
    if room < 17 or me["limit"] < 52:
        return base
    if (me["alcohol"] >= 46 and base.steps[0][0] in (-8, 4)
            and any(k == 8 for k in (c["id"] for c in s["tricks"]))
            and sum(c["id"] == 4 for c in s["tricks"]) >= 2):
        return base
    evaluate = forecast(s, worlds, opened)
    alternative = planner.solve(s, worlds, opened, simulation=True, evaluator=evaluate,
                 after_check=lambda plan, n: evaluate(plan, n).score,
                 all_safe=True, symmetric=True, long_attack=True)
    if alternative.bust or alternative.forced_draw or alternative.win + 1e-8 < base.win:
        return base
    if alternative.win >= 1 - 1e-8:
        return alternative
    if not alternative.paths or not alternative.forecast or alternative.forecast.stranded:
        return base
    # Risk and resource prices break ties. A change needs evidence of
    # actual progress on the long gap, not just a different reserve model.
    damage = sum(p * foe for p, own, foe, *_ in alternative.paths)
    if damage < 24 and not any(v >= 16 for k, v in worlds[0]):
        return base
    gap = s["bartender"]["limit"] - s["bartender"]["alcohol"]
    fee = planner.skill_tax(r["id"] for r in s["bartender_tricks"])
    have = Counter(c["id"] for c in s["tricks"])
    if exposure(alternative, s, worlds, opened) > .12:
        return base
    for p, own, foe, spent, bottles, wipe in alternative.paths:
        if p <= 0 or foe >= gap:
            continue
        if fee and spent and s["coins"] - fee * len(spent) < 320:
            return base
        after = have - Counter(spent)
        after.update(DRINK[k]["gift"] for k in bottles if DRINK[k]["gift"])
        need = 12 if gap - foe < 60 else 18 if after[8] and after[4] else 23
        if room - own < need + int(s.get("fam_due", False)) * 2:
            return base
    # The expanded search already orders equal scores by the safe plan's
    # rank. Keep that choice on a tie, whether the original backend attached
    # branch details or returned only the action and its aggregate score.
    if base.paths and evaluate(base).score > alternative.forecast.score + 1.e-7:
        return base
    return replace(alternative, reason="长局保留安全余量，优先兑现叠加祝福")


def reserve(v, ids, cost):
    """Spend on a real immediate threat. A cheap nuisance can be preferable
    to a new unknown rule and an empty wallet. None keeps the client choice.
    """
    ctx = v.ctx
    gap = ctx.goal - ctx.b
    room = ctx.limit - ctx.a
    hand = Counter(v.hand)
    spare = v.coins - cost
    rules = set(ids)
    if 17 in rules:
        # Keep the higher skill tiers accessible, and do not accept a
        # decrease with little room unless we literally cannot replace it.
        return (room < 24 or ctx.limit < 57 or 2 in ids or 13 in ids or
                spare >= 400 or (spare >= 200 and gap >= 130))
    if 13 in rules:
        return ctx.b > 10 or room < 14 or spare >= 430
    if 16 in rules:
        return True
    if 6 in rules:
        return ctx.b >= 16 or room < 19 or spare >= 250
    if rules & {1, 2, 8} and room < 12:
        return True
    if rules & {9, 12, 18, 19} and room < 9:
        return True
    if 7 in rules and (hand[4] or hand[5] or hand[8]):
        return spare >= 260 or room <= 18 or bool(hand[4] >= 2 and (hand[8] or hand[5]))
    if 15 in rules:
        return (room <= 11 or len(v.hand) >= 3 and spare >= 460 and
                (hand[4] > 0 or bool(rules & {2, 9, 19})))
    return False


def guard_stack(s, worlds, opened, base):
    """Price a miss before committing a second or third blessing.

    A MAX clock or taking both other cups makes the intended drink certain.
    A late check can change the best target. Re-evaluate the original
    posterior after the check, and never suppress an existing sure finish.
    """
    if (not base.steps or base.steps[0][0] != 4 or base.bust or base.forced_draw or
            base.win >= 1 - 1.e-8 or s.get("game_level") != 5 or s.get("event_scene")
            or s.get("reverse_selection") or s.get("coin_flip")
            or any(r["id"] in (13, 16, 17) for r in s["bartender_tricks"])):
        return base
    risk = exposure(base, s, worlds, opened)
    if risk < .2:
        return base
    evaluate = forecast(s, worlds, opened)
    def alternative(visible):
        return planner.solve(visible, worlds, opened, simulation=True,
            after_check=lambda plan, n: evaluate(plan, n).score,
            evaluator=evaluate, all_safe=True, symmetric=True, long_attack=True)
    choice = alternative(s)
    if exposure(choice, s, worlds, opened) >= risk or choice.steps == base.steps:
        # Existing copies retain their continuation value. Do not erase
        # them from the real hand or change the estimated odds of drawing.
        kept = [dict(c, sealed=True) if c["id"] == 4 else c for c in s["tricks"]]
        choice = alternative(dict(s, tricks=kept))
    if (choice.bust or choice.forced_draw or choice.win + 1.e-8 < base.win or
            choice.overkill + 1.e-8 < base.overkill or choice.forecast and choice.forecast.stranded):
        return base
    if choice.steps == base.steps or exposure(choice, s, worlds, opened) >= risk:
        return base
    return replace(choice, reason="叠加可能落空，先保留祝福或锁定梵的杯子")
