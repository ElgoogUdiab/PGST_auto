"""Backward induction for the ordinary level-one five-bottle early battle.

Each admissible action gives the opponent at least one degree. For each gap
we therefore already have the post-draw values needed by all its actions.
Sparse matrices implement expectations, never maximization over hidden cups.
"""
from collections import Counter
from functools import lru_cache
from itertools import combinations, combinations_with_replacement, permutations, product
import json
from math import prod
import os
from time import perf_counter
import zlib

os.environ["OPENBLAS_NUM_THREADS"] = "1"
import numpy as np
from scipy.sparse import csr_matrix

from pgst_mcp.card_rules import DRINKS, THRESHOLDS
from runner.policy.draws import draws
from runner.policy import planner
from pgst_mcp.card_rules import SPECIAL
from runner.policy.tables import LIVE_PRICES, PRICES, layout
from runner.policy.simulation import Simulation


DEGREES = {k: d[1] for k, d in DRINKS.items()}
DT = np.float32


def trim(cards, room, cap, *, inactive=(), spare_kiss=False):
    if len(cards) <= cap:
        return 0
    order = planner.discard_order([dict(id=k) for k in cards], room, inactive=inactive, spare_kiss=spare_kiss)
    count = len(cards) - cap
    indices = [next(order) for _ in range(count)]
    for i in sorted(indices, reverse=True):
        cards.pop(i)
    return count


def offer_mass(ids, pool):
    n = sum(DEGREES[k] == 5 for k in ids)
    # Strong slots first, then sort the public multiset just like the referee.
    orders = sum(all((DEGREES[x] == 5) == (i < n) for i, x in enumerate(row))
                 for row in set(permutations(ids)))
    weight = {k: (100 - 10 * sum(DEGREES[x] == DEGREES[k] and x != k for x in pool)) / 100
              if k in (10, 20) else .1 for k in pool}
    return (.05, .45, .45, .05)[n] * orders * prod(weight[k] for k in ids)


def matrix(rows, size):
    """List of probability dictionaries to CSR, with columns indexed from 0."""
    col, weights, ptr = [], [], [0]
    for row in rows:
        col.extend(row)
        weights.extend(row.values())
        ptr.append(len(col))
    return csr_matrix((np.asarray(weights, dtype=DT), col, ptr), shape=(len(rows), size))


@lru_cache(None)
def options(ws, mode, tokens, blessings=0, power=3, advanced=False):
    """Terminal plans. Each mixture averages positions before comparing actions."""
    unique = set()
    for i in range(3):
        mine = (i,) if mode != 2 else tuple(j for j in range(3) if i != j)
        theirs = tuple(j for j in range(3) if j not in mine)
        # Gate is the maximum room allowed by planner.solve for a conversion.
        setups = [((), 99)]
        if tokens and mode == 9:
            # Kiss transfers our own cup and clears the hand. Spending a
            # conversion to transfer water instead is strictly dominated.
            setups.append((((i, 40),), 4))
        elif tokens:
            if mode != 6:
                setups.extend((((j, 30),), 14) for j in mine)
            if mode == 0:
                setups.append((((i, 40),), 99))
            for count in range(1, min(tokens, len(theirs)) + 1):
                setups.extend((tuple((j, 40) for j in js), 99) for js in combinations(theirs, count))
            if tokens >= 2 and mode in (0, 5):
                setups.extend((((i, 30), (j, 40)), 10) for j in theirs)
        targets = mine if mode == 9 else theirs
        boosts = [()] + [(j,) * n for j in targets for n in range(1, blessings + 1)]
        if blessings >= 2 and len(targets) == 2:
            boosts.append(targets)
        pairs = [(changes, gate, boost) for (changes, gate), boost in product(setups, boosts)]
        if advanced and blessings:
            for changes, gate in setups:
                for j, k in changes:
                    if k == 30 and j in mine:
                        pairs.extend((changes, gate, (j,) * count) for count in range(1, blessings + 1))
        for changes, gate, boost in pairs:
            mixture = Counter()
            for world in ws:
                cups = list(world)
                for j, k in changes:
                    cups[j] = k
                # Negative IDs are internal boosted-water tokens. They share
                # ordinary draw weights and never grant a special card.
                ds = () if mode in (6, 9) else tuple(
                    -3 * power**boost.count(j) if cups[j] == 30 and j in boost else cups[j] for j in mine)
                def degree(j):
                    return min(99, DEGREES[cups[j]] * power**boost.count(j))
                transfer = degree(i) if mode == 9 else 0
                rest = [degree(j) + transfer for j in theirs]
                clock = (.9 if advanced else .5) if mode == 5 else 0.
                if clock:
                    mixture[ds, sum(rest)] += clock / len(ws)
                for amount in rest:
                    mixture[ds, amount] += (1 - clock) / (len(rest) * len(ws))
            unique.add((len(changes), len(boost), gate, tuple(sorted(mixture.items()))))
    return sorted(unique)


