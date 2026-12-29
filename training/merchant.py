"""Train a compact per-shop value ensemble without adding runtime dependencies."""
from argparse import ArgumentParser
import gzip
import hashlib
import json
from math import log
import os
from pathlib import Path

from sim99.data import require
from runner.policy.merchant import FIELDS, Value
from runner.weights import BUILD


ARCHIVE = Path(__file__).resolve().parent / "data" / "merchant.json.gz"
ARCHIVE_SHA256 = "b4a78818422577776291d68360b7b7688278aa12a93ecdfb3faab017bf93f8b2"


def verify(data):
    cfg = data["config"]
    require(cfg["purpose"] == "training-only" and cfg["fields"] == list(FIELDS) and
            cfg["build"] == BUILD and cfg["version"] == 6 and
            len(data["rows"]) == cfg["n"], "wrong training archive")
    for i, r in enumerate(data["rows"]):
        require(r["seed"] == cfg["seed"] + i and 1 <= r["n"] <= 8, "bad seed or stage")
        if "skip" in r:
            require(not r["inputs"] and not r["targets"] and not r["bought"], "sample leakage")
            continue
        require(len(r["inputs"]) == len(r["targets"]) == len(r["bought"]) >= 2, "unpaired response")
        require(len({tuple(sorted(order)) for order in r["bought"]}) == len(r["bought"]),
                "duplicate purchase set")
        for x, y, order in zip(r["inputs"], r["targets"], r["bought"]):
            require(len(x) == len(FIELDS) and len(order) <= r["visits"] and set(order) <= set(r["stock"])
                    and (r["n"] <= y["wins"] <= 9) and (y["wins"] == 9) == bool(y["pass9"]),
                    "counterfactual response invalid")


def split_seed(seed):
    """A shop and all its counterfactuals stay on the same side of a split."""
    bucket = seed % 20
    return 0 if bucket < 14 else 1 if bucket < 17 else 2


def pack(rows):
    import numpy as np
    grouped = [[], [], []]
    for r in rows:
        if len(r["inputs"]) > 1:
            grouped[split_seed(r["seed"])].append(r)
    batches = []
    for subset in grouped:
        require(len(subset) >= 2, "more training groups needed")
        x = np.zeros((len(subset), 8, len(FIELDS)), np.float32)
        y = np.zeros(x.shape[:2], np.float32)
        w = np.zeros_like(y)
        for i, r in enumerate(subset):
            n = len(r["inputs"])
            x[i, :n] = r["inputs"]
            y[i, :n] = [v["pass9"] for v in r["targets"]]
            w[i, :n] = 1 / n
        batches.append((x, y, w))
    return batches


def forward(x, params, xp):
    w, b, v, c = params
    h = xp.tanh(x @ w + b)
    p = .5 + .5 * xp.tanh(.5 * (h @ v + c))
    return h, p


def fit_one(train, valid, seed, epochs, pair_weight, xp):
    import numpy as np
    rng = np.random.default_rng(seed)
    width = 32
    dim = len(FIELDS)
    def init(n, m):
        return xp.asarray(rng.normal(0., .65 / n**.5, (n, m)), dtype=xp.float32)
    x, y, weight = train
    vx, vy, vw = valid
    base = min(.99, max(.01, float(xp.mean(xp.sum(y * weight, axis=1)))))
    params = [init(dim, width), xp.zeros(width, "f"), init(width, 1),
            xp.asarray([log(base / (1. - base))], dtype=xp.float32)]
    first = [xp.zeros_like(u) for u in params]
    second = [xp.zeros_like(u) for u in params]
    optimum, best = 1.e9, None
    step = 0
    for epoch in range(epochs):
        order = xp.asarray(rng.permutation(len(x)))
        rate = .004 if epoch < epochs * .75 else .001
        for start in range(0, len(x), 256):
            index = order[start:start + 256]
            a = x[index].reshape(-1, dim)
            mask = weight[index]
            w, b, v, c = params
            hidden, prob = forward(a, params, xp)
            prob = prob.reshape(-1, 8)
            err = prob - y[index]
            # Subtract the group mean error. The extra gradient estimates
            # differences between purchases under the exact same chance stream.
            contrast = err - xp.sum(err * mask, axis=1, keepdims=True)
            delta = ((err + pair_weight * contrast * prob * (1. - prob)) * mask / len(index)).reshape(-1, 1)
            dh = (delta @ v.T) * (1. - hidden * hidden)
            gradients = [a.T @ dh + .00014 * w, dh.sum(0), hidden.T @ delta + .00014 * v, delta.sum(0)]
            step += 1
            for theta, g, m, s in zip(params, gradients, first, second):
                m *= .9
                m += .1 * g
                s *= .999
                s += .001 * g * g
                theta -= rate * (m / (1. - .9**step)) / (xp.sqrt(s / (1. - .999**step)) + 1.e-8)
        _, p = forward(vx.reshape(-1, dim), params, xp)
        p = xp.clip(p.reshape(-1, 8), 1.e-6, 1. - 1.e-6)
        logloss = -vy * xp.log(p) - (1. - vy) * xp.log(1. - p)
        diff = p - vy
        within = diff - xp.sum(diff * vw, axis=1, keepdims=True)
        crit = float(xp.sum((logloss + .5 * pair_weight * within * within) * vw) / len(vx))
        if crit < optimum - 1.e-6:
            optimum = crit
            best = (epoch + 1, [a.copy() for a in params])
        if best and epoch + 1 - best[0] >= 9:
            break
    require(best is not None, "failed to train merchant model")
    epoch, (w, b, v, c) = best
    model = [[w.T.tolist(), b.tolist()], [v.T.tolist(), c.tolist()]]
    return model, dict(seed=seed, epoch=epoch, criterion=optimum, pair_weight=pair_weight)


