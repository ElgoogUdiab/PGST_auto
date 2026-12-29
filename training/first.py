"""Build the small first-battle dynamic program with NumPy (training only).

One backup compares public actions after averaging their indistinguishable
outcomes. Water and rematches can lower meters, so plain descending induction
on the enemy's remaining gap would be wrong. Iterate complete backups instead.
"""
import hashlib
import gzip
from pathlib import Path
from statistics import mean
from runner.weights import BUILD
from functools import lru_cache
from itertools import permutations
import json
import time
import zlib
import numpy as np

from sim99.economy import offer_cost
from runner.policy.first import (
    GOAL, HANDS, INDEX, LIMIT, PREFS, PROPOSALS, REGULAR, RESERVE,
    RULE_ROLLS, draws, menus
)


def mixture(parts):
    # Priorities independent of the continuation estimate. An integer count
    # over twelve equally likely outcomes is enough for these rank-one cards.
    # 2 = win on all paths, 1 = ended safely, 0 = no loss, negative = loss.
    if len(parts) == 1:
        return parts[0][1]
    p, (q, v) = parts[0]
    deficit = np.minimum(0, q) * p
    least = q
    value = p * v
    for p, (q, v) in parts[1:]:
        deficit += np.minimum(0, q) * p
        least = np.minimum(least, q)
        value += p * v
    return np.where(least < 0, np.rint(deficit), least).astype(np.int16), value


def better(x, y):
    if x is None:
        return y
    q, v = x
    r, w = y
    # Terminal mixed victories/draws share priority with a safe live path.
    a = q - (q == 1)
    b = r - (r == 1)
    swap = (b > a) | ((a == b) & (w > v))
    return np.where(swap, r, q), np.where(swap, w, v)