class Actions:
    """Compile the common action space once, without either player's meter."""
    def __init__(self, profile="standard", power=3, advanced=False, *, bottles=None):
        pool, self.cap, self.cards, hands, self.index = layout(profile)
        self.advanced = advanced
        self.pool, self.hands = pool, hands
        self.prices = PRICES if profile == "standard" else LIVE_PRICES
        # A restricted supply keeps the same hand index as the mixed table.
        # No future outcome is assigned to a locked bottle.
        if bottles is not None:
            if not {10, 20} <= set(bottles) <= set(pool) or len(set(bottles)) != len(bottles):
                raise ValueError("酒池必须是已知的不重复子集")
            pool = tuple(bottles)
        offers = tuple(combinations_with_replacement(pool, 3))
        full = [(ids,) for ids in offers]
        root = [tuple(sorted(set(permutations(ids)))) for ids in offers]
        one = [tuple(w for w in ws if w[0] == k) for ids, ws in zip(offers, root) for k in sorted(set(ids))]
        info = full + one + root
        self.offers, self.I = offers, len(info)
        self.mass = np.array([offer_mass(ids, pool) for ids in offers], dtype=DT)
        self.inspect = tuple(inspection(end, info, offers, one) for end in (False, True))
        self.checkers = np.array([h for h, cards in enumerate(hands) if 1 in cards])
        self.checked = np.array([self.index[hands[h][1:]] for h in self.checkers])
        leaves, mixtures, entries, trick_costs = {}, {}, [], []
        for h, cards in enumerate(hands):
            for i, worlds in enumerate(info):
                for mode in (0, 2, 5, 6, 9):
                    if mode and mode not in cards:
                        continue
                    for spent, boosts, gate, outcomes in options(worlds, mode, cards.count(8), cards.count(4), power, advanced):
                        hand = list(cards)
                        if mode:
                            hand.remove(mode)
                        for _ in range(spent):
                            hand.remove(8)
                        for _ in range(boosts):
                            hand.remove(4)
                        if mode == 9:
                            gate = min(gate, 4)
                            hand.clear()
                        if advanced and mode == 6:
                            hand.append(1)
                        required = max(THRESHOLDS.get(mode, 0), 2 if spent else 0, 10 if boosts else 0)
                        mixture = []
                        for (drinks, enemy), probability in outcomes:
                            key = (tuple(hand), drinks, enemy)
                            mixture.append((leaves.setdefault(key, len(leaves)), probability))
                        action = mixtures.setdefault(tuple(mixture), len(mixtures))
                        own = [sum(DEGREES.get(k, k) for k in ds) for (ds, _), _ in outcomes]
                        enemy_min = min(v for (_, v), _ in outcomes)
                        entries.append((h * self.I + i, action, required, gate, min(own), max(own), enemy_min))
                        trick_costs.append(spent + boosts + int(mode != 0))
        self.entries = np.array(entries).T
        self.trick_costs = np.asarray(trick_costs, dtype=np.int8)
        self.mix = matrix([dict(row) for row in mixtures], len(leaves))
        self.leaves = list(leaves)
        blank = dict(player=dict(alcohol=0, limit=22), bartender=dict(alcohol=0, limit=34),
                     tricks=[], rule_context=dict(base_hand_limit=3, overkill_margin=10, active_round=dict(required_alcohol_offset=0)), turn=0,
                     coin_stop_supported=True, coins=0)
        unlocked = {1, 2, 3} | {SPECIAL[k][0] for k in pool if k in SPECIAL}
        inventory = dict(drinks=[dict(id=k, unlocked=True) for k in pool],
                         tricks=[dict(id=k, rank=0, unlocked=True) for k in sorted(unlocked)])
        self.sim = Simulation(blank, inventory, samples=0)

    @lru_cache(None)
    def after(self, hand, drinks, room):
        result = Counter()
        for p, new in draws(self.sim, hand, drinks):
            cards = list(new)
            removed = trim(cards, room, self.cap)
            result[self.index[tuple(sorted(cards))], 1 + removed] += p
        return result


