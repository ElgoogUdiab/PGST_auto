"""Three-phase Bellman backup for the opening before the first candle.

Known current events are still resolved by the ordinary public planner.
This model estimates *future* events averaged over their assumed distribution.
"""
import json
from time import perf_counter
import zlib

from training.bellman import Actions, Backup, DT, np, rerolls
from runner.weights import PHASES
from runner.policy.tables import LIVE_PRICES

STEP, BINS, TAX = 10, 100, 10
FEE, DRAW = .00008, .94


class Layer(Backup):
    def __init__(self, compiled, a, limit):
        super().__init__(compiled, a, limit, BINS, STEP)
        self.a = a
        _, _, required, gate, _, hi, _ = compiled.entries
        room = limit - a
        valid = (a >= required) & (room <= gate) & (hi < room)
        costs = compiled.trick_costs[valid]
        self.shifts = [(np.where(costs == n)[0], n * TAX) for n in range(1, 5) if (costs == n).any()]
        if (costs > 4).any():
            raise ValueError("开局牌数超出假设")

    def priced(self, gap, windows, reset):
        """Price individual legal moves before each max and each check."""
        c = self.compiled
        h, size = len(c.hands), c.I
        values = np.full((h * size, BINS), -2., dtype=DT)
        # Rule 14 and a passive 201 both prohibit certifying a draw.
        if len(self.groups):
            need = np.maximum(0, gap - self.en)
            if reset:
                need = np.where((self.en >= gap) & (self.en < gap + 10), 6, need)
            q = self.mix @ windows[need * self.stride + self.base]
            choices = q[self.inverse]
            for rows, shift in self.shifts:
                choices[rows, shift:] = choices[rows, :-shift]
                choices[rows, :shift] = -2
            values[self.groups] = np.maximum.reduceat(choices, self.start, axis=0)
        values = values.reshape(h, size, BINS)
        if self.check:
            for dst, src, weights in c.inspect:
                children = values[c.checked[:, None, None], src[None, :, :], :-TAX]
                avg = np.einsum("hiwc,iw->hic", children, weights)
                checked = np.where(children.min(axis=2) >= 0, avg, -2.)
                ix = c.checkers[:, None], dst[None, :], slice(TAX, None)
                values[ix] = np.maximum(values[ix], checked)
        return values[:, -len(c.offers):]


