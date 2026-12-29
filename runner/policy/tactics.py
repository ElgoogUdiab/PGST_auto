"""One public turn. Sum chance branches *before* choosing a move.

The same first action must work in every indistinguishable world. Only an
actual reveal creates a later decision. No RNG or game access in this file.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
from math import fsum, exp

from sim99.data import require
from sim99.economy import DRINK, level_at
from sim99.resolve import ACTIVE, branches, observations, tax


@dataclass(frozen=True, slots=True)
class Move:
    skill: int
    target: int | tuple


@dataclass(frozen=True, slots=True)
class Score:
    win: float = 0.
    over: float = 0.
    draw: float = 0.
    live: float = 0.
    loss: float = 0.
    fatal: float = 0.
    value: float = 0.
    xp: float = 0.
    spent: float = 0.

    @property
    def safe(self):
        return self.loss == self.fatal == 0.

    @property
    def certain_win(self):
        return self.safe and self.draw == self.live == 0.

    @property
    def certain_draw(self):
        return self.safe and self.win == self.live == 0.

    @property
    def decided(self):
        return self.safe and self.live == 0.

    def rank(self):
        # No amount of projected value outweighs an avoidable fatal branch,
        # an avoidable loss, a certain win or its overkill guarantee.
        return (not self.fatal, -round(self.fatal, 12), self.safe, -round(self.loss, 12),
                self.certain_win, round(self.over, 12) if self.certain_win else 0,
                round(self.value, 10), round(self.win, 10), round(self.draw, 10),
                round(self.xp, 8), -round(self.spent, 8))


@dataclass(frozen=True, slots=True)
class Pick:
    move: Move
    score: Score
    nodes: int
    exhaustive: bool


def combine(rows, extra=0):
    xs = list(rows)
    return Score(*(fsum(p * getattr(s, k) for p, s in xs) + (extra if k == "spent" else 0)
                   for k in Score.__slots__))


@dataclass(frozen=True, slots=True)
class Value:
    """Explicit heuristic for continuation only. It cannot change branch labels."""
    xp: int = 0
    lp: int = 0
    retry: float = .76
    next_risk: float = .0

    def __call__(self, ctx, r, cards, drinks, coins, spent):
        state = r.state
        jump = level_at(self.xp + r.positive) - level_at(self.xp)
        if state == "win":
            return 1. + .005 * jump + .00001 * r.positive + .000001 * coins
        if state == "draw":
            return min(.995, self.retry + .038 * jump + .0004 * r.positive)
        if state == "overloss" or state == "loss" and not self.lp:
            return -1.e-5 * max(0, r.mine - r.limit)
        if state == "loss":
            return (.27 if coins >= 10 else .19) - 1.e-5 * max(0, r.mine - r.limit)
        # Forecast the next state, never substitute this estimate for safety.
        room = r.limit - r.mine
        gap = max(1, ctx.goal - r.enemy)
        held = Counter(cards)
        held.update(DRINK[k]["gift"] for k in drinks if DRINK[k]["gift"])
        guard = bool(held[6] or held[8] or (held[9] and room <= 4))
        if room <= 1 and not guard:
            return .04
        force = (1 + held[4] * .95 + bool(held[5]) * .50 + bool(held[8]) * .45)
        power = room * force + 5 * guard + min(2, held[1]) * 1.6 + .5 * len(drinks)
        score = 1 / (1 + exp(max(-30, min(30, 1.65 * (gap / power - 1.05)))))
        return max(.001, min(.99, score + .01 * jump + .00001 * coins - self.next_risk))


def exchangeable(worlds, i, j):
    original = Counter(worlds)
    return Counter(tuple(row[j if k == i else i if k == j else k] for k in range(3))
                   for row in worlds) == original


def search(ctx, worlds, opened, hand, ranks, coins, *, sealed=(), value=None,
           max_nodes=12000, allow_coin=True, allow_reveal_blessing=True):
    """Enumerate public plans using active cards, replicated copies and tax.

    If the configured expansion budget is reached, return a feasible policy
    with a lower-bound search label. Do not claim to have proved optimality.
    """
    require(worlds and all(len(w) == 3 for w in worlds), "incomplete information set")
    require(max_nodes >= 1 and coins >= 0, "invalid budget")
    require(all(0 <= j < 3 and len({w[j] for w in worlds}) == 1 for j in opened),
            "inconsistent reveal")
    value = value or Value()
    coins = int(coins)
    fee = tax(ctx.rules)
    remaining = tuple(sorted(k for j, k in enumerate(hand) if j not in sealed and
                            k in ACTIVE and ranks.get(k, 0) and (k != 8 or allow_coin)))
    fixed = tuple((Counter(hand) - Counter(remaining)).elements())
    nodes = 0
    exhausted = False

    @lru_cache(None)
    def settle(ws, can, mode, slots):
        dist = branches(ctx, ws, mode, slots, ranks.get(mode, 0))
        counts = Counter()
        cards = list(can)
        if mode:
            cards.remove(mode)
        used = len(remaining) - len(cards)
        future = fixed + tuple(cards)
        score = positive = 0.
        for (result, drinks), p in dist.items():
            counts[result.state] += p
            if result.overkill:
                counts["over"] += p
            left = future
            if mode == 9:
                left = (1,) * (ranks[9] - 1)
            score += p * value(ctx, result, left, drinks, coins - used * fee, used)
            positive += p * result.positive
        return Score(counts["win"], counts["over"], counts["draw"], counts["live"],
                     counts["loss"], counts["overloss"], score, positive, used)

    @lru_cache(None)
    def solve(ws, seen, can):
        nonlocal nodes, exhausted
        nodes += 1
        credit = coins - (len(remaining) - len(can)) * fee
        options = []
        reps = []
        for i in range(3):
            if not any((i in seen) == (j in seen) and exchangeable(ws, i, j) for j in reps):
                reps.append(i)
        for mode in (0, 2, 5, 6, 9):
            if mode and (mode not in can or credit < fee):
                continue
            for i in reps:
                slots = tuple(j for j in range(3) if j != i) if mode == 2 else (i,)
                options.append((Move(mode, slots), settle(ws, can, mode, slots)))
        if credit >= fee:
            for skill in (1, 4, -8, 8):
                if abs(skill) not in can:
                    continue
                next_hand = list(can)
                next_hand.remove(abs(skill))
                for i in reps:
                    if skill == 1 and (i in seen or len({w[i] for w in ws}) <= 1):
                        continue
                    if skill == 4:
                        # No effect on a saturated positive or a zero-degree cup.
                        if all(w[i][1] == 0 or abs(w[i][1]) >= 99 for w in ws):
                            continue
                        if not allow_reveal_blessing and len({w[i] for w in ws}) > 1:
                            continue
                    if abs(skill) == 8 and all(w[i] == ((40, 9) if skill == 8 else (30, -3)) for w in ws):
                        continue
                    if nodes >= max_nodes:
                        exhausted = True
                        break
                    outcomes = observations(ws, seen, skill, i, ranks[abs(skill)])
                    children = []
                    for p, rows, revealed in outcomes:
                        _, sub = solve(tuple(sorted(rows)), revealed, tuple(next_hand))
                        children.append((p, sub))
                    options.append((Move(skill, i), combine(children)))
        return max(options, key=lambda q: q[1].rank())

    best, score = solve(tuple(sorted(worlds)), tuple(sorted(opened)), remaining)
    require(abs(score.win + score.draw + score.live + score.loss + score.fatal - 1) < 1e-9,
            "incomplete terminal probability")
    return Pick(best, score, nodes, not exhausted)
