"""Final draw guard shared by both backends."""

def confirmed(s):
    n=s.get("run_round")
    return bool(s.get("active") and s.get("game_level")==5 and s.get("mode")=="battle"
                and type(n) is int and 1<=n<=99 and s.get("level_wins")==n-1
                and s.get("match_instance") and s.get("inspection")=="ok" and s.get("state_id")
                and all((s.get(k) or {}).get("busted") and s[k]["alcohol"]>=s[k]["limit"]>0
                        for k in ("player","bartender")))


def dialogue(s,r):
    allowed = s.get("run_round") == 99 and r.get("final_draw_supported") is True
    return (confirmed(s) and allowed and not s.get("event_scene")
            and not s.get("ui") and not s.get("glasses") and not s.get("coin_flip")
            and r.get("round")==s["run_round"] and r.get("lp")==s["lp"]
            and r.get("wins")==s["level_wins"] and r.get("coins")==s["coins"]
            and r.get("exploring") is False and r.get("waiting") is True
            and not r.get("widget") and not r.get("buttons") and r.get("dialogue")
            and r.get("state_id") and type(r.get("request")) is int)
