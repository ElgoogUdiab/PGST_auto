"""Drive a fresh or resumed 99 challenge using only the public stdio contract."""
from pgst_mcp import draw, retry
from sim99.data import require
from . import panels, receipts, resume
from runner.driver.battle import Battle
from runner.driver.session import Preview
from runner.policy.shop import Visit


class Series:
    def __init__(self, session, *, backup_dir=None):
        self.io = session
        self.backup_dir = backup_dir
        self.fighter = Battle(session)
        self.fresh = False
        self.saved = set()
        self.wins = 0

    def result(self, status, **extra):
        return dict(outcome=status, wins=self.wins, turns=self.fighter.turns,
                    fresh=self.fresh, actions=self.io.actions, **extra)

    async def run(self):
        io = self.io
        await io.connect()
        try:
            return await self._loop()
        except Preview as preview:
            return self.result("preview", request=preview.args[0])

    async def _loop(self):
        io = self.io
        first = await io.read()
        require(first.get("game_level") == 5 and 1 <= first.get("run_round", 0) <= 99,
                "请先在游戏内进入新的或已有的 99 连战")
        s = await io.wait(lambda x: panels.ready(x) and (panels.ready(x), x.get("state_id")),
                        after=first, label="连战起始状态")
        self.fresh = resume.fresh_start(s)
        self.wins = s["level_wins"]
        if panels.ready(s) == "intro":
            s = await self.intro(s)
            self.fresh = resume.fresh_start(s)
        if panels.ready(s) == "route":
            s = await self.travel(s["run_round"])
        while True:
            kind = panels.ready(s)
            if kind == "end":
                self.wins = s["terminal"]["wins"]
                require(self.fighter.turns == s["terminal"]["turns"] or not self.fresh,
                        "模拟回合数不匹配")
                return self.result(s["terminal"]["outcome"])
            require(kind in ("offer", "board", "discard"), "请从稳定的酒单、弃牌或可核验桌面接手")
            n = s["run_round"]
            require(n == self.wins + 1 and s["level_wins"] == n - 1, "连战胜数或场次不符")
            await self.fighter.begin(s)
            io.log("开战", round=n, xp=s["xp"], lp=s["lp"], coins=s["coins"], level=s["player_level"])
            if self.backup_dir and n not in self.saved:
                require(io.live and io.play, "只能为已授权实机挑战备份")
                from runner.driver.backup import backup
                backup(self.backup_dir, n)
                self.saved.add(n)
            while kind in ("offer", "board", "discard"):
                if kind == "offer":
                    s = await self.fighter.offer(s)
                elif kind == "board":
                    s = await self.fighter.board(s)
                else:
                    s = await self.fighter.discard(s)
                kind = panels.ready(s)
                if not kind:
                    s = await io.wait(lambda x: panels.ready(x) and x.get("state_id"), label="下一决策点")
                    kind = panels.ready(s)
                if kind != "end":
                    require(s["run_round"] == n, "未核对本场结算，场次已改变")
            if kind == "end":
                continue
            require(self.fighter.acted, "未见本场最终选杯")
            if kind == "route":
                s = await self.travel(n)
                continue
            require(kind == "result", "未确认胜负")
            if io.live:
                s = await self.settled_result(s)
            me, foe = s["player"], s["bartender"]
            io.log("结算", round=n, player=me["alcohol"], foe=foe["alcohol"], coins=s["coins"],
                   consumed=me.get("total_consumed"), lp=s["lp"])
            if me["busted"] and foe["busted"]:
                require(self.confirmed_draw(s), "双方爆量但结算不完整")
                s = await self.draw(s)
            elif me["busted"]:
                if not s["lp"]:
                    return self.result("overloss" if me["alcohol"] >= me["limit"] + 10 else "loss")
                s = await self.recover(s)
            else:
                require(foe["busted"], "未确认梵爆量")
                self.wins = n
                if n == 99:
                    return self.result("win")
                s = await self.travel(n)

    async def settled_result(self, s):
        """Allow either meter to finish first, including a late simultaneous bust."""
        io = self.io
        previous = receipts.stamp(s)
        since = io.now()
        deadline = since + 55
        while io.now() < deadline:
            await io.delay(.5)
            x = await io.read()
            if panels.ready(x) != "result":
                previous = None
                if x.get("mode") == "exploration" and s["player"]["busted"] and s.get("lp"):
                    return s
                continue
            require(receipts.identity(s) == receipts.identity(x), "结算场次改变")
            stamp = receipts.stamp(x)
            s = x
            if previous != stamp:
                previous, since = stamp, io.now()
                continue
            if draw.confirmed(s):
                return s
            if s["player"]["busted"]:
                if io.now() - since >= 2.5:
                    return s
            elif receipts.ready(s):
                r = await io.read("challenge_state")
                if receipts.victory(s, r):
                    return s
        raise TimeoutError("终杯与局间结算未达成一致")

    async def intro(self, s):
        io = self.io
        deadline = io.now() + 120
        while io.now() < deadline:
            if resume.entry(s) == "offer":
                return s
            if resume.intro(s):
                index = resume.tutorial(s)
                if index:
                    await io.act(s, "activate_control", index)
                    await io.delay(1)
                elif not s.get("ui"):
                    r = await io.read("challenge_state")
                    if (r.get("round") == 1 and not r.get("exploring") and r.get("waiting") and
                            r["action_candidates"] == [dict(action="next", target=0)]):
                        await io.send("challenge_act", r, action="next", target=0)
            await io.delay(.6)
            s = await io.read()
        raise TimeoutError("开场教学尚未进入第一份酒单")

    async def travel(self, n):
        """Handle only a verified victory or an already visible post-win shop."""
        io = self.io
        require(1 <= n < 99, "最后一战不进入商店")
        visit = Visit()
        deadline = io.now() + 95
        for _ in range(180):
            s = await io.read()
            if s.get("terminal") and not io.live:
                return s
            if resume.entry(s) == "offer":
                require(s["run_round"] == n + 1 and s["level_wins"] == n and not visit.pending,
                        "商店后胜数、购物凭据或下一战不符")
                self.wins = n
                return s
            if io.now() >= deadline:
                break
            if s.get("game_level") == 5 and s.get("run_round") == n:
                r = await io.read("challenge_state")
                require(r["round"] == n and r["wins"] in (n - 1, n)
                        and (not r["exploring"] or r["won"]), "局间胜负不明确")
                if r.get("verified"):
                    io.log("购魂", round=n, coins=r["coins"], **r["verified"])
                cmd = visit.propose(r)
                if cmd and ("challenge_act", r["state_id"]) not in io.pending:
                    await io.send("challenge_act", r, **cmd)
                    deadline = io.now() + 80
            await io.delay(.55)
        raise TimeoutError("未核实下一战或局间凭据")

    def confirmed_draw(self, s):
        # A simulated rule 17 draw may take the cap to zero. It cannot
        # authorize a live button or be reinterpreted as a unilateral loss.
        return draw.confirmed(s) or (not self.io.live and s.get("outcome") == "draw"
            and s["player"]["busted"] and s["bartender"]["busted"])

    async def draw(self, old):
        io = self.io
        n = old["run_round"]
        deadline = io.now() + 100
        for _ in range(160):
            s = await io.read()
            if s.get("terminal") and not io.live:
                return s
            if resume.entry(s) == "offer":
                require(s["run_round"] == n and s["level_wins"] == n - 1 and s["turn"] == 0
                        and s["lp"] == old["lp"] and not s.get("fam_offer")
                        and all(s[k]["alcohol"] == 0 for k in ("player", "bartender")),
                        "平局重赛初始状态不符")
                return s
            if io.now() >= deadline:
                break
            if self.confirmed_draw(s) and receipts.identity(s) == receipts.identity(old):
                r = await io.read("challenge_state")
                if n == 99 and draw.dialogue(s, r):
                    if ("final_draw_next", r["state_id"]) not in io.pending:
                        await io.send("final_draw_next", r, battle_id=s["state_id"])
                elif (n < 99 and r["round"] == n and r["wins"] == n - 1 and r["lp"] == s["lp"]
                        and r["coins"] == s["coins"] and not r["exploring"] and not r["buttons"]
                        and r["action_candidates"] == [dict(action="next", target=0)]
                        and ("challenge_act", r["state_id"]) not in io.pending):
                    await io.send("challenge_act", r, action="next", target=0)
            await io.delay(.5)
        raise TimeoutError("平局对白或重赛未核实")

    async def recover(self, s):
        io = self.io
        loss = retry.Loss.from_state(s, allow_over=True)
        deadline = io.now() + 155
        receipt = None
        last = None
        while io.now() < deadline:
            state = await io.read()
            if state.get("terminal"):
                return state
            if resume.entry(state) == "offer":
                panels.safe_start(loss, receipt, state)
                return state
            if receipt and receipt["left"]:
                require(io.live, "未收到重赛或结束状态")
                await io.delay(.6)
                continue
            require(state.get("game_level") == 5 and state.get("run_round") == loss.identity[1]
                    and state.get("level_wins") == loss.identity[2], "重赛场次改变")
            if state.get("active"):
                require(retry.Loss.from_state(state, allow_over=True) == loss, "单方败局结算改变")
            r = await io.read("retry_state")
            require(r["round"] == loss.identity[1] and r["wins"] == loss.identity[2]
                    and (not io.live or r["receipt"]["expected_xp"] == loss.consumed),
                    "蜡烛与经验凭据不符")
            cmd = r["action_candidates"]
            require(len(cmd) <= 1, "未知镜子选项")
            marker = (r["state_id"], str(cmd))
            if cmd and (not io.live or last == marker) and ("retry_act", r["state_id"]) not in io.pending:
                item = cmd[0]
                receipt = dict(r["receipt"])
                if item["action"] == "back":
                    require(receipt["paid"] or loss.coins < 10, "镜子购买未核验")
                    receipt["left"] = True
                await io.send("retry_act", r, **item)
            last = marker
            await io.delay(.45)
        raise TimeoutError("未确认蜡烛回程或超醉结局，未重发操作")
