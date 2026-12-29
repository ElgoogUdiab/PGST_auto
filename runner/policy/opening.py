"""Continuation on the two opening levels and before the first candle."""
from functools import lru_cache
from runner.policy.race import SeriesAgent
from runner.policy.tables import PROFILES, LIVE_PRICES, RaceTable
from runner.weights import PHASES

PROFILES_BY_STATE = {v: k for k, v in PROFILES.items() if k not in ("series99", "standard")}


@lru_cache(None)
def opening_table(name):
    table = RaceTable("early/" + name)
    if (table.meta.get("free") != 1 or table.profile != name or table.prices != LIVE_PRICES
            or table.meta["limit"] != 13 + table.capacity):
        raise ValueError("开局估值表与当前规则不符")
    return table


@lru_cache(20)
def phased(name, phase):
    table = RaceTable(f"early/{name}-{phase}")
    if table.profile != name or table.meta.get("phase") != phase or table.meta["goal"] != PHASES[name]:
        raise ValueError("事件阶段与开局表不符")
    return table


class Opening(SeriesAgent):
    """Only used at levels one and two, before earning any candle."""
    turn = 0

    def table_for(self, sim):
        name = PROFILES_BY_STATE.get((tuple(sorted(sim.drinks)), sim.capacity))
        if (name and sim.limit == 13 + sim.capacity and sim.goal <= 34 and not sim.offset
                and not any(c.get("rank") for c in sim.cards.values())):
            return opening_table(name)
        return super().table_for(sim)

    def board(self, s, sim, worlds, opened=(), preferred=()):
        self.turn = s["turn"]
        return super().board(s, sim, worlds, opened, preferred)

    def continuation(self, sim, gap, a, cards, coins, stage=0):
        table = self.table_for(sim)
        if table.meta.get("free") and sim.goal <= PHASES.get(table.profile, 0) and sim.rules <= {14, 15, 19}:
            phase = (self.turn + 1) % 3 if not stage else 3 if 14 in sim.rules else self.turn % 3
            values = phased(table.profile, phase)
            return values.lookup(gap, a, (k for k in cards if k != 201), coins, stage)
        return super().continuation(sim, gap, a, cards, coins, stage)
