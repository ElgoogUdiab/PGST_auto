"""Keep one verified shopping plan per visit. Never increase the approved budget."""
from sim99.data import require
from . import merchant
from runner.policy.shopping import best_soul, shortlist


class Visit:
    def __init__(self):
        self.round = None
        self.left = None
        self.prices = {}
        self.pending = None

    def select(self, s):
        """Decide only after any prior payment has been reconciled."""
        require(1 <= s["round"] < 99 and 0 <= s["coins"] <= 999 and 0 <= s["remaining"] <= 4,
                "unrecognized shop budget")
        if self.round != s["round"]:
            self.__init__()
            self.round = s["round"]
            if self.round <= 8 and s["remaining"] > 0:
                ordered = sorted(s["spots"], key=lambda x: x["id"])
                public = merchant.unpack(dict(s, spots=ordered))
                if public:
                    g, stock = public
                    self.left, _ = merchant.decide(g, stock, s["remaining"], merchant.load_model())
                    self.prices = {x["soul"]: (x["id"], x["cost"]) for x in ordered}
        if self.left is None:
            return best_soul(s)
        if not self.left:
            return None
        item = self.left[0]
        available = [x for x in shortlist(s) if x["soul"] == item and
                   (x["id"], x["cost"]) == self.prices[item]]
        require(len(available) == 1, "shopping plan no longer valid")
        return available[0]

    def propose(self, s):
        candidates = s.get("action_candidates", [])
        if self.pending:
            k, spot, cost, coins, owned, visits = self.pending
            if s.get("verified"):
                require(s["verified"] == dict(soul=k, cost=cost) and s["coins"] == coins - cost
                        and s["owned"].get(k, 0) == owned + 1 and visits - s["remaining"] in (0, 1),
                        "purchase receipt mismatch")
                if self.left is not None:
                    require(self.left and self.left[0] == k, "out-of-order purchase")
                    self.left = self.left[1:]
                self.pending = None
            elif any(a["action"] == "buy" for a in candidates):
                require(s["coins"] == coins and (s.get("pending") or {}).get("soul") == k and
                        any(x["id"] == spot and x["cost"] == cost and x["soul"] == k and x["bound"]
                            for x in s["spots"]), "purchase quote changed")
                chosen = dict(action="buy", target=spot)
                require(chosen in candidates, "wrong purchase control")
                return chosen
            elif any(a["action"] == "open" for a in candidates):
                raise ValueError("missing purchase receipt")
        if not candidates:
            return None
        if candidates[0]["action"] != "open":
            require(len(candidates) == 1 and candidates[0]["action"] in ("button", "next"),
                    "unwitnessed purchase or ambiguous route")
            return candidates[0]
        require(s["won"] and s["exploring"] and s["wins"] == s["round"], "not a verified victory")
        item = self.select(s)
        selected = dict(action="open", target=item["id"] if item else 13)
        require(selected in candidates, "shop or stool not ready")
        if item:
            k = item["soul"]
            self.pending = (k, item["id"], item["cost"], s["coins"], s["owned"].get(k, 0), s["remaining"])
        return selected
