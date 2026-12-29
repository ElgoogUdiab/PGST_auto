"""Project only public model fields into the v6 observation format."""
from functools import lru_cache

from pgst_mcp.card_rules import drink_info, fam_rule, trick_info
from .data import require
from .economy import CONST, DRINK, LEVEL, SKILL, loadout


CHOICE = "WB_Choise_C"
CARDS = "WB_MainGame_BeforeStart_V2_C"
ROWS={1:[11],2:[21,22],3:[31,32,33],4:[41,42,43,44],5:list(range(51,56)),
      6:list(range(6)),7:[6,7,8,9,10,12,13],8:[14,15,16,17,18,19,20,23],
      9:[25,24,26,27,28,29,30,34,35],10:[36,37,38,39,40,45,46,47,48,49]}



def common(v):
    run = v.run
    return dict(live=False, source="sim99", map="LV_Sandbox_MainGame", game_level=5,
                run_round=min(run.wins+1,99), level_wins=run.wins, coins=v.coins,
                player_level=run.level, xp=run.xp, alcohol_max=LEVEL[run.level-1]["limit"],
                lp=run.lp, max_lp=LEVEL[run.level-1]["lp"])


def rule_context(v):
    gear = v.gear
    permanent = loadout(v.run.level, v.run.owned, ())
    level = LEVEL[v.run.level-1]
    return dict(
        base_hand_limit=level["hand"], discard_coins=CONST["discard"],
        max_coins=CONST["max_coins"], overkill_margin=CONST["margin"],
        fam_gauge_max=CONST["gauge"], strong_special_weight=CONST["strong"],
        weak_special_weight=CONST["weak"], base_drink_min_rate=CONST["floor"],
        special_rate_per_kind=CONST["per_kind"],
        cached_totals=dict(free_changes=permanent.free-1, hand_limit_bonus=permanent.capacity-level["hand"],
                           required_alcohol_offset=0, alcohol_max_bonus=permanent.limit-level["limit"],
                           coin_multiplier=1),
        active_round=dict(free_changes=gear.free-permanent.free, required_alcohol_offset=gear.offset,
                          hand_limit_bonus=gear.capacity-permanent.capacity,
                          alcohol_max_bonus=gear.limit-permanent.limit, coin_multiplier=gear.income),
        estimated_threshold_offset=gear.offset+(20 if 9 in v.ctx.rules else 0),
    )


@lru_cache(256)
def inventory(pool, ranks):
    caps = dict(ranks)
    return dict(drinks=[dict(drink_info(k), unlocked=k in pool, alcohol=d["degree"],
                             special=d["special"], special_card_id=d["gift"] or None)
                        for k,d in DRINK.items()],
                tricks=[dict(trick_info(k), rank=caps.get(k,0), unlocked=k in caps)
                        for k in SKILL])


def collection(v):
    return dict(common(v), rule_context=rule_context(v), equipped_trick_ids=list(v.hand),
                retired_trick_ids=[], **inventory(v.gear.pool, v.gear.ranks))


def glasses(v):
    result = []
    for i in range(3):
        g = dict(slot=i+1, opened=False, known=False, drink=None, modified_alcohol=None,
                 focused=False, multiplier=None)
        if i in v.opened:
            pairs = {w[i] for w in v.worlds}
            require(len(pairs)==1, "ambiguous revealed cup")
            key,degree = pairs.pop()
            g.update(opened=True, known=True, drink=dict(drink_info(key), alcohol=degree),
                     modified_alcohol=degree)
        result.append(g)
    return result


def snapshot(v):
    ctx = v.ctx
    caps = dict(v.gear.ranks)
    rc = rule_context(v)
    tricks = []
    for j,k in enumerate(v.hand):
        info = trick_info(k,ctx.a,ctx.limit,rc["estimated_threshold_offset"],caps.get(k,0))
        tricks.append(dict(info, sealed=j in v.sealed, face_down=False, selectable=k in SKILL))
    return dict(common(v), active=True, mode="battle", turn=v.t, inspection="ok",
                player=dict(alcohol=ctx.a, limit=ctx.limit, busted=ctx.a>=ctx.limit,
                            total_consumed=v.run.xp+v.run.banked+v.positive),
                bartender=dict(alcohol=ctx.b, limit=ctx.goal, busted=ctx.b>=ctx.goal),
                bartender_tricks=[fam_rule(i) for i in ctx.rules],
                fam_rule_gauge=v.gauge, tricks=tricks, rule_context=rc, coin_stop_supported=True,
                hand=[], played=[], glasses=[], ui=None, event_scene=False, reverse_selection=False,
                selection=None, controls=[], labels=[], action_candidates=[], panel_commands=[])


def quote(s, q):
    """Describe a visible menu. Rule re-rolls and drink changes are independent."""
    v = q.view
    rules = q.kind == "rules"
    s.update(ui=dict(widget=CHOICE,focus="NavButtonRight"), choice="accept",
             labels=[dict(name="TextBox_UseCoin_Left_01", text=str(v.price)),
                     dict(name="TextBox_Left", text="更改"),
                     dict(name="TextBox_Right", text="接受" if rules else "就是它了")])
    if rules:
        s["fam_offer"] = dict(expected_count=len(q.ids), rules=[fam_rule(i) for i in q.ids],
                              change_cost=v.price, identified=True)
    else:
        s["offered_drinks"] = [dict(drink_info(k), alcohol=d) for k,d in sorted(v.offer)]
    s["action_candidates"] = [dict(action="accept_offer")]
    if v.price <= v.coins and v.rolls < (4 if rules else 7):
        s["action_candidates"].append(dict(action="change_offer"))
    return s
