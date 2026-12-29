"""Run Guarded 99 on a local simulator or a player-opened challenge."""
import argparse
import asyncio
from collections import Counter
from contextlib import contextmanager
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime
import json
from math import sqrt
import os
from pathlib import Path
import sys
from time import perf_counter

from . import ROOT
from .benchmark import evaluate
from runner.driver.series import Series
from runner.driver.session import Session
from runner.driver.transport import connect
from .weights import DIGEST


LOCAL = ROOT / "local"


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    modes = p.add_subparsers(dest="command", required=True)
    sim = modes.add_parser("simulate", help="Run the complete player offline")
    sim.add_argument("--seed", type=int, default=158000000)
    sim.add_argument("--stdio", action="store_true", help="Use a separate sim99 MCP process")
    live = modes.add_parser("live", help="Inspect an open 99 challenge, or explicitly authorize play")
    live.add_argument("--game-root", type=Path, default=os.environ.get("PGST_GAME_ROOT"))
    live.add_argument("--play", action="store_true", help="Progress and spend game coins to fight 99")
    live.add_argument("--backup", action="store_true", help="Read-only copy of ChallengeData.sav before each fight")
    for item in (live, sim):
        item.add_argument("--quiet", action="store_true", help="Only report the final status")
    bench = modes.add_parser("benchmark", help="Fixed consecutive fresh starts after ending 5")
    bench.add_argument("--seed", type=int, default=158000000)
    bench.add_argument("--runs", type=int, default=1)
    bench.add_argument("--through", type=int, choices=range(1, 100), metavar="1..99", default=99)
    bench.add_argument("--jobs", type=int, default=1, help="Independent CPU processes")
    return p


def trial(item):
    seed, through = item
    answer = evaluate(seed, through)
    return dict(seed=seed, outcome=answer.status, wins=answer.run.wins, turns=answer.turns,
                attempts=len(answer.ledger), retries=sum("mirror" in r and r["outcome"] != "trip" for r in answer.ledger),
                draws=sum(r["outcome"] == "draw" for r in answer.ledger))


def results(items, jobs):
    if jobs == 1:
        yield from map(trial, items)
    else:
        with ProcessPoolExecutor(max_workers=jobs) as pool:
            yield from pool.map(trial, items)


def benchmark(a):
    rows = []
    for r in results([(a.seed + i, a.through) for i in range(a.runs)], a.jobs):
        rows.append(r)
        print(json.dumps(r), flush=True)
    done = [r for r in rows if r["wins"] == a.through and r["outcome"] in ("partial", "win")]
    n = len(rows)
    q = len(done) / n
    z = 1.959963984540054
    center = (q + z * z / (2 * n)) / (1 + z * z / n)
    error = z * sqrt(q * (1 - q) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return dict(backend="sim99", after5=True, fresh_starts=n, through=a.through,
                completed=len(done), fraction=q, wilson95=[max(0., center - error), min(1., center + error)],
                mean_turns_completed=sum(x["turns"] for x in done) / len(done) if done else None,
                outcomes=dict(Counter(x["outcome"] for x in rows)))


async def play(a):
    live = a.command == "live"
    enabled = live and a.play
    logs = LOCAL / datetime.now().strftime("%Y%m%d-%H%M%S-%f") if enabled else None
    if logs:
        logs.mkdir(parents=True)
    def log(name, **detail):
        if logs:
            with (logs / "events.jsonl").open("a", encoding="utf8") as handle:
                row = dict(time=datetime.now().isoformat(timespec="milliseconds"), event=name, **detail)
                handle.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")
        if not a.quiet and name in ("开战", "购魂", "暂停", "结算", "选择" if live and not enabled else ""):
            print(name, json.dumps(detail, ensure_ascii=False), file=sys.stderr, flush=True)
    settings = (dict(root=a.game_root, play=enabled) if live else dict(seed=a.seed, stdio=a.stdio))
    async with connect(**settings) as transport:
        session = Session(transport, live=live, play=enabled,
                        journal=LOCAL / "handoff.json" if live else None, log=log)
        series = Series(session, backup_dir=logs / "backups" if enabled and a.backup else None)
        result = await series.run()
        if live:
            return dict(result, backend="game", log=str(logs) if logs else None)
        return dict(result, backend="sim99", after5=True, seed=a.seed, stdio=a.stdio)


def errors(exc):
    if isinstance(exc, BaseExceptionGroup):
        reason = " / ".join(errors(x) for x in exc.exceptions)
    else:
        reason = str(exc) or type(exc).__name__
    for note in getattr(exc, "__notes__", ()):
        if note.strip() and ("Error" in note or "No module named" in note):
            reason += "\n" + note.strip()[-500:]
    return reason


@contextmanager
def exclusive(enabled):
    """Do not allow two local players to advance the same game."""
    if not enabled:
        yield
        return
    if os.name != "nt":
        raise OSError("Windows is required for the live player")
    import msvcrt
    LOCAL.mkdir(exist_ok=True)
    with (LOCAL / "autoplay.lock").open("a+b") as guard:
        guard.seek(0)
        try:
            msvcrt.locking(guard.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            raise RuntimeError("已有实机执行器在运行") from exc
        try:
            yield
        finally:
            guard.seek(0)
            msvcrt.locking(guard.fileno(), msvcrt.LK_UNLCK, 1)


def main():
    cli = parser()
    args = cli.parse_args()
    if args.command == "live":
        if not args.game_root:
            cli.error("Pass --game-root or set PGST_GAME_ROOT")
        if args.backup and not args.play:
            cli.error("--backup requires --play")
    if args.command == "benchmark" and (not 1 <= args.jobs <= 16 or args.runs < 1):
        cli.error("Expected positive runs and 1..16 jobs")
    tick = perf_counter()
    try:
        with exclusive(args.command == "live" and args.play):
            result = benchmark(args) if args.command == "benchmark" else asyncio.run(play(args))
    except KeyboardInterrupt:
        print("已中断，不自动重发未确认的操作。", file=sys.stderr)
        return 130
    except Exception as exc:
        print("已停止。" + errors(exc), file=sys.stderr)
        return 1
    print(json.dumps(dict(result, checkpoint=DIGEST, seconds=round(perf_counter() - tick, 3)),
                     ensure_ascii=False, allow_nan=False))
    return 0
