"""Use a Bellman continuation table to price public, provably safe plans."""
from collections import Counter, defaultdict
from dataclasses import dataclass
from functools import lru_cache
from math import isclose

from runner.policy import planner
from runner.policy.draws import after_turn
from pgst_mcp.card_rules import DRINKS
from runner.policy.tables import PROFILES, RaceTable


@lru_cache(maxsize=7)
def profile_table(name):
    table = RaceTable("standard" if name == "standard" else "regular/" + name)
    if table.profile != name:
        raise ValueError("酒池与估值表不符")
    return table


@dataclass(frozen=True)
class RaceEstimate:
    score: float
    stranded: float


class RaceAgent:
    extra_bottles = frozenset()
    inactive_cards = frozenset()
    reuse_guard = False

    def table_for(self, sim):
        key = (tuple(sorted(sim.drinks)), sim.capacity)
        for name, spec in PROFILES.items():
            if spec == key and name != "series99":
                return profile_table(name)
        return profile_table("standard")

    def supports(self, s, sim):
        if not self.matches(sim):
            return False
        table = self.table_for(sim)
        extra = table.profile != "standard"
        if not sim.rules <= ({4, 14, 15, 19} if extra else {14, 15, 19}) or sim.hand[201] > 1:
            return False
        normal = []
        for card in s["tricks"]:
            if card.get("face_down") or card.get("sealed"):
                return False
            if card["id"] == 201 and card.get("passive") and card.get("alcohol_delta") == 1:
                continue
            normal.append(card)
        if extra:
            if (s.get("game_level") != 5 or s.get("fam_offer") or s.get("reverse_selection")
                    or sim.offset not in (-3, 0) or not 15 <= sim.limit <= (150 if table.profile == "series99" else 30)):
                return False
            for c in normal:
                k = c["id"]
                inert = table.profile == "series99" and k in self.inactive_cards
                if (k not in table.cards and not inert) or c.get("passive") or c.get("alcohol_delta"):
                    return False
                level = sim.level(k, sim.a)
                if k == 9:
                    level = sum(sim.a >= sim.limit - 4 + i + sim.offset
                                for i in range(sim.cards.get(k, {}).get("rank", 0) + 1))
                if level != planner.level(c):
                    return False
            return all((d["id"] in table.pool or (d["id"] in self.extra_bottles and d["id"] in sim.drinks)
                        or (4 in sim.rules and d["id"] == 40))
                       and d["alcohol"] == DRINKS[d["id"]][1] for d in (s.get("offered_drinks") or ()))
        # Only the distribution check is on a filtered copy. All safety,
        # taxes and terminal branches use the actual unmodified state.
        return (s.get("game_level") == 5 and not s.get("reverse_selection") and not s.get("fam_offer")
                and 15 <= sim.limit <= 30 and 9 <= sim.goal <= 55 and 3 <= sim.capacity <= 5 and sim.offset in (-3, 0)
                and all(d["id"] in sim.drinks and d["alcohol"] == DRINKS[d["id"]][1]
                        for d in (s.get("offered_drinks") or ()))
                and all(not c.get("passive") and not c.get("alcohol_delta") and
                        c["id"] in table.cards and planner.level(c) == sim.level(c["id"], sim.a)
                        for c in normal))

    def matches(self, sim):
        table = self.table_for(sim)
        meta = table.meta
        if not (sim.capacity == table.capacity and sim.coin and sum(sim.hand.values()) <= table.capacity
                and set(sim.drinks) == set(table.pool) and 0 <= sim.b < sim.goal):
            return False
        return sim.limit - sim.a <= meta["limit"] and sim.goal - sim.b <= meta["goal"]

    def continuation(self, sim, gap, a, cards, coins, stage=0):
        table = self.table_for(sim)
        cards = tuple(k for k in cards if k != 201)
        gap = min(table.meta["goal"], gap)
        a = max(0, table.meta["limit"] - (sim.limit - a))
        return table.lookup(gap, a, cards, coins, stage)

    def board(self, s, sim, worlds, opened=(), preferred=()):
        # A board-local cache only. Include previous checks in spent cards
        # before pricing every contingent plan in the inspection subtree.
        cache = {}
        future_stage = 0

        def evaluate(plan, checks=0):
            if plan.bust or not plan.paths:
                raise ValueError("仅允许评估安全方案")
            dist = defaultdict(float)
            for p, own, foe, spent, ds, wipe in plan.paths:
                if (wipe and 9 not in spent) or sim.a + own >= sim.limit:
                    raise ValueError("不支持此结算分支")
                dist[own, foe, (1,) * checks + tuple(sorted(spent)), ds, wipe] += p
            if not isclose(sum(dist.values()), 1., abs_tol=1e-8):
                raise ValueError("结算概率不完整")
            total = stuck = 0.
            for key, weight in dist.items():
                if key not in cache:
                    own, foe, spent, ds, wipe = key
                    a = max(0, sim.a + own)
                    # Replanning after a visible coin conversion also considers
                    # alternatives that leave water to the opponent.
                    gap = sim.goal - max(0, sim.b + foe)
                    score = risk = 0.
                    if gap <= 0:
                        score = 1.
                    else:
                        cost = planner.skill_tax(sim.rules) * len(spent)
                        if cost > s["coins"]:
                            raise ValueError("诡计税超出余额")
                        if wipe:
                            checks_kept = min(sim.capacity, wipe - 1)
                            outcomes = [(1., Counter([1] * checks_kept), wipe - 1 - checks_kept)]
                        else:
                            outcomes = after_turn(sim, spent, ds, sim.limit - a, inactive=self.inactive_cards)
                        for p, hand, n in outcomes:
                            coins = s["coins"] - cost + 20 * (1 + n)
                            # The remaining passive's duration is uncertain. Price
                            # at most one extra degree for the next drink only.
                            future = min(sim.limit - 1, a + 1) if hand[201] and not hand[6] else a
                            score += p * self.continuation(sim, gap, future, hand.elements(), coins, future_stage)
                            if sim.limit - a == 1 and not (hand[6] or hand[8] or hand[9]):
                                risk += p
                    cache[key] = score, risk
                total += weight * cache[key][0]
                stuck += weight * cache[key][1]
            return RaceEstimate(total, stuck)

        def after_check(plan, checks):
            return evaluate(plan, checks).score

        return planner.solve(s, worlds, opened, simulation=sim, preferred=preferred,
                             evaluator=evaluate, after_check=after_check, all_safe=True, symmetric=True)

    def offer(self, s, sim, rolls):
        plan = self.board(s, sim, planner.deals(s["offered_drinks"]))
        if plan.win >= 1 - 1e-8 or plan.forced_draw:
            return None, None, 0.
        # Only an offline batch may reuse its identical public offer search.
        # Live calls always retain the independent original guard.
        guard = planner.challenge_offer(s, rolls, None,
                                        proof=plan if self.reuse_guard else None)
        if plan.bust:
            if not guard:
                raise ValueError("无安全选杯，暂停在酒单")
            if (self.table_for(sim).profile != "standard" and planner.change_price(s)
                    and sim.limit - sim.a == 1 and not sim.rules - {4, 14, 15, 19}
                    and not set(planner.usable(s["tricks"])) - {1, 2}
                    and sim.goal - sim.b > (9 if 4 in sim.rules else 5)):
                raise ValueError("无安全选杯，换酒池中也没有水或可证必平的单杯，暂停付费")
            return guard, None, 0.
        price = planner.change_price(s)
        emergency = guard == "留出下一杯的安全余量"
        if (price is None or not 0 <= price <= 60 or rolls >= 7
                or (price and s["coins"] - price < (150 if emergency else 380))):
            return None, plan.forecast, 0.
        table = self.table_for(sim)
        stage = sum(x <= price for x in table.prices)
        if table.profile != "standard":
            stage = min(rolls + 1, 2) if not price else len(table.prices)
        alternative = self.continuation(sim, sim.goal - sim.b, sim.a, sim.hand.elements(),
                                         s["coins"] - price, stage) - price * table.fee
        edge = plan.forecast.score - alternative
        if (table.profile != "standard" and not price and plan.forecast.stranded >= .5
                and edge < .025):
            return "免费换酒降低余量仅一点且无保命牌的风险", plan.forecast, edge
        reason = guard if emergency else "动态规划建议换酒"
        return (reason if edge < -1e-6 else None), plan.forecast, edge


