"""Finite chance branches shared by the public solver and independently sampled referee.

All cup indices inside this module start at zero. The referee alone receives
an actual permutation. The solver must average over a public distribution.
"""
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
from itertools import permutations
from .drink_math import adjusted, capped, halved, received, transferred

from .data import require
from .deck import mods
from .economy import CONST, DRINK, SKILL


ACTIVE=(1,2,4,5,6,8,9)
END=(0,2,5,6,9)


@lru_cache(2048)
def rank_at(k,a,limit,cap,offset):
    """Return one-based active rank. Owning four tiers and reaching MAX differ."""
    if k not in SKILL or cap<0:
        return 0
    data=SKILL[k]
    base=limit if data["relative"] else 0
    return sum(a>=max(0,base+t+offset) for t in data["thresholds"][:cap+1])


def active_ranks(gear,hand,a,limit,rules,sealed):
    caps=dict(gear.ranks)
    fog=mods()[9]["offset"] if 9 in rules else 0
    return {k:rank_at(k,a,limit,caps.get(k,0),gear.offset+fog)
            for j,k in enumerate(hand) if j not in sealed and k in ACTIVE}


def tax(rules):
    # Keep the referee's rule-data calculation independent of the client.
    return (mods()[19]["tax"]*(3 if 2 in rules else 2 if 1 in rules else 1)
            if 19 in rules else 0)


def delta(hand):
    return sum(-(k%100) if 101<=k<=104 else k%100 if 201<=k<=204 else 0 for k in hand)


def modifiers(hand):
    return tuple(k-200 if k>200 else 100-k for k in hand if 101<=k<=104 or 201<=k<=204)


def gain_factor(gear,rules):
    return gear.income*(3 if 2 in rules else 2 if 1 in rules else 1)


@dataclass(frozen=True,slots=True)
class Context:
    a:int
    b:int
    limit:int
    goal:int
    bonus:int=0
    rules:tuple=()
    protect17:bool=False
    effects:tuple=()
    gift_first:bool=False
    empty_notice:bool=False


@dataclass(frozen=True,slots=True)
class Result:
    mine:int
    enemy:int
    limit:int
    state:str
    positive:int
    enemy_cups:int
    overkill:bool=False


def finish(ctx,own,other,foe_count,penalty=False):
    a=max(0,ctx.a+own)
    b=max(0,ctx.b+other)
    limit=max(0,ctx.limit-(10 if penalty else 0))
    overkill=b>=ctx.goal+CONST["margin"]
    if 14 in ctx.rules and b>=ctx.goal and not overkill:
        b=max(0,ctx.goal-6)
    if a>=limit and b>=ctx.goal:
        outcome="draw"
    elif a>=limit:
        outcome="overloss" if a>=limit+CONST["margin"] else "loss"
    else:
        outcome="win" if b>=ctx.goal else "live"
    return Result(a,b,limit,outcome,max(0,own),foe_count,overkill and outcome=="win")


def resolve(ctx,row,mode,slots,lv,trigger,foe_slot):
    """One realized terminal action without any hidden-information search."""
    effects=ctx.effects or ((ctx.bonus,) if ctx.bonus else ())
    own=0 if mode==6 else sum(adjusted(*row[j],effects) for j in slots)
    if mode==2 and trigger:
        own=halved(own)
    two=mode==5 and trigger
    enemy=(sum(capped(v) for j,(_,v) in enumerate(row) if j not in slots)
           if two else capped(row[foe_slot][1]))
    # GiveDeltaAlcohol consumes the player's signed total and returns zero.
    # The transfer itself doesn't send a second drink notification.
    invert,reset=13 in ctx.rules,14 in ctx.rules
    if mode==9:
        enemy,notice=transferred(ctx.b,ctx.goal,enemy,own,invert,reset,first=ctx.gift_first)
        own=0
    else:
        notice=enemy=received(ctx.b,ctx.goal,enemy,invert,reset)
    penalty=17 in ctx.rules and ((mode!=6 or ctx.empty_notice) and own<=notice or
        ctx.protect17 and (mode!=0 or invert or reset or ctx.bonus!=0))
    return finish(ctx,own,enemy,2 if two else 1,penalty)


def trigger_chance(mode,lv):
    if mode not in (2,5):
        return 0.
    require(1<=lv<=4,"inactive skill")
    effect=SKILL[mode]["effects"][lv-1]
    return effect.get("half" if mode==2 else "clock",0)/100


@lru_cache(64)
def chance(mode,slots,lv):
    require(mode in END and len(slots)==len(set(slots))==1+(mode==2)
            and set(slots)<={0,1,2},"invalid final move")
    remaining=tuple(i for i in range(3) if i not in slots)
    p=trigger_chance(mode,lv)
    branches=[((1-p)/len(remaining),False,j) for j in remaining if p<1]
    if p:
        branches.append((p,True,remaining[0]))
    return tuple(branches)


def branches(ctx,worlds,mode,slots,lv=0):
    """Joint distribution of the two meters, draw, both losses and actual loot."""
    result=Counter()
    for row in worlds:
        drinks=() if mode in (6,9) else tuple(row[j][0] for j in slots)
        for p,hit,j in chance(mode,slots,lv):
            r=resolve(ctx,row,mode,slots,lv,hit,j)
            result[r,drinks]+=p/len(worlds)
    return result


def raw_worlds(offer):
    require(len(offer)==3 and all(k in DRINK and type(v) is int for k,v in offer),"invalid offer")
    return tuple(permutations(sorted(offer)))


def altered(row,skill,target,lv,*,outcome=None):
    if skill==1:
        return row
    if skill==4:
        k,v=row[target]
        changed=(k,v*SKILL[4]["effects"][lv-1]["multiply"])
    elif skill in (8,-8):
        k=outcome or (40 if skill==8 else 30)
        require(k in (30,40),"unexpected coin outcome")
        changed=(k,DRINK[k]["degree"])
    else:
        raise ValueError("unknown set-up skill")
    return row[:target]+(changed,)+row[target+1:]


def condition(worlds,visible,skill,target,lv):
    """Checks and blessings reveal identity. Conversion does not reveal the old cup."""
    out=[]
    for w in worlds:
        row=altered(w,skill,target,lv,outcome=visible[target][0] if abs(skill)==8 else None)
        if all(row[j]==v for j,v in visible.items()):
            out.append(row)
    require(out,"impossible public observation")
    return tuple(out)


def observations(worlds,opened,skill,target,lv):
    """Chance of each observable result, including the full extra-check distribution."""
    remaining=sorted(set(range(3))-set(opened)-{target})
    extra=SKILL[1]["effects"][lv-1]["extra_check"]/100 if remaining and skill==1 else 0
    sets=[((target,),1.-extra)]
    if extra:
        sets.extend(((target,j),extra/len(remaining)) for j in remaining)
    for reveal,p in sets:
        if not p:
            continue
        groups={}
        for w in worlds:
            row=altered(w,skill,target,lv)
            groups.setdefault(tuple(row[j] for j in reveal),[]).append(row)
        for rows in groups.values():
            yield p*len(rows)/len(worlds),tuple(rows),tuple(sorted(set(opened)|set(reveal)))
