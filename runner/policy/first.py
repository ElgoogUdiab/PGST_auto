"""First battle Bellman model. Runtime uses the standard library only.

The only drinks before the first shop are 10/20 plus the rule transforms.
For this particular fight there are no passives, gifts or sealed cards.
The player has rank-one check, double and an intentionally inactive cold
card. We can therefore sum both hidden permutations and future hand draws.
"""
from bisect import bisect_right
from collections import Counter
from functools import lru_cache
from itertools import combinations_with_replacement


from runner.policy.planner import discard_order
from runner.weights import BUILD, read_array
from sim99.data import require
from sim99.deck import offers, materialize
from sim99.partner_rules import distribution as proposals
from sim99.economy import (
    CONST, DRINK, SKILL, Run, advance_gauge, deck_income, offer_cost,
    victory_income
)
from sim99.resolve import Context, active_ranks, raw_worlds
from runner.policy.tactics import search


POOL = (10, 20)
HANDS = tuple(h for n in range(3) for h in combinations_with_replacement((1, 2, 3), n))
INDEX = {h: i for i, h in enumerate(HANDS)}
START = Run().gear
PROPOSALS = proposals(1, POOL, 0, 9)
OPTIONS = ((),) + tuple(r for r, _, p in PROPOSALS)
RULE_ROLLS = 4
RESERVE = 150
REGULAR = 1
GOAL = 9
LIMIT = 15
PREFS = dict(retry=.998, poor=.025, short=.004, xp=.00002)


def eligible(v):
    return (v.run.wins == 0 and v.run.level == 1 and v.run.lp == 0 and not v.run.dead
            and v.gear == START and 0 <= v.ctx.a < LIMIT and 0 <= v.ctx.b < GOAL
            and v.ctx.limit == LIMIT and v.ctx.goal == GOAL and not v.ctx.bonus
            and not v.sealed and v.ctx.rules in OPTIONS and tuple(sorted(v.hand)) in INDEX
            and (0 <= v.gauge < 3 and (not v.ctx.rules or v.gauge == 0)
                 or v.gauge == 3 and not v.ctx.rules))


@lru_cache(None)
def draws(remaining, n):
    """Exactly marginalize the next one/two draws, including duplicate decay."""
    require(n in (1, 2), "unrecognized first-fight drink count")
    result = Counter()
    def visit(cards, count, p):
        if count:
            weights = {j: DRINK[10]["draws"][str(j)] * SKILL[j]["decay"]**cards.count(j)
                     for j in (1, 2, 3)}
            for k, w in weights.items():
                visit(cards + (k,), count - 1, p * w / sum(weights.values()))
            return
        drop = max(0, len(cards) - START.capacity)
        if drop:
            order = discard_order([dict(id=k) for k in cards], LIMIT)
            deleted = {next(order) for _ in range(drop)}
            cards = tuple(k for j, k in enumerate(cards) if j not in deleted)
        result[INDEX[tuple(sorted(cards))], drop * CONST["discard"]] += p
    visit(remaining, n, 1.)
    return tuple((h, refund, p) for (h, refund), p in result.items())


@lru_cache(None)
def menus(rules):
    factor = 2 if rules == (1,) else 1
    return tuple((row, deck_income(row, factor), p) for ids, p in offers(POOL, (), rules)
                 for row in (materialize(ids, rules, 0),))


