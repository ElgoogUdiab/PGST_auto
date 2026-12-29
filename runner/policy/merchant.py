"""Rank *sets* of public early purchases. Only the existing budget can authorize an item.

No evaluator here receives the referee's seed. This file and saved model
inference use the standard library only. Unknown inventories fall back.
"""
from functools import lru_cache
from math import isfinite, tanh
from runner.weights import BUILD, network

from runner.policy.shopping import best_soul, shortlist
from sim99.data import require
from sim99.economy import ICE, LEVEL, ROUNDS, Run, SOUL, XP, shop_rows
from sim99.resolve import rank_at


DRINKS = (50, 60, 70, 80, 90, 100, 110)
SKILLS = (1, 2, 4, 5, 6, 8, 9)
FIELDS = ("round", "next_target", "level", "xp", "next_step", "lp", "spent", "limit",
        "permanent_limit", "next_gap", "hand", "start", "free", "discount", "income", "extra",
        "cash", "cash_050", "cash_100", "cash_150", "cash_250", "cash_380", "cash_550",
        "weak", "strong", "unique") + tuple(str(k) + str(i) for k, ids in
        (("pool", DRINKS), ("rank", SKILLS), ("active", SKILLS), ("boost", DRINKS)) for i in ids)


def priority_order(g, stock, remaining):
    """Cap the early shopping plan at the initial number of visits."""
    order = []
    left = list(stock)
    while left and remaining > 0:
        item = best_soul(shop_rows(g, left, remaining))
        if not item:
            break
        key = item["soul"]
        g = g.buy(key)
        left.remove(key)
        order.append(key)
        remaining -= 1
    return g, tuple(order)


def choices(g, stock, remaining):
    """Every legal subset, including doing nothing and retaining all cash.

    Re-price every step after a purchase. Keep an executable order for
    each set. The pre-existing sequential policy breaks equivalence ties.
    """
    require(not g.dead and 1 <= g.wins <= 8 and 0 <= remaining <= 4 and
            len(set(stock)) == len(stock) <= 3 and all(g.eligible(k) for k in stock),
            "unknown shop assessment")
    after, original = priority_order(g, stock, remaining)
    found = {tuple(sorted(original)): (original, after)}
    def walk(state, stock, order):
        found.setdefault(tuple(sorted(order)), (order, state))
        if len(order) >= remaining or not stock:
            return
        s = shop_rows(state, stock, remaining - len(order))
        for item in shortlist(s):
            k = item["soul"]
            walk(state.buy(k), tuple(x for x in stock if x != k), order + (k,))
    walk(g, tuple(stock), ())
    return tuple(found.values())


def features(g):
    """State after a hypothetical purchase, before seeing the next offer."""
    require(1 <= g.wins <= 8 and not g.dead, "not an early shop")
    gear = g.gear
    ranks = dict(gear.ranks)
    bonus = dict(gear.boosts)
    permanent = LEVEL[g.level - 1]["limit"] + sum(SOUL[k]["limit"] for k in g.owned)
    goal = ROUNDS[g.wins]["limit"]
    x = [g.wins / 8, goal / 34, g.level / 6, min(350, g.xp) / 240,
       (XP[g.level] - g.xp) / 75 if g.level < len(XP) else 0, g.lp / 2,
       (LEVEL[g.level - 1]["lp"] - g.lp) / 2, gear.limit / 50, permanent / 50, (gear.limit - goal) / 25,
       gear.capacity / 4, gear.start, gear.free / 4, gear.offset / 3, gear.income - 1, len(gear.bonus_draws),
       g.coins / 999]
    x.extend(min(1., g.coins / v) for v in (50, 100, 150, 250, 380, 550))
    x.extend((sum(i in gear.pool for i in DRINKS[:3]) / 3, sum(i in gear.pool for i in DRINKS[3:]) / 4,
              len(g.owned) / 20))
    x.extend(int(i in gear.pool) for i in DRINKS)
    x.extend((ranks.get(i, -1) + 1) / 4 for i in SKILLS)
    x.extend(rank_at(i, gear.limit - 1, gear.limit, ranks.get(i, -1), gear.offset) / 4 for i in SKILLS)
    x.extend(bonus.get(i, 1.) - 1 for i in DRINKS)
    require(len(x) == len(FIELDS) and all(isfinite(v) for v in x), "bad purchase features")
    return tuple(x)


def unpack(s):
    """Accept only a complete first shop view with reproducible public ownership."""
    g = Run(s["round"], s["xp"], s["coins"], s["lp"],
          frozenset(k for k, n in s["owned"].items() if n and k.startswith("SOULS_UNIQUE_")))
    if (not 1 <= g.wins <= 8 or g.level != s["level"] or not g.owned <= SOUL.keys()
            or g.lp > LEVEL[g.level - 1]["lp"] or g.lp < 0 or g.xp < 0 or not 0 <= g.coins <= 999
            or LEVEL[g.level - 1]["limit"] != s.get("base_limit") or len(g.owned) > 3 * g.wins
            or any(k in g.owned and not all(t in g.owned for t in SOUL[k]["need"]) for k in ICE)):
        return None
    spots = [v for v in s["spots"] if v["id"] != 13]
    if (len(spots) != 3 or len({item["soul"] for item in spots}) != 3
            or any(k not in SOUL or not g.eligible(k) or x["cost"] != SOUL[k]["cost"] or
                   x["used"] or x["bound"] or not x["ready"] or x.get("acquirable") is False or
                   x.get("accepts_input") is False or x.get("searchable") is False or x.get("instant")
                   for x in spots for k in [x["soul"]])):
        return None
    return g, tuple(x["soul"] for x in spots)


class Value:
    def __init__(self, data):
        require(data["build"] == BUILD and data["fields"] == list(FIELDS)
                and data["target"] == "survive_through_9", "incompatible purchase predictor")
        self.shift = data["shift"]
        self.scale = data["scale"]
        self.models = data["models"]
        require(len(self.shift) == len(self.scale) == len(FIELDS) and all(v > 0 for v in self.scale)
                and 1 <= len(self.models) <= 8, "malformed normalizer")
        for model in self.models:
            width = len(FIELDS)
            require(1 <= len(model) <= 4, "bad layer count")
            for w, b in model:
                require(len(w) == len(b) and 0 < len(b) <= 128 and all(len(row) == width for row in w),
                        "malformed value weights")
                require(all(isfinite(z) for row in [*w, b] for z in row), "non-finite parameter")
                width = len(b)
            require(width == 1, "not a scalar network")

    def predict(self, x):
        require(len(x) == len(FIELDS), "feature mismatch")
        norm = [max(-4., min(4., (v - a) / b)) for v, a, b in zip(x, self.shift, self.scale)]
        scores = []
        for model in self.models:
            h = norm
            for j, (w, b) in enumerate(model):
                out = [c + sum(x * y for x, y in zip(h, row)) for row, c in zip(w, b)]
                h = [tanh(z) for z in out] if j + 1 < len(model) else out
            scores.append(.5 + .5 * tanh(.5 * h[0]))
        return scores


@lru_cache(1)
def load_model():
    return Value(network())


def decide(g, stock, remaining, model):
    options = choices(g, stock, remaining)
    vals = [model.predict(features(next_g)) for items, next_g in options]
    baseline = vals[0]
    mean = lambda x: sum(x) / len(x)
    best = 0
    for i, (order, after) in enumerate(options[1:], 1):
        if mean(vals[i]) <= mean(vals[best]):
            continue
        best = i
    return options[best][0], dict(original=options[0][0], selected=options[best][0],
        initial=mean(baseline), predicted=mean(vals[best]), alternatives=len(vals))
