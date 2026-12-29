"""Strict public-information handoff for a running 99 challenge, never a save restore."""
from collections import Counter
import json
from pathlib import Path

from runner.policy import planner
from pgst_mcp.card_rules import opened_drink, public_triple, visible_glasses


CARDS = "WB_MainGame_BeforeStart_V2_C"
CHOICE = "WB_Choise_C"


def automatic_drink(s):
    """The game skips the card panel if no active card can actually be paid for."""
    glasses = s.get("glasses") or ()
    targets = [c.get("target") for c in s.get("action_candidates", ()) if c["action"] == "choose_glass"]
    if (s.get("ui") or s.get("event_scene") or s.get("coin_flip") or s.get("reverse_selection")
            or (s.get("discard") or {}).get("required") or len(glasses) != 3
            or len(targets) != 3 or set(targets) != {1, 2, 3}
            or any(c.get("face_down") for c in s.get("tricks", ()))):
        return False
    cards = planner.usable(s.get("tricks", ()), s.get("coin_stop_supported", False))
    return (not cards or (set(cards) == {1} and all(g.get("opened") for g in glasses))
            or (type(s.get("coins")) is int and
                0 <= s["coins"] < planner.skill_tax(r["id"] for r in s.get("bartender_tricks", ()))))


def board_ready(s):
    return (len(s.get("glasses") or ()) == 3 and not s.get("coin_flip")
            and not (s.get("discard") or {}).get("required")
            and (s.get("ui") or {}).get("widget") == CARDS
            and any(c["action"] == "start_duel" for c in s.get("action_candidates", ())))


def entry(s):
    """Only states with a complete decision left can start a new client."""
    if (not s.get("active") or s.get("game_level") != 5 or not s.get("state_id")
            or s.get("event_scene") or s.get("inspection") != "ok" or s.get("coin_flip")):
        return None
    widget = (s.get("ui") or {}).get("widget")
    if widget == CHOICE and not s.get("glasses") and (
            len(s.get("offered_drinks") or ()) == 3 or s.get("fam_offer")):
        return "offer"
    discard = s.get("discard") or {}
    if widget == CARDS and discard.get("required") and not discard.get("selected"):
        return "discard"
    if board_ready(s):
        return "board"
    if (automatic_drink(s) and all(g.get("opened") for g in s["glasses"])
            and s.get("match_instance") and (s.get("selection") or {}).get("kind") == "BCS_Glass"):
        return "revealed"
    return None


def intro(s):
    return (s.get("game_level") == 5 and s.get("run_round") == 1 and s.get("level_wins") == 0
            and s.get("turn") == 0 and s.get("active") and s.get("inspection") == "ok" and s.get("state_id")
            and not s.get("offered_drinks") and not s.get("glasses") and not s.get("fam_offer")
            and not s.get("event_scene") and not s.get("coin_flip")
            and all((s.get(k) or {}).get("alcohol") == 0 for k in ("player", "bartender")))


def tutorial(s):
    if not intro(s) or (s.get("ui") or {}).get("widget") != "WB_TutorialDialog_C":
        return None
    controls = s.get("controls", [])
    if len(controls) != 1 or not any(x.get("name") == "Text_Title" and x.get("text") == "地狱的99场对决"
                                    for x in s.get("labels", [])):
        return None
    c = controls[0]
    if (c.get("name") == "OkButton" and c.get("label") == "OK" and c.get("trick_id") is None
            and isinstance(c.get("index"), int) and any(x.get("action") == "activate_control"
            and x.get("target") == c["index"] for x in s.get("action_candidates", []))):
        return c["index"]
    return None


def fresh_start(s):
    """Conservative live-cohort gate. Never count a resumed segment as a new attempt."""
    return (s.get("game_level") == 5 and s.get("run_round") == 1 and s.get("turn") == 0
            and s.get("level_wins") == 0 and s.get("player_level") == 1 and s.get("xp") == 0
            and s.get("coins") == 300 and not s.get("tricks") and not s.get("glasses")
            and not s.get("fam_offer") and s.get("active") and s.get("inspection") == "ok"
            and (s.get("player") or {}).get("limit") == 15
            and (s.get("bartender") or {}).get("limit") == 9
            and all((s.get(k) or {}).get("alcohol") == 0 for k in ("player", "bartender")))


