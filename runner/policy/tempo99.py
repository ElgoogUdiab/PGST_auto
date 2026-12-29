"""Use only a verified prefix of a late attack and rescore each reveal."""
from collections import Counter
from itertools import combinations
from types import SimpleNamespace
from runner.policy.advice import validate
from runner.policy import planner
from pgst_mcp.card_rules import public_drink, public_triple, visible_glasses
from . import reserve
from sim99.economy import ROUNDS, level_at
from sim99.resolve import (ACTIVE, END, Context, altered, branches, delta,
                                       modifiers, raw_worlds)


def view(s, catalog, *, rolls=0, worlds=None, opened=()):
    """Do not infer ranks from owned items or the identity of a hidden glass."""
    n = s.get("run_round")
    level = s.get("player_level")
    xp = s.get("xp")
    gauge = s.get("fam_rule_gauge")
    if (s.get("game_level") != 5 or type(n) is not int or not 1 <= n <= 99 or
            s.get("level_wins") != n - 1 or type(level) is not int or not 15 <= level <= 20 or
            type(xp) is not int or xp < 0 or level != level_at(xp) or type(gauge) is not int
            or not 0 <= gauge <= 4 or not s.get("coin_stop_supported") or
            s.get("coin_flip") or s.get("reverse_selection") or s.get("fam_offer") or
            s.get("event_scene") or not s.get("active") or s.get("inspection") != "ok"):
        return None
    rules = validate(s)
    me, foe = s["player"], s["bartender"]
    if foe["limit"] != ROUNDS[n - 1]["limit"] or set(rules) & {13, 16, 17, 19}:
        return None
    pool = tuple(k["id"] for k in catalog["drinks"] if k.get("unlocked"))
    if 90 not in pool:
        return None
    cards = s["tricks"]
    hand = tuple(c["id"] for c in cards)
    sealed = tuple(i for i, c in enumerate(cards) if c.get("sealed"))
    ranks = {}
    for i, c in enumerate(cards):
        k = c["id"]
        if i in sealed or k not in ACTIVE:
            continue
        rank = planner.level(c) if c.get("selectable", True) else 0
        if not 0 <= rank <= 4 or ranks.setdefault(k, rank) != rank:
            return None
    ctx = Context(me["alcohol"], foe["alcohol"], me["limit"], foe["limit"], delta(hand),
                rules, effects=modifiers(hand))
    if worlds is None:
        price = planner.change_price(s)
        if price != 0 or opened or type(rolls) is not int or not 0 <= rolls < 7:
            return None
        offer = public_triple(s["offered_drinks"])
        rows = raw_worlds(offer)
    else:
        glasses = s.get("glasses") or []
        if (len(glasses) != 3 or not 1 <= len(worlds) <= 6 or any(len(w) != 3 for w in worlds)
                or any(not x.get("opened") and (x.get("drink") or x.get("modified_alcohol") is not None)
                       for x in glasses)):
            return None
        seen = visible_glasses(glasses)
        rows = tuple(tuple(public_drink(k, d) for k, d in row) for row in worlds)
        if ({g.get("slot") for g in glasses} != {1, 2, 3} or set(seen) != {i + 1 for i in opened} or
                any(row[i - 1] != value for i, value in seen.items() for row in rows)):
            return None
        # Unopened slots must be exchangeable under all public evidence.
        # A prematurely resolved secret permutation is not a public state.
        counts = Counter(rows)
        for i, j in combinations(sorted(set(range(3)) - set(opened)), 2):
            for row, count in counts.items():
                swapped = list(row)
                swapped[i], swapped[j] = row[j], row[i]
                if counts[tuple(swapped)] != count:
                    return None
        price, offer = 0, ()
    v = SimpleNamespace(run=SimpleNamespace(wins=n - 1, level=level, lp=s["lp"]),
        ctx=ctx, gear=SimpleNamespace(pool=pool), hand=hand, sealed=sealed, ranks=ranks,
        coins=s["coins"], gauge=gauge, offer=offer, worlds=rows, opened=tuple(opened), rolls=rolls, price=price)
    return v if reserve.permitted(v, 15) else None


def menu(s, catalog, rolls):
    v = view(s, catalog, rolls=rolls)
    return reserve.reroll(v) if v is not None else None


def terminal(v, steps):
    """Reprice the entire known suffix after every actual transformation."""
    if not steps or len(set(v.worlds)) != 1:
        return None
    row = v.worlds[0]
    available = Counter(k for i, k in enumerate(v.hand) if i not in v.sealed and v.ranks.get(k))
    for i, (skill, index) in enumerate(steps):
        if skill:
            if not available[abs(skill)]:
                return None
            available[abs(skill)] -= 1
        if i < len(steps) - 1:
            if skill not in (4, 8, -8) or index not in range(3):
                return None
            row = altered(row, skill, index, v.ranks[abs(skill)])
    k, slots = steps[-1]
    if (k not in END or not isinstance(slots, tuple) or len(set(slots)) != len(slots)
            or len(slots) != 1 + int(k == 2) or not set(slots) <= {0, 1, 2}):
        return None
    dist = branches(v.ctx, (row,), k, slots, v.ranks.get(k, 0))
    if any(r.state not in ("win", "live") for r, _ in dist):
        return None
    return (sum(p for (r, _), p in dist.items() if r.state == "win"),
            sum(p for (r, _), p in dist.items() if r.overkill),
            min(r.limit - r.mine for r, _ in dist))


class Tempo99:
    def __init__(self):
        self.pending = None

    def board(self, s, catalog, worlds, opened, prior, preferred):
        previous, self.pending = self.pending, None
        if not prior.steps or prior.forced_draw or prior.bust or prior.win >= 1. - 1.e-8:
            return None
        v = view(s, catalog, worlds=worlds, opened=opened)
        if v is None:
            return None
        key = (s.get("match_instance"), v.run.wins, s["turn"], v.ctx, v.coins, v.gauge)
        if previous is not None:
            stamp, expected, remaining = previous
            if key != stamp or remaining != preferred or set(v.worlds) != {expected}:
                return None
            steps = remaining
            why = "核实上一步后继续连招"
        elif len(set(v.worlds)) > 1:
            if not v.ranks.get(1) or prior.win or prior.overkill:
                return None
            j = next((i for i in range(3) if len({w[i] for w in v.worlds}) > 1), None)
            if j is None or j in v.opened:
                return None
            return planner.Plan(((1, j),), 0., 0., 0., 0., "提速前查验未知杯"), None
        else:
            line = reserve.select(v)
            if not line or line.win < 1. - 1.e-8 and v.ctx.goal - v.ctx.b <= reserve.ceiling(v):
                return None
            steps = tuple((m.skill, m.target) for m in line.steps)
            why = "保留解酒余量并缩短长局"
        proof = terminal(v, steps)
        if not proof:
            return None
        win, overkill, room = proof
        if win + 1.e-8 < prior.win or overkill + 1.e-8 < prior.overkill or room <= 0:
            return None
        water = None
        if len(steps) > 1:
            k, i = steps[0]
            expected = altered(v.worlds[0], k, i, v.ranks[abs(k)])
            self.pending = (key, expected, steps[1:])
            if expected[i][0] == 30:
                water = expected[i][1]
        return planner.Plan(steps, 0., win, overkill, 0., why), water
