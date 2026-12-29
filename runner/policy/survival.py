"""99-battle decisions using only the current public offer and cards."""
from collections import Counter
from copy import copy
from functools import lru_cache
from itertools import product
from math import prod

from runner.policy import planner
from pgst_mcp.card_rules import DRINKS, public_triple
from runner.policy.race import SeriesAgent
from runner.policy.tables import RaceTable


def restore_water(s, worlds, opened, base):
    """An optional first step only. Re-prove the plan after every public change.

    At high rank, two blessings make verified water -48 or -75. This can
    trade an offensive setup for enough room to reach a distant opponent.
    """
    if (base.win or base.forced_draw or base.bust or not worlds or
            s.get("game_level") != 5 or s.get("reverse_selection") or s.get("fam_offer")
            or s.get("event_scene") or s.get("coin_flip")):
        return base
    own, other = s["player"], s["bartender"]
    if (own["limit"] < 47 or not 46 <= own["alcohol"] < own["limit"]
            or other["limit"] - other["alcohol"] <= 99):
        return base
    rules = {r["id"] for r in s["bartender_tricks"]}
    if rules - {14, 15, 19} or any(c.get("face_down") or c.get("sealed") or
            (c.get("passive") or c.get("alcohol_delta")) and not
            (c["id"] == 201 and c.get("passive") and c.get("alcohol_delta") == 1)
            for c in s["tricks"]):
        return base
    bonus = sum(c.get("alcohol_delta", 0) for c in s["tricks"])
    if bonus > 1 or any(len(w) != 3 for w in worlds):
        return base
    can = planner.usable(s["tricks"], s.get("coin_stop_supported", False))
    known = {j: worlds[0][j][1] for j in opened if 0 <= j < 3 and
           all(row[j] == worlds[0][j] and row[j][0] == 30 and row[j][1] < 0 for row in worlds)}
    if known:
        index = min(known, key=lambda j: (known[j], j))
        value = known[index]
        # This is the only drink step returned by this rule. The choice must
        # already be safe on the actual public glass in every possible world.
        if value in (-48, -75) and max(0, own["alcohol"] + value + bonus) < own["limit"]:
            return planner.Plan(((0, (index,)),), 0, 0, 0, 0, "喝下已核验的强化水")
    else:
        if not can[8]:
            return base
        # A public posterior only. Equal unseen cups give the same total.
        index = min(range(3), key=lambda j: sum(row[j][1] for row in worlds))
        value = None
    ranks = {planner.level(c) for c in s["tricks"] if c["id"] == 4 and c.get("selectable", True)}
    if ranks not in ({3}, {4}):
        return base
    mult = 1 + next(iter(ranks))
    if value not in (None, -3, -3 * mult):
        return base
    copies = 1 if value == -3 * mult else 2
    if can[4] < copies or s["coins"] < planner.skill_tax(rules) * (copies + int(value is None)):
        return base
    if value is None:
        return planner.Plan(((-8, index),), 0, 0, 0, 0, "长局先变水，核验后再决定是否叠加")
    return planner.Plan(((4, index),), 0, 0, 0, 0, "长局强化已确认的水")


SUPPLY = {(10, 20, 50, 80): "supply4", (10, 20, 50, 80, 90): "supply5",
        (10, 20, 50, 70, 80): "kiss"}


@lru_cache(maxsize=3)
def supply_table(pool):
    table = RaceTable("supply/" + SUPPLY[pool])
    m = table.meta
    if (table.profile != "series99" or tuple(m.get("bottles", ())) != pool
            or (m["limit"], m["goal"], m["free"], m["paid"], m["power"]) != (60, 150, 1, 60, 2)):
        raise ValueError("酒池与连战估值表不匹配")
    return table


def discard(cards, room, count):
    """Retain a first break over a redundant double when capacity is tight."""
    order = planner.discard_order(cards, room)
    indices = [next(order) for _ in range(count)]
    if room > 16:
        return indices
    kept = Counter(c["id"] for j, c in enumerate(cards) if j not in indices)
    if kept[6] or kept[8] or kept[2] < 2:
        return indices
    for j, i in enumerate(indices):
        if cards[i]["id"] == 6:
            indices[j] = next(k for k, c in enumerate(cards) if k not in indices and c["id"] == 2)
            break
    return indices


def exposure(plan, s, worlds, opened):
    """Extra blessings committed to one opponent glass times its miss chance.

    A double forces the other glass, a successful clock consumes both, and
    boosts on our own water are excluded. Never infer an unopened position.
    """
    if (not plan.steps or plan.steps[0][0] != 4 or plan.bust or plan.win >= 1 - 1e-8
            or plan.forced_draw or not worlds):
        return 0.
    mode, mine = plan.steps[-1]
    if mode not in (0, 5, 6):
        return 0.
    target = plan.steps[0][1]
    if target in mine:
        return 0.
    n = plan.steps.count((4, target))
    if target in opened:
        values = {w[target] for w in worlds}
        if len(values) == 1:
            k, v = next(iter(values))
            if k in DRINKS and DRINKS[k][1] and v > DRINKS[k][1] > 0:
                n += 1
    if n < 2:
        return 0.
    chance = 0.
    if mode == 5:
        rank = max((planner.level(c) for c in s["tricks"] if c["id"] == 5 and not c.get("sealed")), default=0)
        chance = (0., .5, .7, .9, 1.)[rank]
    return (n - 1) * .5 * (1. - chance)


