"""Validate 99 challenge interactions. No shopping policy or actor handles in responses."""
import hashlib

from . import bridge

SPOTS={3:"留声机",4:"留声机箱",5:"书堆",6:"墙镜",7:"右画",8:"左画",9:"铠甲",
       10:"柜台架",11:"钱包",13:"高脚凳"}


def parse(packet):
    first,*lines=packet.split("\n")
    version,token=first.split("\t")
    if version != "v5":raise ValueError("需要 v6 Mod 的 v5 探索报文")
    s=dict(spots=[],buttons=[],labels=[])
    handles={}
    for line in lines:
        tag,*v=line.split("\t")
        if tag=="route":
            ui,widget,pawn,explore,won,left,event,rid,visible,waiting,text,current,coins,wins=v
            s.update(widget=widget,exploring=explore=="1",won=won=="1",remaining=int(left),
                     event=event=="1",request=int(rid),dialogue=text if visible=="1" else "",
                     waiting=visible=="1" and waiting=="1",busy=int(current)!=0,
                     coins=int(coins),wins=int(wins))
            handles["ui"]=int(ui)
            handles["current"]=int(current)
        elif tag=="spot":
            v,flags=v[:13],v[13:]
            if len(flags)!=5 or not set(flags)<={"0","1"}:
                raise ValueError("魂点校验信息不完整")
            checks=dict(zip(("interacted","acquirable","accepts_input","searchable","seen_fight"),
                            (b=="1" for b in flags)))
            spot,actor,key,cost,ready,bound,used,title,desc,spend,yes,no,instant=v
            spot=int(spot)
            if spot not in SPOTS or spot in handles:raise ValueError("未知或重复的探索点")
            handles[spot]=int(actor)
            s["spots"].append(dict(id=spot,location=SPOTS[spot],soul=key,cost=int(cost),
                ready=ready=="1",bound=bound=="1",used=used=="1",title=title,description=desc,
                spend=spend=="1",accept=yes,reject=no,instant=instant=="1",**checks))
        elif tag=="button":
            ptr,name,label=v
            index=len(s["buttons"])+1
            handles["b"+str(index)]=int(ptr)
            s["buttons"].append(dict(index=index,name=name,label=label))
        elif tag=="text":
            s["labels"].append(dict(name=v[0],text=v[1]))
        else:raise ValueError("未知探索数据")
    if "ui" not in handles:raise ValueError("缺少挑战状态")
    s["at_stool"]=handles.get(13)==handles["current"] and s["busy"]
    handles["token"]=int(token)
    return s,handles


def inspect(g):
    info=g.common()
    if info["game_level"]!=5 or info["map"]!="LV_Sandbox_MainGame":
        raise ValueError("仅支持 99 连战地图")
    packet=bridge.exchange("route_inspect",0,g.world,info["run_round"],0,0,g.gi,0)
    s,h=parse(packet)
    if s["coins"]!=info["coins"] or s["wins"]!=info["level_wins"]:
        raise ValueError("探索状态正在变化")
    soul=g.subsystem(g.gi+0x108,"BCS_SoulSubsystem")
    if not soul:raise ValueError("魂列表未就绪")
    s["owned"]={g.name(k):count for k,_,count in g.rows(soul+0x78,"<iii8x",True) if count>0}
    s.update(round=info["run_round"],lp=info["lp"],level=info["player_level"],
             xp=info.get("xp"),base_limit=info.get("alcohol_max"))
    s["state_id"]=hashlib.sha256(f"{g.pid}:{g.world}:{s['round']}:{packet}:{s['owned']}".encode()).hexdigest()[:24]
    return s,h


def candidates(s, pending=None):
    """Expose choices verified against the visible dialog and session receipt."""
    def one(action, target=0):
        return [dict(action=action, target=target)]

    if not 1 <= s["round"] < 99 or (s["exploring"] and not s["won"]):
        return []
    widget = s["widget"]
    if widget:
        buttons = s["buttons"]
        if widget == "WB_ChoiseSimple_C" and s["at_stool"] and s["exploring"]:
            free = [b for b in buttons if b["label"] == "挑战下一轮"]
            if len(free) == 1:
                return one("button", free[0]["index"])
        if widget in ("WB_SoulTrickResult_C", "WB_SoulResult_C", "WB_LevelUpOk_C"):
            ok = [b for b in buttons if b["name"] == "OkButton" and b["label"] == "OK"]
            if len(ok) == 1:
                return one("button", ok[0]["index"])
        if (widget == "WB_Choise_C" and pending and pending["action"] == "open"
                and pending["id"] != 13 and s["coins"] == pending["coins"]):
            item = next((x for x in s["spots"] if x["id"] == pending["id"] and x["bound"]), None)
            if not (item and item["soul"] == pending["soul"] and item["cost"] == pending["cost"]
                    and item["acquirable"] and 0 <= item["cost"] <= s["coins"]):
                return []
            for name, value in (("TextBox_UseCoin_Right_01", str(item["cost"])),
                                ("TextBox_Right", "喝下"), ("TextBox_Left", "不喝")):
                if [label["text"].strip() for label in s["labels"] if label["name"] == name] != [value]:
                    return []
            if sum(b["name"] == "NavButtonRight" for b in buttons) == 1:
                return one("buy", item["id"])
        return []
    if s["waiting"] and s["dialogue"]:
        return one("next")
    if not s["exploring"] or s["busy"] or s["event"] or pending:
        return []
    return [dict(action="open", target=x["id"]) for x in s["spots"]
            if x["ready"] and (x["id"] == 13 or (
                s["remaining"] > 0 and x["searchable"] and x["acquirable"]
                and x["accepts_input"] and not (x["used"] or x["instant"] or x["bound"])
                and 0 <= x["cost"] <= s["coins"]))]


class Route:
    def __init__(self):
        self.pending=None
        self.last=None
        self.key=None

    def read(self,g):
        s,h=inspect(g)
        key=(g.pid,g.world,s["round"])
        if self.key!=key:
            self.pending=self.last=None
            self.key=key
        p=self.pending
        if p and p["id"]!=13:
            received=s["owned"].get(p["soul"],0)>p["before"]
            if received and p["coins"]-s["coins"]==p["cost"]:
                s["verified"]=dict(soul=p["soul"],cost=p["cost"])
                self.pending=None
        s["pending"]=self.pending
        s["action_candidates"]=candidates(s, self.pending)
        return s,h

    def act(self,g,state_id,action,target):
        s,h=self.read(g)
        if state_id!=s["state_id"] or self.last==state_id:
            raise ValueError("局间状态已变化或重复")
        if dict(action=action, target=target) not in s["action_candidates"]:
            raise ValueError("非当前可执行操作")
        if action=="open":
            x=next(v for v in s["spots"] if v["id"]==target)
            self.pending=dict(action="open",id=target,soul=x["soul"],cost=x["cost"],
                              coins=s["coins"],before=s["owned"].get(x["soul"],0))
        if action=="buy":self.pending["action"]="buy"
        self.last=state_id
        real=h["b"+str(target)] if action=="button" else target
        result=bridge.exchange("route_"+action,real,g.world,s["round"],s["request"],
                               h["ui"],g.gi,h["token"])
        return dict(result=result,action=action,target=target)
