"""Exercise the real MCP client against an isolated offline process."""
import sys
from types import SimpleNamespace
import unittest

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from pgst_mcp.api import make_server
from tests.test_api import ROOT, TOOLS


class MatchingTools(unittest.IsolatedAsyncioTestCase):
    async def test_schema_and_actions(self):
        opts = StdioServerParameters(command=sys.executable, cwd=ROOT,
                                     args=["-X","utf8","-B","-m","sim99","--seed","5"])
        expected = {x.name:x.inputSchema for x in await make_server(SimpleNamespace()).list_tools()}
        async with stdio_client(opts) as pipes, ClientSession(*pipes) as client:
            await client.initialize()
            schema = {x.name:x.inputSchema for x in (await client.list_tools()).tools}
            self.assertEqual(set(schema),TOOLS)
            self.assertEqual(schema,expected)

            async def call(name,**params):
                reply=await client.call_tool(name,params)
                self.assertFalse(reply.isError,reply.content)
                return reply.structuredContent

            status = await call("game_status")
            self.assertTrue(status["actions_enabled"] and status["after5"])
            self.assertEqual(status["backend"],"sim99")
            self.assertEqual((await call("card_collection"))["xp"],0)
            start = await call("battle_state")
            params = dict(state_id=start["state_id"],action="accept_offer",wait_ms=0)
            reply = await call("battle_act",**params)
            self.assertEqual(reply["after"],await call("battle_state"))
            self.assertTrue(all(g["drink"] is None for g in reply["after"]["glasses"]))
            self.assertTrue((await client.call_tool("battle_act",params)).isError)
            a = await call("battle_act",state_id=reply["after"]["state_id"],action="start_duel")
            b = await call("battle_act",state_id=a["after"]["state_id"],action="choose_glass",target=1)
            self.assertEqual(b["after"]["turn"],1)
