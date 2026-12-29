"""Maximize survival when no guaranteed move remains.

No game access. A losing branch is not a failed request. An unknown position,
an unverified command or missing price, however, is never a playing decision.
Only the first move is executable, and every observation starts a new search.
"""
from collections import Counter
from dataclasses import asdict, replace
from functools import lru_cache
from math import fsum

from runner.policy import planner
from pgst_mcp.card_rules import public_drink, public_triple, visible_glasses
from runner.policy.advice import Recommendation, validate
from sim99.data import require
from sim99.resolve import Context, END, branches, delta, modifiers, observations, raw_worlds, tax
from runner.policy.tactics import Move, Pick, Score, Value, combine, exchangeable


def exit_risk(score, lp, door=.5):
    """A solo over-bust is a flag. With LP, the roll is on leaving the bathroom."""
    require(type(lp) is int and 0 <= lp <= 3 and 0 <= door <= 1, "unknown candle or door risk")
    return score.loss + score.fatal if not lp else score.fatal * door


def priority(score, lp):
    """Do not trade a certified win or safe move for a speculative resource gain.

    The two positive door rates order moves identically when LP is present.
    Without LP, a normal loss and an over-bust both end the campaign. Ties in
    exit risk prefer retaining a candle, winning or drawing, then continuation.
    """
    return (score.certain_win, score.safe, -round(exit_risk(score, lp), 12),
            -round(score.loss + score.fatal, 12), round(score.win, 12),
            round(score.over, 12) if score.certain_win else 0,
            round(score.draw, 12), round(score.value, 10), -round(score.spent, 8))


def interpretations(ctx, ranks):
    """Use a common policy for indistinguishable order and rule-17 cases."""
    models = [ctx]
    if 9 in ranks and set(ctx.rules) & {13, 14}:
        models.append(replace(ctx, gift_first=True))
    if 17 in ctx.rules:
        models.extend(replace(x, protect17=True) for x in tuple(models))
    return tuple(models)


def solve(ctx, worlds, opened, hand, ranks, coins, lp, *, disabled=(), xp=0, max_nodes=6000):
    """Compare every final drink first, then public setup actions and their outcomes."""
    require(1 <= len(worlds) <= 6 and all(len(w) == 3 for w in worlds) and
            len(set(opened)) == len(opened) and all(i in (0, 1, 2) and
            len({w[i] for w in worlds}) == 1 for i in opened), "invalid public worlds")
    require(type(max_nodes) is int and max_nodes > 0 and type(coins) is int and 0 <= coins <= 999
            and type(lp) is int and 0 <= lp <= 3, "unknown search resources")
    require(all(k in (1, 2, 4, 5, 6, 8, 9) and 1 <= rank <= 4 for k, rank in ranks.items()),
            "unknown active skill")
    start = tuple(sorted(k for j, k in enumerate(hand) if j not in disabled and k in ranks))
    fixed = tuple((Counter(hand) - Counter(start)).elements())
    cases = interpretations(ctx, ranks)
    price = tax(ctx.rules)
    continuation = Value(xp, lp)
    nodes = 0
    bounded = False

    def rank(scores):
        return min(priority(q, lp) for q in scores), priority(scores[0], lp)

    @lru_cache(None)
    def settle(ws, can, mode, slots):
        after = list(can)
        if mode:
            after.remove(mode)
        used = len(start) - len(after)
        left = coins - price * used
        require(left >= 0, "unfunded skill")
        kept = (1,) * (ranks[9] - 1) if mode == 9 else fixed + tuple(after)
        results = []
        for case in cases:
            mass = Counter()
            value = growth = 0.
            for (end, drinks), p in branches(case, ws, mode, slots, ranks.get(mode, 0)).items():
                mass[end.state] += p
                mass["over"] += p * int(end.overkill)
                value += p * continuation(case, end, kept, drinks, left, used)
                growth += p * end.positive
            results.append(Score(mass["win"], mass["over"], mass["draw"], mass["live"],
                                 mass["loss"], mass["overloss"], value, growth, used))
        return tuple(results)

    @lru_cache(None)
    def visit(ws, seen, can):
        nonlocal nodes, bounded
        nodes += 1
        credit = coins - price * (len(start) - len(can))
        reps = []
        for i in range(3):
            if not any((i in seen) == (j in seen) and exchangeable(ws, i, j) for j in reps):
                reps.append(i)
        options = []
        for k in END:
            if k and (k not in can or credit < price):
                continue
            for i in reps:
                slots = tuple(j for j in range(3) if j != i) if k == 2 else (i,)
                options.append((Move(k, slots), settle(ws, can, k, slots)))
        for k in (1, 4, -8, 8):
            if abs(k) not in can or credit < price:
                continue
            remaining = list(can)
            remaining.remove(abs(k))
            for i in reps:
                if k == 1 and (i in seen or len({w[i] for w in ws}) <= 1):
                    continue
                if k == 4 and all(w[i][1] == 0 or abs(w[i][1]) >= 99 for w in ws):
                    continue
                if abs(k) == 8 and all(w[i] == ((40, 9) if k == 8 else (30, -3)) for w in ws):
                    continue
                if nodes >= max_nodes:
                    bounded = True
                    break
                children = []
                for p, rows, visible in observations(ws, seen, k, i, ranks[abs(k)]):
                    _, out = visit(tuple(sorted(rows)), visible, tuple(remaining))
                    children.append((p, out))
                scores = tuple(combine((p, out[j]) for p, out in children) for j in range(len(cases)))
                options.append((Move(k, i), scores))
        return max(options, key=lambda item: rank(item[1]))

    move, scores = visit(tuple(sorted(worlds)), tuple(sorted(opened)), start)
    require(all(abs(fsum((q.win, q.draw, q.live, q.loss, q.fatal)) - 1.) < 1.e-9 for q in scores),
            "incomplete probability mass")
    pick = Pick(move, scores[0], nodes, not bounded)
    proof = dict(play_out=True, worlds=len(worlds), lp=lp, nodes=nodes, exhaustive=not bounded,
               move=asdict(move), score=asdict(scores[0]), rules=list(ctx.rules),
               all_safe=all(q.safe for q in scores), any_draw=any(q.draw > 0 for q in scores),
               any_loss=any(q.loss + q.fatal > 0 for q in scores),
               possible_exit={str(door): max(exit_risk(q, lp, door) for q in scores)
                              for door in (.5, .05)},
               interpretations=[dict(protect17=c.protect17, gift_first=c.gift_first,
                                     score=asdict(q)) for c, q in zip(cases, scores)])
    return Recommendation(pick, proof)


