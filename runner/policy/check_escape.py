"""A check is safe if each *observable* result has its own safe response.

This is not permission to drink on a partial proof. The returned step can only
be a check. The next board must again prove its own action from public evidence.
"""
from collections import defaultdict

from runner.policy import planner


def inspect_to_escape(s, worlds, opened=(), *, settle=False):
    rules = {r["id"] for r in s["bartender_tricks"]}
    if (s.get("game_level") != 5 or s.get("fam_offer") or s.get("reverse_selection")
            or not rules <= {4, 19} or not worlds or len(worlds) > 6
            or any(c.get("face_down") or c.get("sealed") or c.get("alcohol_delta")
                   or c.get("passive") for c in s["tricks"])):
        return None
    tax = planner.skill_tax(rules)
    def proof(node, rows, visible, depth):
        if depth >= 2 or node["coins"] < tax or not planner.usable(node["tricks"])[1]:
            return None
        cards = node["tricks"].copy()
        card = cards.pop(next(i for i, c in enumerate(cards) if c["id"] == 1 and planner.usable([c])))
        child = dict(node, tricks=cards, coins=node["coins"] - tax)
        unknown = sorted({0, 1, 2} - visible)
        for target in unknown:
            if len({row[target] for row in rows}) <= 1:
                continue
            reveals = [(target,)]
            if planner.level(card) > 1:
                reveals.extend((target, i) for i in unknown if i != target)
            ok = True
            for pair in reveals:
                groups = defaultdict(list)
                for row in rows:
                    groups[tuple(row[i] for i in pair)].append(row)
                observed = visible.union(pair)
                for group in groups.values():
                    sub = tuple(group)
                    p = planner.solve(child, sub, observed, symmetric=True)
                    if p.forced_draw or (not p.bust and (not settle or p.win >= 1 - 1e-8)):
                        continue
                    # The ordinary policy takes any already safe plan. It
                    # will only ask for another rescue on a true stop.
                    if not p.bust or not proof(child, sub, observed, depth + 1):
                        ok = False
                        break
                if not ok:
                    break
            if ok:
                return planner.Plan(((1, target),), 0, 0, 0, 0, "仅查验，各公开结果可分别安全行动或必平")
    return proof(s, tuple(worlds), frozenset(opened), 0)


def keep_offer(s, reason):
    """Override a protective reroll only when all reveals settle this turn."""
    if reason != "连战优先保命":
        return False
    return bool(inspect_to_escape(s, planner.deals(s["offered_drinks"]), settle=True))


def guarded_offer(s, decide, *, before_roll=True):
    """Price the option to inspect before consuming an emergency reroll."""
    try:
        result = decide()
    except ValueError as exc:
        if "无安全选杯" not in str(exc) or not inspect_to_escape(s, planner.deals(s["offered_drinks"])):
            raise
        return None, None, 0.
    if before_roll and keep_offer(s, result[0]):
        return None, None, 0.
    return result


def guarded_board(s, worlds, opened, plan):
    if plan.bust and not plan.forced_draw:
        return inspect_to_escape(s, worlds, opened) or plan
    return plan
