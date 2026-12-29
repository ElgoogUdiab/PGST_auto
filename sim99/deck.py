"""Rule-conditioned, public offer and hand distributions for the challenge."""
from __future__ import annotations
from collections import Counter
from functools import lru_cache
from itertools import product
from math import prod

from .data import load, require
from .economy import CONST, DATA, DRINK, SKILL


@lru_cache(1)
def mods():
    return {int(k): v for k, v in load("modifiers").items()}


def mixed_weights(pool,kind,boosts=(),rules=()):
    """Native base weight and special weights have different scales."""
    extras=sorted(k for k in pool if DRINK[k]["special"] and not DRINK[k]["transform"]
                  and (DRINK[k]["degree"]>=5)==(kind==20))
    scale=prod(mods().get(i,{}).get("scale",1) for i in rules)
    minimum=0 if any(mods().get(i,{}).get("ignore") for i in rules) else CONST["floor"]
    base=max(minimum,100-CONST["per_kind"]*len(extras))
    # Add temporary ordinary drinks only after the base/special draw.
    ordinary={kind}
    for i in rules:
        for k in mods().get(i,{}).get("add",()):
            if not DRINK[k]["special"] and strength(k)==int(kind==20):
                ordinary.add(k)
    weights={key:base/len(ordinary) for key in sorted(ordinary)}
    bias=dict(boosts)
    for k in extras:
        weights[k]=CONST["strong" if kind==20 else "weak"]*scale*bias.get(k,1.)
    return weights


def strength(k):
    return int(DRINK[k]["degree"] is not None and DRINK[k]["degree"]>=5)


@lru_cache(4096)
def distribution(pool,kind,boosts=(),rules=()):
    """Distribution conditional on one requested strong or weak slot."""
    weights=mixed_weights(pool,kind,boosts,rules)
    total=sum(weights.values())
    dist=Counter({k:v/total for k,v in weights.items()})
    for rule in rules:
        for t in mods().get(rule,{}).get("transform",()):
            after=Counter()
            for k,p in dist.items():
                applies=(t["type"]==2 or t["type"]==0 and k==t["source"]
                         or t["type"]==1 and strength(k)==t["alcohol"])
                if t["unlocked"] and t["target"] not in pool:
                    applies=False
                q=t["rate"]/100 if applies else 0
                if q:
                    after[t["target"]]+=p*q
                if q<1:
                    after[k]+=p*(1-q)
            dist=after
    return tuple(sorted(dist.items()))


@lru_cache(1024)
def offers(pool,boosts=(),rules=()):
    """All multisets, with their probability *before* the hidden shuffle."""
    weak=distribution(pool,10,boosts,rules)
    strong=distribution(pool,20,boosts,rules)
    result=Counter()
    for pattern in DATA["patterns"]:
        n=3 if 8 in rules else pattern["strong"]
        for row in product(*([strong]*n+[weak]*(3-n))):
            result[tuple(sorted(k for k,p in row))]+=pattern["weight"]*.01*prod(p for k,p in row)
    require(abs(sum(result.values())-1)<1e-10,"offer distribution lost mass")
    return tuple(sorted(result.items()))


@lru_cache(1024)
def offer_cdf(pool,boosts,rules):
    from itertools import accumulate
    ids,mass=zip(*offers(pool,boosts,rules))
    return ids,tuple(accumulate(mass))


def materialize(ids,rules,b):
    factor=3 if 2 in rules else 2 if 1 in rules else 1
    return tuple((k,(b if k==120 else DRINK[k]["degree"])*factor) for k in ids)


def deal(gear,rules,b,rng):
    ids,mass=offer_cdf(gear.pool,gear.boosts,tuple(rules))
    return materialize(rng.choices(ids,cum_weights=mass)[0],rules,b)


def give(cards,k,rng):
    drink=DRINK[k]
    if drink["gift"]:
        cards.append(drink["gift"])
    weights=[drink["draws"].get(str(j),0)*SKILL[j]["decay"]**cards.count(j) for j in (1,2,3)]
    if sum(weights):
        cards.append(rng.choices((1,2,3),weights)[0])


def initial(gear,rng):
    cards=[]
    for _ in range(gear.start):
        give(cards,10,rng)
    for choices in gear.bonus_draws:
        ids,weights=zip(*choices)
        cards.append(rng.choices(ids,weights)[0])
    return tuple(cards)


def _eligible(k,pool,b,goal):
    d=DATA["fam_conditions"][str(k)]
    return (d["enabled"] and sum(DRINK[x]["special"] and not DRINK[x]["transform"] for x in pool)>=d["specials"]
            and all(x in pool for x in d["required"])
            and (k in DATA["hard_ignore"] or 100*b>=d["percent"]*goal))


def _weight(row,b,goal):
    scale=(1.,min(1.,b/goal),2. if 2*b>=goal else 1.)[row["scaling"]]
    return row["weight"]*scale




def replenish(hand, drinks, rng):
    """Both cups in one draw use the original counts. Gifts precede each basic card."""
    before = tuple(hand)
    for k in drinks:
        drink = DRINK[k]
        if drink["gift"]:
            hand.append(drink["gift"])
        weights = [drink["draws"].get(str(j),0)*SKILL[j]["decay"]**before.count(j)
                   for j in (1,2,3)]
        if sum(weights):
            hand.append(rng.choices((1,2,3),weights)[0])
