"""Two local transports. Neither launches the game."""
import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
import sys
import tempfile

from runner import ROOT


class RequestError(RuntimeError):
    pass


class InProcess:
    def __init__(self, seed):
        from sim99.backend import Simulator
        self.sim = Simulator(seed)

    async def call(self, tool, **params):
        if tool == "game_status":
            return dict(self.sim.game_status(), backend=self.sim.backend, actions_enabled=True)
        return getattr(self.sim, tool)(**params)


class Stdio:
    def __init__(self, client):
        self.client = client

    async def call(self, tool, **params):
        async with asyncio.timeout(22):
            result = await self.client.call_tool(tool, params)
        if result.isError:
            msg = " ".join(getattr(c, "text", "") for c in result.content)
            raise RequestError(f"{tool} failed. {msg}")
        if not isinstance(result.structuredContent, dict):
            raise RequestError(f"{tool} returned no structured data")
        return result.structuredContent


@asynccontextmanager
async def connect(*, seed=None, root=None, play=False, stdio=False):
    if (seed is None) == (root is None):
        raise ValueError("Choose exactly one local backend")
    if root is None and not stdio:
        yield InProcess(seed)
        return
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    if root is None:
        args = ["sim99", "--seed", str(seed)]
    else:
        args = ["pgst_mcp", "--game-root", str(Path(root).resolve())]
        if play:
            args.append("--enable-actions")
    params = StdioServerParameters(command=sys.executable, cwd=ROOT,
                                 args=["-X", "utf8", "-B", "-m", *args])
    # Keep the server MCP diagnostics away from the player progress stream.
    with tempfile.TemporaryFile(mode="w+b") as diagnostics:
        try:
            async with stdio_client(params, errlog=diagnostics) as pipes, ClientSession(*pipes) as client:
                await client.initialize()
                yield Stdio(client)
        except Exception as exc:
            diagnostics.seek(max(0, diagnostics.seek(0, 2) - 1200))
            exc.add_note(diagnostics.read().decode("utf8", errors="replace"))
            raise
