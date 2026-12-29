"""PGST v6 Windows backend. One backend instance per stdio process."""
import time
import json
from hashlib import sha256
from pathlib import Path

import win32api
import win32gui as gui
import win32process

from . import actions, bridge, card_rules as rules, challenge, draw, retry
from .live import Live, Unavailable

GAME = "PUKEY_GODDESS_SHOT_TRICK"

def matches(h, exe):
    try:
        if not gui.IsWindowVisible(h) or gui.GetClassName(h) != "UnrealWindow":
            return False
        pid = win32process.GetWindowThreadProcessId(h)[1]
        proc = win32api.OpenProcess(0x410, False, pid)
        try:
            return Path(win32process.GetModuleFileNameEx(proc, 0)) == exe
        finally:
            proc.Close()
    except win32api.error:
        return False


def window(exe):
    found = []
    gui.EnumWindows(lambda h, _: found.append(h) if matches(h, exe) else None, None)
    return max(found, key=lambda h: gui.GetClientRect(h)[2], default=None)


def sample(game):
    state = game.battle()
    if state["active"] or (state.get("mode")=="transition" and game.widget_address):
        try:
            actions.inspect(game, state)
        except (RuntimeError, OSError, ValueError, IndexError) as exc:
            state.update(inspection=str(exc),action_candidates=[],controls=[],labels=[])
            return state
        rules.enrich_battle(game,state)
        state["action_candidates"] = [
            a for a in state["action_candidates"]
            if not bridge.cold_blocked(state, a["action"], a.get("target"))
        ]
        stable = {k:v for k,v in state.items() if k not in ("sampled_utc","labels")}
        if state.get("offered_drinks"):
            stable["change_prices"]=[x["text"] for x in state.get("labels",[])
                                     if x.get("name")=="TextBox_UseCoin_Left_01"]
        raw = json.dumps([game.pid, game.world, game.widget_address,game.controls,game.coin_target,stable], sort_keys=True)
        state["state_id"] = sha256(raw.encode()).hexdigest()[:20]
        if state.get("game_level")==5:
            state["match_instance"] = sha256(json.dumps(
                [game.pid, game.world, state.get("run_round"), state.get("level_wins")]).encode()).hexdigest()[:20]
    return state


def verify_coin(game, state, callback, action, index, wait_ms, observer=None):
    desired = bridge.COIN[action]
    before=next(((g.get("drink") or {}).get("id") for g in state.get("glasses",())
                 if g.get("slot")==index and g.get("opened")),None)
    outcome = dict(requested_id=desired,slot=index,actual_id=None,verified=False,status="pending")
    result = dict(callback=callback,coin_result=outcome,after=None)
    _,_,glass,_ = game.coin_target
    deadline = time.monotonic()+6
    time.sleep(wait_ms/1000)
    try:
        while True:
            match=game.subsystem(game.world+0x9f0,"BCS_MainGameSubsystem")
            if (game.q(game.base+0x899E630)!=game.world or not match or
                    game.i(match+0x37c)!=state["turn"] or
                    glass not in game.pointers(game.q(match+0x1e8)+0x310)):
                outcome["status"]="target_lost"
                break
            if game.flag(glass+0x2ed):
                after=(observer or sample)(game)
                visible=next((g for g in after.get("glasses",[]) if g["slot"]==index and g["opened"]),None)
                actual=(visible.get("drink") or {}).get("id") if visible else None
                if actual in (30,40) and after.get("inspection")=="ok" and not after.get("coin_flip"):
                    current=game.pointers(game.q(match+0x1e8)+0x310)
                    if not 1<=index<=len(current) or current[index-1]!=glass:
                        outcome["status"]="target_lost"
                        break
                    # Stopping the coin clears the indicator before replacing
                    # an *already opened* glass. The old water/spirit can still
                    # be rendered during this gap, even on a valid callback.
                    # Poll the same actor, never dispatch a second stop.
                    ready=any(c["action"] in ("start_duel","choose_glass")
                              for c in after.get("action_candidates",()))
                    if actual==before and (actual!=desired or not ready) and time.monotonic()<deadline:
                        time.sleep(.2)
                        continue
                    if actual==before and not ready:
                        break
                    outcome.update(actual_id=actual,verified=actual==desired,
                                   status="verified" if actual==desired else "mismatch")
                    result["after"]=after
                    return result
            if time.monotonic()>=deadline:
                break
            time.sleep(.15)
        result["after"]=(observer or sample)(game)
    except (Unavailable, OSError, win32api.error, ValueError) as exc:
        result["error"]=str(exc)
    return result




