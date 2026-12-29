"""Rebuild one complete guarded checkpoint from numeric inputs and simulation rules."""
from argparse import ArgumentParser
from concurrent.futures import ProcessPoolExecutor
import json
import os
from pathlib import Path

from runner.weights import TABLES, SHAPES, PHASES
from sim99.data import require


def assemble(root, name):
    """Build a component in a fresh output directory without reading production weights."""
    from . import bellman, early, series, first
    output = root / (name + ".bin")
    output.parent.mkdir(parents=True, exist_ok=True)
    if name.startswith("phase/"):
        early.phases(name.split("/")[1], root / "early")
    elif name.startswith("early/"):
        early.early(name.split("/")[1], root / "early")
    elif name.startswith("regular/"):
        bellman.build(16, 34, 10, .0006, .2, output, name.split("/")[1])
    elif name == "standard":
        bellman.build(22, 34, 10, .0006, .2, output)
    elif name == "series":
        series.build(60, 150, .00035, .6, 3, .9997, output)
    elif name == "late":
        series.build(60, 150, .00012, .8, 4, .9985, output, advanced=True)
    elif name == "first":
        first.build(output)
    else:
        bottles = {"supply/supply4": [10, 20, 50, 80], "supply/supply5": [10, 20, 50, 80, 90],
                   "supply/kiss": [10, 20, 50, 70, 80]}[name]
        fee = .00015 if name == "supply/supply5" else .00012
        series.build(60, 150, fee, .6, 2, .9997, output, bottles=bottles, free=1, paid=60)
    return name


def rebuild(root, jobs):
    units = ["series", "late", "standard", "first", "supply/supply5", "supply/supply4", "supply/kiss"]
    units.extend("phase/" + key for key in reversed(PHASES))
    for key in reversed(SHAPES):
        units.extend(("early/" + key, "regular/" + key))
    with ProcessPoolExecutor(max_workers=jobs) as pool:
        futures = [pool.submit(assemble, root, name) for name in units]
        for future in futures:
            print("Finished", future.result(), flush=True)


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, required=True, help="New output directory")
    cli.add_argument("--jobs", type=int, default=2, help="Parallel DP builders")
    cli.add_argument("--gpu", action="store_true", help="Use CuPy only for network fitting")
    args = cli.parse_args()
    require(1 <= args.jobs <= 16, "use 1 to 16 workers")
    root = args.out.resolve()
    root.mkdir(parents=True, exist_ok=False)
    os.environ["OPENBLAS_NUM_THREADS"] = "1"
    os.environ["MKL_NUM_THREADS"] = "1"
    from .merchant import train, ARCHIVE
    from .pack import bundle
    data = train(ARCHIVE, 115900001, 64, 4, args.gpu)
    net = json.dumps(data, separators=(",", ":"), allow_nan=False).encode()
    (root / "merchant.json").write_bytes(net)
    counts = (Path(__file__).parent / "data" / "shop_counts.json").read_bytes()
    (root / "shops.json").write_bytes(counts)
    rebuild(root, args.jobs)
    bundle({k: root / (k + ".bin") for k in TABLES}, net, json.loads(counts), root / "guarded.pgst")


if __name__ == "__main__":
    main()
