"""Rank visible soul offers within the current budget. No client or game imports."""

WEIGHTS = {"GREED": 110, "PRIDE": 103, "SLOTH": 99, "DAREKA": 92, "WRATH": 73,
         "CHARITY": 96, "COURAGE": 96, "FAITH": 96, "HOPE": 96, "JUSTICE": 96,
         "ORDER": 96, "PRUDENCE": 96, "LUST": 52}
COMMON = {"BLESSED01": 50, "DRUNKARD01": 44, "REJECTION01": 36, "MISER01": 25,
        "GREED05": 55, "PRIDE05": 49, "SLOTH05": 45}


def priority(key):
    if key.startswith("SOULS_UNIQUE_") and key[-2:] in ("01", "02", "03", "04"):
        return WEIGHTS.get(key[13:-2], 0)
    if key.startswith("SOULS_COMMON_"):
        return COMMON.get(key[13:], 0)
    return 0


def series_priority(key, s):
    """Buy unlocks and usable ranks before stockpiling inaccessible upgrades."""
    score = priority(key)
    if not score:
        return 0
    limit = s.get("base_limit") or 15
    family = key[13:-2]
    if key.startswith("SOULS_COMMON_"):
        if family == "MISER" and s["coins"] < 400 and s["round"] < 98:
            return 65
        return score
    tier = int(key[-2:])
    if family in ("CHARITY", "COURAGE", "FAITH", "HOPE", "JUSTICE", "ORDER", "PRUDENCE"):
        return 129 if limit < 25 else 104
    if family == "DAREKA":
        threshold = 1 + 12 * tier
    elif family == "LUST":
        threshold = limit - 4 + tier - 1
    else:
        threshold = (10 if family in ("GREED", "SLOTH") else 2) + 12 * (tier - 1)
    if threshold >= limit:
        return 22 if s["round"] < 95 else 0
    if tier == 1:
        return {"GREED": 133, "PRIDE": 131, "WRATH": 113, "SLOTH": 119, "DAREKA": 102, "LUST": 91}.get(family, score)
    return {"GREED": 126, "PRIDE": 48, "WRATH": 83, "SLOTH": 113, "DAREKA": 101, "LUST": 45}.get(family, score)


def soul_option(s, x):
    """Use the same eligibility and reserve checks for decisions and their log."""
    key = x["soul"]
    score = series_priority(key, s)
    reserve = 0 if s["round"] == 98 or score >= 110 else 150 if score >= 70 else 380
    reason = None
    if not score:
        reason = "策略未选用"
    elif x["used"]:
        reason = "已互动" if not x.get("seen_fight") else "本轮已互动"
    elif x["bound"]:
        reason = "已打开"
    elif key.startswith("SOULS_UNIQUE_") and s["owned"].get(key):
        reason = "已持有"
    elif s["remaining"] <= 0:
        reason = "探索次数用尽"
    elif x["cost"] < 0:
        reason = "价格异常"
    elif x["cost"] > s["coins"]:
        reason = "金币不足"
    elif x.get("acquirable") is False:
        reason = "游戏不允许获得该魂"
    elif x.get("searchable") is False:
        reason = "当前无法探索"
    elif x.get("accepts_input") is False:
        reason = "游戏不接受该点互动"
    elif x.get("instant") and "interacted" in x:
        reason = "缺少确认面板"
    elif not x["ready"]:
        reason = "当前不可互动"
    elif s["coins"] - x["cost"] < reserve:
        reason = "需保留金币"
    return score, reserve, reason


def shortlist(s):
    candidates = []
    for x in s["spots"]:
        if x["id"] == 13:
            continue
        score, _, reason = soul_option(s, x)
        if not reason:
            candidates.append((score, -x["cost"], -x["id"], x))
    return [row[-1] for row in sorted(candidates, reverse=True)]


def best_soul(s):
    from runner.policy.shop_value import propose
    ranked = shortlist(s)
    if not ranked:
        return None
    choice = propose(s, ranked)
    return next(x for x in ranked if x["id"] == choice["id"]) if choice else ranked[0]