@lru_cache(maxsize=2)
def mixed_table(advanced=False):
    table = RaceTable("late" if advanced else "series")
    if table.profile != "series99" or bool(table.meta.get("advanced")) != advanced:
        raise ValueError("连战表不匹配")
    return table


def high_pressure(limit, goal, greed_rank, clock_rank):
    # One cup is capped at 99. Only replace the ordinary model if the
    # opponent also has more than twice our capacity and high ranks are usable.
    return (goal > max(99, 2 * limit) and limit >= 47 and
            greed_rank >= 2 and clock_rank >= 2)


class SeriesAgent(RaceAgent):
    """Use the matching early table, then price continuation with a larger pool."""
    def table_for(self, sim):
        small = super().table_for(sim)
        if (sim.capacity == small.capacity and set(sim.drinks) == set(small.pool)
                and sim.limit <= 30 and sim.limit - sim.a <= small.meta["limit"]
                and sim.goal - sim.b <= small.meta["goal"]):
            return small
        use = high_pressure(sim.limit, sim.goal, sim.cards.get(4, {}).get("rank", 0),
                            sim.cards.get(5, {}).get("rank", 0))
        return mixed_table(use and 90 in sim.drinks)

    def matches(self, sim):
        table = self.table_for(sim)
        if table.profile != "series99":
            return super().matches(sim)
        return (2 <= sim.capacity <= 7 and sim.coin and sum(sim.hand.values()) <= sim.capacity
                and {10, 20} <= sim.drinks.keys() <= (set(table.pool) | self.extra_bottles)
                and 0 <= sim.a < sim.limit and 0 <= sim.b < sim.goal)

    def continuation(self, sim, gap, a, cards, coins, stage=0):
        table = self.table_for(sim)
        if table.profile != "series99":
            return super().continuation(sim, gap, a, cards, coins, stage)
        cards = tuple(k for k in cards if k != 201)
        room = sim.limit - a
        if len(cards) > table.capacity:
            order = planner.discard_order([dict(id=k) for k in cards], room, inactive=self.inactive_cards)
            drop = {next(order) for _ in range(len(cards) - table.capacity)}
            cards = tuple(k for j, k in enumerate(cards) if j not in drop)
        # Only the continuation table uses the non-playable slot. The live
        # hand, drink effects, discard order and legal skills stay unchanged.
        if self.inactive_cards:
            cards = tuple(3 if k in self.inactive_cards else k for k in cards)
        # A table is an approximation of future turns only. Never change the
        # actual rank caps, current hand, legal actions, or alcohol limits.
        factor = max(1., room / table.meta["limit"], gap / table.meta["goal"])
        projected = table.meta["limit"] - max(1, round(room / factor))
        remaining = max(1, round(gap / factor))
        value = table.lookup(remaining, projected, cards, coins, stage)
        return value * table.meta["discount"] if stage == 0 else value