class Backup:
    """One own-meter slice. Collapse a plan only if every hidden branch is safe."""
    def __init__(self, compiled, a, limit, bins, step):
        room = limit - a
        self.compiled = compiled
        H, I = len(compiled.hands), compiled.I
        group, act, required, gate, lo, hi, foe = compiled.entries
        legal = (a >= required) & (room <= gate)
        valid = legal & (hi < room)
        self.draw = np.zeros(H * I, dtype=int)
        tie = legal & (lo >= room)
        np.maximum.at(self.draw, group[tie], foe[tie])
        self.groups, self.start = np.unique(group[valid], return_index=True)
        codes, self.inverse = np.unique(act[valid], return_inverse=True)
        self.check = a >= 1
        self.bins = bins
        self.emergency = np.array([[min(DEGREES[k] for k in ids) >= room - 1
                                    and 6 not in cards and 8 not in cards
                                    and not (9 in cards and room <= 4) for ids in compiled.offers]
                                   for cards in compiled.hands])
        if not len(codes):
            return
        mix = compiled.mix[codes]
        indices, compact = np.unique(mix.indices, return_inverse=True)
        future, rows = {}, []
        for leaf in indices:
            hand, drinks, enemy = compiled.leaves[leaf]
            new_a = max(0, a + sum(DEGREES.get(k, k) for k in drinks))
            assert 0 <= new_a < limit and enemy > 0
            row = {}
            for (h, income), p in compiled.after(hand, drinks, limit - new_a).items():
                col = (enemy, new_a, h, income * (20 // step))
                row[future.setdefault(col, len(future))] = p
            rows.append(row)
        mix = csr_matrix((mix.data, compact.astype(np.int32), mix.indptr),
                         shape=(len(codes), len(rows)))
        self.mix = mix @ matrix(rows, len(future))
        en, to, h, income = np.array(list(future)).T
        self.en = en
        self.base = (to * H + h) * (bins + 10) + income
        self.stride = limit * H * (bins + 10)

    def accept(self, gap, windows):
        c = self.compiled
        H, I = len(c.hands), c.I
        # Invalid = -2, forced draw = -1, safe = nonnegative.
        values = np.full((H * I, self.bins), -2., dtype=DT)
        values[self.draw >= gap] = -1.
        if len(self.groups):
            offsets = np.maximum(0, gap - self.en) * self.stride + self.base
            q = self.mix @ windows[offsets]
            values[self.groups] = np.maximum.reduceat(q[self.inverse], self.start, axis=0)
        values = values.reshape(H, I, self.bins)
        if self.check:
            for dst, src, weights in c.inspect:
                children = values[c.checked[:, None, None], src[None, :, :]]
                low, high = children.min(axis=2), children.max(axis=2)
                avg = np.einsum("hiwc,iw->hic", children, weights)
                if c.advanced and dst[0] >= I - len(c.offers):
                    full = values[c.checked[:, None], (dst - I + len(c.offers))[None, :]]
                    avg = .4 * avg + .6 * full
                    low, high = np.minimum(low, full), np.maximum(high, full)
                inspected = np.where(low >= 0, avg, np.where((low == -1) & (high == -1), -1, -2))
                ix = c.checkers[:, None], dst[None, :]
                values[ix] = np.maximum(values[ix], inspected)
        return values[:, -len(c.offers):]


def inspection(end, info, offers, one):
    dst, src, weights = [], [], []
    for i, worlds in enumerate(info):
        if len(worlds) == 1 or (i >= len(info) - len(offers)) != end:
            continue
        # A second inspection determines the final cup too.
        children = [(len(offers) + one.index(tuple(w for w in worlds if w[0] == x))) if end
                    else offers.index(tuple(sorted(worlds[0]))) for x in sorted({w[0] for w in worlds})]
        probs = [sum(w[0] == x for w in worlds) / len(worlds) for x in sorted({w[0] for w in worlds})]
        src.append(children + [children[0]] * (3 - len(children)))
        weights.append(probs + [0.] * (3 - len(probs)))
        dst.append(i)
    return np.array(dst), np.array(src), np.array(weights, dtype=DT)


def rerolls(accept, emergency, step, fee, draw, compiled):
    """Expected utility before the offer at every remaining price stage."""
    safe, tied = accept >= 0, accept == -1
    current = np.where(safe, accept, np.where(tied, draw, 0.)).astype(DT)
    coins = np.arange(0, 1000, step)
    reserve = np.where(emergency | ~safe[:, :, 0], 150, 380)
    stages = [np.einsum("hic,i->hc", current, compiled.mass)]
    for price in reversed(compiled.prices):
        alternative = stages[-1][:, np.maximum(0, coins - price) // step] - price * fee
        allowed = ~tied & ((price == 0) | ((coins - price) >= reserve[:, :, None]))
        chosen = np.where(allowed, np.maximum(current, alternative[:, None, :]), current)
        stages.append(np.einsum("hic,i->hc", chosen, compiled.mass))
    return np.clip(np.stack(stages[::-1], axis=1), 0., 1.)


def build(limit, goal, step, fee, draw, output, profile="standard"):
    start = perf_counter()
    bins = 1000 // step
    compiled = Actions(profile)
    H = len(compiled.hands)
    print("actions", compiled.entries.shape[1], compiled.mix.shape, flush=True)
    slices = [Backup(compiled, a, limit, bins, step) for a in range(limit)]
    # Terminal gap zero is always won. Replicate the top coin bracket to
    # include gains from the round and up to four discarded cards.
    pre = np.ones((goal + 1, limit, H, bins + 10), dtype=DT)
    windows = np.lib.stride_tricks.sliding_window_view(pre.ravel(), bins)
    packed = np.empty((goal, limit, H, len(compiled.prices) + 1, bins), dtype="<u2")
    for gap in range(1, goal + 1):
        for a, backup in enumerate(slices):
            values = rerolls(backup.accept(gap, windows), backup.emergency, step, fee, draw, compiled)
            pre[gap, a, :, :bins] = values[:, 0]
            pre[gap, a, :, bins:] = values[:, 0, -1, None]
            packed[gap - 1, a] = np.rint(65535 * np.sqrt(np.clip(1 - values, 0, 1)))
        if gap % 4 == 0 or gap == goal:
            print(gap, round(perf_counter() - start, 2), float(pre[gap, 0, 0, 582 // step]), flush=True)
    if not np.isfinite(pre).all() or pre.min() < 0 or pre.max() > 1.0001:
        raise ValueError("invalid Bellman values")
    meta = dict(version=1, cards=compiled.cards, pool=compiled.pool, prices=compiled.prices, limit=limit, goal=goal,
                step=step, fee=fee, draw=draw)
    if profile != "standard":
        meta["profile"] = profile
    with output.open("xb") as out:
        out.write(json.dumps(meta).encode() + b"\n" + zlib.compress(packed.tobytes(), 6))
    print(output, output.stat().st_size, round(perf_counter() - start, 2))
