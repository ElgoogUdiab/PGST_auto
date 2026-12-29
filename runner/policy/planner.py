"""Finite-horizon public-information planner. This module has no game access."""
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from itertools import combinations, permutations, product
from functools import lru_cache
from pgst_mcp.card_rules import SPECIAL as DRINK_EFFECTS, public_triple, visible_glasses, skill_tax
from sim99.drink_math import adjusted, capped, halved, received, transferred

LEVELS = ("Lv.1", "Lv.2", "Lv.3", "MAX")
SPECIAL = {k: d[0] for k, d in DRINK_EFFECTS.items()}


def deals(offer):
    # Keep repeated permutations: their multiplicity is the posterior weight.
    return tuple(permutations(public_triple(offer)))


def observe(worlds, glasses, changed=None, blessing=False):
    """Condition on visible evidence only. A conversion replaces, not reveals, its old value."""
    visible = {slot - 1: pair for slot, pair in visible_glasses(glasses).items()}
    if changed is not None and changed not in visible:
        raise ValueError("Modified cup not revealed")
    out = []
    for world in worlds:
        if all((not blessing or world[i][0] == item[0]) if i == changed else world[i] == item
               for i, item in visible.items()):
            row = list(world)
            if changed is not None:
                row[changed] = visible[changed]
            out.append(tuple(row))
    if not out:
        raise ValueError("Public evidence disagrees with remembered offer")
    return tuple(out)


def level(card):
    name = (card.get("threshold_estimate") or {}).get("level")
    return LEVELS.index(name) + 1 if name in LEVELS else 0


def usable(cards, coin=True):
    return Counter(c["id"] for c in cards if c and c["id"] in (1, 2, 4, 5, 6, 8, 9)
                   and level(c) and not c.get("sealed") and not c.get("face_down")
                   and c.get("selectable", True) and (coin or c["id"] != 8))


def worth(i, hand, room):
    # Marginal replacement value; preserve the first bell and enough copies of blessings.
    if i == 4: return 31 if hand[4] < 4 else 4
    if i == 5:
        return 24 if not hand[5] else 3
    if i == 8:
        return (42 if room <= 10 else 21) if hand[8] < 2 else 5
    if i == 6:
        return 25 if room <= 6 else 4
    if i == 9:
        return 19 if room <= 8 else 2
    if i == 1:
        return 10 if not hand[1] else 3
    return {2: 7, 7: 3, 3: -9, 10: 1}.get(i, 0)


def discard_order(cards, room, *, inactive=(), spare_kiss=False):
    hand = Counter(c["id"] for c in cards)
    def marginal(i):
        k = cards[i]["id"]
        if 101 <= k <= 104:
            return 14
        if 201 <= k <= 204:
            return -20
        if k in inactive:
            return -2 if k == 10 else -1
        if spare_kiss and k == 9 and hand[k] > 1:
            return 0
        return worth(k, hand - Counter([k]), room)
    left = set(range(len(cards)))
    while left:
        i = min(left, key=lambda j: (marginal(j), j))
        yield i
        left.remove(i)
        hand[cards[i]["id"]] -= 1


def discard_options(agent, pool):
    """This ordering applies to actual discards only."""
    return dict(inactive=getattr(agent, "inactive_cards", ()),
                spare_kiss=bool(getattr(agent, "spare_kiss", False)
                                and getattr(agent, "extra_bottles", frozenset()).intersection(pool)))


def change_price(s):
    return next((int(x["text"]) for x in s["labels"]
                 if x["name"] == "TextBox_UseCoin_Left_01" and x["text"].isdigit()), None)


