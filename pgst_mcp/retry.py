"""Opt-in loss route. Does not select a cup or initiate any loss.

The in-process server must witness the original glass selection, the loss
and its receipt. The UI alone can never authorize visiting a mirror. A new
server cannot reconstruct a pending purchase from an old log.
"""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json

from . import bridge
from .challenge import parse as parse_common
from bisect import bisect_right
from itertools import accumulate

# Only the XP/LP progression needed for a witnessed loss receipt.
ICE = tuple(f"SOULS_UNIQUE_ICE{i:02}" for i in (1, 2, 3))
MIRROR_PRICE = 10
XP = tuple(accumulate((0,33,38,44,50,57,64,71,79,87,96,105,114,124,134,145,156,167,179,191)))
LP = (0,0,1,1,1,2,2,2,2) + (3,) * 11


def level_at(xp):
    require(xp >= 0, "负经验")
    return bisect_right(XP, xp)


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def stamp(s):
    return tuple(s.get(k) for k in ("game_level", "run_round", "level_wins", "lp", "turn", "match_instance"))


def ordinary(s):
    return retryable(s,allow_over=False)


def retryable(s,*,allow_over):
    me, foe = s.get("player") or {}, s.get("bartender") or {}
    game, n, wins, candles, turn, instance = stamp(s)
    return bool(game == 5 and type(n) is int and 1 <= n <= 99 and wins == n-1
                and type(candles) is int and 0 < candles <= 3 and type(turn) is int
                and turn >= 0 and instance and s.get("active") and s.get("mode") == "battle"
                and s.get("inspection") == "ok" and s.get("state_id") and not s.get("coin_flip")
                and me.get("busted") is True and foe.get("busted") is False
                and all(type(actor.get(k)) is int for actor in (me, foe) for k in ("alcohol", "limit"))
                and 0 < me["limit"] <= me["alcohol"]
                and (me["alcohol"] < me["limit"]+10 or allow_over is True)
                and 0 <= foe["alcohol"] < foe["limit"])


def parse(packet):
    header, *rows = packet.split("\n")
    protocol, token = header.split("\t")
    require(protocol == "v6" and token.isdigit(), "败局重赛需要支持镜子的 v6 Mod")
    public, extra, actors = [], {}, {}
    for line in rows:
        kind, *v = line.split("\t")
        if kind == "mirror":
            addr, key, cost, ready, bound, can = v
            require(kind not in extra and int(addr)>0 and key in ICE and int(cost)==10
                    and {ready, bound, can} <= {"0", "1"}, "镜子商品或价格不符")
            actors[12] = int(addr)
            extra[kind] = dict(soul=key, cost=10, ready=ready=="1", bound=bound=="1",
                               available=can=="1")
        elif kind == "back":
            addr, free = v
            require(kind not in extra and int(addr)>0 and free in ("0","1"), "返回门不明确")
            actors[15] = int(addr)
            extra[kind] = free == "1"
        else:
            require(kind in ("route", "button", "text"), "败局中出现其他探索点")
            public.append(line)
    require(len(set(actors.values()))==len(actors)
            and sum(line.startswith("route\t") for line in public)==1, "局间身份冲突")
    status, handles = parse_common("v5\t"+token+"\n"+"\n".join(public))
    return dict(status, **extra), handles | actors


@dataclass(frozen=True)
class Loss:
    identity: tuple
    coins: int
    xp: int
    consumed: int
    level: int
    own: int
    limit: int
    foe: int
    goal: int

    @classmethod
    def from_state(cls, s, *, allow_over=False):
        require(retryable(s,allow_over=allow_over), "没有已授权且可重试的败局")
        me, foe = s["player"], s["bartender"]
        xp, total, lv = s.get("xp"), me.get("total_consumed"), s.get("player_level")
        require(type(xp) is type(total) is type(lv) is int and total >= xp >= 0
                and level_at(xp) == lv and s["lp"] <= LP[lv-1]
                and type(s.get("coins")) is int and 0 <= s["coins"] <= 999,
                "败局经验或资源不完整")
        return cls(stamp(s), s["coins"], xp, total, lv, me["alcohol"], me["limit"],
                   foe["alcohol"], foe["limit"])

    def growth_ok(self, r):
        lv = level_at(self.consumed)
        old, new = LP[self.level-1], LP[lv-1]
        candles = min(new, self.identity[3]-1+max(0, new-old))
        return (r.get("lp"),r.get("xp"),r.get("level")) == (candles,self.consumed,lv)