def phases(name, root):
    start = perf_counter()
    c = Actions(name)
    c.prices = (0, 50)
    limit, goal, h = 13 + c.cap, PHASES[name], len(c.hands)
    layers = [Layer(c, a, limit) for a in range(limit)]
    # Before an offer on turns divisible by three, including the random
    # proposal; before a regular offer one and two turns after it.
    pre = np.ones((3, goal + 1, limit, h, BINS + 10), dtype=DT)
    windows = [np.lib.stride_tricks.sliding_window_view(x.ravel(), BINS) for x in pre]
    packed = np.empty((4, goal, limit, h, 4, BINS), dtype="<u2")
    remove = np.zeros((h, h), dtype=DT)
    for i, hand in enumerate(c.hands):
        for j in range(len(hand)):
            remove[i, c.index[hand[:j] + hand[j + 1:]]] += 1 / len(hand)
    def layer_values(gap):
        regular = np.zeros((3, limit, h, 3, BINS), dtype=DT)
        taxed = np.zeros((limit, h, BINS), dtype=DT)
        reset = np.zeros_like(regular[0])
        for a, layer in enumerate(layers):
            def choose(values):
                return rerolls(values, layer.emergency, STEP, FEE, DRAW, c)
            for phase in range(3):
                regular[phase, a] = choose(layer.accept(gap, windows[(phase + 1) % 3]))
            taxed[a] = choose(layer.priced(gap, windows[1], False))[:, 0]
            reset[a] = choose(layer.priced(gap, windows[1], True))
        # Fatigue replaces one random card and is approximated by one
        # extra point already on our meter. Do not fabricate a level-up.
        fatigue = remove @ taxed[np.minimum(np.arange(limit) + 1, limit - 1)]
        fatigue[:, 0] = taxed[:, 0]
        base = regular[0, :, :, 0]
        coins = np.arange(BINS)
        pre[:, gap, :, :, :BINS] = regular[:, :, :, 0]
        pre[0, gap, :, :, :BINS] = (.60 * base + .075 * base[:, :, np.maximum(0, coins - 10)]
                              + .075 * base[:, :, np.maximum(0, coins - 20)]
                              + .10 * fatigue + .15 * reset[:, :, 0])
        pre[:, gap, :, :, BINS:] = pre[:, gap, :, :, BINS - 1, None]
        regular[0, :, :, 0] = pre[0, gap, :, :, :BINS]
        for k, table in enumerate((*regular, reset)):
            v = np.take(table, (0, 1, 1, 2), axis=2)
            packed[k, gap - 1] = np.rint(65535 * np.sqrt(np.clip(1 - v, 0, 1)))
    # Only the reset needs a layer whose gap is not strictly smaller.
    # Close that six-point cycle, then proceed in topological order.
    for sweep in range(1, 10):
        anchor = pre[1, 6].copy()
        for gap in range(1, 7):
            layer_values(gap)
        residual = float(np.max(abs(pre[1, 6] - anchor)))
        print(name, sweep, "residual", round(residual, 8), "seconds", round(perf_counter() - start, 1), flush=True)
        if residual < 1e-5:
            break
    if residual >= 1e-5:
        raise ValueError("事件递推未收敛")
    for gap in range(7, goal + 1):
        layer_values(gap)
    if not np.isfinite(pre).all() or pre.min() < 0 or pre.max() > 1.0001:
        raise ValueError("无效事件估值")
    root.mkdir(exist_ok=True, parents=True)
    for phase, data in enumerate(packed):
        path = root / f"{name}-{phase}.bin"
        meta = dict(version=1, cards=c.cards, pool=c.pool, prices=LIVE_PRICES, limit=limit, goal=goal,
                  step=STEP, fee=FEE, draw=DRAW, profile=name, free=1, phase=phase)
        with path.open("xb") as stream:
            stream.write(json.dumps(meta).encode() + b"\n" + zlib.compress(data.tobytes(), 5))
    print(name, "done", round(perf_counter() - start, 1), flush=True)


def early(name, root):
    """Fit an early Bellman table. Build-time NumPy/SciPy only."""
    import json
    import zlib
    from training.bellman import Actions, Backup, DT, np, rerolls
    compiled = Actions(name)
    # One ordinary free replacement and a 50-coin paid replacement.
    compiled.prices = (0, 50)
    limit = 13 + compiled.cap
    goal, step, bins = 34, 10, 100
    fee, draw = .00008, .94
    h = len(compiled.hands)
    backups = [Backup(compiled, a, limit, bins, step) for a in range(limit)]
    pre = np.ones((goal + 1, limit, h, bins + 10), dtype=DT)
    windows = np.lib.stride_tricks.sliding_window_view(pre.ravel(), bins)
    packed = np.empty((goal, limit, h, 4, bins), dtype="<u2")
    for gap in range(1, goal + 1):
        for a, backup in enumerate(backups):
            current = backup.accept(gap, windows)
            values = rerolls(current, backup.emergency, step, fee, draw, compiled)
            pre[gap, a, :, :bins] = values[:, 0]
            pre[gap, a, :, bins:] = values[:, 0, -1, None]
            # The production table layout reserves two intermediate stages.
            # After the first free replacement only the paid one remains.
            packed[gap - 1, a] = np.rint(65535 * np.sqrt(np.clip(1 - values[:, (0, 1, 1, 2), :], 0, 1)))
    if not np.isfinite(pre).all():
        raise ValueError("无效的开局估值")
    meta = dict(version=1, cards=compiled.cards, pool=compiled.pool, prices=LIVE_PRICES, limit=limit,
              goal=goal, step=step, fee=fee, draw=draw, profile=name, free=1)
    root.mkdir(exist_ok=True, parents=True)
    path = root / (name + ".bin")
    with path.open("xb") as stream:
        stream.write(json.dumps(meta).encode() + b"\n" + zlib.compress(packed.tobytes(), 6))
    print(name, path.stat().st_size, flush=True)