def redraws(sim):
    """Distribution of public triples only. Never use a future shuffle."""
    if 11 in sim.rules:
        # Same explicit, unconfirmed 50:50 water assumption as the MC model.
        return {tuple([30] * n + [40] * (3 - n)): w / 8 for n, w in enumerate((1, 3, 3, 1))}
    supply = {}
    for kind, (ids, weights) in sim.pool.items():
        total = sum(weights)
        supply[kind] = tuple((k, w / total) for k, w in zip(ids, weights) if w)
    out = Counter()
    counts, weights = sim.patterns
    for strong, mass in zip(counts, weights):
        for row in product(*([supply[20]] * strong + [supply[10]] * (3 - strong))):
            out[tuple(sorted(k for k, _ in row))] += mass * prod(p for _, p in row) / sum(weights)
    return out


class SurvivalAgent(SeriesAgent):
    """Keep the strict planner, changing only valuation and reroll preferences."""
    extra_bottles = frozenset((100, 110))
    inactive_cards = frozenset((7, 10))
    spare_kiss = True
    reuse_guard = True

    def table_for(self, sim):
        if not hasattr(sim, "_bar_table"):
            key = tuple(sorted(sim.drinks))
            sim._bar_table = supply_table(key) if key in SUPPLY and sim.limit <= 40 and sim.goal <= 100 else None
        if sim._bar_table is not None:
            return sim._bar_table
        return super().table_for(sim)

    def supports(self, s, sim):
        if super().supports(s, sim):
            return True
        # These effects only change the current public supply or selectable
        # cards. Keep the live flags, tax and terminal rules in the solver.
        if (not sim.rules.intersection((3, 6, 11, 12)) or sim.rules - {3, 4, 6, 11, 12, 14, 19}
                or not self.matches(sim) or self.table_for(sim).profile != "series99"
                or any(c.get("face_down") or c.get("passive") or c.get("alcohol_delta")
                       or (c.get("id") not in self.table_for(sim).cards and c.get("id") not in self.inactive_cards)
                       for c in s["tricks"])):
            return False
        if sim.sealed and 12 not in sim.rules:
            return False
        if 12 in sim.rules and len(planner.usable(s["tricks"], sim.coin)) > 1:
            return False
        gate = copy(sim)
        gate.rules = sim.rules & {14, 19}
        visible = dict(s, tricks=[c for c in s["tricks"] if not c.get("sealed")])
        if s.get("offered_drinks"):
            # Only remove verified event additions from the ordinary table's
            # distribution check. The search still gets the entire public offer.
            pairs = public_triple(s["offered_drinks"])
            ordinary = []
            for k, v in pairs:
                if k == 30 and sim.rules & {3, 11} and v == -3:
                    continue
                if k == 40 and sim.rules & {4, 11} and v == 9:
                    continue
                if 11 in sim.rules:
                    return False
                if k == 120 and 6 in sim.rules:
                    continue
                ordinary.append(dict(id=k, alcohol=v))
            visible["offered_drinks"] = ordinary
        return super().supports(visible, gate)

    def offer(self, s, sim, rolls):
        if not sim.rules.intersection((3, 6, 11, 12)):
            return super().offer(s, sim, rolls)
        # The lock and tax survive a reroll. Comparing against an unrestricted
        # continuation value here would incorrectly restore the sealed cards.
        plan = self.board(s, sim, planner.deals(s["offered_drinks"]))
        if plan.forced_draw or plan.win >= 1 - 1e-8:
            return None, None, 0.
        guard = planner.challenge_offer(s, rolls, None, proof=plan)
        if plan.bust:
            if (not sim.rules.intersection((3, 4, 6, 11)) and planner.change_price(s) and sim.limit - sim.a == 1
                    and sim.goal - sim.b > 5 and not set(planner.usable(s["tricks"])) - {1, 2}):
                raise ValueError("无安全选杯，受限酒池也没有水或可证必平的单杯")
            if not guard:
                raise ValueError("无安全选杯，暂停在酒单")
            return guard, None, 0.
        price = planner.change_price(s)
        if 11 not in sim.rules and sim.rules.intersection((3, 4, 6)):
            # We know this offer's actual degrees, not the probability that
            # a reroll contains water, spirits or another dynamic bottle.
            return guard, plan.forecast, 0.
        if (price is None or not 0 <= price <= 60 or rolls >= 7 or
                (price and (11 in sim.rules or s["coins"] - price < (150 if guard else 380)))):
            return None, plan.forecast, 0.
        # Water plus two spirits already gives the best possible opponent
        # single and a safe water if the location can be established.
        if 11 in sim.rules and sorted(d["id"] for d in s["offered_drinks"]) == [30, 40, 40]:
            return None, plan.forecast, 0.
        value = -price * self.table_for(sim).fee
        for ids, weight in redraws(sim).items():
            offer = [dict(id=k, alcohol=DRINKS[k][1]) for k in ids]
            nxt = dict(s, offered_drinks=offer, coins=s["coins"] - price)
            p = self.board(nxt, sim, planner.deals(offer))
            v = .6 if p.forced_draw else 0. if p.bust else 1. if p.win >= 1 - 1e-8 else p.forecast.score
            value += weight * v
        edge = plan.forecast.score - value
        return ("按当前梵诡及可用手牌换酒" if edge < -1e-6 else None), plan.forecast, edge
