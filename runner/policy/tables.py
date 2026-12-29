"""Continuation values for the active policy."""
from itertools import combinations_with_replacement
from math import prod

from pgst_mcp.card_rules import SPECIAL
from runner.weights import read_array


POOL = (10, 20, 50, 60, 80)
PRICES = (0, 20, 40, 60)
LIVE_PRICES = (0, 0, 50)
PROFILES = {
    "standard": (POOL, 3),
    "series99": ((10, 20, 50, 60, 70, 80, 90), 3),
    "start2": ((10, 20), 2),
    "start3": ((10, 20), 3),
    "rescue2": ((10, 20, 50, 80), 2),
    "rescue3": ((10, 20, 50, 80), 3),
    "kiss2": ((10, 20, 50, 70, 80), 2),
    "kiss3": ((10, 20, 50, 70, 80), 3),
}


def layout(profile):
    pool, cap = PROFILES[profile]
    cards = (1, 2, 3, *sorted(SPECIAL[k][0] for k in pool if k in SPECIAL))
    hands = tuple(h for n in range(cap + 1) for h in combinations_with_replacement(cards, n))
    return pool, cap, cards, hands, {h: i for i, h in enumerate(hands)}


class RaceTable:
    """V[opponent gap, own meter, sorted hand, reroll stage, coin bracket]."""
    def __init__(self, key):
        meta, self.data = read_array(key)
        self.profile = meta.get("profile", "standard")
        self.pool, self.capacity, self.cards, hands, self.index = layout(self.profile)
        self.prices = PRICES if self.profile == "standard" else LIVE_PRICES
        if (meta["version"] != 1 or meta["pool"] != list(self.pool)
                or meta["cards"] != list(self.cards) or meta["prices"] != list(self.prices)
                or meta["step"] != (1000 if self.profile == "series99" else 10)):
            raise ValueError("Invalid continuation table")
        self.meta = meta
        self.bins = 1000 // meta["step"]
        self.fee = meta["fee"]
        n = prod((meta["goal"], meta["limit"], len(hands), len(self.prices) + 1, self.bins))
        if len(self.data) != n:
            raise ValueError("Wrong continuation dimensions")

    def lookup(self, gap, a, cards, coins, stage=0):
        if gap <= 0:
            return 1.
        # Confirmed conversions arrive via the bridge as e.g. 9.0 or -3.0.
        # Never silently round a fractional state into a different bracket.
        if isinstance(gap, float) or isinstance(a, float):
            if gap % 1 or a % 1:
                raise ValueError("非整数酒量，无法查表")
            gap, a = int(gap), int(a)
        if not (gap <= self.meta["goal"] and 0 <= a < self.meta["limit"] and 0 <= stage <= len(self.prices)):
            raise ValueError("动态规划表局面超出范围")
        h = self.index[tuple(sorted(cards))]
        i = ((gap - 1) * self.meta["limit"] + a) * len(self.index) + h
        bucket = min(999, max(0, coins)) // self.meta["step"]
        loss = self.data[(i * (len(self.prices) + 1) + stage) * self.bins + bucket] / 65535
        return 1. - loss * loss