def diagnostics(data, held, avg):
    import numpy as np
    x, y, w = held
    valid = w > 0
    estimates = []
    norm = np.clip((x - np.asarray(data["shift"])) / data["scale"], -4., 4.)
    for model in data["models"]:
        params = [np.asarray(v) for a, b in model for v in (np.asarray(a).T, b)]
        estimates.append(forward(norm.reshape(-1, x.shape[2]), params, np)[1].reshape(len(x), 8))
    scores = np.stack(estimates, -1)
    read = Value(data)
    errors = []
    for i, j in np.argwhere(valid)[:1024]:
        actual = read.predict(x[i, j].tolist())
        errors.append(np.max(np.abs(scores[i, j] - actual)))
    require(max(errors) < 1.e-6, "array and portable prediction differ")
    pred = np.mean(scores, axis=-1)
    best = np.argmax(np.where(valid, pred, -1.), axis=1)
    diff = y[np.arange(len(best)), best] - y[:, 0]
    return dict(groups=len(x), examples=int(valid.sum()), brier=float(np.sum(w * (pred - y)**2) / len(x)),
                constant_brier=float(np.sum(w * (avg - y)**2) / len(x)),
                portable_checked=len(errors), max_error=float(max(errors)),
                changed=int((best != 0).sum()), better=int((diff > 0).sum()), worse=int((diff < 0).sum()),
                note="One training-distribution shop only, not a fresh-start evaluation")


def train(archive, seed, epochs, members, gpu):
    os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
    os.environ.setdefault("MKL_NUM_THREADS", "1")
    import numpy as np
    xp = np
    if gpu:
        # Keep compilation in the project. CuPy's optional CUB reduction
        # triggers a separate Jitify home-directory cache on some builds.
        cache = Path(__file__).resolve().parents[1] / "local" / "cupy"
        cache.mkdir(exist_ok=True, parents=True)
        os.environ.setdefault("CUPY_CACHE_DIR", str(cache))
        os.environ.setdefault("CUPY_ACCELERATORS", "")
        os.environ.setdefault("CUPY_CACHE_IN_MEMORY", "1")
        import cupy as xp
    require(hashlib.sha256(archive.read_bytes()).hexdigest() == ARCHIVE_SHA256, "unexpected training data")
    with gzip.open(archive, "rt", encoding="utf8") as f:
        survey = json.load(f)
    verify(survey)
    batches = pack(survey["rows"])
    raw, y, w = batches[0]
    x = raw[w > 0]
    shift = x.mean(0, dtype=np.float64).astype("f")
    scale = np.maximum(.12, x.std(0, dtype=np.float64)).astype("f")
    avg = float((w * y).sum() / len(y))
    converted = [(xp.asarray(np.clip((a - shift) / scale, -4., 4.)), xp.asarray(b), xp.asarray(c))
               for a, b, c in batches[:2]]
    out = dict(build=BUILD, fields=list(FIELDS), models=[], shift=shift.tolist(), scale=scale.tolist(),
             seed=seed, epochs=epochs, training=[], backend=xp.__name__, target="survive_through_9",
             archive_sha256=hashlib.sha256(archive.read_bytes()).hexdigest(),
             groups=[len(a) for a, b, c in batches], version=1)
    for j in range(members):
        m, meta = fit_one(*converted, seed + 419 * j, epochs, 12. if j % 2 == 0 else 4., xp)
        out["models"].append(m)
        out["training"].append(meta)
        print(meta, flush=True)
    out["diagnostic"] = diagnostics(out, batches[2], avg)
    return out


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument("--gpu", action="store_true")
    p.add_argument("--epochs", type=int, default=64)
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    require(not a.out.exists() and a.epochs > 0, "bad fit arguments")
    a.out.parent.mkdir(parents=True, exist_ok=True)
    data = train(ARCHIVE, 115900001, a.epochs, 4, a.gpu)
    with a.out.open("x", encoding="utf8") as f:
        json.dump(data, f, separators=(",", ":"), allow_nan=False)
    print(data["diagnostic"])


if __name__ == "__main__":
    main()
