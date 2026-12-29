"""Public late-game pricing of the last affordable rule replacement.

The calculation is for an unmodified one-cup fallback. It never assumes
a particular retained skill, drink offer or hidden permutation.
"""
from dataclasses import dataclass

PAIR_COST = 210


@dataclass(frozen=True)
class Change:
    change: bool
    upper: int
    reason: str


def price(level, n, room, lp, coins, hand, ids, cost, changes, prior):
    if (any(type(q) is not int for q in
            (level, n, room, lp, coins, cost, changes)) or not 15 <= level <= 20 or
            not 36 <= n <= 99 or not 1 <= room <= 120 or not 0 <= lp <= 3 or
            not 0 <= changes < 4 or not 0 < cost <= coins <= 999 or len(set(ids)) != len(ids)
            or not 1 <= len(ids) <= 2 or not set(ids) <= set(range(1, 20))
            or set(ids) & {6, 16, 17, 18} or any(type(k) is not int or k not in
                (*range(1, 11), *range(101, 105), *range(201, 205)) for k in hand)):
        return None
    extra = sum(k - 200 for k in hand if 201 <= k <= 204) + int(15 in ids and bool(hand))
    peak = 9 if set(ids) & {4, 8, 11} else 5
    upper = peak * (3 if 2 in ids else 2 if 1 in ids else 1) + extra
    # Paying can force the last roll, or leave less than the price of
    # replacing (2,12). A plain single drink under this known rule is
    # bounded even if inspection, blessings and water are all sealed.
    last = changes == 3 or coins - cost < PAIR_COST
    if (prior and last and 2 not in ids and room <= 12 and
            upper - room < 10 and (room > upper or lp > 0)):
        return Change(False, upper, "保留非超醉的单杯退路，避免耗尽换梵诡预算")
    if (not prior and set(ids) == {2, 12} and cost == PAIR_COST
            and changes < 3 and coins - cost >= 380 and room <= 21 and room <= upper + 6):
        return Change(True, upper, "三倍封牌可能用尽下一手余量，预留金币后更换")
    return None
