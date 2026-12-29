"""99-mode progression, money and soul transitions. No live game access."""
from __future__ import annotations

from bisect import bisect_right
from collections import Counter
from dataclasses import dataclass, replace
from functools import lru_cache
from itertools import accumulate
from math import floor
from random import Random

from .data import load, require


DATA=load()
CONST=DATA["constants"]
DRINK={int(k):v for k,v in DATA["drinks"].items()}
SKILL={int(k):v for k,v in DATA["skills"].items()}
SOUL=DATA["souls"]
LEVEL=DATA["levels"]
XP=tuple(accumulate(row["hard"] for row in LEVEL))
ROUNDS=DATA["rounds"]
ICE=tuple(f"SOULS_UNIQUE_ICE{i:02}" for i in (1,2,3))
UNIQUE=tuple(k for k,d in SOUL.items() if d["category"]==0 and not d["appear"])
COMMON=tuple(k for k,d in SOUL.items() if d["category"]==1 and not d["appear"])
PRICE=CONST["max_coins"]


def stage(n, lost=False):
    """The first fight at a newly reached internal level uses Fam table 4."""
    require(1<=n<=99,"invalid battle number")
    return 4 if not lost and n>1 and ROUNDS[n-1]["internal"]>ROUNDS[n-2]["internal"] else ROUNDS[n-1]["fam"]


def level_at(xp):
    require(xp>=0,"negative XP")
    return bisect_right(XP,xp)


def offer_cost(n,rolls,free,rules):
    """The first paid quote is one offer later on a Fam turn.

    'rolls' counts only already completed changes of the current drink offer.
    Changes of the preceding rule proposal are never billed as drink changes.
    """
    require(1<=n<=99 and rolls>=0 and free>=0,"invalid change counter")
    factor=3 if 2 in rules else 2 if 1 in rules else 1
    return max(0,rolls+1-free-int(bool(rules)))*ROUNDS[n-1]["price"]*factor


def advance_gauge(before,rules,enemy_cups):
    """One proposal consumes the threshold, not the overflow."""
    require(before>=0 and enemy_cups in (1,2),"invalid Fam progress")
    require((before>=CONST["gauge"])==bool(rules),"missing or premature rule")
    factor=3 if 2 in rules else 2 if 1 in rules else 1
    return before-CONST["gauge"]*int(bool(rules))+factor*enemy_cups


