"""Guarded 99 regression tests. No real transport or user save."""
import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import AsyncMock

from runner import weights
from runner.benchmark import evaluate
from runner.cli import parser
from runner.driver.battle import Battle
from runner.driver.resume import Handoff
from runner.driver.series import Series
from runner.driver.session import Session
from runner.driver.transport import InProcess
from runner.policy import merchant, planner, quote_guard
from runner.policy.decisions import Strategy, unlocked
from runner.policy.shop import Visit
from sim99 import Run
from sim99.backend import Simulator
from sim99.engine import Context, View
from sim99.public import collection, glasses, snapshot
from sim99.resolve import raw_worlds


class Parameters(unittest.TestCase):
    def test_single_checkpoint(self):
        self.assertEqual(weights.file_hash(weights.CHECKPOINT), weights.DIGEST)
        self.assertEqual(len(weights.manifest()["tables"]), 39)
        net = weights.network()
        self.assertEqual(net["target"], "survive_through_9")
        self.assertEqual(net["fields"], list(merchant.FIELDS))
        self.assertEqual(len(net["models"]), 4)
        self.assertEqual(len(list(weights.CHECKPOINT.parent.glob("*.pgst"))), 1)

    def test_judge_and_reference_replay(self):
        first = evaluate(158000001, through=1)
        draw = first.ledger[0]
        self.assertEqual((draw["outcome"], draw["earned"], draw["left"]), ("draw", 23, 602))
        self.assertEqual(draw["held"], ((1, None),))
        self.assertEqual(first.ledger[1]["banked"], 23)
        self.assertEqual(first.ledger[1]["attempt"], 2)

    def test_forced_draw_precedes_first_table(self):
        offer = ((10, 2), (20, 10), (20, 10))
        v = View(Run(), 3, Context(11, 7, 15, 9, rules=(1,)), (2, 1), (), 442, 0, 11, offer, raw_worlds(offer))
        s = dict(snapshot(v), state_id="test", glasses=glasses(v))
        plan = Strategy().board(s, unlocked(collection(v)), v.worlds)
        self.assertTrue(plan.forced_draw)
        self.assertEqual(plan.steps[0], (2, (1, 2)))

    def test_quote_cushion(self):
        self.assertTrue(quote_guard.price(15, 36, 14, 1, 590, (1, 2), (2, 12), 210, 1, False).change)
        self.assertIsNone(quote_guard.price(15, 36, 14, 1, 589, (1, 2), (2, 12), 210, 1, False))
        self.assertFalse(quote_guard.price(16, 45, 9, 1, 210, (1,), (1,), 100, 3, True).change)

    def test_unknown_last_charge_is_never_bought(self):
        with self.assertRaises(ValueError):
            Visit().propose(dict(action_candidates=[dict(action="buy", target=4)]))

    def test_no_strategy_switches(self):
        args = parser().parse_args(["live", "--game-root", "example"])
        self.assertFalse(args.play or args.backup)
        self.assertNotIn("policy", vars(args))


