"""PGST 1.0.2.3104. Values checked against BCS rank data and zh-Hans text tables."""
from __future__ import annotations

from math import isfinite
import struct

DRINKS = {
    10: ("地狱味美思", 1, 1), 20: ("地狱龙舌兰", 5, 1),
    30: ("水", -3, 1), 40: ("地狱生命之水", 9, 2),
    50: ("路西法苦艾酒", 1, 2), 60: ("贝尔芬格蜂蜜酒", 1, 2),
    70: ("阿斯莫德杏仁酒", 1, 3), 80: ("撒旦伏特加", 5, 0),
    90: ("玛门君度", 5, 2), 100: ("利维坦阿夸维特", 5, 3),
    110: ("别西卜波本", 5, 3), 120: ("阿斯塔龙舌兰", None, 3),
}
TRANSFORM_ONLY=frozenset((30,40,120))
DRAWABLE=frozenset(DRINKS)-TRANSFORM_ONLY
# Drink -> card, soul name, game resource key stem.
SPECIAL = {50:(8,"傲慢","PRIDE"), 60:(5,"怠惰","SLOTH"), 70:(9,"色欲","LUST"),
           80:(6,"愤怒","WRATH"), 90:(4,"贪婪","GREED"), 100:(10,"嫉妒","ENVY"),
           110:(7,"暴食","GLUTTONY")}
NAMES = {1:"查验", 2:"双杯双饮", 3:"冷静", 4:"恶魔的祝福", 5:"错乱之钟",
         6:"碎杯破局", 7:"兴奋剂", 8:"天堂地狱", 9:"呕吐之吻", 10:"重置一饮"}
LEVELS = ("Lv.1", "Lv.2", "Lv.3", "MAX")
THRESHOLDS = {1:1, 2:2, 3:2, 4:10, 5:10, 6:2, 7:1, 8:2, 9:-4, 10:2}
EFFECTS = {
    1: ["辨认指定一杯"] + [f"辨认指定一杯，{p}% 再随机辨认一杯" for p in (30,60,90)],
    2: ["自己喝两杯"] + [f"自己喝两杯，{p}% 概率使增量减半" for p in (10,25,50)],
    3: [f"自身醉酒度 −{a}，永久上限 −{b}" for a,b in ((8,3),(8,2),(8,1),(10,1))],
    4: [f"指定一杯度数 ×{n}" for n in (2,3,4,5)],
    5: [f"{p}% 概率让梵喝两杯" for p in (50,70,90,100)],
    6: ["碎一杯，跳过自己选杯"+extra for extra in
        ("","，抽牌时 50% 得一张查验","，抽牌时得一张查验","，抽牌时得两张查验")],
    7: [f"每喝一杯抽一张恶魔之肝，每张使饮酒增量 −{n}" for n in range(1,5)],
    8: [f"抛币将一杯变为水或地狱生命之水，转速 {p}%" for p in (100,50,25,10)],
    9: ["把本回合醉酒增量转给梵，下次抽牌后"+extra for extra in
        ("清空手牌","仅留一张查验","仅留两张查验","仅留三张查验")],
    10: ["随机重置可变换手牌"+extra for extra in
         ("","，25% 额外得一张查验","，50% 额外得一张查验","，额外得一张查验")],
}
FAM = {
    1:("双倍","金币收支、酒度和梵诡进度均翻倍"),
    2:("三倍","金币收支和酒度变为三倍，下回合触发梵诡"),
    3:("酒后水","候选池加入水，基础度数 −3"),
    4:("地狱生命之水","候选池加入地狱生命之水，基础度数 9"),
    5:("炼狱七宗罪","特殊酒出现概率翻倍"),
    6:("阿斯塔龙舌兰","梵醉酒度减半，加入度数随减半后数值变化的酒"),
    7:("混沌诡计","随机替换手牌，恶魔之肝和烂醉除外"),
    8:("殊死一搏","只出现度数至少 5 的酒"),
    9:("脑雾","酒诡使用门槛 +20"),
    11:("末日决战","只出现水与地狱生命之水"),
    12:("限制","本回合随机只允许一种酒诡"),
    13:("恶魔谕令","梵饮酒时按酒的度数降低醉酒度"),
    14:("终杯宣告","梵须超醉才败，普通爆量后回落到上限减 6。超醉余量配置为 10"),
    15:("宿醉","随机手牌变为烂醉，增加饮酒增量"),
    16:("障眼洗牌","可用酒诡背面朝上洗牌"),
    17:("梵的祝福","玩家喝的度数必须高于梵，否则玩家上限 −10"),
    18:("禁止","本回合随机禁用部分手牌"),
    19:("诡计税","每张酒诡消耗 100 金币，受双倍和三倍收支影响"),
}

