"""99-mode fallback. Only a public check or an ordinary single cup."""
from dataclasses import dataclass

from runner.policy import planner
from pgst_mcp.card_rules import FAM, public_drink


@dataclass(frozen=True)
class Rescue:
    plan: planner.Plan
    proof: dict


def rescue(s, worlds, opened=()):
    """Re-prove that the ordinary solver has no safe action, including draws.

    Never choose a guaranteed defeat over a chance to survive. Any possible
    loss must be below the overkill line. No automatic play of a second step.
    """
    rules = {r["id"] for r in s.get("bartender_tricks", ())}
    cards = s["tricks"]
    if (s.get("game_level") != 5 or not s.get("active") or s.get("inspection") != "ok"
            or not s.get("state_id") or s.get("event_scene") or s.get("coin_flip")
            or s.get("reverse_selection") or s.get("fam_offer")
            or type(s.get("lp")) is not int or s["lp"] not in range(4)
            or s["rule_context"].get("overkill_margin") != 10 or rules - FAM.keys() or rules & {16, 17}
            or not 1 <= len(worlds) <= 6 or any(len(w) != 3 for w in worlds)):
        return None
    for c in cards:
        if (c.get("face_down") or c.get("id") not in (*range(1, 11), *range(101, 105), *range(201, 205))
                or (c["id"] < 100 and (c.get("passive") or c.get("alcohol_delta")))
                or (c["id"] >= 100 and (not c.get("passive") or
                    c.get("alcohol_delta") != (c["id"] % 100) * (-1 if c["id"] < 200 else 1)))):
            return None
    for w in worlds:
        for k, v in w:
            public_drink(k, v)
    me, foe = s["player"], s["bartender"]
    a, limit = me["alcohol"], me["limit"]
    b, goal = foe["alcohol"], foe["limit"]
    if not (0 <= a < limit and 0 <= b < goal) or me.get("busted") or foe.get("busted"):
        return None
    exact = planner.solve(s, worlds, opened, symmetric=True)
    if not exact.bust or exact.forced_draw:
        return None
    can = planner.usable(cards, s.get("coin_stop_supported", False))
    bonus = sum(max(0, c.get("alcohol_delta", 0)) for c in cards)
    base = dict(lp=s["lp"], worlds=len(worlds), limit=limit, overkill_at=limit + 10)
    # Buy information when it can separate a safe cup from a bust. Even an
    # extra reveal from a high-rank check is re-observed before proceeding.
    tax = planner.skill_tax(rules)
    if can[1] and (not tax or s["coins"] >= tax + (10 if s["lp"] else 0)):
        for i in range(3):
            if i in opened:
                continue
            vals = [a + max(-99, min(99, w[i][1])) + bonus for w in worlds]
            if min(vals) < limit <= max(vals) or min(vals) < limit + 10 <= max(vals):
                return Rescue(planner.Plan(((1, i),), 0, 0, 0, 0, "无保底解，先查验再重算"),
                              dict(base, action="check", slot=i + 1))
    candidates = []
    for i in range(3):
        own = [max(0, a + max(-99, min(99, w[i][1])) + bonus) for w in worlds]
        if max(own) >= limit + 10:
            continue
        losses = ties = wins = over = 0
        for w, self_after in zip(worlds, own):
            for j, (_, v) in enumerate(w):
                if j == i:
                    continue
                enemy = max(0, b + max(-99, min(99, v)) * (-1 if 13 in rules else 1))
                enemy_out = enemy >= goal + (10 if 14 in rules else 0)
                if self_after >= limit:
                    if enemy_out and not (rules & {13, 14}) and not any(c.get("passive") for c in cards):
                        ties += 1
                    else:
                        losses += 1
                elif enemy_out:
                    wins += 1
                    over += enemy >= goal + 10
        total = len(worlds) * 2
        if not losses + ties or ties == total:
            # A safe or forced-draw choice belongs to the normal planner.
            return None
        proof = dict(base, action="single", slot=i + 1, own_range=[min(own), max(own)],
                   ordinary_loss=losses / total, possible_draw=ties / total,
                   safe=sum(x < limit for x in own) / len(own))
        reason = "无保底解，争取低杯继续" if min(own) < limit else "无安全杯，避开超醉并核对结算"
        plan = planner.Plan(((0, (i,)),), 0, wins / total, over / total, (ties + losses) / total, reason)
        candidates.append(((losses, -wins, -ties, max(own), sum(own), i), Rescue(plan, proof)))
    if not candidates:
        return None
    return min(candidates, key=lambda pair: pair[0])[1]


def after_failed_offer(s, rolls, error):
    """Never bypass a safe reroll, an unrelated error or an unknown price."""
    if "无安全选杯" not in str(error):
        return None
    price = planner.change_price(s)
    if price is None or price < 0 or not 0 <= rolls <= 7:
        return None
    if rolls < 7 and (not price or price <= 60 and s["coins"] - price >= 150):
        # A solver may refuse a paid reroll when no combination in the
        # current pool can help. Respect that explicit proof.
        if not price or "没有水或可证必平" not in str(error):
            return None
    return rescue(s, planner.deals(s["offered_drinks"]))
