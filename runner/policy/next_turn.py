"""Early-game continuation risk from the public drink, draw and rule processes.

For a currently safe play compare its possible continuations on the following
turn. Risk here means a one-sided defeat at or before that horizon. A draw
ends the local calculation. This is neither a whole-run probability nor a
substitute for the first action's safety certificate.
"""
from collections import Counter
from dataclasses import asdict, dataclass
from functools import lru_cache
from math import fsum

from runner.policy import planner
from pgst_mcp.card_rules import public_drink, visible_glasses
from runner.policy.advice import Recommendation, validate
from sim99.data import require
from sim99.partner_rules import distribution as proposals
from runner.policy.early_rule import Profile, after_offers, capability, keep
from sim99.economy import CONST, DRINK, ROUNDS, SKILL, offer_cost
from sim99.resolve import ACTIVE, END, Context, branches, observations, rank_at
from runner.policy.tactics import Move, Pick, Score, combine, exchangeable

THRESHOLDS = {"guard": .02, "wide": .005, "exchange": .02}


@dataclass(frozen=True, slots=True)
class Gear:
    n: int
    limit: int
    goal: int
    pool: tuple
    ranks: tuple
    capacity: int
    free: int
    offset: int
    discard: int


@lru_cache(16384)
def hand_draws(hand, drinks):
    """Preserve gift, ordinary draw and the multiplicity of the *new* hand."""
    if not drinks:
        return ((hand, 1.),)
    d = DRINK[drinks[0]]
    h = hand + (d["gift"],) if d["gift"] else hand
    weights = {k: d["draws"].get(str(k), 0) * SKILL[k]["decay"]**h.count(k) for k in (1, 2, 3)}
    total = fsum(weights.values())
    if not total:
        return hand_draws(h, drinks[1:])
    out = Counter()
    for k, w in weights.items():
        if w:
            for child, p in hand_draws(h + (k,), drinks[1:]):
                out[child] += p * w / total
    require(abs(fsum(out.values()) - 1) < 1.e-9, "incomplete next hand")
    return tuple(out.items())


@lru_cache(8192)
def additions(hand, drinks, mode, lv):
    if mode == 9:
        return (((1,) * SKILL[9]["effects"][lv - 1]["keep_checks"], 1.),)
    if mode == 6:
        bonus = SKILL[6]["effects"][lv - 1]
        p = bonus.get("draw_chance", 0) / 100
        return tuple((h, q) for h, q in ((hand, 1. - p),
                      (hand + (1,) * bonus.get("draw_count", 0), p)) if q)
    return hand_draws(hand, drinks)


@lru_cache(32768)
def discard(hand, capacity, room):
    if len(hand) <= capacity:
        return tuple(sorted(hand)), 0
    n = len(hand) - capacity
    order = planner.discard_order([dict(id=k) for k in hand], room)
    remove = {next(order) for _ in range(n)}
    return tuple(sorted(k for i, k in enumerate(hand) if i not in remove)), n


@lru_cache(65536)
def immediate(profile, wallet, due):
    """Average *after* seeing each quote. Never select by a hidden permutation."""
    n = profile.n
    if not due:
        modes = capability(profile.levels, profile.hand)
        count = 1
        for i in range(7):
            fee = offer_cost(n, i, profile.free, ())
            if fee and (fee > 60 or wallet - fee < 150):
                break
            count += 1
            wallet -= fee
        # ID 0 is a no-op in the drink law. Price the actual empty rule set above.
        return after_offers(profile.pool, profile.room, profile.gap, modes, 0, count)
    require(n <= 8, "a future challenge rule has not been modeled")
    law = proposals(1, profile.pool, ROUNDS[n - 1]["limit"] - profile.gap, ROUNDS[n - 1]["limit"])
    require(all(ids in ((1,), (3,), (4,), (7,)) for ids, fee, p in law), "different early table")
    @lru_cache(None)
    def cost(cash, rolls):
        total = 0.
        for (k,), price, p in law:
            hold = keep(profile, k, cash)
            if rolls and hold and price <= cash:
                hold = min(hold, cost(cash - price, rolls - 1))
            total += hold * p
        return total
    return cost(wallet, 4)


@lru_cache(65536)
def danger(gear, mine, enemy, cards, drinks, mode, lv, due, coins):
    room = gear.limit - mine
    if room > (10 if due else 5):
        return 0.
    gap = gear.goal - enemy
    levels = tuple((k, rank_at(k, mine, gear.limit, cap, gear.offset)) for k, cap in gear.ranks)
    mass = Counter()
    for held, p in additions(cards, drinks, mode, lv):
        retained, count = discard(held, gear.capacity, room)
        cash = min(999, coins + count * gear.discard)
        mass[retained, cash] += p
    total = 0.
    for (hand, wallet), p in mass.items():
        profile = Profile(gear.n, room, gap, gear.pool, levels, hand, gear.free)
        total += p * immediate(profile, wallet, due)
    require(-1.e-9 <= total <= 1. + 1.e-9, "invalid next-turn probability")
    return max(0., min(total, 1.))


