"""Ordered rule offers, random-pair compatibility and paid replacements."""
from collections import Counter
from functools import lru_cache
from itertools import product
from math import fsum,prod

from .data import require
from .deck import _eligible, _weight
from .economy import DATA


ATTEMPTS=32
DISCOUNT=70
# Each set represents one of the effect tags checked for an intersection.
# 1 and 2 share two tags. Half-Fam Astequila derives from ModifyDrinkDraw.
GROUPS=((3,4,5,6,8,11),(9,19),(1,2),(1,2),(12,18),(16,),(),(7,15))


def compatible(i,j):
    return i!=j and all(i not in g or j not in g for g in GROUPS)


def random_law(choices,b,goal):
    """Two independent weighted draws are both discarded on each failed try."""
    weights=[_weight(x,b,goal) for x in choices]
    denom=fsum(weights)**2
    items=[]
    for (a,wa),(z,wz) in product(zip(choices,weights),repeat=2):
        i,j=a["skills"][0],z["skills"][0]
        if compatible(i,j):
            items.append(((i,j),(a["cost"]+z["cost"])*DISCOUNT//100,wa*wz))
    ok=fsum(p for _,_,p in items)
    if not ok:
        return (),1.
    fail=max(0.,1.-ok/denom)**ATTEMPTS
    return tuple((ij,cost,w/ok) for ij,cost,w in items),fail


@lru_cache(8192)
def distribution(table,pool,b,goal,force=False):
    """Include offered order, original fee, forced pair and bounded fallback."""
    group=DATA["fam"][str(table)]
    require(0<=b<goal and type(force) is bool,"incorrect public rule context")
    choices=[x for x in group["single"] if _eligible(x["skills"][0],pool,b,goal)]
    available={x["skills"][0] for x in choices}
    fixed=[x for x in group["pair"] if x["skills"] and set(x["skills"])<=available]
    special=[x for x in group["pair"] if x["random"] and len(available)>=2]
    require(len(special)<=1 and all(len(x["skills"])==2 for x in fixed),"different pair table")
    def weight(x):
        return _weight(x,b,goal)*prod(DATA["hard_combo"].get(str(k),1.) for k in x["skills"])
    normal=fsum(_weight(x,b,goal) for x in choices)
    definite=fsum(weight(x) for x in fixed)
    random=fsum(_weight(x,b,goal) for x in special)
    total=definite+random
    require(normal>0,"no single proposal")
    chance=(1. if force else group["pair_chance"]*b/goal) if total else 0.
    pair_share=chance/total if total else 0.
    fixed_share=pair_share
    single_share=1.-chance
    law=()
    if random and chance:
        law,failed=random_law(choices,b,goal)
        fallback=pair_share*random*failed
        # A paid pair removes the exhausted entry, then reselects from the
        # remaining fixed pairs. Ordinary attempts can fall back to a single.
        if force and definite:
            fixed_share+=fallback/definite
        else:
            single_share+=fallback
        random*=1.-failed
    out=Counter()
    for x in choices:
        out[tuple(x["skills"]),x["cost"]]+=single_share*_weight(x,b,goal)/normal
    for x in fixed:
        out[tuple(x["skills"]),x["cost"]]+=fixed_share*weight(x)
    for ids,c,p in law:
        out[ids,c]+=pair_share*random*p
    require(abs(fsum(out.values())-1.)<1.e-10 and min(out.values())>=0,"proposal mass")
    return tuple((k,c,p) for (k,c),p in out.items() if p)
