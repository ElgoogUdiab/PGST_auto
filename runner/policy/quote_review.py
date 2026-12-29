"""Check the public budget before a late-game replacement."""
from runner.policy.advice import validate
from sim99.economy import ROUNDS, level_at
from runner.policy.quote_guard import price


def allow_tempo(s):
    me = s.get("player") or {}
    limit, value, coins = me.get("limit"), me.get("alcohol"), s.get("coins")
    return (all(type(x) is int for x in (limit, value, coins))
            and 0 <= value <= limit - 23 and 380 <= coins <= 999)


def review(s, changes, prior):
    n = s.get("run_round")
    offer = s.get("fam_offer") or {}
    level, xp = s.get("player_level"), s.get("xp")
    if (s.get("game_level") != 5 or type(n) is not int or not 36 <= n <= 99 or
            s.get("level_wins") != n - 1 or s.get("inspection") != "ok" or not offer.get("identified")
            or not s.get("active") or not s.get("state_id") or not offer.get("rules")
            or s.get("offered_drinks") or s.get("glasses") or s.get("coin_flip") or
            s.get("reverse_selection") or s.get("event_scene") or
            type(s.get("lp")) is not int or type(s.get("coins")) is not int or
            type(level) is not int or type(xp) is not int or xp < 0 or level_at(xp) != level or
            s["bartender"]["limit"] != ROUNDS[n - 1]["limit"] or
            any(not x or x.get("face_down") or x.get("sealed") for x in s["tricks"])):
        return None
    rules = validate(dict(s, fam_offer=None, bartender_tricks=offer["rules"]))
    me = s["player"]
    return price(level, n, me["limit"] - me["alcohol"], s["lp"], s["coins"],
                 tuple(c["id"] for c in s["tricks"]), rules, offer.get("change_cost"),
                 changes, bool(prior))
