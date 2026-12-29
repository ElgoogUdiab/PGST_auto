"""Keep a degree reserve for the next rule and an available self-heal.

Only acts on public observations. All branches use exact native arithmetic.
"""
from collections import Counter
from functools import lru_cache
from sim99.data import require
from sim99.economy import DRINK
from sim99.resolve import altered, branches
from runner.policy.tactics import Move
from sim99.economy import SKILL
from dataclasses import dataclass


def ceiling(v):
    """Upper bound, including transforms, arbitrary blessing placement and clock."""
    ranks = v.ranks
    mult = SKILL[4]["effects"][ranks[4] - 1]["multiply"] if ranks.get(4) else 1
    count = sum(k == 4 and j not in v.sealed for j, k in enumerate(v.hand))
    extra = [9] * v.hand.count(8) if ranks.get(8) else []
    top = [sorted([max(0, d) for k, d in w] + extra, reverse=True)[:2] for w in v.worlds]
    return max(max(min(99, w[0] * mult**i) + (min(99, w[1] * mult**(count - i))
               if ranks.get(5) else 0) for i in range(count + 1)) for w in top)


@dataclass(frozen=True)
class Line:
    steps: tuple
    score: float
    win: float
    damage: float
    worst_room: int


def mutations(row, ranks, cards):
    """One target is sufficient for a stacked attack or an amplified water."""
    yield row, ()
    for j, (k, d) in enumerate(row):
        if (k, d) in row[:j]:
            continue
        for coin in (0, 8, -8):
            if coin and (not cards[8] or coin == 8 and d >= 9 or coin == -8 and d < 0):
                continue
            board = altered(row, coin, j, ranks[8]) if coin else row
            setup = (Move(coin, j),) if coin else ()
            if coin:
                yield board, setup
            for _ in range(cards[4]):
                if abs(board[j][1]) >= 99:
                    break
                board = altered(board, 4, j, ranks[4])
                setup += (Move(4, j),)
                yield board, setup


def permitted(v, level):
    return (v.run.level >= level and v.ctx.limit >= 54 and v.ctx.limit - v.ctx.a >= 14
            and v.ctx.goal - v.ctx.b >= 40 and not {13, 16, 17, 19}.intersection(v.ctx.rules)
            and 90 in v.gear.pool)


def reroll(v):
    """Do not pay on a tight wallet or while a strong public finish is possible."""
    ctx = v.ctx
    room = ctx.limit - ctx.a
    if (room < 22 or v.rolls >= 7 or v.price != 0):
        return None
    ids = tuple(k for k, d in v.offer)
    if max(d for k, d in v.offer) > 9 or ctx.goal - ctx.b <= ceiling(v):
        return None
    h = Counter(v.hand)
    if 90 in ids:
        if room >= 27 and h[4] < 2 and not v.sealed and not ctx.effects:
            return "accept"
        return None
    if h[4] >= 2 and (h[2] or h[5]):
        return None
    if not h[8] and 50 in ids and (ctx.a >= 32 or h[4] >= 1):
        return None
    if 60 in ids and not (h[5] or h[2]) and (h[4] > 0 or 50 in ids):
        return None
    if 30 in ids and ctx.a >= 34:
        return None
    if ctx.a >= 39 and not h[8] and room < 24:
        return None
    return "change"


def variants(row, ranks, cards, double):
    for w, prefix in mutations(row, ranks, cards):
        if prefix and prefix[0].skill == 4 and row[prefix[0].target][1] < 0 and len(prefix) > 1:
            continue
        if len(prefix) > 1 and prefix[0].skill == -8 and len(prefix) > 2:
            continue
        yield w, prefix
        if (not double or not prefix or not cards[8] or
                prefix[0].skill != 4 or w[prefix[0].target][1] < 20):
            continue
        for j, (k, d) in enumerate(w):
            if d > 0 and j != prefix[0].target and (k, d) not in w[:j]:
                yield altered(w, -8, j, ranks[8]), prefix + (Move(-8, j),)


@lru_cache(32768)
def valuation(mine, limit, risk, hard, h4, h5, h2, h8, h6, h1):
    room = limit - mine
    # The last tier competes with a buffer against a seal or the -10 rule.
    aim = min(limit - 23, 34 if risk else 39)
    meter = 1.35 * min(mine, aim) - 2.45 * max(0, mine - aim)
    meter += 3.5 * (mine >= 22) + 4.5 * (mine >= 34) + 3 * (mine >= 46)
    guard = int(h8 and h4)
    risk_cost = max(0, 25 + 2 * risk + hard - room)**1.55 * (.55 if guard else 1.1)
    engine = 26 * int(h4 > 0) + 23 * int(h4 >= 2) + 10 * int(h4 >= 3)
    timing = 11 * int(h5 > 0) + 9 * int(h2 > 0) + 3 * int(h2 + h5 >= 2) + 6 * int(h4 and h5 + h2 > 0)
    cooling = min(1, h8) * (10 + 7 * (mine >= 29) + 7 * (room < 24)) + 6 * int(h8 >= 2)
    other = 4 * int(h1 > 0) + min(h6, 1) * (5 + 5 * (room < 24))
    return meter - risk_cost + engine + timing + cooling + other


def select(v):
    require(not set(v.ctx.rules) & {13, 16, 17, 19} and len(set(v.worlds)) == 1, "unresolved row")
    ctx, row, ranks = v.ctx, v.worlds[0], v.ranks
    hand = Counter(v.hand)
    cards = Counter(k for j, k in enumerate(v.hand) if j not in v.sealed and ranks.get(k))
    gap, room = ctx.goal - ctx.b, ctx.limit - ctx.a
    hard = int((v.run.wins + 1) % 9 == 0 or v.run.lp <= 1)
    best, best_key = None, None
    for board, prefix in variants(row, ranks, cards, ctx.a >= 29):
        used = Counter(abs(m.skill) for m in prefix)
        for k in (0, 2, 5, 6):
            if k and not cards[k]:
                continue
            # A stacked large drink must have an explicit routing card.
            if used[4] >= 2 and k not in (2, 5):
                continue
            for j in range(3):
                if board[j] in board[:j]:
                    continue
                slots = tuple(i for i in range(3) if i != j) if k == 2 else (j,)
                if any((m.target in slots) != (board[m.target][1] < 0) or k == 6 and m.target in slots
                       for m in prefix):
                    continue
                outcomes = branches(ctx, (board,), k, slots, ranks.get(k, 0))
                damage = win = score = 0.
                worst = ctx.limit
                for (r, loot), p in outcomes.items():
                    space = r.limit - r.mine
                    worst = min(worst, space)
                    if r.state == "win":
                        win += p
                        score += 400 * p
                    elif r.state != "live":
                        break
                    else:
                        risk = int(v.gauge + r.enemy_cups >= 3 or v.coins < 350)
                        after = tuple(hand[m] - used[m] - int(k == m) + sum(DRINK[i]["gift"] == m for i in loot)
                                      for m in (4, 5, 2, 8, 6, 1))
                        water = bool(after[0] and after[3])
                        floor = 16 + hard + risk - 2 * water
                        if space < min(room, floor) or space < 16 and not water and space <= room:
                            break
                        value = valuation(r.mine, ctx.limit, risk, hard, *after)
                        score += p * (value + min(gap, r.enemy - ctx.b) + 2.5 * len(loot))
                    damage += p * (r.enemy - ctx.b)
                else:
                    key = (round(win, 9), score - len(prefix) * .4)
                    if not best or key > best_key:
                        best_key = key
                        best = Line(prefix + (Move(k, slots),), key[1], win, damage, worst)
    return best
