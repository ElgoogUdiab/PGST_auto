"""Receipt-driven client. Timeouts bound polling and never authorize another click."""
import asyncio
from time import monotonic

from sim99.data import require
from . import receipts
from runner.driver.resume import Handoff
from runner.driver.transport import RequestError


class Preview(Exception):
    """The read-only command stops before its first input."""


class Session:
    def __init__(self, transport, *, live=False, play=False, journal=None, log=None):
        self.transport = transport
        self.live = live
        self.play = play if live else True
        self.memory = Handoff(journal)
        self.log = log or (lambda *args, **kw: None)
        self.actions = 0
        self.paused = 0.
        self.last = {}
        self.pending = set()
        self.rolls = 0

    def now(self):
        return monotonic() - self.paused

    async def delay(self, seconds):
        if self.live:
            await asyncio.sleep(seconds)

    async def connect(self):
        status = await self.transport.call("game_status")
        require(status.get("backend") == ("game" if self.live else "sim99")
                and status.get("actions_enabled") == self.play
                and status.get("glass_visibility") == "opened_only", "后端或操作权限不符")
        if self.live:
            require(status.get("window_found"), "没有找到指定安装目录下的游戏窗口")
        connection = await self.transport.call("bridge_status")
        require(connection.get("connected") and connection.get("candle_retry")
                and connection.get("round_soul_checks"), "需要 v6 接口")
        await self.transport.call("card_collection")

    async def read(self, tool="battle_state"):
        # Only read calls are retryable. A write of unknown status is terminal.
        require(tool in ("battle_state", "challenge_state", "retry_state", "card_collection"),
                "unexpected read")
        for attempt in range(14):
            try:
                s = await self.transport.call(tool)
                break
            except RequestError as exc:
                if (not self.live or attempt == 13 or
                        not any(key in str(exc) for key in (
                            "Phase changed", "Map changed", "World not ready", "not ready",
                            "正在变化", "重赛状态变化", "未就绪", "route changed", "Cards changed"))):
                    raise
                await self.delay(.5)
        if tool == "card_collection":
            return s
        def paused(frame):
            return (frame.get("ui") or {}).get("widget") == "WB_GameMenu_C" or frame.get("widget") == "WB_GameMenu_C"
        if paused(s):
            require(self.live, "unexpected simulator pause")
            started = monotonic()
            previous = self.last.get(tool)
            check = receipts.frozen if tool == "battle_state" else receipts.route
            before = check(previous) if previous else None
            self.log("暂停", tool=tool)
            while paused(s):
                await asyncio.sleep(.7)
                s = await self.transport.call(tool)
            self.paused += monotonic() - started
            if before and check(s) and before != check(s):
                raise ValueError("暂停期间公开资源发生变化，请从稳定阶段重新接手")
        self.last[tool] = s
        return s

    async def wait(self, check, *, after=None, seconds=45, stable=2, label="状态"):
        """Consecutive equal receipts, not just equal timestamps or delays."""
        start = self.now()
        previous = None
        streak = 0
        while True:
            s = after if after is not None else await self.read()
            after = None
            key = check(s)
            if key:
                streak = streak + 1 if previous == key else 1
                if not self.live or streak >= stable:
                    self.last["battle_state"] = s
                    return s
            if not self.live or self.now() - start >= seconds:
                raise TimeoutError(f"{label}未核验，未重发操作")
            previous = key
            await self.delay(.32 if self.now() - start < 4 else .55)

    async def send(self, tool, s, **request):
        key = s["state_id"]
        label = request.get("action", tool)
        self.log("动作", tool=tool, round=s.get("run_round", s.get("round")), turn=s.get("turn"),
                 coins=s.get("coins"), **request)
        if not self.play:
            raise Preview(dict(tool=tool, **request))
        require(key and (tool, key) not in self.pending, "同一状态不重复操作")
        self.memory.check_pending(s)
        self.memory.pending(s, label, self.rolls + int(label == "change_offer"))
        self.pending.add((tool, key))
        self.actions += 1
        if tool == "battle_act":
            delay = {"activate_control": 280, "start_duel": 260, "accept_offer": 450,
                   "change_offer": 450, "confirm_discard": 400, "choose_glass": 500}
            request["wait_ms"] = delay.get(label, 400) if self.live else 0
        result = await self.transport.call(tool, state_id=key, **request)
        if tool == "battle_act":
            require(result.get("callback"), "游戏未回执")
        else:
            require(result.get("result") and result.get("action") == request.get("action", "next")
                    and result.get("target") == request.get("target", 0), "局间回执不匹配")
            await self.delay(1.1)
        return result

    async def act(self, s, action, target=None):
        cmd = dict(action=action)
        if target is not None:
            cmd["target"] = target
        require(cmd in s.get("action_candidates", ()), f"动作不可用 {action}")
        return await self.send("battle_act", s, **cmd)