class WindowsGame:
    backend = "game"

    def __init__(self, root):
        self.exe = (Path(root).resolve() / GAME / "Binaries" / "Win64" / f"{GAME}-Win64-Shipping.exe")
        self.route = challenge.Route()
        self.retry = retry.Server(allow_over=True)

    def live(self):
        return Live(window(self.exe), self.exe)

    def observe(self, game):
        state = sample(game)
        self.retry.observe(game, state)
        return state

    def game_status(self):
        h = window(self.exe)
        return dict(window_found=bool(h), foreground=bool(h and h == gui.GetForegroundWindow()),
                    minimized=bool(h and gui.IsIconic(h)), transport="UE4SS",
                    input_simulation=False, glass_visibility="opened_only")

    def card_collection(self):
        with self.live() as game:
            return rules.enrich_inventory(game, game.inventory())

    def bridge_status(self):
        try:
            with self.live() as game:
                message = bridge.exchange("ping", 0, game.world, 0, 0, 0, 0, 0)
        except (OSError, RuntimeError, win32api.error) as exc:
            message = str(exc)
        ok = message == "connected_v6"
        return dict(connected=ok, message=message, coin_stop_supported=ok,
                    challenge_supported=ok, round_soul_checks=ok, candle_retry=ok)

    def battle_state(self, previous_state_id=None, timeout_ms=0):
        end = time.monotonic() + timeout_ms / 1000
        while True:
            with self.live() as game:
                state = self.observe(game)
            if not previous_state_id or state.get("state_id") != previous_state_id or time.monotonic() >= end:
                return state
            time.sleep(min(.35, max(0, end-time.monotonic())))

    def battle_act(self, action, state_id, target=None, slot=None, wait_ms=400):
        h = window(self.exe)
        with Live(h, self.exe) as game:
            state = self.observe(game)
            if state.get("inspection") != "ok":
                raise ValueError("Inspection failed")
            index = bridge.resolve(state, action, state_id, target, slot)
            callback = bridge.dispatch(game, state, action, target, index)
            self.retry.sent(game, state, action)
            if action in bridge.COIN:
                return verify_coin(game, state, callback, action, index, wait_ms, self.observe)
        time.sleep(wait_ms/1000)
        try:
            with Live(h, self.exe) as game:
                return dict(callback=callback, after=self.observe(game))
        except (Unavailable, OSError, win32api.error) as error:
            return dict(callback=callback, after=None, error=str(error))

    def retry_state(self):
        with self.live() as game:
            return self.retry.read(game)[0]

    def retry_act(self, state_id, action, target=0):
        with self.live() as game:
            return self.retry.act(game, state_id, action, target)

    def _inspect_route(self, game):
        r, h = self.route.read(game)
        if r.get("round") == 99 and r.get("wins") == 98 and not r.get("exploring"):
            r["final_draw_supported"] = bridge.exchange("ping", 0, game.world, 0, 0, 0, 0, 0) == "connected_v6"
        return r, h

    def challenge_state(self):
        with self.live() as game:
            return self._inspect_route(game)[0]

    def challenge_act(self, state_id, action, target=0):
        with self.live() as game:
            return self.route.act(game, state_id, action, target)

    def final_draw_next(self, state_id, battle_id):
        with self.live() as game:
            s = self.observe(game)
            r, h = self._inspect_route(game)
            if s.get("state_id") != battle_id or r.get("state_id") != state_id or not draw.dialogue(s, r):
                raise ValueError("决胜战双方爆量或对白未确认")
            result = bridge.exchange("route_draw", 0, game.world, 99, r["request"], h["ui"], game.gi, h["token"])
            return dict(action="next", target=0, result=result)
