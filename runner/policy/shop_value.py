"""Value first drink unlocks and permanent capacity under limited shop slots."""
from functools import lru_cache
from itertools import combinations
from runner.weights import manifest
from pgst_mcp.card_rules import SPECIAL


BOTTLES = (50, 60, 70, 80, 90)
ALL_BOTTLES = tuple(sorted(SPECIAL))
PERMANENT = ("HOPE", "FAITH", "JUSTICE", "COURAGE", "CHARITY", "ORDER", "PRUDENCE")
ALL_BITS = {"SOULS_UNIQUE_" + SPECIAL[d][2] + "01": 1 << j for j, d in enumerate(ALL_BOTTLES)}
# Acquiring a new skill and recognizing a manual unlock are separate decisions.
BITS = {key: bit for key, bit in ALL_BITS.items() if bit < 1 << len(BOTTLES)}
BONUS = frozenset("SOULS_UNIQUE_" + name + "01" for name in PERMANENT)


def holdings(owned):
    return sum(bit for key, bit in ALL_BITS.items() if owned.get(key, 0) > 0), sum(
        owned.get(key, 0) > 0 for key in BONUS)


def unlocked(mask):
    return [d for j, d in enumerate(ALL_BOTTLES) if mask & (1 << j)]


@lru_cache(maxsize=2)
def values(expanded=False):
    data = manifest()["shops"][int(expanded)]
    keys = ALL_BOTTLES if expanded else BOTTLES
    first = 1 << len(BOTTLES) if expanded else 0
    cells = data["wins"]
    if (data["version"] != (2 if expanded else 1) or tuple(data["bottles"]) != keys or data["n"] < 32
            or data.get("first_mask", 0) != first
            or len(cells) != 4 or any(len(row) != 5 for row in cells) or
            any(len(col) != (1 << len(keys)) - first or any(type(x) is not int or not 0 <= x <= data["n"] for x in col)
                for row in cells for col in row)):
        raise ValueError("购魂估值表无效")
    return cells, data["n"]


def project(round_no, mask, bonus):
    """One reference battle now, plus a future pressure point. Not a 99-win rate."""
    if not 0 <= mask < 1 << len(ALL_BOTTLES) or not 0 <= bonus <= 4:
        raise ValueError("购魂酒池或酒量加成超出范围")
    expanded = mask >= 1 << len(BOTTLES)
    cells, n = values(expanded)
    index = mask - (1 << len(BOTTLES) if expanded else 0)
    now = 0 if round_no < 4 else 1 if round_no < 8 else 2 if round_no < 17 else 3
    later = 2 if now < 2 else 3
    def score(phase):
        return cells[phase][bonus][index] / n
    return .6 * score(now) + .4 * score(later)


def propose(s, ranked):
    """Reorder equally priced eligible purchases, never add an unsafe item.

    ranked is sorted by the original policy, including reserve requirements.
    Rank-ups and temporary buffs are not candidates for this comparison.
    """
    if not ranked or not 1 <= s["round"] <= 25 or s["remaining"] <= 0:
        return None
    mask, bonus = holdings(s["owned"])
    if bonus >= 4:
        return None
    offers = []
    seen = set()
    for x in ranked:
        key = x["soul"]
        if key not in BITS and key not in BONUS:
            continue
        if key in seen or x["cost"] != 50:
            continue
        offers.append(x)
        seen.add(key)
    if len(offers) < 2 or ranked[0] is not offers[0]:
        return None
    slots = min(s["remaining"], s["coins"] // 50, len(ranked))
    take = sum(x in offers for x in ranked[:slots])
    if take == 0 or take >= len(offers) or bonus + min(take, sum(x["soul"] in BONUS for x in offers)) > 4:
        return None
    def score(items):
        pool, perms = mask, bonus
        for item in items:
            pool |= BITS.get(item["soul"], 0)
            perms += item["soul"] in BONUS
        return project(s["round"], pool, perms)
    original = tuple(offers[:take])
    best = max(combinations(offers, take), key=score)
    gain = score(best) - score(original)
    # Small sampling differences are not a reason to change a known order.
    if gain < .03 or original[0] in best:
        return None
    choice = best[0]
    return dict(id=choice["id"], prior=original[0]["soul"], selected=choice["soul"],
                before=round(score(original), 5), after=round(score(best), 5),
                pool=unlocked(mask), pool_after=unlocked(mask | BITS.get(choice["soul"], 0)))
