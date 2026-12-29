"""Read-only adapter from public battle data to one verified recommendation.

There is no UI or MCP client here. A caller can display the proof or act on
the first move only. A subsequent decision needs a fresh public observation.
"""
from dataclasses import asdict, dataclass

from runner.policy import planner
from pgst_mcp.card_rules import FAM, public_drink, public_triple, visible_glasses
from sim99.data import require
from sim99.economy import CONST
from sim99.resolve import Context, branches, delta, raw_worlds, modifiers
from runner.policy.tactics import Pick, Value, search


@dataclass(frozen=True)
class Recommendation:
    pick: Pick
    proof: dict

    def plan(self):
        sel = self.pick.move
        q = self.pick.score
        words = ("保胜" if q.certain_win else "必平重赛" if q.certain_draw else
               "保住本回合" if q.safe else "无保底解，争取生还或平局")
        return planner.Plan(((sel.skill, sel.target),), q.value, q.win, q.over, q.loss + q.fatal,
                            "公开分支复核，" + words, forced_draw=q.certain_draw)


def validate(s):
    require(s.get("game_level") == 5 and s.get("active") and s.get("inspection") == "ok"
            and s.get("state_id") and not any(s.get(k) for k in ("event_scene", "coin_flip",
            "reverse_selection", "fam_offer")), "unexpected battle phase")
    require(type(s.get("lp")) is int and 0 <= s["lp"] <= 3 and type(s.get("coins")) is int
            and 0 <= s["coins"] <= 999 and 1 <= s["run_round"] <= 99, "unknown resources")
    require(s["rule_context"].get("overkill_margin") == CONST["margin"], "unknown overkill line")
    rules = tuple(x["id"] for x in s["bartender_tricks"])
    require(set(rules) <= FAM.keys() and len(rules) == len(set(rules)) <= 2 and
            16 not in rules, "unsupported rule or face-down shuffle")
    for who in ("player", "bartender"):
        person = s[who]
        require(not person.get("busted") and 0 <= person["alcohol"] < person["limit"],
                "unsettled meters")
    cards = s["tricks"]
    require(len(cards) <= 10, "unrecognized hand")
    for c in cards:
        k = c.get("id")
        require(type(k) is int and k in (*range(1, 11), *range(101, 105), *range(201, 205))
                and not c.get("face_down"), "unknown or hidden card")
        require(bool(c.get("passive")) == (k > 100) and (c.get("alcohol_delta") or 0) == delta((k,)),
                "unverified passive")
    return rules


def recommend(s, worlds=None, opened=(), *, max_nodes=6000, protect17=True):
    rules = validate(s)
    player, foe = s["player"], s["bartender"]
    a, b = player["alcohol"], foe["alcohol"]
    if worlds is None:
        require(not s.get("glasses") and not opened, "missing offer")
        worlds = raw_worlds(public_triple(s["offered_drinks"]))
    else:
        glasses = s.get("glasses", [])
        require(len(glasses) == 3 and all(g.get("opened") or
                (not g.get("drink") and g.get("modified_alcohol") is None) for g in glasses),
                "unopened information is not allowed")
        seen = visible_glasses(glasses)
        require({j + 1 for j in opened} == set(seen) and all(
                all(row[j - 1] == value for j, value in seen.items()) for row in worlds),
                "reveal does not match public history")
    require(1 <= len(worlds) <= 6 and all(len(w) == 3 for w in worlds), "invalid information set")
    worlds = tuple(tuple(public_drink(k, v) for k, v in w) for w in worlds)
    cards = s["tricks"]
    hand = tuple(c["id"] for c in cards)
    ranks = {}
    disabled = []
    for j, c in enumerate(cards):
        if not planner.usable([c], s.get("coin_stop_supported", False)):
            disabled.append(j)
            continue
        lv = planner.level(c)
        require(ranks.setdefault(c["id"], lv) == lv, "inconsistent card ranks")
    ctx = Context(a, b, player["limit"], foe["limit"], delta(hand), rules, protect17, modifiers(hand))
    value = Value(s.get("xp") or 0, s["lp"])
    result = search(ctx, worlds, opened, hand, ranks, s["coins"], sealed=tuple(disabled),
                  value=value, max_nodes=max_nodes)
    score = result.score
    proof = dict(rules=rules, worlds=len(worlds), nodes=result.nodes, exhaustive=result.exhaustive,
               protection=bool(protect17 and 17 in rules), lp=s["lp"],
               move=asdict(result.move), score=asdict(score), safe=score.safe,
               certain_draw=score.certain_draw, certain_win=score.certain_win)
    return Recommendation(result, proof)


def fallback17(s, worlds, opened, protected):
    """Explicit last-chance mode only. No success assumptions about a missed callback.

    Check both interpretations of a nonstandard drink (e.g. a broken glass).
    If the ordinary model gives a safe drink, never replace it by a deliberate
    loss. Refuse whenever a worse interpretation could exceed the fatal line.
    """
    rules = validate(s)
    if (17 not in rules or protected.pick.score.safe or not protected.proof.get("protection")
            or not protected.pick.exhaustive or protected.pick.score.fatal):
        return None
    is_menu = worlds is None
    nominal = recommend(s, worlds, opened, protect17=False)
    if not nominal.pick.exhaustive:
        return None
    pick = nominal if nominal.pick.score.safe else protected
    move = pick.pick.move
    if move.skill in (1, 4, 8, -8):
        # A different continuation under the two interpretations is not
        # a proof that the initial setup can safely be shared.
        if nominal.pick.move != protected.pick.move:
            return None
        worst = protected.pick.score.loss
    else:
        if move.skill not in (0, 2, 5, 6, 9):
            return None
        rank = next((planner.level(c) for c in s["tricks"] if c["id"] == move.skill
                   and planner.usable([c])), 0)
        if move.skill and not rank:
            return None
        if is_menu:
            worlds = raw_worlds(public_triple(s["offered_drinks"]))
        me, foe = s["player"], s["bartender"]
        worst = 0.
        for bound in (False, True):
            ctx = Context(me["alcohol"], foe["alcohol"], me["limit"], foe["limit"],
                        delta(c["id"] for c in s["tricks"]), rules, bound,
                        modifiers(c["id"] for c in s["tricks"]))
            end = branches(ctx, worlds, move.skill, move.target, rank)
            if any(r.mine >= r.limit + 10 or r.state == "overloss" for r, ds in end):
                return None
            worst = max(worst, sum(p for (r, ds), p in end.items() if r.state == "loss"))
        if worst > protected.pick.score.loss + 1.e-8:
            return None
    return Recommendation(pick.pick, dict(pick.proof, last_chance=True, worst_loss=worst,
                                         alternate_safe=nominal.pick.score.safe))


def guarded_offer(s, rolls, *, last_chance=False):
    """A narrow fallback for rule 17. Signed budgets still come from the UI."""
    rules = validate(s)
    require(17 in rules and 0 <= rolls <= 7, "not a rule 17 offer")
    price = planner.change_price(s)
    require(price is not None and price >= 0, "no verified change price")
    q = recommend(s)
    score = q.pick.score
    allow = rolls < 7 and (price == 0 or price <= 60 and s["coins"] - price >= 150)
    if not score.decided and allow and (not score.safe or price == 0 and score.value < .47):
        return "梵的祝福，保留上限余量", q
    if not score.safe and last_chance:
        result = fallback17(s, None, (), q)
        if result:
            return None, result
    require(score.safe, "rule 17 has no verified safe path")
    return None, q
