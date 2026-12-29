"""Pure readiness checks for public 99-series panels. No input dispatch."""
from collections import Counter

from pgst_mcp.card_rules import public_triple, visible_glasses
from runner.policy import planner
from runner.policy.planner import change_price
from runner.driver.resume import CHOICE, automatic_drink, board_ready


def menu_key(s):
    """Require a selectable two-button panel and a complete price and proposal."""
    if (not s.get("active") or s.get("inspection") != "ok" or not s.get("state_id") or
            (s.get("ui") or {}).get("widget") != CHOICE or s.get("event_scene") or
            s.get("coin_flip") or (s.get("discard") or {}).get("required") or
            not any(a["action"] == "accept_offer" for a in s.get("action_candidates", ()))):
        return None
    labels = {x.get("text") for x in s.get("labels", ())}
    fam = s.get("fam_offer")
    if not {"更改", "接受" if fam else "就是它了"} <= labels:
        return None
    if fam:
        rs = fam.get("rules") or []
        if (not fam.get("identified") or not 1 <= len(rs) <= 2 or
                not all(type(r.get("id")) is int for r in rs)):
            return None
        kind, price, values = "rules", fam.get("change_cost"), tuple(sorted(r["id"] for r in rs))
    else:
        kind, price = "drinks", change_price(s)
        try:
            values = public_triple(s.get("offered_drinks"))
        except ValueError:
            return None
    if type(price) is not int or price < 0 or type(s.get("coins")) is not int:
        return None
    return kind, price, values, s["coins"]


def changed_offer(before, after, age):
    """A repeat deal can be identical. Do not fast-track an unchanged free screen."""
    old, new = menu_key(before), menu_key(after)
    if not old or not new or old[0] != new[0] or not before.get("match_instance"):
        return None
    if any(before.get(k) != after.get(k) for k in
           ("game_level", "run_round", "level_wins", "lp", "turn", "match_instance")):
        return None
    if before.get("game_level") != 5 or old[3] - new[3] != old[1]:
        return None
    if old == new and (old[1] or (age < 3.25 and before.get("live") is not False)):
        return None
    return new


def discard_finished(before, after, removed):
    """Transition out of discard mode with exactly the selected card IDs gone."""
    if (after.get("discard") or {}).get("required"):
        return False
    if not after.get("active") or after.get("inspection") != "ok" or not after.get("state_id"):
        return False
    if not before.get("match_instance") or before.get("match_instance") != after.get("match_instance"):
        return False
    def cards(s):
        return Counter(c["id"] for c in s.get("tricks", ()) if not c.get("face_down"))
    count = before["discard"]["required"]
    return (count > 0 and len(removed) == count
            and len(before.get("tricks", ())) - len(after.get("tricks", ())) == count
            and cards(after) + Counter(removed) == cards(before))


def identity(s):
    return [s.get(k) for k in ("game_level", "run_round", "level_wins", "lp", "turn", "match_instance")]


def _cards(s):
    return tuple((c["id"], bool(c.get("sealed")), bool(c.get("passive")), planner.level(c),
                  c.get("alcohol_delta", 0), c.get("selectable", True)) for c in s["tricks"])


def _valid(s):
    return (s.get("active") and s.get("mode") == "battle" and s.get("inspection") == "ok"
            and s.get("game_level") == 5 and s.get("match_instance") and s.get("state_id")
            and not s.get("event_scene") and not s.get("reverse_selection")
            and type(s.get("coins")) is int and 0 <= s["coins"] <= 999
            and type(s.get("turn")) is int and type(s.get("run_round")) is int
            and s.get("level_wins") == s["run_round"] - 1
            and all(s.get(k) and s[k].get("busted") is False for k in ("player", "bartender"))
            and isinstance(s.get("tricks"), list)
            and not any(not c or c.get("face_down") for c in s["tricks"]))


def _table(s):
    return (tuple(identity(s)), s.get("xp"), s.get("player_level"),
            tuple((s[k]["alcohol"], s[k]["limit"]) for k in ("player", "bartender")),
            tuple(r["id"] for r in s["bartender_tricks"]))


