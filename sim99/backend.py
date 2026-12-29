"""Synchronous v6 actions over the same incremental referee used for batch play."""
from collections import Counter
from copy import deepcopy
from uuid import uuid4

from pgst_mcp import challenge, draw
from . import public
from .data import require
from .economy import ICE, LEVEL, SOUL
from .engine import Move, campaign
from .resolve import tax


def option(action, target=None, **extra):
    return dict(action=action, **extra) if target is None else dict(action=action, target=target, **extra)


def validate(state, state_id, action, target, slot=None):
    require(state_id and state.get("state_id")==state_id, "Stale state")
    candidate = option(action, target)
    if slot is not None:
        candidate["slot"] = slot
    require(candidate in state["action_candidates"], "Action not available in this state")


def panel(s, item):
    s.update(widget="WB_Choise_C", busy=True, labels=[
        dict(name="TextBox_UseCoin_Right_01",text=str(item["cost"])),
        dict(name="TextBox_Right", text="喝下"), dict(name="TextBox_Left", text="不喝")],
        buttons=[dict(index=1, name="NavButtonRight", label="喝下")])


class Simulator:
    """All counters are session-local. There is no connection to a process or a save."""
    backend = "sim99"

    def __init__(self, seed, *, after5=True, start=None, through=99):
        self._engine = campaign(seed, through=through, start=start, after5=after5)
        self.q = next(self._engine)
        self.outcome = None
        self.after5 = after5
        self.identity = uuid4().hex
        self.revision = 0
        self._reset()

    def _reset(self):
        self.selected = []
        self.skill = None
        self.card = None
        self.pending = None
        self.verified = None

    @property
    def phase(self):
        return self.q.kind if self.outcome is None else "end"

    def _send(self, answer):
        try:
            self.q = self._engine.send(answer)
        except StopIteration as complete:
            self.outcome = complete.value
        self._reset()

    def _id(self, key):
        return f"{self.identity}-{self.revision}-{key}"

    def game_status(self):
        return dict(window_found=False, foreground=False, minimized=False, transport="offline",
                    glass_visibility="opened_only", input_simulation=False, after5=self.after5)

    def bridge_status(self):
        return dict(connected=True, message="sim99_v6", challenge_supported=True, candle_retry=True,
                    round_soul_checks=True, coin_stop_supported=True)

    def card_collection(self):
        return deepcopy(public.collection(self.q.view))

    def battle_state(self, previous_state_id=None, timeout_ms=0):
        # Polling is immediate. This backend has no asynchronous animation or input.
        v = self.q.view
        if self.phase == "end" and self.outcome.final:
            v = self.outcome.final
        s = public.snapshot(v)
        s.update(phase=self.phase, state_id=self._id("battle"),
                 match_instance=f"{self.identity}-{v.run.wins+1}")
        if self.phase == "end":
            end = self.outcome
            s.update(terminal=dict(outcome=end.status, wins=end.run.wins, turns=end.turns),
                     active=False, mode="end")
            return s
        if self.phase in ("shop", "mirror", "return"):
            s.update(active=False, mode="exploration", run_round=self._round())
        elif self.phase in ("offer", "rules"):
            public.quote(s, self.q)
        elif self.phase == "result":
            s["outcome"]=self.q.outcome
        elif self.phase in ("discard", "board"):
            self._board(s, v)
        return s

    def _board(self, s, v):
        actions = s["action_candidates"]
        discard = self.phase == "discard"
        if not discard:
            s["glasses"] = public.glasses(v)
        if self.skill is not None:
            if self.card is not None:
                s["tricks"].pop(self.card)
                s["coins"] -= tax(v.ctx.rules)
            if self.skill == 8 and self.selected:
                s["coin_flip"] = dict(mode="spinning", slot=self.selected[0]+1)
                actions.extend([option("coin_water"), option("coin_spirit")])
            else:
                s["selection"] = dict(kind="BCS_Glass")
                actions.extend(option("choose_glass", i+1) for i in range(3)
                               if i not in self.selected and not (self.skill==1 and i in v.opened))
            return
        s["ui"] = dict(widget=public.CARDS, focus=None)
        if discard:
            ready = len(self.selected)==self.q.count
            s["discard"] = dict(required=self.q.count, selected=len(self.selected), can_confirm=ready)
            if ready:
                actions.append(option("confirm_discard"))
        else:
            actions.append(option("start_duel"))
        for i,k in enumerate(v.hand):
            name = public.ROWS[len(v.hand)][i]
            s["controls"].append(dict(index=i+1, name=f"Card_{name}" if name else "Card",
                                      trick_id=k, label=s["tricks"][i]["name"], focused=False))
            legal = (i not in v.sealed and v.ranks.get(k,0) and v.coins>=tax(v.ctx.rules)
                     and (k!=1 or len(v.opened)<3))
            if (discard and i not in self.selected and not ready) or (not discard and legal):
                actions.append(option("activate_control", i+1))
                if not discard:
                    actions.append(option("use_trick", k, slot=i+1))

    def battle_act(self, action, state_id, target=None, slot=None, wait_ms=400):
        s = self.battle_state()
        if action == "use_trick" and slot is None:
            slots = [a["slot"] for a in s["action_candidates"]
                     if a["action"]==action and a["target"]==target]
            require(len(slots)==1, "Supply a unique card slot")
            slot = slots[0]
        validate(s,state_id,action,target,slot)
        reply = dict(callback=action)
        if action in ("accept_offer", "change_offer"):
            self._send("accept" if action=="accept_offer" else "change")
        elif action == "confirm_discard":
            self._send(tuple(self.selected))
        elif self.phase=="discard":
            self.selected.append(target-1)
        elif action == "start_duel":
            self.skill=0
        elif action in ("activate_control","use_trick"):
            self.card=(target if action=="activate_control" else slot)-1
            self.skill=self.q.view.hand[self.card]
        elif action=="choose_glass":
            self.selected.append(target-1)
            if self.skill in (1,4):
                self._send(Move(self.skill,target-1))
            elif self.skill!=8 and len(self.selected)==1+int(self.skill==2):
                self._send(Move(self.skill,tuple(self.selected)))
        else:
            key=30 if action=="coin_water" else 40
            index=self.selected[0]
            self._send(Move(-8 if key==30 else 8,index))
            visible=public.glasses(self.q.view)[index]
            actual=visible["drink"]["id"]
            require(actual==key,"coin outcome mismatch")
            reply["coin_result"]=dict(requested_id=key,actual_id=actual,slot=index+1,
                                      verified=True,status="verified")
        self.revision+=1
        reply["after"]=self.battle_state()
        return reply

    def _round(self):
        return self.q.view.run.wins + int(self.phase!="shop")

    def _visit(self, route):
        g=self.q.view.run
        exploring=self.phase!="result"
        owned=Counter(sorted(g.owned))
        owned.update(g.pending)
        return dict(state_id=self._id(route), round=self._round(), level=g.level, lp=g.lp,
                    xp=g.xp, coins=self.q.view.coins, wins=g.wins, owned=dict(owned),
                    base_limit=LEVEL[g.level-1]["limit"], exploring=exploring, won=False,
                    action_candidates=[], spots=[], remaining=0, request=self.revision, widget="",
                    waiting=not exploring, dialogue="" if exploring else "继续", labels=[], buttons=[],
                    busy=False, event=False, at_stool=False)

    def challenge_state(self):
        s=self._visit("shop")
        if self.phase=="result" and self.q.outcome in ("win","draw"):
            s["wins"]+=int(self.q.outcome=="win")
            s["final_draw_supported"]=self.q.outcome=="draw" and s["round"]==99
        elif self.phase=="shop":
            s.update(won=True, remaining=self.q.count, pending=deepcopy(self.pending))
            if self.verified:
                s["verified"]=dict(self.verified)
            for i,k in enumerate(self.q.stock,3):
                bound=bool(self.pending and self.pending["id"]==i)
                used=k in self.q.bought
                available=self.q.view.run.eligible(k)
                s["spots"].append(dict(id=i,soul=k,cost=SOUL[k]["cost"],location=challenge.SPOTS[i],
                    ready=not used and not self.pending and available,bound=bound,used=used,
                    interacted=used or bound,acquirable=available,searchable=True,accepts_input=True,
                    instant=False,seen_fight=True,spend=False))
            s["spots"].append(dict(id=13,soul="",cost=0,location=challenge.SPOTS[13],
                                   ready=not self.pending,bound=False,used=False))
            if self.pending:
                if self.pending["id"]==13:
                    s.update(widget="WB_ChoiseSimple_C", at_stool=True, busy=True,
                             buttons=[dict(index=1,name="Next",label="挑战下一轮")])
                else:
                    panel(s,self.pending)
        else:
            s.update(waiting=False,dialogue="")
            return s
        s["action_candidates"]=challenge.candidates(s,self.pending)
        return s

    def challenge_act(self, state_id, action, target=0):
        r=self.challenge_state()
        validate(r,state_id,action,target)
        if action=="open":
            x=next(x for x in r["spots"] if x["id"]==target)
            self.verified=None
            self.pending=dict(action="open",id=target,soul=x["soul"],cost=x["cost"],
                              coins=r["coins"],before=r["owned"].get(x["soul"],0))
        elif action=="buy":
            key,fee=self.pending["soul"],self.pending["cost"]
            self._send(key)
            self.verified=dict(soul=key,cost=fee)
        else:
            self._send(None)
        self.revision+=1
        return dict(result="ok",action=action,target=target)

    def retry_state(self):
        require(self.phase in ("mirror","return") or self.phase=="result"
                and self.q.outcome in ("loss","overloss"), "No witnessed retry")
        s=self._visit("retry")
        s["owned"]={k:n for k,n in s["owned"].items() if k in ICE}
        paid=bool(self.q.bought)
        cost=10 if paid else 0
        key=(self.q.bought or self.q.stock or (None,))[0]
        s["receipt"]=dict(opened=bool(self.pending or paid),sent=paid,paid=paid,left=False,
                          soul=key,cost=cost,expected_xp=s["xp"])
        if self.phase=="result":
            s["action_candidates"]=[option("next",0)]
        elif self.phase=="return":
            s.update(back=True, action_candidates=[option("back",15)])
        else:
            bound=bool(self.pending)
            s["mirror"]=dict(soul=key,cost=10,ready=not bound,bound=bound,available=True)
            if bound:
                panel(s,s["mirror"])
            s["action_candidates"]=[option("buy" if bound else "open",12)]
        return s

    def retry_act(self, state_id, action, target=0):
        validate(self.retry_state(),state_id,action,target)
        if action=="open":
            self.pending=dict(id=12)
        else:
            self._send(action=="buy")
        self.revision+=1
        return dict(result="ok",action=action,target=target)

    def final_draw_next(self, state_id, battle_id):
        r,s=self.challenge_state(),self.battle_state()
        require(state_id==r["state_id"] and battle_id==s["state_id"] and draw.dialogue(s,r),
                "No verified final draw")
        self._send(None)
        self.revision+=1
        return dict(action="next",target=0,result="dialogue_next")
