"""Build an approximate continuation model for mixed late-game collections."""
from copy import copy
import json
from time import perf_counter
import zlib

from training.bellman import Actions, Backup, DT, np


def build(limit, goal, fee, draw, power, discount, output, advanced=False,
          bottles=None, free=2, paid=50):
    start = perf_counter()
    c = Actions("series99", power, advanced, bottles=bottles)
    if not np.isclose(c.mass.sum(), 1., atol=1e-6):
        raise ValueError("候选酒单概率不完整")
    h = len(c.hands)
    print("Compiled", c.entries.shape, c.mix.shape, round(perf_counter() - start, 2), flush=True)
    slices, cache = [], {}
    for a in range(limit):
        # Above 20 room even the largest modeled own drink leaves more
        # than 10. Discard priorities and action gates are then identical.
        key = (min(a, 10), min(limit - a, 21))
        if key in cache:
            origin, same = cache[key]
            backup = copy(same)
            backup.base = same.base + (a - origin) * h * 11
        else:
            backup = Backup(c, a, limit, 1, 1000)
            cache[key] = a, backup
        slices.append(backup)
    print("Layers", len(cache), round(perf_counter() - start, 2), flush=True)
    pre = np.ones((goal + 1, limit, h, 11), dtype=DT)
    windows = pre.reshape(-1, 1)
    packed = np.empty((goal, limit, h, 4), dtype="<u2")
    for gap in range(1, goal + 1):
        for a, backup in enumerate(slices):
            q = backup.accept(gap, windows)[:, :, 0]
            tied = q == -1
            current = np.where(tied, draw, np.maximum(q, 0))
            stages = [current @ c.mass]
            for price in (paid or None, 0 if free == 2 else None, 0):
                if price is None:
                    stages.append(stages[-1])
                    continue
                alt = stages[-1][:, None] - fee * price
                stages.append(np.where(tied, draw, np.maximum(current, alt)) @ c.mass)
            values = np.clip(np.stack(stages[::-1], axis=1), 0, 1)
            pre[gap, a, :, 0] = values[:, 0] * discount
            packed[gap - 1, a] = np.rint(65535 * np.sqrt(1 - values))
        if gap == 1 or gap % 10 == 0:
            print(gap, round(perf_counter() - start, 1), float(pre[gap, 0, 0, 0]), flush=True)
    if not np.isfinite(pre).all():
        raise ValueError("nonfinite series values")
    meta = dict(version=1, cards=c.cards, pool=c.pool, prices=c.prices, limit=limit, goal=goal,
                step=1000, fee=fee, draw=draw, profile="series99", power=power, discount=discount)
    if advanced:
        meta["advanced"] = True
    if bottles is not None or free != 2 or paid != 50:
        meta.update(bottles=bottles or c.pool, free=free, paid=paid)
    with output.open("xb") as stream:
        stream.write(json.dumps(meta).encode() + b"\n" + zlib.compress(packed.tobytes(), 6))
    print(output, output.stat().st_size, round(perf_counter() - start, 2))