def offer_reason(s, rolls, advantage=0):
    ds = s["offered_drinks"]
    hand = Counter(x["id"] for x in s["tricks"])
    player = s["player"]
    room = player["limit"] - player["alcohol"]
    ids = [d["id"] for d in ds]
    low, mid, high = sorted(d["alcohol"] for d in ds)
    price = change_price(s)
    ceiling = s["rule_context"].get("max_coins", 999)
    flush = s["coins"] >= ceiling - 60
    if price is None or rolls >= 7 or (price and (price > (120 if flush else 60) or s["coins"] - price < 380)):
        return None
    if room <= high and not (hand[8] or hand[6]) and low >= room:
        return "换掉所有杯子都可能爆量的组合"
    if 11 in [x["id"] for x in s["bartender_tricks"]]:
        if not price and not (low < 0 and mid >= 9):
            return "末日决战找水和两杯烈酒"
        return None
    gap = s["bartender"]["limit"] - s["bartender"]["alcohol"]
    if 3 in {r["id"] for r in s["bartender_tricks"]}:
        # The ordinary reroll distribution omits added water. Do not pay
        # for a speculative improvement, or discard a known clock setup.
        if (low < 0 and mid > 0 and mid + high >= gap and hand[1] >= 2 and hand[5]
                and player["alcohol"] >= 10):
            return None
        if price:
            return None
        advantage = 0
    if hand[8] >= 2 and hand[5] and gap <= 18 and player["alcohol"] >= 46 and high < room:
        return None
    if advantage >= 12:
        return None
    if advantage < -18 - price / (12 if flush else 5):
        return "多回合模拟倾向换酒"
    if hand[4] >= 4 and hand[5] and player["alcohol"] >= 46:
        if high < 5 or (mid < 5 and hand[8] < 2):
            return "收尾需要两杯可强化的烈酒"
        if high >= room and not hand[8] and low >= room:
            return "给自己留安全杯"
        return None
    if 90 in ids and hand[4] < 4:
        return None
    if 60 in ids and not hand[5]:
        return None
    if 50 in ids and hand[8] < 2 and (room < 15 or hand[4] >= 2 or price):
        return None
    if hand[4] < 4 and room > 7 and (not price or ((flush or hand[4] < 3) and rolls < 6)):
        return "寻找玛门君度补祝福"
    if not price and (high < 5 or (room <= 10 and 50 not in ids and low >= 5)):
        return "免费换酒改善选杯"
    return None


@dataclass(frozen=True)
class Plan:
    steps: tuple
    utility: float
    win: float
    overkill: float
    bust: float
    reason: str
    paths: tuple = ()
    forecast: object = None
    forced_draw: bool = False


def rank(plan):
    return (plan.bust == 0, plan.forced_draw, plan.win >= 1 - 1e-8, plan.overkill >= 1 - 1e-8,
            round(plan.utility, 5), -len(plan.steps))