def _visible(s):
    glasses = s.get("glasses") or []
    if (len(glasses) != 3 or {g.get("slot") for g in glasses} != {1, 2, 3} or
            any(not g.get("opened") and (g.get("drink") or g.get("modified_alcohol") is not None)
                for g in glasses)):
        return None
    return tuple(sorted(visible_glasses(glasses).items()))


def board_key(s):
    if (not _valid(s) or s.get("fam_offer") or s.get("coin_flip")
            or not (board_ready(s) or automatic_drink(s))):
        return None
    visible = _visible(s)
    if visible is None:
        return None
    buttons = tuple((c.get("index"), c.get("name"), c.get("trick_id"))
                  for c in s.get("controls", ()) if c.get("trick_id"))
    return (_table(s), _cards(s), s["coins"], visible, bool(board_ready(s)), buttons)


def selected(before, after, k):
    """A charged card can disappear before its payment is shown."""
    if (not _valid(after) or _table(before) != _table(after)
            or before["coins"] - after["coins"] not in (0, planner.skill_tax(_table(before)[-1]))
            or Counter(c["id"] for c in before["tricks"]) !=
               Counter(c["id"] for c in after["tricks"]) + Counter([k])):
        return None
    return (tuple(identity(after)), _cards(after))


def deal(before, after):
    """Accepted price and received deck income are different transactions."""
    from sim99.economy import deck_income
    board = board_key(after)
    if (not board or board[3] or board[0] != _table(before)
            or [c["id"] for c in before["tricks"]] != [c["id"] for c in after["tricks"]]):
        return None
    rules = board[0][-1]
    factor = 3 if 2 in rules else 2 if 1 in rules else 1
    active = (before.get("rule_context") or {}).get("active_round") or {}
    bonus = active.get("coin_multiplier")
    multipliers = (bonus,) if bonus in (1, 2) else (1, 2)
    offer = public_triple(before["offered_drinks"])
    balances = {min(999, before["coins"] + deck_income(offer, factor * i)) for i in multipliers}
    return board if after["coins"] in balances else None


def setup(before, after, worlds, k, i, receipt=None):
    """Accept only a legal reveal, conversion or multiplier plus the actual tax."""
    from sim99.resolve import observations
    board = board_key(after)
    if (not board or not selected(before, after, abs(k))
            or before["coins"] - after["coins"] != planner.skill_tax(board[0][-1])):
        return None
    old = {j - 1: v for j, v in _visible(before)}
    new = {j - 1: v for j, v in board[3]}
    if (i not in new or not old.keys() <= new.keys()
            or any(new[j] != v for j, v in old.items() if j != i)):
        return None
    actual = k
    if abs(k) == 8:
        if (not receipt or receipt.get("slot") != i + 1 or receipt.get("requested_id") != (40 if k > 0 else 30)
                or new[i] not in ((30, -3), (40, 9))):
            return None
        actual = 8 if new[i][0] == 40 else -8
        if receipt.get("verified"):
            if actual != k or receipt.get("actual_id") != new[i][0]:
                return None
        elif receipt.get("status") != "mismatch":
            return None
    lv = next((planner.level(c) for c in before["tricks"] if c["id"] == abs(k)
             and planner.usable([c], before.get("coin_stop_supported", False))), 0)
    if not lv:
        return None
    for p, rows, reveals in observations(worlds, tuple(old), actual, i, lv):
        if p > 0 and set(reveals) == new.keys() and any(all(w[j] == v for j, v in new.items()) for w in rows):
            return board
    return None


def discard_step(before, after, number):
    d = after.get("discard") or {}
    total = before["discard"]["required"]
    if (not _valid(after) or _table(before) != _table(after) or before["coins"] != after["coins"]
            or before["tricks"] != after["tricks"] or d.get("required") != total
            or d.get("selected") != number or not 0 <= number <= total):
        return None
    if number == total and (not d.get("can_confirm") or not any(
            c["action"] == "confirm_discard" for c in after["action_candidates"])):
        return None
    return (tuple(identity(after)), number, after["state_id"])


