"""One public move at a time. All sub-actions must return a phase-specific receipt."""
from pgst_mcp.card_rules import public_triple
from sim99.data import require

from . import panels, receipts, resume
from runner.policy import planner
from runner.policy.decisions import Strategy, proposal, unlocked


class Battle:
    def __init__(self, session):
        self.io = session
        self.strategy = Strategy()
        self.menu = None
        self.worlds = None
        self.catalog = None
        self.turns = 0
        self.acted = False

    async def begin(self, s):
        self.catalog = unlocked(await self.io.read("card_collection"))
        self.io.rolls, self.menu, self.worlds = self.io.memory.recover(s)
        self.io.pending.clear()
        self.acted = False

    def bookmark(self, s):
        if self.io.play and self.io.live:
            self.io.memory.ready(s, self.io.rolls, self.menu, self.worlds)

    async def offer(self, s):
        io = self.io
        rules = bool(s.get("fam_offer"))
        self.bookmark(s)
        mode = (proposal(s, self.catalog, io.rolls) if rules else
              self.strategy.offer(s, self.catalog, io.rolls))
        if mode == "change":
            start = io.now()
            result = await io.act(s, "change_offer")
            new = await io.wait(lambda x: receipts.changed_offer(s, x, io.now() - start),
                              after=result.get("after"), label="更换提案")
            io.rolls += 1
            # A verified free replacement can return the same combination.
            io.pending.discard(("battle_act", s["state_id"]))
            return new

        if not rules:
            io.memory.begin()
            self.menu = [dict(id=k, alcohol=d) for k, d in public_triple(s["offered_drinks"])]
            self.worlds = planner.deals(self.menu)
        reply = await io.act(s, "accept_offer")
        if rules:
            ids = sorted(i["id"] for i in s["fam_offer"]["rules"])
            def received(x):
                if (receipts.identity(x) == receipts.identity(s) and not x.get("fam_offer")
                        and x.get("offered_drinks") and x.get("coins") == s["coins"]
                        and sorted(r["id"] for r in x["bartender_tricks"]) == ids):
                    return receipts.menu_key(x)
            new = await io.wait(received, after=reply.get("after"), label="梵诡生效")
        else:
            new = await io.wait(lambda x: receipts.deal(s, x), after=reply.get("after"),
                              label="发牌和酒单入账")
        io.rolls = 0
        self.bookmark(new)
        return new

    async def discard(self, s):
        io = self.io
        self.bookmark(s)
        indices = self.strategy.discard(s, self.catalog)
        frame = s
        for count, i in enumerate(indices, 1):
            target = panels.control(frame, i, discard=True)
            reply = await io.act(frame, "activate_control", target)
            frame = await io.wait(lambda x: receipts.discard_step(s, x, count), after=reply.get("after"),
                                label="弃牌数量")
        removed = [s["tricks"][i]["id"] for i in indices]
        reply = await io.act(frame, "confirm_discard")
        return await io.wait(lambda x: receipts.discarded(s, x, removed), after=reply.get("after"),
                             label="弃牌后的手牌")

    async def board(self, s):
        io = self.io
        require(self.worlds, "缺少已核实的公开酒单")
        self.bookmark(s)
        plan = self.strategy.board(s, self.catalog, self.worlds)
        require(plan.steps, "未找到有效操作")
        k, target = plan.steps[0]
        require(k in (0, 1, 2, 4, 5, 6, 8, -8, 9), "不支持的技能")
        setup = k in (1, 4, 8, -8)
        indices = (target,) if setup else target
        require(isinstance(indices, tuple) and len(set(indices)) == len(indices) == 1 + int(k == 2)
                and all(i in range(3) for i in indices), "杯位无效")
        io.log("选择", round=s["run_round"], turn=s["turn"], skill=k, slots=[j + 1 for j in indices],
               win=plan.win, loss_or_draw=plan.bust, certain_draw=plan.forced_draw, reason=plan.reason)
        frame = s
        if k:
            fee = planner.skill_tax(r["id"] for r in s["bartender_tricks"])
            require(s["coins"] >= fee, "技能税超过余额")
            i = next((i for i, c in enumerate(s["tricks"]) if c["id"] == abs(k)
                    and planner.usable([c], s.get("coin_stop_supported", False))), None)
            require(i is not None, "技能当前不可用")
            reply = await io.act(s, "activate_control", panels.control(s, i))
            frame = await io.wait(lambda x: receipts.selected(s, x, abs(k)) and
                                panels.selectable(s, x, indices[0]) and
                                (x["coins"], x["state_id"]), after=reply.get("after"),
                                label="技能消耗和目标选择")
        elif resume.board_ready(s):
            reply = await io.act(s, "start_duel")
            frame = await io.wait(lambda x: panels.selectable(s, x, indices[0]) and x["state_id"],
                                after=reply.get("after"), label="开始选杯")
        else:
            require(resume.automatic_drink(s), "不是已核验的自动选杯")
        for j, i in enumerate(indices):
            if j:
                frame = await io.wait(lambda x: panels.selectable(s, x, i) and
                                    x["state_id"] != previous and x["state_id"],
                                    after=frame, label="双杯第二次选杯")
            previous = frame["state_id"]
            reply = await io.act(frame, "choose_glass", i + 1)
            frame = reply.get("after")
        if setup:
            receipt = None
            if abs(k) == 8:
                def spinning(x):
                    flip = x.get("coin_flip") or {}
                    if (receipts.identity(x) == receipts.identity(s) and flip.get("slot") == target + 1
                            and flip.get("mode") == "spinning"):
                        return x["state_id"]
                coin = await io.wait(spinning, after=frame, seconds=22, stable=1, label="硬币旋转")
                reply = await io.act(coin, "coin_spirit" if k == 8 else "coin_water")
                receipt = reply.get("coin_result")
                require(receipt and receipt.get("status") in ("verified", "mismatch"),
                        "停币结果不明，不重复停币")
                frame = reply.get("after")
            frame = await io.wait(lambda x: receipts.setup(s, x, self.worlds, k, target, receipt),
                                after=frame, seconds=30, label="翻杯和技能税")
            if abs(k) == 8 and not receipt["verified"]:
                k = 8 if receipt["actual_id"] == 40 else -8
                self.strategy.tempo.pending = None
                self.strategy.preferred = ()
            self.worlds = planner.observe(self.worlds, frame["glasses"], None if k == 1 else target, blessing=k == 4)
            io.memory.record(frame["glasses"], k, target)
            self.bookmark(frame)
            return frame

        self.acted = True
        self.turns += 1
        self.worlds = self.menu = None
        io.rolls = 0
        return await io.wait(lambda x: transition(s, x), after=frame, seconds=85, label="饮用结算")


def transition(before, after):
    phase = panels.ready(after)
    if phase == "end":
        return phase
    if phase in ("result", "route"):
        return phase, receipts.stamp(after)
    if (phase in ("discard", "offer") and after.get("match_instance") == before["match_instance"]
            and (after["turn"] > before["turn"] or phase == "discard")):
        return phase, after["state_id"]