def solve(s, worlds, revealed=(), allow_coin=True, simulation=None, preferred=(), *,
          evaluator=None, after_check=None, all_safe=False, win_rank=None, symmetric=False,
          long_attack=False):
    """Enumerate plans over a joint belief, then evaluate information-gathering branches."""
    p, b = s["player"], s["bartender"]
    a, limit = p["alcohol"], p["limit"]
    room = limit - a
    fam = {x["id"] for x in s["bartender_tricks"]}
    if s.get("reverse_selection") or 16 in fam or any(c.get("face_down") for c in s["tricks"]):
        raise ValueError("反选或暗牌需要人工判断")
    cards = s["tricks"]
    hand = Counter(c["id"] for c in cards)
    can = usable(cards, allow_coin and s.get("coin_stop_supported", False))
    lv = {c["id"]: level(c) for c in cards if not c.get("sealed")}
    multiplier = 1 + lv.get(4, 0)
    clock = (0, .5, .7, .9, 1)[lv.get(5, 0)]
    half = (0, 0, .1, .25, .5)[lv.get(2, 0)]
    extra = (0, 0, .3, .6, .9)[lv.get(1, 0)]
    tax = skill_tax(fam)
    margin = s["rule_context"]["overkill_margin"]
    modifiers = tuple(c["alcohol_delta"] for c in cards if c.get("alcohol_delta"))
    # Do not rely on passive reductions for safety.
    def payoff(mine, theirs, loot):
        own = max(0, a + mine)
        enemy = max(0, b["alcohol"] + theirs)
        over = enemy >= b["limit"] + margin
        win = over or (enemy >= b["limit"] and 14 not in fam)
        if own >= limit:
            return (-100000., 0, 0, 1)
        if win:
            return (10000. + 1500 * over - max(0, mine), 1, int(over), 0)
        if enemy >= b["limit"] and 14 in fam:
            enemy = b["limit"] - 6
        progress = enemy - b["alcohol"]
        # Level up while there is room, then protect the last few points.
        early = s.get("game_level") == 5 and limit <= 24
        target = min(46, limit - (10 if early else 6))
        growth = min(own, target) - min(a, target)
        pressure = max(0, own - target) - max(0, a - target)
        return (1.4 * progress + 1.45 * growth - (13 if early else 6) * pressure + loot, 0, 0, 0)

    candidates = {}
    def shortlist(options):
        if all_safe:
            return list(options.values())
        selected = sorted(options.values(), key=rank, reverse=True)[:8]
        if "continue" in options and options["continue"] not in selected:
            selected.append(options["continue"])
        return selected

    @lru_cache(None)
    def branch(world, mode, i):
        mine = [i] if mode != 2 else [j for j in range(3) if j != i]
        rest = [j for j in range(3) if j not in mine]
        myvals = [adjusted(*world[j], modifiers) for j in mine]
        enemyvals = [capped(world[j][1]) for j in rest]
        own = sum(myvals)
        loot = sum(worth(SPECIAL.get(world[j][0]), hand, room) for j in mine)
        if mode == 6:
            own = loot = 0
        if mode == 9:
            loot = 0
        outcomes = []
        if mode == 5:
            outcomes.append((clock, sum(enemyvals)))
        # No access to the AI's decision. Average the two choices; score both for safety.
        for v in enemyvals:
            outcomes.append(((1 - clock if mode == 5 else 1) / len(enemyvals), v))
        total = [0.] * 4
        tied = (s.get("game_level") == 5 and not fam.intersection({13, 14, 17})
              and not any(c.get("alcohol_delta") or c.get("passive") for c in cards))
        paths = []
        drinks = tuple(world[j][0] for j in mine) if mode not in (6, 9) else ()
        for pr, v in outcomes:
            if not pr:
                continue
            me = own
            if mode == 9:
                v, _ = transferred(b["alcohol"], b["limit"], v, own, 13 in fam, 14 in fam)
                me = 0
            elif 13 in fam:
                v = received(b["alcohol"], b["limit"], v, True, 14 in fam)
            for prob, amt in ([(1 - half, me), (half, halved(me))] if mode == 2 else [(1, me)]):
                if not prob:
                    continue
                u, w, o, d = payoff(amt, v, loot)
                # Require both meters to cross in every nonzero probability branch.
                tied = tied and bool(d) and b["alcohol"] + v >= b["limit"]
                if mode == 2 and half and halved(me) < room:
                    tied = False
                if simulation or win_rank is not None:
                    delta = b["limit"] - 6 - b["alcohol"] if not w and 14 in fam and v + b["alcohol"] >= b["limit"] else v
                    paths.append((pr * prob, amt, delta, drinks))
                if 17 in fam and min(myvals) <= max(enemyvals):
                    u -= 30000
                for j, x in enumerate((u, w, o, d)):
                    total[j] += pr * prob * x
        return tuple(total), paths, tied

    def score(ws, steps, mode, i, cost):
        scores = [branch(w, mode, i) for w in ws]
        u, w, o, d = (sum(col) / len(scores) for col in zip(*(x[0] for x in scores)))
        spent = tuple(abs(k) for k, _ in steps if k)
        paths = tuple((pr / len(ws), me, v, spent, drinks, lv[9] if mode == 9 else 0)
                    for _, rows, _ in scores for pr, me, v, drinks in rows)
        if all(x[2] for x in scores):
            return Plan(steps, u - cost, 0, 0, 1, "必定双方爆量，平局重赛", paths, forced_draw=True)
        return Plan(steps, u - cost, w, o, d, {0: "正常选杯", 2: "双杯锁定剩余杯", 5: "钟的成功与失败分支", 6: "碎杯保命", 9: "吻转移本回合增量"}[mode], paths)

    @lru_cache(None)
    def best(ws, checks, depth, opened):
        best_plan = None
        best_key = None
        ranked = candidates if not depth else {}
        unknown = [i for i in range(3) if len({w[i] for w in ws}) > 1]
        # Retain multiplicities. Only collapse targets if swapping any two
        # unknown positions leaves the entire public posterior unchanged.
        exchangeable = False
        if symmetric and len(unknown) > 1 and not opened.intersection(unknown):
            i = unknown[0]
            bag = Counter(ws)
            exchangeable = all(Counter(tuple(w[j if k == i else i if k == j else k]
                                          for k in range(3)) for w in ws) == bag for j in unknown[1:])
        def add(plan):
            nonlocal best_plan, best_key
            key = rank(plan)
            if win_rank is not None and not plan.bust and key[2]:
                # A secondary objective can only order already-proved wins.
                key = key[:4] + win_rank(plan) + key[4:]
            if best_plan is None or key > best_key:
                best_plan, best_key = plan, key
            if simulation and (not depth or after_check) and not plan.bust:
                key = plan.paths if all_safe else tuple(sorted(abs(k) for k, _ in plan.steps))
                if key not in ranked or rank(plan) > rank(ranked[key]):
                    ranked[key] = plan
                if not all_safe and not depth and plan.steps == preferred:
                    ranked["continue"] = plan
        spent = can[1] - checks
        # A setup is a set of conversions followed by a distribution of blessings.
        # Direct finishing moves always come last.
        modes = [0] + [k for k in (2, 5, 6, 9) if can[k]]
        for mode in modes:
            if mode == 9 and room > 4:
                continue
            for i in range(3):
                if exchangeable and i in unknown[1:]:
                    continue
                my = [i] if mode != 2 else [j for j in range(3) if j != i]
                enemy = [j for j in range(3) if j not in my]
                targets = enemy if mode != 9 else [i]
                end = ((mode, tuple(my)),)
                can_finish = (b["limit"] - b["alcohol"] <= 99 * (2 if mode in (5, 9) else 1))
                nbless = min(6, can[4])
                for counts in product(range(min(nbless, 3) + 1), repeat=len(targets)):
                    if sum(counts) > nbless:
                        continue
                    boosts = tuple((4, j) for j, n in zip(targets, counts) for _ in range(n))
                    # Only model conversions that are needed for safety, levelling or a finish.
                    options = [()]
                    if can[8]:
                        if mode != 6:
                            options.extend(((-8, j),) for j in my if room < (24 if long_attack else 15))
                        if mode == 0 and a < 39:
                            options.append(((8, i),))
                        if can_finish or long_attack and boosts and mode in (2, 5, 9):
                            for k in range(1, min(len(targets), can[8]) + 1):
                                options.extend(tuple((8, j) for j in js) for js in combinations(targets, k))
                            if room < 11 and can[8] >= 2 and mode in (0, 5):
                                options.extend(((-8, i), (8, j)) for j in targets)
                    setups = [changes + boosts for changes in options]
                    # Water may be a revealed drink, deduced, or produced by the coin.
                    # Never bet survival on an unverified negative value.
                    if mode in (0, 2, 5) and len(boosts) < nbless:
                        for changes in options:
                            replaced = dict((j, k) for k, j in changes)
                            for j in my:
                                if j in replaced:
                                    if replaced[j] != -8:
                                        continue
                                elif not all(w[j][1] < 0 for w in ws):
                                    continue
                                for copies in range(1, min(3, nbless - len(boosts)) + 1):
                                    setups.append(changes + boosts + ((4, j),) * copies)
                    for setup in setups:
                        cost = len(setup) + int(mode != 0)
                        if tax * (spent + cost) > s["coins"]:
                            continue
                        penalty = tax * cost / 20 + sum({4: 24, 8: 15, -8: 13}[k] for k, j in setup)
                        penalty += {0: 0, 2: 7, 5: 19, 6: 9, 9: 45}[mode]
                        if mode == 5 and b["limit"] - b["alcohol"] > 99 and hand[5] == 1 and not boosts:
                            penalty += 40
                        changed = ws
                        if setup:
                            rows = []
                            for w in ws:
                                row = list(w)
                                for k, j in setup:
                                    if k == 4:
                                        row[j] = (row[j][0], row[j][1] * multiplier)
                                    else:
                                        row[j] = (40, 9) if k == 8 else (30, -3)
                                rows.append(tuple(row))
                            changed = tuple(rows)
                        plan = score(changed, setup + end, mode, i, penalty)
                        add(plan)
        if checks and depth < 2 and len(set(ws)) > 1 and (not tax or (spent + 1) * tax <= s["coins"]):
            for i in (unknown[:1] if exchangeable else unknown):
                future = [0.] * 4
                all_draw = True
                paths = []
                others = [k for k in range(3) if k != i and k not in opened]
                if exchangeable and all(j in unknown for j in others):
                    others = others[:1]
                bonus_chance = extra if others else 0
                for pair, chance in [((i,), 1 - bonus_chance)] + [((i, j), bonus_chance / len(others)) for j in others]:
                    if chance == 0:
                        continue
                    groups = defaultdict(list)
                    for w in ws:
                        groups[tuple(w[k] for k in pair)].append(w)
                    for subset in groups.values():
                        child = best(tuple(subset), checks - 1, depth + 1, opened.union(pair))
                        all_draw = all_draw and child.forced_draw
                        weight = chance * len(subset) / len(ws)
                        paths.extend((pr * weight, me, v, (1,) + used, drinks, wipe)
                                     for pr, me, v, used, drinks, wipe in child.paths)
                        for k, v in enumerate((child.utility, child.win, child.overkill, child.bust)):
                            future[k] += chance * len(subset) / len(ws) * v
                future[0] -= 1.5 + tax / 20
                add(Plan(((1, i),), *future, "查验后按揭示结果重新决策", tuple(paths), forced_draw=all_draw))
        if depth and simulation and after_check and not best_plan.bust and best_plan.win < 1 - 1e-8:
            return max(shortlist(ranked), key=lambda plan: (after_check(plan, spent), rank(plan)))
        return best_plan
    exact = best(tuple(worlds), can[1], 0, frozenset(revealed))
    if not simulation or exact.bust or exact.win >= 1 - 1e-8:
        return exact
    # Compare different spending patterns. Never let rollouts override safety
    # or a forced immediate win. Re-check the previous suffix against new evidence.
    selected = shortlist(candidates)
    if evaluator is not None:
        # Admit scores only. Neither actions nor safety proofs come from the model.
        scored = [replace(plan, forecast=evaluator(plan)) for plan in selected]
        return max(scored, key=lambda plan: (plan.forecast.score, rank(plan)))
    def evaluate(plan):
        forecast = simulation.forecast(paths=plan.paths)
        bonus = 6 if preferred and plan.steps == preferred else 0
        return replace(plan, forecast=forecast, utility=plan.utility + .65 * forecast.score + bonus)
    return max(map(evaluate, selected), key=rank)