def ice_count(owned):
    """Only the consecutive prefix ICE01, ICE02, ICE03 is valid."""
    flags = [owned.get(k,0) for k in ICE]
    require(all(type(n) is int and n in (0,1) for n in flags) and flags==sorted(flags,reverse=True),
            "镜子魂前置关系错误")
    return sum(flags)


def ok_button(r):
    buttons = r.get("buttons",())
    require(len(buttons)==1 and buttons[0]["name"]=="OkButton" and buttons[0]["label"]=="OK",
            "无法确认唯一的结果按钮")
    return buttons[0]["index"]


def decision(action="wait", target=0):
    return dict(action=action, target=target)


class Recovery:
    """A single authorized purchase and a free return in one process.

    In addition to the bridge's one-shot token, remember each request
    *before* dispatch. No timeout permits a second press.
    """
    def __init__(self, loss):
        self.loss = loss
        self.before = None
        self.soul = None
        self.opened = self.sent = self.paid = self.left = False
        self.actions = set()

    def decide(self, r):
        n = self.loss.identity[1]
        require(r["round"]==n and r["wins"]==n-1 and r["state_id"], "重赛场次或胜场改变")
        if r["exploring"]:
            require(r["won"] is False, "不是败局探索")
        if self.left and not r["exploring"]:
            return decision()
        if self.before is None:
            count = ice_count(r["owned"])
            require(count<3 and r["coins"]==self.loss.coins, "进镜子前余额或已购数量不符")
            self.before, self.soul = count, ICE[count]
        count = ice_count(r["owned"])
        cost = MIRROR_PRICE
        if self.sent:
            require(count in (self.before,self.before+1)
                    and r["coins"] in (self.loss.coins,self.loss.coins-cost), "镜子账目不符")
            received = count==self.before+1 and r["coins"]==self.loss.coins-cost
            require(received or not self.paid, "镜子收据回退")
            self.paid = received
        else:
            require(count == self.before and r["coins"]==self.loss.coins, "购买前资源变动")
        widget = r.get("widget")
        if widget == "WB_LevelUpOk_C" and not self.opened and not self.left:
            return decision("button", ok_button(r))
        if not widget and r.get("waiting") and r.get("dialogue") and not r.get("buttons"):
            return decision("next")
        if not r["exploring"] or self.left:
            return decision()
        if not self.loss.growth_ok(r):
            return decision()
        x = r.get("mirror")
        if widget:
            if widget=="WB_Choise_C" and self.opened and not self.sent:
                require(x and x["soul"]==self.soul and x["bound"] and x["available"]
                        and x["cost"]==cost<=r["coins"], "没有绑定同一面镜子的商品")
                for field, value in (("TextBox_UseCoin_Right_01",str(cost)),
                                     ("TextBox_Right","喝下"),("TextBox_Left","不喝")):
                    require([a["text"].strip() for a in r["labels"] if a["name"]==field]==[value],
                            "未核实购买标签或价格")
                require(sum(c["name"]=="NavButtonRight" for c in r["buttons"])==1,
                        "缺少购买按钮")
                return decision("buy",12)
            if widget in ("WB_SoulResult_C","WB_SoulTrickResult_C") and self.sent:
                return decision("button",ok_button(r))
            return decision()
        if r["waiting"] or r["busy"] or r["event"] or r["buttons"]:
            return decision()
        if self.paid or self.loss.coins < cost:
            return decision("back",15) if r.get("back") else decision()
        if not self.opened and x and x["ready"] and x["available"] and not x["bound"]:
            require(x["soul"]==self.soul and x["cost"]==cost, "镜子魂或价格改变")
            return decision("open",12)
        return decision()

    def remember(self, r, action, target):
        require(action in ("open","buy","back","next","button")
                and self.decide(r)==decision(action,target), "不是已核实的重赛操作")
        key = (action,r["request"] if action=="next" else r["widget"] if action=="button" else target)
        require(key not in self.actions and len(self.actions)<32, "重赛操作已发送")
        self.actions.add(key)
        if action=="open":
            self.opened=True
        elif action=="buy":
            self.sent=True
        elif action=="back":
            self.left=True

    def summary(self):
        return dict(opened=self.opened, sent=self.sent, paid=self.paid, left=self.left,
                    soul=self.soul, cost=10 if self.paid else 0, expected_xp=self.loss.consumed)


