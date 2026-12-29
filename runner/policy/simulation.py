"""Seeded public-information rollouts. No game or MCP access."""
from collections import Counter
from dataclasses import dataclass
from random import Random

from pgst_mcp.card_rules import DRINKS, DRAWABLE, SPECIAL, THRESHOLDS


@dataclass(frozen=True)
class Forecast:
    score: float
    wins: float
    losses: float
    samples: int
    horizon: int


class Simulation:
    """One shared set of future deals for all alternatives in a decision."""
    def __init__(self, s, catalog, samples=96, horizon=4, seed=42):
        self.a, self.b = s["player"]["alcohol"], s["bartender"]["alcohol"]
        self.limit, self.goal = s["player"]["limit"], s["bartender"]["limit"]
        self.hand = Counter(c["id"] for c in s["tricks"] if not c.get("face_down"))
        self.sealed = Counter(c["id"] for c in s["tricks"] if c.get("sealed") and not c.get("face_down"))
        self.rules = {r["id"] for r in s.get("bartender_tricks", [])}
        self.coin = s.get("coin_stop_supported", False)
        ctx = s["rule_context"]
        active = ctx.get("active_round", {})
        self.capacity = ctx.get("base_hand_limit", 7) + active.get("hand_limit_bonus", 0)
        self.offset = active.get("required_alcohol_offset", 0)
        self.margin = ctx["overkill_margin"]
        self.cards = {c["id"]: c for c in catalog["tricks"]}
        self.catalog_drinks = {d["id"]: d for d in catalog["drinks"]}
        if any(type(k) is not int or k not in DRINKS for k in self.catalog_drinks):
            raise ValueError("图鉴包含未识别的酒种")
        self.drinks = {d["id"]: d for d in self.catalog_drinks.values() if d["unlocked"]
                       and d["id"] in DRAWABLE and not d.get("draw_only_by_transform")}
        self.pool = {}
        for base in (10, 20):
            specials = [k for k in sorted(self.drinks) if k in SPECIAL and DRINKS[k][1] == DRINKS[base][1]]
            rate = ctx.get("special_rate_per_kind", 10)
            basic = max(ctx.get("base_drink_min_rate", 60), 100 - rate * len(specials))
            self.pool[base] = ([base] + specials, [basic] + [rate] * len(specials))
        patterns = [(p["strong"], p["weight"]) for p in ctx.get("deck_patterns", [])
                    if p["strong"] + p["weak"] == 3 and p["weight"] > 0]
        self.patterns = tuple(zip(*patterns)) if patterns else (range(4), (5, 45, 45, 5))
        self.horizon = horizon
        self.samples = samples
        rng = Random(seed + 1009 * s.get("turn", 0))
        self.trials = [(rng.random(), rng.getrandbits(48),
                        tuple(self.deal(rng) for _ in range(horizon))) for _ in range(samples)]

    def deal(self, rng):
        n = rng.choices(*self.patterns)[0]
        ids = [rng.choices(*self.pool[20 if j < n else 10])[0] for j in range(3)]
        rng.shuffle(ids)
        return tuple((k, DRINKS[k][1]) for k in ids)

    def level(self, k, a, fog=0):
        c = self.cards.get(k, {})
        if not c.get("unlocked", True):
            return 0
        thresholds = c.get("rank_thresholds") or [THRESHOLDS[k] + 12 * i for i in range(4)]
        return sum(a >= t + self.offset + fog for t in thresholds[:c.get("rank", 3) + 1])

    def draw_weights(self, drink):
        # Water, spirits and Astar can be present without being drawable.
        return self.catalog_drinks.get(drink, {}).get("additional_weights") or {"1": 70, "2": 20, "3": 10}

    def draw(self, hand, drinks, rng):
        for d in drinks:
            if d in SPECIAL:
                hand[SPECIAL[d][0]] += 1
            weights = self.draw_weights(d)
            w = [weights.get(str(k), 0) * self.cards.get(k, {}).get(
                "hand_count_draw_decay", 1 if k == 1 else .7)**hand[k] for k in (1, 2, 3)]
            if sum(w):
                hand[rng.choices((1, 2, 3), w)[0]] += 1
        for k in (3, 10, 7, 9, 2, 1, 6, 8, 5, 4):
            hand[k] -= min(hand[k], max(0, sum(hand.values()) - self.capacity))

    def play(self, a, b, hand, deal, rng, current=False):
        # Only use the unordered offer, plus legitimately sampled inspection results.
        room = self.limit - a
        fog = 20 if current and 9 in self.rules else 0
        check = self.level(1, a, fog) if hand[1] else 0
        known = 0
        if check and len(set(deal)) > 1:
            hand[1] -= 1
            known = 1 + (rng.random() < (0, 0, .3, .6, .9)[check])
        if known == 2 or len(set(deal[known:])) == 1:
            known = 3
        def value(pair):
            k, v = pair
            loot = (12 if k == 90 and hand[4] < 4 else 9 if k == 60 and not hand[5]
                    else 8 if k == 50 and hand[8] < 2 else 0)
            return loot + (v * .5 if a < 40 else -v) - 1000 * (v >= room)
        scores = [value(x) for x in deal[:known]]
        if known < 3:
            scores.append(sum(map(value, deal[known:])) / (3 - known))
        i = max(range(len(scores)), key=scores.__getitem__)
        k, own = deal[i]
        worst = own if i < known else max(v for _, v in deal[known:])
        rest = [v for j, (_, v) in enumerate(deal) if j != i]
        clock = self.level(5, a, fog) if hand[5] else 0
        boost = self.level(4, a, fog) if hand[4] else 0
        water = self.coin and hand[8] and self.level(8, a, fog)
        converted = water and worst >= 0 and (worst >= room or (room <= 10 and a >= 49))
        if converted:
            hand[8] -= 1
            k, own = 30, -3
        elif worst >= room and hand[6] and self.level(6, a, fog):
            hand[6] -= 1
            return a, b + rng.choice(rest)
        # Spend on known strong glasses, or use conversions to force a finish.
        seen = [j < known for j in range(3) if j != i]
        if water and self.goal - b <= 18 and clock and hand[8] >= 2:
            hand[8] -= 2
            rest = [9, 9]
            seen = [True, True]
        if boost:
            if (converted or i < known) and own < 0 and room - own < 9 and a + own * (boost + 1) >= 10:
                own *= boost + 1
                hand[4] -= 1
            for _ in range(hand[4]):
                gains = [min(99, v * (boost + 1)) - v if seen[j] and v >= 5 else 0
                         for j, v in enumerate(rest)]
                j = gains.index(max(gains))
                if gains[j] < 12 or (not clock and hand[4] < 3 and b + rest[j] + gains[j] < self.goal):
                    break
                rest[j] += gains[j]
                hand[4] -= 1
        # Decisions on unrevealed cups use a lower bound from the public set.
        lower = sum(rest) if i < known or all(seen) else sum(v for _, v in deal) - worst
        if clock and (lower >= self.goal - b or lower >= 40):
            hand[5] -= 1
            double = rng.random() < (0, .5, .7, .9, 1)[clock]
        else:
            double = False
        self.draw(hand, (k,), rng)
        enemy = b + (sum(min(99, v) for v in rest) if double else min(99, rng.choice(rest)))
        if current and 14 in self.rules and self.goal <= enemy < self.goal + self.margin:
            enemy = self.goal - 6
        return max(0, a + min(99, own)), enemy

    def forecast(self, paths=(), offer=None, halved=False):
        """Paths contain (probability, own delta, enemy delta, spent cards, drinks, wipe).
        A decision on the board includes this turn in the horizon.
        """
        total = wins = losses = 0
        for u, seed, deals in self.trials:
            rng = Random(seed)
            a, b, hand = self.a, self.b, self.hand.copy()
            start = 0
            if paths:
                for prob, own, other, spent, drinks, wipe in paths:
                    u -= prob
                    if u <= 0:
                        break
                a, b = max(0, a + own), max(0, b + other)
                hand.subtract(spent)
                self.draw(hand, drinks, rng)
                if wipe:
                    hand = Counter({1: min(self.capacity, wipe - 1)})
                start = 1
            elif halved:
                b //= 2
            turns = start
            for t in range(start, self.horizon):
                if a >= self.limit or b >= self.goal:
                    break
                deal = deals[t]
                if not t and offer:
                    row = list(offer)
                    rng.shuffle(row)
                    deal = tuple(row)
                elif not t and halved:
                    row = list(deal)
                    row[rng.randrange(3)] = (120, min(99, b))
                    deal = tuple(row)
                elif not t:
                    scale = 3 if 2 in self.rules else 2 if 1 in self.rules else 1
                    if 11 in self.rules:
                        deal = tuple(rng.choice(((30, -3), (40, 9))) for _ in range(3))
                    elif 8 in self.rules:
                        deal = tuple((rng.choices(*self.pool[20])[0], 5) for _ in range(3))
                    deal = tuple((k, v * scale) for k, v in deal)
                if not t:
                    hand.subtract(self.sealed)
                a, b = self.play(a, b, hand, deal, rng, current=not t)
                if not t:
                    hand.update(self.sealed)
                turns += 1
            if a >= self.limit:
                losses += 1
                total -= 280
            elif b >= self.goal:
                wins += 1
                total += 320 + 15 * (b >= self.goal + self.margin) + 5 * (self.horizon - turns)
            else:
                target = min(46, self.limit - 6)
                total += (b - self.b) + min(a, target) * .5 - 5 * max(0, a - target)
                total += 12 * min(hand[4], 4) + 14 * bool(hand[5]) + 9 * min(hand[8], 2) + 4 * bool(hand[1])
        n = self.samples
        return Forecast(total / n, wins / n, losses / n, n, self.horizon)
