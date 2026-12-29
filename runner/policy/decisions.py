"""Guarded 99. The same decisions are used on both v6 public backends."""
from pgst_mcp.card_rules import public_triple, visible_glasses
from sim99.data import require

from . import advice, check_escape, early_rule, finish, growth, last_chance, next_turn
from . import planner, play_out, quote_review, review, tempo99, triple
from runner.policy.both17 import joint
from runner.policy.opening import Opening
from runner.policy.simulation import Simulation
from runner.policy.survival import SurvivalAgent, restore_water


def unlocked(catalog):
    return {k: tuple(c for c in catalog[k] if c.get("unlocked")) for k in ("drinks", "tricks")}


def proposal(s, catalog, changes):
    """Handle one visible rule quote. Drink and rule replacement counts are independent."""
    offer = s["fam_offer"]
    ids = tuple(item["id"] for item in offer["rules"])
    cost = offer["change_cost"]
    require(offer["identified"] and len(ids) in (1, 2) and type(cost) is int
            and cost >= 0 and 0 <= changes <= 4, "unknown rule or fee")
    if changes >= 4 or cost > s["coins"]:
        return "accept"
    result = bool(review.rule_reason(s, catalog, changes, None))
    if result and ids == (13,) and triple.public_guard(s, catalog, changes):
        result = False
    p = s["player"]
    if (2 <= s["run_round"] <= 8 and not s["lp"] and p["limit"] - p["alcohol"] <= 10):
        early = early_rule.public_policy(s, catalog, changes)
        if early and early["change"] is not None:
            result = early["change"]
    decision = quote_review.review(s, changes, result)
    if decision is not None:
        result = decision.change
    return "change" if result else "accept"


class Strategy:
    """Choose quotes and single public moves. Always reconsider after a reveal."""
    def __init__(self):
        self.opening = Opening()
        self.main = SurvivalAgent()
        self.tempo = tempo99.Tempo99()
        self.preferred = ()

    def discard(self, s, catalog):
        p = s["player"]
        room = p["limit"] - p["alcohol"]
        pool = (d["id"] for d in catalog["drinks"] if d["unlocked"])
        options = planner.discard_options(self.main, pool)
        order = planner.discard_order(s["tricks"], room, **options)
        return tuple(next(order) for _ in range(s["discard"]["required"]))

    def estimate(self, s, catalog):
        agent = self.opening if s["player_level"] <= 2 else self.main
        sim = Simulation(s, catalog, samples=0)
        if agent.supports(s, sim):
            return agent, sim
        return None, Simulation(s, catalog, 96, 4, 42)

    def _quote(self, s, catalog, rolls):
        agent, sim = self.estimate(s, catalog)
        if agent:
            return agent.offer(s, sim, rolls)
        seen = public_triple(s["offered_drinks"])
        edge = sim.forecast(offer=seen).score - sim.forecast().score
        reason = planner.offer_reason(s, rolls, edge)
        if reason == "寻找玛门君度补祝福" and 90 not in sim.drinks:
            reason = None
        return planner.challenge_offer(s, rolls, reason), None, edge

    def _offer(self, s, catalog, rolls, rules):
        opening = review.menu(s, catalog, rolls) if s["run_round"] == 1 else None
        if opening:
            answer, pick = opening
            if answer == "change" or pick.score.safe:
                return answer == "change"
        if 17 in rules:
            try:
                return advice.guarded_offer(s, rolls, last_chance=True)[0]
            except ValueError as exc:
                if str(exc) != "rule 17 has no verified safe path":
                    raise
                if joint(s):
                    return False
                return play_out.retry_offer(s, rolls, exc)
        try:
            if s["player_level"] <= 2:
                return check_escape.guarded_offer(s, lambda: self._quote(s, catalog, rolls))[0]
            return self._quote(s, catalog, rolls)[0]
        except ValueError as exc:
            if "无安全选杯" not in str(exc):
                raise
            if last_chance.after_failed_offer(s, rolls, exc):
                return False
            return play_out.retry_offer(s, rolls, exc)

    def offer(self, s, catalog, rolls):
        self.tempo.pending = None
        self.preferred = ()
        rules = advice.validate(s)
        cost = planner.change_price(s)
        require(0 <= rolls <= 7 and type(cost) is int and cost >= 0, "invalid drink quote")
        decision = "change" if self._offer(s, catalog, rolls, rules) else "accept"
        if s["player_level"] >= 15 and not cost and quote_review.allow_tempo(s):
            decision = tempo99.menu(s, catalog, rolls) or decision
        require(decision == "accept" or rolls < 7 and cost <= s["coins"], "unaffordable change")
        return decision

    def board(self, s, catalog, worlds):
        rules = advice.validate(s)
        visible = visible_glasses(s["glasses"])
        opened = tuple(sorted(j - 1 for j in visible))
        require(1 <= len(worlds) <= 6 and all(len(row) == 3 and
                all(row[i - 1] == pair for i, pair in visible.items()) for row in worlds),
                "inconsistent public cup evidence")
        if 17 in rules:
            rec = advice.recommend(s, worlds, opened)
            if not rec.pick.score.safe:
                rec = (advice.fallback17(s, worlds, opened, rec) or joint(s, worlds, opened)
                     or play_out.choose(s, worlds, opened))
            return rec.plan()

        agent, sim = self.estimate(s, catalog)
        base = (agent.board(s, sim, worlds, opened) if agent else
              planner.solve(s, worlds, opened, simulation=sim))
        if s["player_level"] <= 2:
            base = check_escape.guarded_board(s, worlds, opened, base)
            base = growth.improve(s, worlds, opened, base)
        elif agent and s["player"]["alcohol"] >= 46:
            base = restore_water(s, worlds, opened, base)
        if base.win >= 1. - 1.e-8 or base.forced_draw:
            return finish.improve(s, worlds, opened, base)

        plan, proof = review.board(s, catalog, worlds, opened, base)
        if proof:
            return proof.plan()
        if 2 <= s["run_round"] <= 9:
            alternative = next_turn.review_plan(s, catalog, worlds, opened, plan, .005)
            if alternative:
                return alternative.plan()
        if s["player_level"] >= 15 and quote_review.allow_tempo(s):
            choice = self.tempo.board(s, catalog, worlds, opened, plan, self.preferred)
            self.preferred = choice[0].steps[1:] if choice else ()
            if choice:
                return choice[0]
        else:
            self.tempo.pending = None
            self.preferred = ()
        if plan.steps != base.steps or not base.bust:
            return plan
        rescue = last_chance.rescue(s, worlds, opened)
        return rescue.plan if rescue else play_out.choose(s, worlds, opened).plan()