def deck_income(offer, factor=1):
    """CalcDrinkDeckBonus rewards matching displayed degrees, even across IDs."""
    require(len(offer)==3 and factor>=0,"invalid offer")
    equal=max(Counter(v for _,v in offer).values())
    base=sum(v+5*DRINK[k]["special"] for k,v in offer)
    return max(0,floor((base*(equal+1)//2)*factor))


def victory_income(mine,other,goal,factor=1):
    require(mine>=0 and other>=goal>0,"not a victory")
    excess=other-goal
    extra=CONST["bonus"]*excess if excess>=CONST["margin"] else 0
    return floor((2*(mine+other)+extra)*factor)


def searches(mine):
    """Exploration count derives from final alcohol."""
    require(isinstance(mine,int) and mine>=0,"bad final alcohol")
    return min(CONST["searches"],1+mine//CONST["denominator"])


@dataclass(frozen=True)
class Loadout:
    pool: tuple
    ranks: tuple
    limit: int
    capacity: int
    free: int
    offset: int
    income: float
    boosts: tuple
    bonus_draws: tuple
    start: int


@lru_cache(16384)
def loadout(level,owned,pending):
    row=LEVEL[level-1]
    pool={10,20}
    ranks={1:0,2:0,3:0}
    limit,capacity,free=row["limit"],row["hand"],1
    for k in owned:
        data=SOUL[k]
        pool.update(data["unlocks"])
        limit+=data["limit"]
        free+=data["free"]
        capacity+=data["hand"]
        for i in data["upgrades"]:
            ranks[i]=max(data["rank"],ranks.get(i,0))
    for k in pool:
        if DRINK[k]["gift"]:
            ranks.setdefault(DRINK[k]["gift"],0)
    income=1
    offset=0
    boosts={}
    bonus=[]
    for k in pending:
        d=SOUL[k]
        limit+=d["temporary_limit"]
        free+=d["temporary_free"]
        offset+=d["offset"]
        income*=d["income"]
        for idx,factor in d["boost"].items():
            boosts[int(idx)]=boosts.get(int(idx),1.)*factor
        bonus.extend([tuple((int(j),v) for j,v in d["candidates"].items())]*d["draws"])
    return Loadout(tuple(sorted(pool)),tuple(sorted(ranks.items())),min(limit,CONST["max_limit"]),
                   capacity,free,offset,income,tuple(sorted(boosts.items())),tuple(bonus),row["start"])


@dataclass(frozen=True)
class Run:
    wins:int=0
    xp:int=0
    coins:int=CONST["challenge"]
    lp:int=0
    owned:frozenset=frozenset()
    pending:tuple=()
    dead:bool=False
    retry:int=0
    banked:int=0
    penalty:int=0
    # None means a new starting hand. An empty tuple is a rematch
    # with no cards left. Preserve that distinction through settlement.
    held:tuple|None=None

    @property
    def level(self):
        return level_at(self.xp)

    @property
    def gear(self):
        base=loadout(self.level,self.owned,self.pending)
        return base if not self.penalty else replace(base,limit=max(0,base.limit-self.penalty))

    @property
    def complete(self):
        return self.wins==99

    def eligible(self,k):
        """Challenge ignores campaign-only level, tip and special-count gates."""
        d=SOUL[k]
        return ((d["category"]==1 or k not in self.owned) and
                all(key in self.owned for key in d["need"]) and not d["appear"]
                and d["category"] in (0,1) and d["weight"]>0)

    def buy(self,k):
        d=SOUL[k]
        require(not self.dead and not self.complete and self.eligible(k) and
                self.coins>=d["cost"],"invalid soul purchase")
        changes=dict(coins=self.coins-d["cost"])
        if d["category"]==0:
            changes["owned"]=self.owned|{k}
        else:
            changes["pending"]=self.pending+(k,)
        return replace(self,**changes)

    def settle(self,disposition,positive,coins,*,buy_ice=True,
               cap_loss=0,hand=None):
        """coins includes all battle income. A draw/defeat never advances a win."""
        require(not self.dead and not self.complete and positive>=0 and 0<=coins<=PRICE,"invalid ledger")
        require(disposition in ("win","draw","loss","fatal"),"invalid outcome")
        require(isinstance(cap_loss,int) and cap_loss>=0,"invalid limit reduction")
        draw=disposition=="draw"
        banked=self.banked+positive if draw else 0
        xp=self.xp+self.banked+positive-banked
        old=LEVEL[self.level-1]["lp"]
        new=LEVEL[level_at(xp)-1]["lp"]
        lp=self.lp
        owned=self.owned
        dead=disposition=="fatal" or (disposition=="loss" and lp==0)
        if disposition=="loss" and not dead:
            lp-=1
            key=next((k for k in ICE if k not in owned),None)
            if buy_ice and key and coins>=SOUL[key]["cost"]:
                coins-=SOUL[key]["cost"]
                owned=owned|{key}
        lp=0 if dead or ICE[-1] in owned else min(new,lp+max(0,new-old))
        return Run(self.wins+int(disposition=="win"),xp,coins,lp,owned,
                   self.pending if draw else (),dead,
                   0 if disposition=="win" else self.retry+1,banked,
                   self.penalty+cap_loss if draw else 0,
                   tuple(hand) if draw and hand is not None else None)


def weights_for_series(keys):
    """Pick a series with its largest eligible weight, then a uniform member."""
    groups={}
    for k in keys:
        groups.setdefault(SOUL[k]["series"] or k,[]).append(k)
    return [(members,max(SOUL[k]["weight"] for k in members)) for members in groups.values()]


def supply(run,rng:Random,count=3):
    """Shop choices without replacement. No knowledge of future assignments."""
    unique=[k for k in UNIQUE if run.eligible(k)]
    common=[k for k in COMMON if run.eligible(k)]
    choices=[]
    for _ in range(count):
        if not (unique or common):
            break
        if unique and (not common or rng.randrange(100)<80):
            groups,weights=zip(*weights_for_series(unique))
            k=rng.choice(rng.choices(groups,weights)[0])
            unique.remove(k)
        else:
            k=rng.choices(common,[SOUL[k]["weight"] for k in common])[0]
            common.remove(k)
        choices.append(k)
    return tuple(choices)


def shop_rows(run,choices,remaining=None):
    require(len(set(choices))==len(choices),"duplicate soul")
    return dict(owned={k:1 for k in sorted(run.owned)},round=run.wins,coins=run.coins,
                level=run.level,base_limit=LEVEL[run.level-1]["limit"],lp=run.lp,xp=run.xp,
                remaining=len(choices) if remaining is None else remaining,
                spots=[dict(id=i+3,soul=k,cost=SOUL[k]["cost"],used=False,bound=False,
                            ready=run.eligible(k)) for i,k in enumerate(choices)])
