"""Offline fresh starts. Use only public prompts, with a separate controller per seed."""
from sim99 import Move, play
from sim99.economy import shop_rows
from sim99 import public
from runner.policy.decisions import Strategy, proposal, unlocked
from runner.policy.shop import Visit


class Adapter:
    def __init__(self):
        self.agent = Strategy()
        self.shop = Visit()
        self.catalog = None
        self.run = None

    def __call__(self, q):
        v = q.view
        if q.kind in ("result", "return"):
            return None
        if q.kind == "mirror":
            return True
        if q.kind == "shop":
            s = shop_rows(v.run, q.stock, q.count)
            for x in s["spots"]:
                if x["soul"] in q.bought:
                    x.update(used=True, ready=False)
            item = self.shop.select(s)
            if item and self.shop.left is not None:
                self.shop.left = self.shop.left[1:]
            return item["soul"] if item else None
        if self.run is not v.run:
            self.run = v.run
            self.catalog = unlocked(public.collection(v))
        s = public.snapshot(v)
        s["state_id"] = "public"
        if q.kind == "discard":
            s["discard"] = dict(required=q.count)
            return self.agent.discard(s, self.catalog)
        if q.kind == "board":
            s["glasses"] = public.glasses(v)
            plan = self.agent.board(s, self.catalog, v.worlds)
            return Move(*plan.steps[0])
        public.quote(s, q)
        if q.kind == "rules":
            return proposal(s, self.catalog, v.rolls)
        return self.agent.offer(s, self.catalog, v.rolls)


def evaluate(seed, through=99, *, trace=False):
    return play(seed, Adapter(), through=through, trace=trace)