class Server:
    """Session-local gate for the separate, opt-in v6 transport."""
    def __init__(self,*,allow_over=False):
        self.allow_over=allow_over is True
        self.reset()

    def reset(self):
        self.identity = self.context = self.loss = self.recovery = None

    def sent(self, g, s, action):
        self.reset()
        if action == "choose_glass" and s.get("game_level")==5 and s.get("match_instance") and s.get("lp",0)>0:
            self.identity = stamp(s)
            self.context = (g.pid,g.world,g.gi)

    def observe(self, g, s):
        if self.identity is None:
            return
        if self.context != (g.pid,g.world,g.gi):
            self.reset()
            return
        if not s.get("active"):
            return
        if stamp(s) != self.identity or (s.get("bartender") or {}).get("busted"):
            self.reset()
            return
        if self.recovery and self.recovery.left:
            return
        if (s.get("player") or {}).get("busted"):
            try:
                loss = Loss.from_state(s,allow_over=self.allow_over)
            except (TypeError, KeyError, ValueError):
                self.reset()
                return
            if self.recovery and loss!=self.loss:
                self.reset()
                return
            self.loss = loss

    def read(self, g):
        info = g.common()
        require(self.loss and self.context==(g.pid,g.world,g.gi)
                and info.get("map")=="LV_Sandbox_MainGame" and info.get("game_level")==5
                and info["run_round"]==self.identity[1] and info["level_wins"]==self.identity[2],
                "未见本进程选杯后的同一场已授权败局")
        packet = bridge.exchange("retry_inspect",0,g.world,info["run_round"],0,0,g.gi,0)
        r,h = parse(packet)
        require(r["coins"]==info["coins"] and r["wins"]==info["level_wins"], "重赛状态变化")
        soul = g.subsystem(g.gi+0x108, "BCS_SoulSubsystem")
        require(soul, "镜子魂列表未就绪")
        owned = {g.name(k):qty for k,_,qty in g.rows(soul+0x78,"<iii8x",True) if qty>0}
        r.update(owned={k:owned[k] for k in ICE if k in owned}, level=info["player_level"],
                 xp=info["xp"], lp=info["lp"], round=info["run_round"])
        digest = json.dumps([self.context,self.identity,packet,r["owned"],r["level"],r["xp"],r["lp"]],
                            sort_keys=True)
        r["state_id"] = sha256(digest.encode()).hexdigest()[:24]
        if self.recovery is None:
            self.recovery = Recovery(self.loss)
        step = self.recovery.decide(r)
        r["action_candidates"] = [] if step["action"] == "wait" else [step]
        r["receipt"] = self.recovery.summary()
        return r,h

    def act(self, g, state_id, action, target):
        r,h = self.read(g)
        require(r["state_id"]==state_id and decision(action,target) in r["action_candidates"], "重赛界面已变化")
        real = h["b"+str(target)] if action=="button" else target
        self.recovery.remember(r,action,target)
        result = bridge.exchange("retry_"+action,real,g.world,r["round"],r["request"],
                                 h["ui"],g.gi,h["token"])
        return dict(result=result, action=action, target=target)