class Backup:
    def __init__(self, bins=1000, preferences=PREFS):
        if 1000 % bins or 50 % (1000 // bins):
            raise ValueError("wallet step must divide 50")
        self.prefs = preferences
        self.bins = bins
        self.step = 1000 // bins
        self.shape = (LIMIT, GOAL, len(HANDS), bins)
        self.coins = np.arange(bins) * self.step
        self.a = np.arange(LIMIT)[:, None, None, None]
        self.b = np.arange(GOAL)[None, :, None, None]
        self.h = np.arange(len(HANDS))[None, None, :, None]
        self.legal = {}
        self.consume = {}
        for k in (1, 2):
            self.legal[k] = (self.a >= k) & np.array([k in h for h in HANDS])[None, None, :, None]
            self.consume[k] = [INDEX[h[:h.index(k)] + h[h.index(k) + 1:]] if k in h else 0
                             for h in HANDS]
        self.prize = (1. - preferences["poor"] * np.maximum(0, 210 - self.coins) / 210
                    - preferences["short"] * np.maximum(0, 380 - self.coins) / 380).astype("f")
        if "market" in preferences:
            market = preferences["market"]
            x = market["wallet"]
            self.prize = np.array([np.interp(self.coins, x, row) - .0001 * np.maximum(0, x[0] - self.coins)
                                 for row in market["utility"]], dtype="f")

    def shift(self, values, delta):
        """Saturate positive income at the cap. Unaffordable moves are masked by callers."""
        index = np.clip((self.coins + delta) // self.step, 0, self.bins - 1)
        return np.take(values, index, axis=-1)

    def draw_values(self, following, n):
        out = np.zeros(self.shape, "f")
        for j, h in enumerate(HANDS):
            if n == 2:
                if 2 not in h:
                    continue
                h = HANDS[self.consume[2][j]]
            for i, refund, p in draws(h, n):
                out[:, :, j] += p * self.shift(following[:, :, i], refund)
        return out

    def evaluate(self, following, rules, retry):
        """Compute values immediately before an unknown deal for each wallet."""
        post = {n: self.draw_values(following, n) for n in (1, 2)}
        factor = 2 if 1 in rules else 1
        @lru_cache(None)
        def known(own, other, n):
            a = np.maximum(0, self.a + own)
            b = np.maximum(0, self.b + other)
            lost = a >= LIMIT
            win = b >= GOAL
            # A single cup of maximum degree 10 cannot cause excess >=10
            # for the opponent entering this turn at most 8/9.
            y = np.minimum(999, self.coins + factor * 2 * (a + b)) // self.step
            end = self.prize[y] if self.prize.ndim == 1 else self.prize[np.minimum(2, a // 5), y]
            end = (end + self.prefs["xp"] * a.astype("f")).astype("f")
            v = post[n][np.minimum(a, LIMIT - 1)[:, :, 0, 0], np.minimum(b, GOAL - 1)[:, :, 0, 0]]
            q = np.where(lost, np.where(win, 1, np.where(a >= LIMIT + 10, -1200, -12)),
                       np.where(win, 2, 0)).astype(np.int16)
            if self.prefs.get("keep_hand"):
                # A draw happens before the ordinary pickup/discard phase.
                # The hand here already excludes any inspection used by
                # solve(). Only double still needs to be consumed.
                left = self.h if n == 1 else np.asarray(self.consume[2])[None, None, :, None]
                rematch = retry[left, y]
            else:
                rematch = retry[y] if self.prefs.get("draw_reward") else retry
            score = np.where(lost, np.where(win, rematch, 0.), np.where(win, end, v))
            return q, score.astype("f", copy=False)

        def act(worlds, n, i):
            outcomes = {}
            for row in worlds:
                if n == 1:
                    pairs = [(row[i], row[j]) for j in range(3) if j != i]
                else:
                    pairs = [(sum(row) - row[i], row[i])]
                for pair in pairs:
                    outcomes[pair] = outcomes.get(pair, 0) + 1
            total = sum(outcomes.values())
            return tuple(sorted((a, b, num / total) for (a, b), num in outcomes.items()))

        def solve(worlds):
            best = None
            for n in (1, 2):
                choices = sorted({act(worlds, n, i) for i in range(3)})
                for option in choices:
                    sub = mixture([(p, known(a, b, n)) for a, b, p in option])
                    if n == 2:
                        sub = (np.where(self.legal[n], sub[0], -2000).astype(np.int16), sub[1])
                    best = better(best, sub)
            if len(worlds) > 1:
                j = next(i for i in range(3) if len({row[i] for row in worlds}) > 1)
                children = []
                for v in sorted({row[j] for row in worlds}):
                    child = tuple(row for row in worlds if row[j] == v)
                    children.append((len(child) / len(worlds), solve(child)))
                prob, value = mixture(children)
                before = self.consume[1]
                prob = np.where(self.legal[1], prob[:, :, before], -2000).astype(np.int16)
                best = better(best, (prob, value[:, :, before]))
            return best

        items = []
        for offer, reward, p in menus(rules):
            worlds = tuple(sorted(set(permutations([int(v) for _, v in offer]))))
            q, v = solve(worlds)
            items.append((self.shift(q, reward), self.shift(v, reward), p))
        known.cache_clear()
        del post
        alt = None
        # Include the final deal *after* the one affordable paid change.
        for rolls in reversed(range(3 + int(bool(rules)))):
            price = offer_cost(1, rolls, REGULAR, rules)
            if alt is not None:
                other = self.shift(alt, -price)
                legal = (price == 0) | ((self.coins - price >= RESERVE) & (price <= 60))
            result = np.zeros(self.shape, "f")
            for q, v, p in items:
                if alt is None:
                    selected = v
                else:
                    change = legal & ((q < 0) | ((q == 0) & (other > v + 1.e-7)))
                    selected = np.where(change, other, v)
                result += p * selected
            alt = result
        return result

    def update(self, pre):
        # Normal 2 -> first proposal, 1 -> 2, 0 -> 1. A rule turn never
        # admits a clock in this fight, so its largest post-meter is two.
        current = np.empty_like(pre)
        retry = (pre[0, 0, 0] if self.prefs.get("keep_hand") else pre[0, 0, 0, 0]) * self.prefs["retry"]
        rules = {ids: self.evaluate(pre[2 if ids == (1,) else 1], ids, retry)
               for ids, cost, p in PROPOSALS}
        alt = None
        for _ in range(RULE_ROLLS + 1):
            result = np.zeros(self.shape, "f")
            for ids, cost, p in PROPOSALS:
                keep = rules[ids]
                if alt is not None:
                    keep = np.where(self.coins >= cost, np.maximum(keep, self.shift(alt, -cost)), keep)
                result += p * keep
            alt = result
        current[3] = alt
        for g in range(2, -1, -1):
            current[g] = self.evaluate(current[g + 1], (), retry)
        return current


def fit(target, *, bins=1000, preferences=PREFS, max_iter=40, tol=5.e-7):
    if target.exists():
        raise FileExistsError(target)
    start = time.perf_counter()
    builder = Backup(bins, preferences)
    value = np.ones((4, *builder.shape), dtype="f")
    for i in range(1, max_iter + 1):
        cur = builder.update(value)
        residual = float(np.abs(cur - value).max())
        value = cur
        print(i, round(time.perf_counter() - start, 2), residual, float(cur[0, 0, 0, 0, 300 // builder.step]),
              flush=True)
        if residual <= tol:
            break
    if not np.isfinite(cur).all() or residual > tol:
        raise ArithmeticError("nonconverged backup")
    meta = dict(version=2, build=BUILD, bins=bins, hands=HANDS,
              preferences=preferences, sweeps=i, residual=residual)
    raw = zlib.compress(value.astype("<f4").tobytes(), 6)
    with target.open("xb") as out:
        out.write(json.dumps(meta).encode() + b"\n" + raw)


COINS = (140, 210, 290, 380, 520)
XP = (3, 8, 12)


def increasing(xs):
    """Least-squares isotonic projection of one equally sampled curve."""
    blocks = []
    for v in xs:
        blocks.append((v, 1))
        while len(blocks) > 1 and blocks[-2][0] / blocks[-2][1] > blocks[-1][0] / blocks[-1][1]:
            x, n = blocks.pop()
            y, m = blocks.pop()
            blocks.append((x + y, n + m))
    return [x / n for x, n in blocks for _ in range(n)]


def curve(rows):
    rates = [mean(row[0] for row in cell) for cell in zip(*(values for _, values in rows))]
    raw = [rates[i * len(COINS):(i + 1) * len(COINS)] for i in range(3)]
    # More coins and the option to search an additional point do not
    # restrict the agent. Smooth sampling noise on both axes before use.
    monotone = list(map(increasing, raw))
    fitted = list(map(list, zip(*map(increasing, zip(*monotone)))))
    return dict(wallet=COINS, xp=XP, observed=raw, utility=fitted)


def build(output):
    raw = (Path(__file__).parent / "data" / "first.json.gz").read_bytes()
    data = json.loads(gzip.decompress(raw))
    profile = curve(data["rows"])
    if data["config"]["purpose"] != "training-only" or json.loads(json.dumps(profile)) != data["curve"]:
        raise ValueError("invalid first-shop samples")
    pref = dict(PREFS, market=profile, training=hashlib.sha256(raw).hexdigest(), keep_hand=True, draw_reward=True)
    fit(output, preferences=pref)
