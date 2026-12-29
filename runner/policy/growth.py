"""Early-series XP tie-breaks. Only the public current battle is used."""
from dataclasses import replace
from math import isclose

from runner.policy import planner


# Integer bounds inferred from two local challenge series, not game constants.
NEXT_LEVEL = {1: (31, 37), 2: (70, 71)}


def snapshot(s):
    """Keep settled experience separate from the potentially unsettled meter."""
    return dict(level=s.get("player_level"), xp=s.get("xp"), base_limit=s.get("alcohol_max"),
                hand_limit=(s.get("rule_context") or {}).get("base_hand_limit"),
                consumed=(s.get("player") or {}).get("total_consumed"))


def ranker(s):
    level, xp = s.get("player_level"), s.get("xp")
    if (s.get("game_level") != 5 or not 1 <= s.get("run_round", 0) < 99
            or level not in NEXT_LEVEL or type(xp) is not int or xp < 0
            or any(r["id"] in (13, 14, 16, 17, 19) for r in s["bartender_tricks"])
            or any(c.get("face_down") or c.get("passive") or c.get("alcohol_delta") for c in s["tricks"])):
        return None
    lo, hi = NEXT_LEVEL[level]
    # A conservative proxy: water can lower the meter, but never earns extra
    # credit here. Do not add total_consumed, which can include previous battles.
    current = xp + s["player"]["alcohol"]
    if xp >= hi or current >= NEXT_LEVEL[2][1] or (level == 2 and xp < NEXT_LEVEL[1][0]):
        return None

    def score(plan):
        high = low = progress = 0.
        for p, delta, _, _, _, _ in plan.paths:
            projected = current + max(0, delta)
            high += p * (projected >= hi)
            low += p * (projected >= lo)
            progress += p * min(max(0, delta), NEXT_LEVEL[2][1] - current)
        return tuple(round(x, 8) for x in (plan.overkill, high, low, progress))
    return score


def improve(s, worlds, opened, base):
    """Never trade away a win, a draw, overkill, or a turn for XP."""
    if base.bust or base.forced_draw or base.win < 1 - 1e-8:
        return base
    score = ranker(s)
    if score is None:
        return base
    chosen = planner.solve(s, worlds, opened, win_rank=score)
    if (chosen.steps == base.steps or chosen.bust or chosen.forced_draw
            or chosen.win < 1 - 1e-8 or chosen.overkill < base.overkill - 1e-8
            or not isclose(sum(row[0] for row in chosen.paths), 1., abs_tol=1e-8)):
        return base
    for p, own, foe, used, _, _ in chosen.paths:
        if p > 0 and (3 in used or s["player"]["alcohol"] + own >= s["player"]["limit"]
                      or s["bartender"]["alcohol"] + foe < s["bartender"]["limit"]):
            return base
    return replace(chosen, reason="保胜收尾兼顾经验，" + chosen.reason)