def order(q):
    return (q.certain_win, q.safe, -round(q.fatal + q.loss, 12), round(q.value, 12),
            round(q.win, 12), round(q.over, 12), round(q.draw, 12), -round(q.spent, 8))


def alternatives(gear, ctx, worlds, opened, hand, ranks, coins, gauge, incumbent, *, max_nodes=256):
    """Price each possible first move, with a common optimal public follow-up.

    In particular, a check is evaluated as a reveal followed by a choice,
    not as knowledge of a glass before selecting the check's target.
    """
    require(len(hand) <= 4 and all(k in SKILL for k in hand) and
            ctx.rules in ((), (1,), (3,), (4,), (7,)) and 0 <= gauge <= 4 and
            1 <= len(worlds) <= 6 and 0 <= coins <= 999 and max_nodes > 0, "outside the short tree")
    nodes = 0
    factor = 2 if 1 in ctx.rules else 1
    class Exhausted(Exception):
        pass

    @lru_cache(None)
    def final(ws, held, k, slots):
        rest = list(held)
        if k:
            rest.remove(k)
        lv = ranks.get(k, 0)
        outcomes = Counter()
        value = 0.
        for (end, drinks), p in branches(ctx, ws, k, slots, lv).items():
            outcomes[end.state] += p
            outcomes["over"] += p * int(end.overkill)
            if end.state in ("win", "draw"):
                value += p
            elif end.state == "live":
                due = gauge + factor * end.enemy_cups >= CONST["gauge"]
                risk = danger(gear, end.mine, end.enemy, tuple(rest), drinks, k, lv, due, coins)
                value += p * (1. - risk)
        return Score(outcomes["win"], outcomes["over"], outcomes["draw"], outcomes["live"],
                     outcomes["loss"], outcomes["overloss"], value, 0., len(hand) - len(rest))

    @lru_cache(None)
    def visit(ws, seen, held, root=False):
        nonlocal nodes
        nodes += 1
        if nodes > max_nodes:
            raise Exhausted
        reps = []
        for i in range(3):
            if root or not any((i in seen) == (j in seen) and exchangeable(ws, i, j) for j in reps):
                reps.append(i)
        choices = {}
        for k in END:
            if k and (k not in held or not ranks.get(k)):
                continue
            for i in reps:
                slots = tuple(j for j in range(3) if j != i) if k == 2 else (i,)
                choices[Move(k, slots)] = final(ws, held, k, slots)
        for k in (1, 4, 8, -8):
            if abs(k) not in held or not ranks.get(abs(k)):
                continue
            left = list(held)
            left.remove(abs(k))
            for i in reps:
                if k == 1 and (i in seen or len({w[i] for w in ws}) == 1):
                    continue
                if k == 4 and all(w[i][1] == 0 or abs(w[i][1]) >= 99 for w in ws):
                    continue
                if abs(k) == 8 and all(w[i] == ((40, 9) if k == 8 else (30, -3)) for w in ws):
                    continue
                groups = []
                for p, rows, visible in observations(ws, seen, k, i, ranks[abs(k)]):
                    _, score = visit(tuple(sorted(rows)), visible, tuple(left))
                    groups.append((p, score))
                choices[Move(k, i)] = combine(groups)
        selected = max(choices.items(), key=lambda x: order(x[1]))
        return (choices.get(incumbent), selected) if root else selected
    try:
        prior, (move, best) = visit(tuple(sorted(worlds)), tuple(sorted(opened)), hand, True)
    except Exhausted:
        return None
    if prior is None:
        return None
    for q in (prior, best):
        require(abs(fsum((q.win, q.live, q.draw, q.fatal, q.loss)) - 1) < 1.e-8 and
                -1.e-8 <= q.value <= 1. + 1.e-8, "invalid two-turn tree")
    return prior, Pick(move, best, nodes, True)


