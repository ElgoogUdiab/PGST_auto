"""Public, win-preserving comparison of search opportunities and XP."""
from dataclasses import replace
from runner.policy import planner
from sim99.economy import level_at, searches, victory_income


def improve(s, worlds, opened, base):
    if (base.win < 1 - 1.e-8 or base.forced_draw or base.bust or
            not 1 <= s.get("run_round", 0) <= 18 or type(s.get("xp")) is not int
            or any(c.get("passive") or c.get("face_down") for c in s["tricks"])):
        return base
    rules = {r["id"] for r in s["bartender_tricks"]}
    if rules & {13, 14, 16, 17}:
        return base
    me, foe = s["player"], s["bartender"]
    a, b = me["alcohol"], foe["alcohol"]
    start = max(s["xp"] + a, me.get("total_consumed") or 0)
    mult = 3 if 2 in rules else 2 if 1 in rules else 1
    fee = planner.skill_tax(rules)
    def key(plan):
        acc = [0.] * 6
        for p, own, other, used, _, _ in plan.paths:
            final = max(0, a + own)
            if (final >= me["limit"] or other + b < foe["limit"] or not p > 0
                    or 3 in used or s["coins"] < fee * len(used)):
                return (-1.,) * len(acc)
            income = victory_income(final, other + b, foe["limit"], mult)
            coins = min(999, s["coins"] - fee * len(used) + income)
            slots = min(searches(final), 3, coins // 50)
            xp = start + max(0, own)
            # A guaranteed win has already been established. Across such
            # finishes prefer the first candle, usable visits, and levels.
            step = (int(xp >= 71), slots, level_at(xp), min(380, coins), xp, coins)
            for i, item in enumerate(step):
                acc[i] += p * item
        return tuple(round(x, 8) for x in acc)
    choice = planner.solve(s, worlds, opened, win_rank=key, symmetric=True)
    if (not choice.paths or choice.steps == base.steps or choice.bust or choice.forced_draw
            or choice.win < 1. - 1.e-8 or choice.overkill + 1.e-8 < base.overkill
            or key(choice)[0] < 0 or base.paths and key(choice) <= key(base)):
        return base
    return replace(choice, reason="保胜并核对蜡烛、探索次数和升级")