def skill_tax(ids):
    """GetTrickUseCost (4DF1B70) at the challenge multiplier of one."""
    ids=frozenset(ids)
    return 0 if 19 not in ids else 300 if 2 in ids else 200 if 1 in ids else 100


def fam_rule(i):
    if i not in FAM:
        return dict(id=i,name="未识别",effect=None)
    name,effect=FAM[i]
    return dict(id=i,name=name,effect=effect)


SOURCE = {card:drink for drink,(card,_,_) in SPECIAL.items()}


def drink_info(i):
    name, alcohol, tp = DRINKS[i]
    item = dict(id=i, name=name, base_alcohol=alcohol, tp=tp,
                transform_only=i in TRANSFORM_ONLY)
    if i in SPECIAL:
        card, soul, key = SPECIAL[i]
        item.update(special_card_id=card, special_card=NAMES[card],
                    unlock=soul+"之魂Ⅰ", unlock_id="SOULS_UNIQUE_"+key+"01",
                    next_round_rate_up=soul+"之魂Ⅴ", rate_up_id="SOULS_COMMON_"+key+"05")
    return item


def public_drink(key, degree):
    """Use the current offer value or the already modified visible glass value."""
    if type(key) is not int or key not in DRINKS:
        raise ValueError("未知的公开酒种，停止选杯")
    if (type(degree) not in (int,float) or
            (type(degree) is float and (not isfinite(degree) or not degree.is_integer()))):
        raise ValueError(f"{DRINKS[key][0]}缺少有效的公开度数")
    if (key==30 and degree>=0) or (key!=30 and degree<0) or (degree==0 and key!=120):
        raise ValueError(f"{DRINKS[key][0]}的公开度数与酒种不符")
    return key,int(degree)


def _current_reading(d,degree):
    if not isinstance(d,dict):
        raise ValueError("公开酒牌不完整")
    if d.get("id")==120 and any(k in d for k in (
            "unlocked","draw_only_by_transform","base_alcohol","transform_only")):
        raise ValueError("不能用图鉴占位值代替阿斯塔龙舌兰的当前度数")
    return public_drink(d.get("id"),degree)


def public_triple(offer):
    """The offer is a multiset. Catalog defaults are never a dynamic reading."""
    if not isinstance(offer,(list,tuple)) or len(offer)!=3:
        raise ValueError("需要三瓶公开酒单")
    values=[]
    for d in offer:
        if not isinstance(d,dict):
            raise ValueError("公开酒牌不完整")
        values.append(_current_reading(d,d.get("alcohol")))
    return tuple(sorted(values))


def opened_drink(g):
    if not isinstance(g,dict) or g.get("opened") is not True:
        raise ValueError("未翻开的杯子没有可用读数")
    d=g.get("drink")
    if not isinstance(d,dict):
        raise ValueError("已翻开杯的酒种尚未确认")
    return _current_reading(d,g.get("modified_alcohol"))


