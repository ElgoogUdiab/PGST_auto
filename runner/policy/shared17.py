"""Joint public response to rule 17 under two interpretations of the penalty.

Separate optimizations can disagree on the first card even when a common
nonfatal policy exists. Here an observation, not a hidden resolution rule,
determines which continuation is allowed. This module has no I/O.
"""
from collections import Counter
from dataclasses import dataclass, replace
from functools import lru_cache
from math import fsum

from sim99.data import require
from sim99.economy import CONST
from sim99.resolve import ACTIVE, END, chance, observations, resolve, tax
from runner.policy.tactics import Move, Score, Value, exchangeable


@dataclass(frozen=True, slots=True)
class Across:
    normal: Score
    conservative: Score
    unsafe: float
    extra: float

    def order(self):
        a, b = self.normal, self.conservative
        return (self.unsafe == 0., -round(self.unsafe, 12),
                a.safe and b.safe, a.safe, -round(a.loss, 12), -round(b.loss, 12),
                a.certain_win and b.certain_win, a.certain_win, a.decided and b.decided,
                round(a.win + .65 * a.draw + .3 * (b.win + .65 * b.draw), 12),
                round(.7 * a.value + .3 * b.value, 10), -round(a.spent, 9))


@dataclass(frozen=True, slots=True)
class Shared:
    move: Move
    result: Across
    nodes: int
    exhaustive: bool

    @property
    def acceptable(self):
        # A found common safe policy is useful even when the wider search is
        # truncated. A proposed risk needs a completed search.
        return (self.result.unsafe == 0 and
                (self.exhaustive or self.result.normal.safe and self.result.conservative.safe))


def combine(parts):
    def average(key):
        return Score(**{k: fsum(p * getattr(getattr(r, key), k) for p, r in parts)
                        for k in Score.__dataclass_fields__})
    return Across(average("normal"), average("conservative"),
                  fsum(p * r.unsafe for p, r in parts), fsum(p * r.extra for p, r in parts))


def plan(v, max_nodes=6000):
    """Use the same legal card, slot and subsequent observation in both referees."""
    require(17 in v.ctx.rules and not set(v.ctx.rules) & {16, 18} and max_nodes > 0, "not a public rule 17 turn")
    require(0 <= v.coins <= 999 and 1 <= len(v.worlds) <= 6 and all(len(w) == 3 for w in v.worlds),
            "invalid public offer")
    require(all(j in range(3) and len({w[j] for w in v.worlds}) == 1 for j in v.opened), "bad reveal")
    ranks = v.ranks
    ctx = replace(v.ctx, protect17=False)
    alternate = replace(ctx, protect17=True)
    original = tuple(sorted(k for j, k in enumerate(v.hand)
                          if j not in v.sealed and k in ACTIVE and ranks.get(k, 0)))
    fixed = tuple((Counter(v.hand) - Counter(original)).elements())
    fee = tax(v.ctx.rules)
    utility = Value(v.run.xp + v.run.banked + v.positive, v.run.lp)
    nodes = 0
    exhausted = False

    @lru_cache(None)
    def finish(ws, can, mode, slots):
        remaining = list(can)
        if mode:
            remaining.remove(mode)
        used = len(original) - len(remaining)
        after = fixed + tuple(remaining) if mode != 9 else (1,) * (ranks[9] - 1)
        level = ranks.get(mode, 0)
        stats = [Counter(), Counter()]
        unsafe = extra = 0.
        for row in ws:
            gifts = tuple(row[j][0] for j in slots) if mode not in (6, 9) else ()
            for weight, trigger, foe in chance(mode, slots, level):
                p = weight / len(ws)
                results = [resolve(c, row, mode, slots, level, trigger, foe) for c in (ctx, alternate)]
                if any(x.state == "overloss" or x.mine >= x.limit + CONST["margin"] for x in results):
                    unsafe += p
                if results[0].limit != results[1].limit:
                    extra += p
                for i, (x, c) in enumerate(zip(results, (ctx, alternate))):
                    counts = stats[i]
                    counts["fatal" if x.state == "overloss" else x.state] += p
                    counts["xp"] += x.positive * p
                    counts["over"] += p * int(x.overkill)
                    counts["value"] += p * utility(c, x, after, gifts, v.coins - fee * used, used)
        return Across(*(Score(**q, spent=used) for q in stats), unsafe, extra)

    @lru_cache(None)
    def solve(ws, opened, can):
        nonlocal nodes, exhausted
        nodes += 1
        credit = v.coins - fee * (len(original) - len(can))
        reps = []
        for i in range(3):
            if not any((j in opened) == (i in opened) and exchangeable(ws, i, j) for j in reps):
                reps.append(i)
        choices = []
        for k in END:
            if k and (k not in can or credit < fee):
                continue
            for i in reps:
                slots = tuple(j for j in range(3) if j != i) if k == 2 else (i,)
                choices.append((Move(k, slots), finish(ws, can, k, slots)))
        if credit >= fee:
            for k in (1, 4, -8, 8):
                if abs(k) not in can:
                    continue
                rest = list(can)
                rest.remove(abs(k))
                for i in reps:
                    if k == 1 and (i in opened or len({w[i] for w in ws}) == 1):
                        continue
                    if k == 4 and all(w[i][1] == 0 or abs(w[i][1]) >= 99 for w in ws):
                        continue
                    if abs(k) == 8 and all(w[i] == ((40, 9) if k == 8 else (30, -3)) for w in ws):
                        continue
                    if nodes >= max_nodes:
                        exhausted = True
                        break
                    children = []
                    for p, rows, seen in observations(ws, opened, k, i, ranks[abs(k)]):
                        children.append((p, solve(tuple(sorted(rows)), seen, tuple(rest))[1]))
                    choices.append((Move(k, i), combine(children)))
        return max(choices, key=lambda option: option[1].order())

    move, result = solve(tuple(sorted(v.worlds)), tuple(sorted(v.opened)), original)
    for q in (result.normal, result.conservative):
        require(abs(q.win + q.loss + q.draw + q.live + q.fatal - 1.) < 1e-8, "missing public outcome")
    return Shared(move, result, nodes, not exhausted)