class HandoffTests(unittest.TestCase):
    def test_closed_board_requires_exact_public_journal(self):
        sim = Simulator(1)
        menu = sim.battle_state()
        offer = menu["offered_drinks"]
        board = sim.battle_act("accept_offer", menu["state_id"])["after"]
        with TemporaryDirectory() as folder:
            path = Path(folder) / "handoff.json"
            first = Handoff(path)
            with self.assertRaises(ValueError):
                first.recover(board)
            first.ready(board, 0, offer, planner.deals(offer))
            second = Handoff(path)
            self.assertEqual(second.recover(board)[2], planner.deals(offer))
            with self.assertRaises(ValueError):
                second.recover(dict(board, state_id="other"))

    def test_no_duplicate_after_unacknowledged_change(self):
        menu = Simulator(5).battle_state()
        memory = Handoff()
        memory.pending(menu, "change_offer", 2)
        with self.assertRaises(ValueError):
            memory.recover(menu)
        self.assertEqual(memory.recover(dict(menu, state_id="new"))[0], 2)

    def test_mirror_and_multiple_draws(self):
        tr = InProcess(158000275)
        tr.sim = Simulator(158000275, through=9)
        result = asyncio.run(Series(Session(tr)).run())
        self.assertEqual((result["wins"], result["turns"]), (9, 52))
        rows = tr.sim.outcome.ledger
        self.assertEqual(sum(r["outcome"] == "draw" for r in rows), 2)
        self.assertEqual([r["n"] for r in rows if r.get("mirror")], [6])
        self.assertEqual(tr.sim.outcome.ledger, evaluate(158000275, through=9).ledger)

    def test_simultaneous_zero_limit_does_not_enter_mirror(self):
        tr = InProcess(158000605)
        result = asyncio.run(Series(Session(tr)).run())
        self.assertEqual((result["wins"], result["turns"], result["outcome"]), (8, 46, "stop"))
        self.assertEqual(tr.sim.outcome.ledger[-1]["reason"], "exhausted_limit")

    def test_resume_with_an_existing_victory(self):
        run = evaluate(158000000, through=1).run
        tr = InProcess(158000000)
        tr.sim = Simulator(158000000, start=run, through=3)
        outcome = asyncio.run(Series(Session(tr)).run())
        self.assertFalse(outcome["fresh"])
        self.assertEqual(outcome["wins"], 3)
        self.assertEqual(tr.sim.outcome.ledger, evaluate(158000000, through=3).ledger[1:])


class DriverTests(unittest.IsolatedAsyncioTestCase):
    async def test_preview_never_calls_an_action(self):
        tr = InProcess(158000093)
        real = tr.call
        async def inspect(tool, **params):
            if tool == "game_status":
                return dict(backend="game", actions_enabled=False, window_found=True,
                            glass_visibility="opened_only")
            self.assertNotIn(tool, ("battle_act", "challenge_act", "retry_act", "final_draw_next"))
            return await real(tool, **params)
        tr.call = inspect
        session = Session(tr, live=True)
        session.delay = AsyncMock()
        summary = await Series(session).run()
        self.assertEqual(summary["outcome"], "preview")
        self.assertEqual(summary["actions"], 0)
        self.assertEqual(tr.sim.revision, 0)

    async def test_do_not_replay_an_ambiguous_receipt(self):
        s = Simulator(11).battle_state()
        transport = AsyncMock()
        transport.call.side_effect = TimeoutError("unknown outcome")
        client = Session(transport)
        with self.assertRaises(TimeoutError):
            await client.act(s, "accept_offer")
        with self.assertRaises(ValueError):
            await client.act(s, "accept_offer")
        transport.call.assert_awaited_once()

    async def test_game_or_simulator_identity_is_mandatory(self):
        with self.assertRaisesRegex(ValueError, "后端"):
            await Session(InProcess(4), live=True, play=True).connect()

    async def test_no_candle_ends_the_attempt(self):
        tr = InProcess(158000093)
        result = await Series(Session(tr)).run()
        self.assertEqual((result["outcome"], result["turns"], result["wins"]), ("loss", 4, 0))
        self.assertTrue(result["fresh"])

    async def test_reported_shop_balance_change_blocks_buy(self):
        tr = InProcess(158000000)
        io = Session(tr)
        fighter = Battle(io)
        s = await io.read()
        await fighter.begin(s)
        while "outcome" not in s:
            if s.get("offered_drinks") or s.get("fam_offer"):
                s = await fighter.offer(s)
            elif s.get("discard"):
                s = await fighter.discard(s)
            else:
                s = await fighter.board(s)
        r = await io.read("challenge_state")
        await io.send("challenge_act", r, **r["action_candidates"][0])
        shop = Visit()
        r = await io.read("challenge_state")
        choice = shop.propose(r)
        self.assertNotEqual(choice["target"], 13)
        await io.send("challenge_act", r, **choice)
        quote = await io.read("challenge_state")
        with self.assertRaises(ValueError):
            shop.propose(dict(quote, coins=quote["coins"] - 1))