def challenge_offer(s, rolls, reason, *, proof=None):
    """Prefer low cups early, keep draws affordable and pause before unsafe commitments."""
    p = s["player"]
    price = change_price(s)
    can = usable(s["tricks"], s.get("coin_stop_supported", False))
    vals = sorted(d["alcohol"] for d in s["offered_drinks"])
    room = p["limit"] - p["alcohol"]
    allowed = price is not None and 0 <= price <= s["coins"] and rolls < 7
    bonus = sum(max(0, c.get("alcohol_delta", 0)) for c in s["tricks"])
    if vals[-1] + bonus >= room:
        plan = proof or solve(s, deals(s["offered_drinks"]))
        if plan.forced_draw:
            return None
        if plan.bust:
            if allowed and price <= 60 and (not price or s["coins"] - price >= 150):
                return "连战优先保命"
            raise ValueError("无安全选杯，达到换酒预算，暂停在酒单")
        if plan.win >= 1 - 1e-8:
            return None
    if (allowed and vals[0] + bonus >= room - 1 and not (can[6] or can[8] or can[9])
            and (price == 0 or (price <= 60 and s["coins"] - price >= 150))):
        # A safe cup now may leave no room even for the weakest next drink.
        if (proof or solve(s, deals(s["offered_drinks"]))).win < 1 - 1e-8:
            return "留出下一杯的安全余量"
    if not allowed:
        return None
    if p["limit"] <= 24:
        if can[1] and vals[0] <= 1 and vals[1] >= 5:
            return None
        if not price and vals[1] >= 5 and not can[1] and not can[8]:
            return "连战初期降低盲选风险"
        if vals[-1] < room and (room <= 6 or price):
            return None
    if price and s["coins"] - price < 300:
        return None
    return reason
