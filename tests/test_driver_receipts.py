"""Exercise live timing and receipt gates against synthetic, delayed v6 frames."""
import asyncio
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from runner.driver.series import Series
from runner.driver.session import Session
from runner.driver.transport import InProcess


class FinishedFixture(Exception):
    pass


class DelayedFrames(InProcess):
    """Simulate an old HUD snapshot after a callback and a settled result before XP."""
    def __init__(self):
        super().__init__(158000275)
        self.dispatched = set()
        self.old_frame = None
        self.duplicates = 0
        self.retries = []

    async def call(self, tool, **params):
        if tool == "game_status":
            return dict(backend="game", window_found=True, glass_visibility="opened_only",
                        actions_enabled=True)
        if tool == "card_collection" and self.sim.q.view.run.wins == 6:
            raise FinishedFixture
        if tool == "battle_state" and self.old_frame:
            last, self.old_frame = self.old_frame, None
            self.duplicates += 1
            return last
        if tool.endswith("_act") or tool == "final_draw_next":
            signature = (tool, params["state_id"])
            if signature in self.dispatched:
                raise AssertionError("replayed input")
            self.dispatched.add(signature)
        if tool == "retry_act":
            self.retries.append(params["action"])
        if tool == "battle_act":
            before = self.sim.battle_state()
            before["live"] = True
            reply = await super().call(tool, **params)
            # Both an incomplete acknowledgement and one stale read are possible.
            self.old_frame = deepcopy(before)
            return dict(reply, after=before)
        result = await super().call(tool, **params)
        if tool == "battle_state":
            result["live"] = True
        elif tool == "challenge_state" and self.sim.phase == "result" and self.sim.q.outcome == "win":
            result.update(won=True, wins=result["round"]-1)
        elif tool == "retry_state" and self.sim.phase == "result":
            result["receipt"]["expected_xp"] = self.sim.battle_state()["player"]["total_consumed"]
        return result


class FastClock(Session):
    elapsed = 0.

    def now(self):
        return self.elapsed

    async def delay(self, seconds):
        self.elapsed += seconds


class Receipts(unittest.TestCase):
    def test_tolerates_stale_frames_without_replay(self):
        fake = DelayedFrames()
        with TemporaryDirectory() as root:
            io = FastClock(fake, live=True, play=True, journal=Path(root)/"journal.json")
            with self.assertRaises(FinishedFixture):
                asyncio.run(Series(io).run())
        self.assertEqual(len(fake.dispatched), io.actions)
        self.assertGreater(fake.duplicates, 50)
        self.assertEqual(fake.retries, ["next", "open", "buy", "back"])
        self.assertEqual(fake.sim.q.view.run.wins, 6)
