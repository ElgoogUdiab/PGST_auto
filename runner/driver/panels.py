"""Visible 99-mode panels and legal input targets."""
from pgst_mcp import retry
from sim99.data import require
from . import receipts
from runner.driver.resume import CARDS, entry, intro, tutorial

ROWS = {1: [11], 2: [21, 22], 3: [31, 32, 33], 4: [41, 42, 43, 44], 5: list(range(51, 56)),
      6: list(range(6)), 7: [6, 7, 8, 9, 10, 12, 13], 8: [14, 15, 16, 17, 18, 19, 20, 23],
      9: [25, 24, 26, 27, 28, 29, 30, 34, 35], 10: [36, 37, 38, 39, 40, 45, 46, 47, 48, 49]}


def control(s, index, discard=False):
    """Check the whole row, including duplicates, before resolving a button."""
    cards = s["tricks"]
    require((s.get("ui") or {}).get("widget") == CARDS and len(cards) in ROWS, "未知手牌布局")
    require(bool((s.get("discard") or {}).get("required")) == discard, "弃牌阶段不匹配")
    require(not any(c.get("face_down") for c in cards), "不能操作暗牌")
    controls = [c for c in s["controls"] if c.get("trick_id")]
    by_name = {c["name"]: c for c in controls}
    require(len(controls) == len(by_name), "重复的手牌控件")
    row = [by_name.get("Card_" + str(k) if k else "Card") for k in ROWS[len(cards)]]
    require(all(x and x["trick_id"] == c["id"] for x, c in zip(row, cards)), "手牌与控件不匹配")
    require(discard or cards[index]["id"] in (1, 2, 4, 5, 6, 8, 9), "禁止使用此牌")
    return row[index]["index"]


def ready(s):
    """Stable, actionable public frames only."""
    if s.get("terminal"):
        return "end"
    if s.get("game_level") != 5 or not 1 <= s.get("run_round", 0) <= 99:
        return None
    if s.get("mode") == "exploration":
        return "route"
    if s.get("inspection") != "ok" or not s.get("active") or not s.get("state_id"):
        return None
    me, foe = s.get("player") or {}, s.get("bartender") or {}
    if me.get("busted") or foe.get("busted"):
        if not s.get("glasses") and not s.get("ui") and not s.get("event_scene"):
            return "result"
        return None
    if s.get("event_scene") or s.get("coin_flip") or s.get("reverse_selection"):
        return None
    if receipts.menu_key(s):
        return "offer"
    if entry(s) == "discard":
        return "discard"
    if receipts.board_key(s):
        return "board"
    if tutorial(s) or intro(s) and not s.get("ui"):
        return "intro"
    return None


def selectable(before, x, i):
    return (receipts.identity(x) == receipts.identity(before)
            and x.get("active") and x.get("inspection") == "ok" and not x.get("ui")
            and not x.get("event_scene") and not x.get("coin_flip")
            and any(a["action"] == "choose_glass" and a["target"] == i + 1
                    for a in x.get("action_candidates", ())))


def safe_start(loss, receipt, s):
    require(receipt and receipt.get("left") and receipt["expected_xp"] == loss.consumed
            and (receipt["paid"] or loss.coins < 10), "缺少镜子和回程凭据")
    require(entry(s) == "offer" and s.get("turn") == 0 and not s.get("fam_offer")
            and retry.stamp(s)[:3] == loss.identity[:3] and retry.stamp(s)[-1] == loss.identity[-1]
            and all(not s[k]["busted"] and s[k]["alcohol"] == 0 for k in ("player", "bartender"))
            and s.get("coins") == loss.coins - (10 if receipt["paid"] else 0)
            and loss.growth_ok(dict(lp=s["lp"], xp=s["xp"], level=s["player_level"])),
            "重赛场次、读数、经验、蜡烛或余额不符")