def discarded(before, after, removed):
    if (not _valid(after) or identity(before)[:4] != identity(after)[:4]
            or before["match_instance"] != after["match_instance"]
            or after["turn"] not in (before["turn"], before["turn"] + 1)
            or (after.get("discard") or {}).get("required")):
        return None
    if discard_finished(before, after, removed):
        return (_cards(after), after["coins"], after["turn"])
    # A subsequent hand-changing rule can replace the remaining card IDs.
    # A new menu by itself cannot acknowledge an arbitrary disappearance.
    rules = {r["id"] for r in after["bartender_tricks"]}
    if (rules & {7, 15} and menu_key(after) and
            len(after["tricks"]) + len(removed) == len(before["tricks"])):
        return (_cards(after), after["coins"], after["turn"], menu_key(after))
    return None


def stamp(s):
    return (identity(s), s.get("coins"), s.get("xp"), s.get("player_level"),
            tuple((s.get(k) or {}).get(f) for k in ("player", "bartender")
                  for f in ("limit", "alcohol", "busted", "total_consumed")))


def ready(s):
    me = s.get("player") or {}
    foe = s.get("bartender") or {}
    n = s.get("run_round")
    return (s.get("active") and s.get("mode") == "battle" and s.get("game_level") == 5
            and type(n) is int and 1 <= n <= 99 and s.get("level_wins") == n - 1
            and s.get("match_instance") and s.get("inspection") == "ok" and s.get("state_id")
            and not any(s.get(k) for k in ("event_scene", "ui", "glasses", "reverse_selection",
                                          "coin_flip", "fam_offer", "offered_drinks"))
            and me.get("busted") is False and foe.get("busted") is True
            and all(type(x) is int for x in (me.get("limit"), me.get("alcohol"),
                    me.get("total_consumed"), foe.get("limit"), foe.get("alcohol"),
                    s.get("xp"), s.get("lp"), s.get("coins")))
            and 0 <= me["alcohol"] < me["limit"] and foe["alcohol"] >= foe["limit"] > 0)


def victory(s, r):
    if not (ready(s) and r.get("won") is True and r.get("state_id")
            and r.get("round") == s["run_round"] and r.get("wins") == s["level_wins"]
            and all(r.get(k) == s[k] for k in ("lp", "coins", "xp"))):
        return False
    return bool(r.get("exploring") or (r.get("waiting") and r.get("dialogue")
                and not r.get("event") and not r.get("widget") and not r.get("buttons")
                and r.get("exploring") is False))


def frozen(s):
    """Fields that must survive a pause. No hidden cup information."""
    if (not s.get("active") or s.get("mode") != "battle" or s.get("game_level") != 5
            or s.get("inspection") != "ok" or not s.get("state_id") or not s.get("match_instance")
            or type(s.get("run_round")) is not int or not 1 <= s["run_round"] <= 99
            or s.get("level_wins") != s["run_round"] - 1
            or any(type(s.get(k)) is not int for k in ("lp", "player_level", "xp", "turn", "coins"))
            or not isinstance(s.get("tricks"), list)
            or any(c.get("face_down") for c in s["tricks"])):
        return None
    actors = tuple((s.get(k) or {}).get(f) for k in ("player", "bartender")
                 for f in ("alcohol", "limit", "busted"))
    if None in actors:
        return None
    return (identity(s), actors, s["player_level"], s["xp"], s["coins"],
            [c["id"] for c in s["tricks"]], [r["id"] for r in s.get("bartender_tricks", ())])


def route(s):
    keys = ("round", "wins", "lp", "xp", "coins", "remaining", "exploring", "won")
    if (not s.get("state_id") or any(s.get(k) is None for k in keys)
            or type(s.get("round")) is not int or not 1 <= s["round"] <= 99):
        return None
    return tuple(s[k] for k in keys)