def public_gear(s, catalog):
    """Extract only fields available to a resumed live policy."""
    n = s.get("run_round")
    if (type(n) is not int or not 2 <= n <= 9 or s.get("level_wins") != n - 1 or
            s.get("lp") not in ((0, 1) if n == 9 else (0,)) or
            type(s.get("fam_rule_gauge")) is not int or not 0 <= s["fam_rule_gauge"] <= 4):
        return None
    rules = validate(s)
    me, foe = s["player"], s["bartender"]
    if (rules not in ((), (1,), (3,), (4,), (7,)) or not 1 <= me["limit"] - me["alcohol"] <= 12
            or foe["limit"] != ROUNDS[n - 1]["limit"] or not 1 <= len(s["tricks"]) <= 4
            or n == 9 and (rules or s["fam_rule_gauge"] >= 2)):
        return None
    rc = s["rule_context"]
    active = rc.get("active_round") or {}
    free = 1 + (rc.get("cached_totals") or {}).get("free_changes", 0) + active.get("free_changes", 0)
    cap = rc["base_hand_limit"] + active.get("hand_limit_bonus", 0)
    offset = active.get("required_alcohol_offset", 0)
    mult = active.get("coin_multiplier", 1)
    pool = tuple(sorted(d["id"] for d in catalog["drinks"] if d.get("unlocked")))
    levels = {c["id"]: c["rank"] for c in catalog["tricks"] if c.get("unlocked")}
    if (type(free) is not int or not 1 <= free <= 5 or type(cap) is not int or not 2 <= cap <= 4
            or type(offset) is not int or mult not in (1, 2) or len(s["tricks"]) > cap
            or not {10, 20} <= set(pool) <= {10, 20, 50, 60, 70, 80, 90} or
            set(levels) != {1, 2, 3} | {DRINK[i]["gift"] for i in pool if DRINK[i]["gift"]} or
            any(type(rank) is not int or rank not in range(4) for rank in levels.values())
            or 8 in levels and not s.get("coin_stop_supported")):
        return None
    for card in s["tricks"]:
        k = card["id"]
        if (k not in levels or card.get("sealed") or card.get("passive") or
                planner.level(card) != rank_at(k, me["alcohol"], me["limit"], levels[k], offset)
                or k in ACTIVE and card.get("selectable") is False):
            return None
        if n == 9 and k == 5 and planner.level(card) and s["fam_rule_gauge"] == 1:
            return None
    return Gear(n, me["limit"], foe["limit"], pool, tuple(sorted(levels.items())),
                cap, free, offset, int(CONST["discard"] * mult))


def reconsider(s, catalog, worlds, opened, incumbent, *, threshold=.02, max_nodes=256):
    gear = public_gear(s, catalog)
    if not gear:
        return None
    visible = visible_glasses(s["glasses"])
    require(len(s["glasses"]) == 3 and all(g["opened"] or
            (not g.get("drink") and g.get("modified_alcohol") is None) for g in s["glasses"])
            and set(visible) == {j + 1 for j in opened} and
            all(all(w[j - 1] == pair for j, pair in visible.items()) for w in worlds),
            "unverified public next-turn state")
    worlds = tuple(tuple(public_drink(k, v) for k, v in w) for w in worlds)
    hand = tuple(c["id"] for c in s["tricks"])
    ranks = {c["id"]: planner.level(c) for c in s["tricks"] if c["id"] in ACTIVE}
    ctx = Context(s["player"]["alcohol"], s["bartender"]["alcohol"], gear.limit, gear.goal,
                rules=tuple(c["id"] for c in s["bartender_tricks"]))
    result = alternatives(gear, ctx, worlds, opened, hand, ranks, s["coins"], s["fam_rule_gauge"],
                        incumbent, max_nodes=max_nodes)
    if not result:
        return None
    prior, best = result
    q = best.score
    if (prior.decided or not prior.safe or not q.safe or best.move == incumbent
            or q.value < prior.value + threshold - 1.e-10 or q.win + 1.e-9 < prior.win
            or q.over + 1.e-9 < prior.over or q.value <= prior.value + 1.e-8):
        return None
    return Recommendation(best, dict(next_turn=True, prior=asdict(incumbent), move=asdict(best.move),
             room=ctx.limit - ctx.a, gap=ctx.goal - ctx.b, nodes=best.nodes,
             old_risk=max(0., 1. - prior.value), new_risk=max(0., 1. - q.value),
             old_win=prior.win, old_over=prior.over, score=asdict(q), any_draw=bool(q.draw),
             any_loss=False, threshold=threshold))


def review_plan(s, catalog, worlds, opened, prior, threshold=.02):
    if (not prior.steps or prior.bust or prior.forced_draw or prior.win >= 1. - 1.e-8 or
            not 2 <= s.get("run_round", 0) <= 9):
        return None
    result = reconsider(s, catalog, worlds, opened, Move(*prior.steps[0]), threshold=threshold)
    if result and (result.pick.score.win + 1.e-8 < prior.win or result.pick.score.over + 1.e-8 < prior.overkill):
        return None
    return result