def prize(coins, mine, prefs=PREFS):
    # A small, bounded terminal adjustment for the following shop. The
    # transition probabilities are independent of this continuation utility.
    if "market" in prefs:
        estimate = prefs["market"]
        x = estimate["wallet"]
        j = min(len(x) - 2, max(0, bisect_right(x, coins) - 1))
        w = max(0., min(1., (coins - x[j]) / (x[j + 1] - x[j])))
        values = estimate["utility"][min(2, mine // 5)]
        return ((1. - w) * values[j] + w * values[j + 1] + prefs["xp"] * mine
                - .0001 * max(0, x[0] - coins))
    return (1. - prefs["poor"] * max(0, 210 - coins) / 210 - prefs["short"] * max(0, 380 - coins) / 380
            + prefs["xp"] * mine)


def can_pay(coins, price):
    return price == 0 or 0 < price <= 60 and coins - price >= RESERVE


class Table:
    """Exact wallet indexing for step=1. Check sizes before scoring any move."""
    def __init__(self):
        meta, data = read_array("first")
        self.meta = meta
        self.size = meta["bins"]
        self.step = 1000 // self.size
        self.prefs = meta["preferences"]
        require(meta["build"] == BUILD and meta["version"] == 2 and
                self.size * self.step == 1000 and len(data) == 4 * LIMIT * GOAL * len(HANDS) * self.size
                and meta["hands"] == list(map(list, HANDS)), "incompatible first-battle model")
        self.data = data

    def at(self, g, a, b, h, coins):
        ix = ((g * LIMIT + a) * GOAL + b) * len(HANDS) + h
        return self.data[ix * self.size + min(999, coins) // self.step]

    def begin(self, coins=300):
        return self.at(0, 0, 0, 0, coins)

    def choose(self, ctx, hand, gauge, coins, worlds, opened=()):
        before = 3 if ctx.rules else gauge
        after = advance_gauge(before, ctx.rules, 1)
        ranks = active_ranks(START, hand, ctx.a, LIMIT, ctx.rules, ())
        def continuation(q, r, cards, drinks, left, spent):
            if r.state == "win":
                income = victory_income(r.mine, r.enemy, GOAL, 2 if q.rules == (1,) else 1)
                return prize(min(999, left + income), r.mine, self.prefs)
            if r.state == "draw":
                reward = (victory_income(r.mine, r.enemy, GOAL, 2 if q.rules == (1,) else 1)
                        if self.prefs.get("draw_reward") else 0)
                h = INDEX[tuple(sorted(cards))] if self.prefs.get("keep_hand") else 0
                return self.prefs["retry"] * self.at(0, 0, 0, h, min(999, left + reward))
            if r.state != "live":
                return 0.
            return sum(p * self.at(after, r.mine, r.enemy, h, left + refund)
                       for h, refund, p in draws(tuple(sorted(cards)), len(drinks)))
        return search(ctx, worlds, opened, hand, ranks, coins, value=continuation)

    @lru_cache(10000)
    def fresh(self, a, b, rules, hand, gauge, coins):
        ctx = Context(a, b, LIMIT, GOAL, rules=rules)
        return tuple((self.choose(ctx, hand, gauge, min(999, coins + bonus), raw_worlds(row)).score, p)
                     for row, bonus, p in menus(rules))

    @lru_cache(24000)
    def quote(self, a, b, rules, hand, gauge, coins, rolls):
        price = offer_cost(1, rolls, REGULAR, rules)
        alt = self.quote(a, b, rules, hand, gauge, coins - price, rolls + 1) if can_pay(coins, price) else None
        return sum(p * (alt if prefer_change(s, alt) else s.value)
                   for s, p in self.fresh(a, b, rules, hand, gauge, coins))

    @lru_cache(20000)
    def proposal(self, a, b, hand, coins, changes):
        def best(rules, price):
            val = self.quote(a, b, rules, hand, 0, coins, 0)
            if changes >= RULE_ROLLS or price > coins:
                return val
            return max(val, self.proposal(a, b, hand, coins - price, changes + 1))
        return sum(p * best(r, cost) for r, cost, p in PROPOSALS)

    def change(self, v, rules, cost, changes):
        hand = tuple(sorted(v.hand))
        a, b = v.ctx.a, v.ctx.b
        return (changes < RULE_ROLLS and v.coins >= cost and
                self.proposal(a, b, hand, v.coins - cost, changes + 1) >
                self.quote(a, b, rules, hand, 0, v.coins, 0) + 1.e-7)

    def board(self, v):
        return self.choose(v.ctx, tuple(sorted(v.hand)), v.gauge, v.coins, v.worlds, v.opened)

    def offer(self, v):
        hand = tuple(sorted(v.hand))
        q = v.ctx
        after = min(999, v.coins + deck_income(v.offer, 2 if 1 in q.rules else 1))
        result = self.choose(q, hand, v.gauge, after, v.worlds)
        alt = None
        if can_pay(v.coins, v.price):
            alt = self.quote(q.a, q.b, q.rules, hand, v.gauge, v.coins - v.price, v.rolls + 1)
        return ("change" if prefer_change(result.score, alt) else "accept"), result


def prefer_change(score, alt):
    return alt is not None and not score.decided and (
        not score.safe or alt > score.value + 1.e-7)


@lru_cache(4)
def table():
    result = Table()
    require(result.prefs.get("draw_reward") and result.prefs.get("keep_hand")
            and result.prefs.get("market"), "missing first-fight options")
    return result