def choose(s, worlds, opened=(), *, max_nodes=6000):
    rules = validate(s)
    glasses = s.get("glasses", ())
    require(len(glasses) == 3 and all(g.get("opened") or
            (not g.get("drink") and g.get("modified_alcohol") is None) for g in glasses),
            "unopened information is not allowed")
    seen = visible_glasses(glasses)
    require({j + 1 for j in opened} == set(seen) and all(
            all(w[j - 1] == value for j, value in seen.items()) for w in worlds),
            "reveals differ from verified public history")
    worlds = tuple(tuple(public_drink(k, v) for k, v in row) for row in worlds)
    cards = s["tricks"]
    hand = tuple(c["id"] for c in cards)
    ranks = {}
    disabled = []
    for j, c in enumerate(cards):
        if not planner.usable([c], s.get("coin_stop_supported", False)):
            disabled.append(j)
            continue
        lv = planner.level(c)
        require(ranks.setdefault(c["id"], lv) == lv, "inconsistent ranks")
    me, foe = s["player"], s["bartender"]
    ctx = Context(me["alcohol"], foe["alcohol"], me["limit"], foe["limit"],
                delta(hand), rules, effects=modifiers(hand))
    return solve(ctx, worlds, opened, hand, ranks, s["coins"], s["lp"], disabled=disabled,
                 xp=s.get("xp") or 0, max_nodes=max_nodes)


def retry_offer(s, rolls, error):
    """Rescue a strategic refusal only. Actual credited cash is read on the board."""
    text = str(error)
    if "无安全选杯" not in text and text != "rule 17 has no verified safe path":
        raise error
    rules = validate(s)
    require(not s.get("glasses") and 0 <= rolls <= 7, "uncertain drink offer")
    if text.startswith("rule 17"):
        require(17 in rules, "unexpected guarded refusal")
    price = planner.change_price(s)
    require(type(price) is int and price >= 0, "unverified reroll price")
    menu = public_triple(s["offered_drinks"])
    require(len(raw_worlds(menu)) == 6, "unknown drink offer")
    if rolls < 7 and (not price or price <= 60 and s["coins"] - price >= 150 and
                    "没有水或可证必平" not in text):
        return "无保底解，先用预算内换酒"
    return None
