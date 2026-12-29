"""Exercise stdio without opening a game or sending an input."""
import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from pgst_mcp.api import make_server
from pgst_mcp import challenge, bridge

ROOT = Path(__file__).resolve().parents[1]
TOOLS = {"game_status", "bridge_status", "battle_state", "battle_act", "card_collection",
         "challenge_state", "challenge_act", "retry_state", "retry_act", "final_draw_next"}


class ToolTests(unittest.IsolatedAsyncioTestCase):
    async def test_default_denies_mutations(self):
        backend = SimpleNamespace(battle_act=Mock(), challenge_act=Mock(), retry_act=Mock(),
                                  final_draw_next=Mock(), backend="test")
        server = make_server(backend)
        for name, args in (
                ("battle_act", dict(action="accept_offer")),
                ("challenge_act", dict(action="open")),
                ("retry_act", dict(action="open")),
                ("final_draw_next", dict(battle_id="b"))):
            with self.assertRaisesRegex(Exception, "Read-only"):
                await server.call_tool(name, dict(state_id="a", **args))
            getattr(backend, name).assert_not_called()

    @unittest.skipUnless(os.name == "nt", "Windows game entry point")
    async def test_windows_stdio_schema(self):
        params = StdioServerParameters(command=sys.executable, cwd=ROOT, args=[
            "-B", "-X", "utf8", "-m", "pgst_mcp", "--game-root", str(ROOT/"absent")])
        async with stdio_client(params) as (read, write), ClientSession(read, write) as client:
            await client.initialize()
            self.assertEqual({t.name for t in (await client.list_tools()).tools}, TOOLS)
            reply = await client.call_tool("battle_act", {"action":"accept_offer", "state_id":"old"})
            self.assertTrue(reply.isError)
            self.assertIn("Read-only", reply.content[0].text)


class ReceiptTests(unittest.TestCase):
    def test_all_eligible_spots_and_stool(self):
        base = dict(ready=True, acquirable=True, searchable=True, bound=False, instant=False,
                    accepts_input=True, cost=50, used=False)
        s = dict(round=4, exploring=True, won=True, waiting=False, busy=False, event=False,
                 coins=52, remaining=1, widget="", spots=[
                     dict(base, id=3), dict(base, id=4), dict(base, id=5, cost=53),
                     dict(base, id=6, instant=True), dict(base, id=7, used=True),
                     dict(base, id=8, acquirable=False), dict(id=13, ready=True)])
        self.assertEqual([x["target"] for x in challenge.candidates(s)], [3,4,13])
        self.assertEqual(challenge.candidates(dict(s, round=99)), [])
        self.assertEqual(challenge.candidates(dict(s, won=False)), [])

    def test_price_and_actor_binding(self):
        a = dict(id=4, bound=True, acquirable=True, soul="example", cost=50)
        pending = dict(a, coins=300, action="open")
        s = dict(round=8, exploring=True, won=True, buttons=[dict(name="NavButtonRight")],
                 spots=[a], coins=300, widget="WB_Choise_C",
                 labels=[dict(name="TextBox_Right", text="喝下"), dict(name="TextBox_Left", text="不喝"),
                         dict(name="TextBox_UseCoin_Right_01", text="50")])
        self.assertEqual(challenge.candidates(s, pending), [dict(action="buy", target=4)])
        for change in (dict(coins=301), dict(action="buy"), dict(id=7), dict(soul="other"), dict(cost=60)):
            self.assertFalse(challenge.candidates(s, dict(pending, **change)))
        s["labels"].append(dict(name="TextBox_UseCoin_Right_01", text="90"))
        self.assertFalse(challenge.candidates(s, pending))

    def test_cold_cannot_be_activated(self):
        state = dict(event_scene=False, active=True, state_id="a", controls=[dict(index=4, trick_id=3)])
        for action,target in (("activate_control",4), ("use_trick",3)):
            with self.assertRaises(ValueError):
                bridge.resolve(state,action,"a",target,None)
        state["discard"] = dict(required=1)
        self.assertEqual(bridge.resolve(state,"activate_control","a",4,None),4)
