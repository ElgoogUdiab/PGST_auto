"""Probability mass for one simultaneous replenishment."""
from collections import Counter
from functools import lru_cache
from math import fsum
from .data import require
from .economy import SKILL


@lru_cache(256)
def weights(doubles,cold):
    require(all(type(k) is int and 0<=k<=12 for k in (doubles,cold)),"invalid basic counts")
    return (70.,20*SKILL[2]["decay"]**doubles,10*SKILL[3]["decay"]**cold)


@lru_cache(1024)
def distribution(counts,n):
    """Discrete mass of a single batch, conditional on the pre-draw hand."""
    require(n in (1,2) and len(counts)==3 and all(type(k) is int and k>=0 for k in counts),
            "invalid public draw state")
    w=weights(counts[1],counts[2])
    total=sum(w)
    law=Counter()
    for i,first in enumerate(w):
        one=tuple(int(i==k) for k in range(3))
        if n==1:
            law[one]=first/total
            continue
        for j,second in enumerate(w):
            out=tuple(x+int(j==k) for k,x in enumerate(one))
            law[out]+=first/total*(second/total)
    require(abs(fsum(law.values())-1.)<1.e-12,"incomplete draw law")
    return dict(law)