def visible_glasses(glasses):
    """One entry per revealed slot. Never inspect a closed glass's contents."""
    visible={}
    for g in glasses or ():
        if not isinstance(g,dict):
            raise ValueError("杯位信息缺失")
        if not g.get("opened"):
            continue
        slot=g.get("slot")
        if type(slot) is not int or slot not in (1,2,3) or slot in visible:
            raise ValueError("已翻开杯存在未知或重复的杯位")
        visible[slot]=opened_drink(g)
    return visible


def public_drinks(s):
    """Human-readable, unordered offer and revealed glass identities only."""
    def describe(k,v):
        item=drink_info(k)
        return dict(id=k,name=item["name"],alcohol=v,dynamic=k==120,
                    special_card_id=item.get("special_card_id"),special_card=item.get("special_card"))
    offer=public_triple(s["offered_drinks"]) if s.get("offered_drinks") and not s.get("fam_offer") else ()
    opened=[dict(slot=slot,**describe(*pair))
            for slot,pair in sorted(visible_glasses(s.get("glasses")).items())]
    return dict(offer=[describe(*pair) for pair in offer],opened=opened)


def trick_info(i, alcohol=None, limit=None, offset=0, rank=None, thresholds=None):
    if i not in NAMES:
        if i not in (*range(101,105),*range(201,205)):
            raise ValueError("Unknown trick ID")
        liver = i < 200
        return dict(id=i,name=("恶魔之肝" if liver else "烂醉")+" "+LEVELS[i%100-1],
                    passive=True, duration_turns=2, alcohol_delta=(-1 if liver else 1)*(i%100),
                    source="兴奋剂" if liver else "宿醉等效果")
    origin = SOURCE.get(i)
    base = THRESHOLDS[i]
    raw = thresholds if thresholds is not None else [base+n*(1 if i==9 else 12) for n in range(4)]
    if len(raw)!=4:
        raise ValueError("Unexpected number of trick ranks")
    levels = []
    usable = None
    for n, value in enumerate(raw):
        threshold = value if i!=9 else (None if limit is None else limit+value)
        adjusted = max(0, threshold+offset) if threshold is not None else None
        unlocked = rank is None or n<=rank
        if alcohol is not None and unlocked and adjusted is not None and alcohol>=adjusted:
            usable = n
        levels.append(dict(level=LEVELS[n], base=value if i!=9 else f"上限{value}",
                           threshold=adjusted, effect=EFFECTS[i][n],
                           unlocked=unlocked if rank is not None else None))
    out = dict(id=i,name=NAMES[i],source=DRINKS[origin][0] if origin else "普通抽取",
               source_drink_id=origin, immediately_select_glass=i in (2,5,6,9),
               levels=levels, requires_unopened_glass=i==1)
    if alcohol is not None:
        out["threshold_estimate"] = levels[usable] if usable is not None else None
    return out


def enrich_inventory(game, inventory):
    inventory["rule_context"] = context(game)
    inventory["draw_note"] = "特殊酒由玩家饮用后，下次抽牌获得对应酒诡。权重和衰减参数不是最终概率。"
    skills = dict(game.rows(game.pr+0x470,"<i4xQ8x",True))
    drinks = dict(game.rows(game.pr+0x420,"<i4xQ8x",True))
    for card in inventory["tricks"]:
        i = card["id"]
        if i in NAMES:
            x = skills[i]
            card.update(name=NAMES[i],source_drink_id=SOURCE.get(i),
                        rank_thresholds=[a for a, in game.rows(x+144,"<i")],
                        relative_to_limit=bool(game.read(x+160,1)[0]))
            card.update(trick_info(i,rank=card["rank"] if card["unlocked"] else -1,
                                   thresholds=card["rank_thresholds"]))
            card["max_unlocked_level"]=LEVELS[card["rank"]] if card["unlocked"] else None
            card["upgrade_souls"]=("无名之魂Ⅰ–Ⅲ" if i<=3 else SPECIAL[SOURCE[i]][1]+"之魂Ⅱ–Ⅳ")
        else:
            card.update(trick_info(i))
    for d in inventory["drinks"]:
        i=d["id"]
        if i not in DRINKS:
            raise ValueError(f"图鉴中有未识别的酒种 {i}，请核对游戏版本")
        x=drinks[i]
        special=game.q(x+160)
        d.update(drink_info(i))
        d["base_alcohol"]=None if game.flag(x+96) else d["alcohol"]
        d["tp"]=game.i(x+92)
        d["special_card_id"]=game.i(special+52) if special else None
        d["additional_weights"]={str(game.i(v+52)):weight for v,weight in game.rows(x+144,"<Qi4x") if v}
    return inventory