class Handoff:
    def __init__(self, path=None):
        self.path = Path(path) if path else None
        self.observations = []
        self.last = {}

    def begin(self):
        self.observations = []

    def record(self, glasses, skill, target):
        """Called only after the Bot has verified the action and observed the new board."""
        visible = [[slot, *pair] for slot, pair in sorted(visible_glasses(glasses).items())]
        self.observations.append([skill, target, visible])

    def _posterior(self, offer, glasses):
        worlds = planner.deals(offer)
        if len(self.observations) > 10:
            raise ValueError("交接记录超出单回合行动上限")
        for k, i, visible in self.observations:
            if k not in (1, 4, 8, -8) or i not in (0, 1, 2):
                raise ValueError("未知的交接动作")
            revealed = {slot: (bottle, degree) for slot, bottle, degree in visible}
            if (len(revealed) != len(visible) or not revealed.keys() <= {1, 2, 3}
                    or i + 1 not in revealed):
                raise ValueError("交接记录中无已核验的目标杯")
            if abs(k) == 8 and revealed[i + 1][0] != (30 if k < 0 else 40):
                raise ValueError("停币结果与交接记录不一致")
            evidence = [dict(slot=j, opened=True, drink=dict(id=b), modified_alcohol=v)
                        for j, (b, v) in revealed.items()]
            worlds = planner.observe(worlds, evidence, None if k == 1 else i, blessing=k == 4)
        if not set(revealed_slot for _, _, step in self.observations for revealed_slot, _, _ in step
                   ) <= {g["slot"] for g in glasses if g.get("opened")}:
            raise ValueError("当前翻开的杯位与交接记录不符")
        return planner.observe(worlds, glasses)

    def _write(self, s, phase, **fields):
        data = dict(version=1, state_id=s["state_id"], phase=phase,
                    match=[s.get(k) for k in ("game_level", "run_round", "level_wins", "lp", "turn", "match_instance")],
                    **fields)
        if self.path is None:
            self.last = data
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, allow_nan=False), encoding="utf8")
        tmp.replace(self.path)

    def pending(self, s, action, rolls=0):
        self._write(s, "pending", action=action, rolls=rolls, rules=bool(s.get("fam_offer")))

    def ready(self, s, rolls, offer=None, worlds=None):
        kind = entry(s)
        if not kind or kind == "revealed":
            return
        public = None
        if kind == "board" and offer and worlds:
            # Keep the unordered offer only when the confirmed observations
            # and current visible glasses reproduce the complete posterior.
            try:
                expected = self._posterior(offer, s["glasses"])
            except ValueError:
                expected = ()
            if Counter(expected) == Counter(worlds):
                public = public_triple(offer)
        self._write(s, kind, rolls=rolls, rules=bool(s.get("fam_offer")), offer=public, observations=self.observations if public else [])

    def read(self):
        if self.path is None:
            return self.last
        if not self.path.exists():
            return {}
        if self.path.stat().st_size > 4096:
            raise ValueError("连战交接记录大小异常")
        saved = json.loads(self.path.read_text(encoding="utf8"))
        if not isinstance(saved, dict) or saved.get("version") != 1:
            raise ValueError("连战交接记录格式异常")
        return saved

    def check_pending(self, s):
        record = self.read()
        if record.get("phase") == "pending" and record["state_id"] == s.get("state_id"):
            raise ValueError("上一动作结果未确认，同一局面不重发")
        return record

    def recover(self, s):
        self.begin()
        saved = self.check_pending(s)
        kind = entry(s)
        if not kind:
            raise ValueError("当前不在可接手的稳定决策点")
        same = saved.get("match") == [s.get(k) for k in
                                      ("game_level", "run_round", "level_wins", "lp", "turn", "match_instance")]
        exact = same and saved.get("state_id") == s.get("state_id") and saved.get("phase") == kind
        if kind == "offer":
            if not s.get("fam_offer"):
                public_triple(s["offered_drinks"])
            # Keep paid reroll limits even when the changed offer is already on screen.
            prior = same and saved.get("rules") == bool(s.get("fam_offer")) and saved.get("action") == "change_offer" and saved.get("phase") == "pending"
            rolls = saved.get("rolls", 0) if exact or prior else 0
            if type(rolls) is not int or not 0 <= rolls <= 7:
                raise ValueError("换酒计数无效")
            return rolls, None, None
        if kind == "discard":
            return 0, None, None
        if (any(not isinstance(g, dict) or type(g.get("slot")) is not int for g in s["glasses"])
                or {g["slot"] for g in s["glasses"]} != {1, 2, 3}):
            raise ValueError("杯位不完整")
        glasses = sorted(s["glasses"], key=lambda g: g["slot"])
        if all(g.get("opened") for g in glasses):
            return 0, None, (tuple(opened_drink(g) for g in glasses),)
        if not exact or not saved.get("offer"):
            raise ValueError("有未翻开的杯子，找不到与当前状态完全匹配的公开酒单")
        offer = [dict(id=k, alcohol=v) for k, v in saved["offer"]]
        self.observations = saved.get("observations", [])
        return 0, offer, self._posterior(offer, glasses)