def context(game):
    soul=game.subsystem(game.gi+0x108,"BCS_SoulSubsystem")
    rule=game.q(game.pr+0x2d0)
    if not soul or not rule:
        raise RuntimeError("Soul or rule data not ready")
    def modifiers(addr):
        return dict(alcohol_max_bonus=game.i(addr),free_changes=game.i(addr+4),
                    hand_limit_bonus=game.i(addr+8),required_alcohol_offset=game.i(addr+12),
                    coin_multiplier=struct.unpack("<f",game.read(addr+16,4))[0])
    return dict(cached_totals=modifiers(soul+0x248),active_round=modifiers(soul+0x2b0),
                base_hand_limit=game.i(game.pr+0x234),
                special_rate_per_kind=game.i(rule+0x184),weak_special_weight=game.i(rule+0x188),
                strong_special_weight=game.i(rule+0x18c),base_drink_min_rate=game.i(rule+0x190),
                deck_patterns=[dict(strong=a,weak=b,weight=c) for a,b,c in game.rows(rule+0x1a8,"<iii")],
                fam_gauge_max=game.i(rule+0x1f8),discard_coins=game.i(rule+0xe8),
                overkill_margin=game.i(rule+0xec),max_coins=game.i(rule+0xe4))


def enrich_battle(game, state):
    mods = context(game)
    state["rule_context"] = mods
    fam = set()
    for item in state.get("bartender_tricks", []):
        if item:
            fam.add(item["id"])
            item.update(fam_rule(item["id"]))
    if "fam_offer" in state:
        offer=state["fam_offer"]
        offer["rules"]=[fam_rule(i) for i in offer.pop("ids")]
        offer["identified"]=len(offer["rules"])==offer["expected_count"] and all(
            rule["id"] in FAM for rule in offer["rules"])
    offset = mods["active_round"]["required_alcohol_offset"] + (20 if 9 in fam else 0)
    mods["estimated_threshold_offset"] = offset
    player = state.get("player") or {}
    ranks = dict(game.rows(game.pr+0x338,"<ii8x",True))
    assets = dict(game.rows(game.pr+0x470,"<i4xQ8x",True))
    for item in state.get("tricks", []):
        if not item or item.get("face_down"):
            continue
        i = item["id"]
        if i not in NAMES:
            if i in (101,102,103,104,201,202,203,204):
                item.update(trick_info(i))
            continue
        rank=ranks.get(i,0)
        thresholds=[t for t, in game.rows(assets[i]+144,"<i")]
        guide=trick_info(i,player.get("alcohol"),player.get("limit"),offset,rank,thresholds)
        item.update(name=guide["name"],max_unlocked_level=LEVELS[min(3,max(0,rank))],
                    threshold_estimate=guide["threshold_estimate"],source_drink_id=SOURCE.get(i))
    cups=[g.get("drink") for g in state.get("glasses",[]) if g.get("opened")]
    for d in cups+state.get("hand",[])+state.get("offered_drinks",[]):
        if d and d["id"] in DRINKS:
            d["name"]=DRINKS[d["id"]][0]
            if d["id"] in SPECIAL:
                d["next_draw_trick"]=NAMES[SPECIAL[d["id"]][0]]
