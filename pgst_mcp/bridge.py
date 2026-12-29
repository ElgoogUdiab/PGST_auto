"""Single-flight, local file mailbox for the in-game PGST mod."""
from pathlib import Path

import time
from uuid import uuid4
import os

ROOT = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local")) / "PGST_MCP"
OFFER = {"focus_change", "focus_accept", "accept_offer", "change_offer"}
GLASS = {"choose_glass", "focus_glass"}
CARD = {"play_drink", "use_trick"}
CONTROL = {"focus_control", "activate_control"}
PANEL = {"return_panel", "next_panel", "previous_panel"}
STAGE = {"start_duel", "confirm_discard"}
COIN = {"coin_water":30, "coin_spirit":40}
ROUTE = {"route_inspect","route_open","route_buy","route_next","route_button","route_draw"}
RETRY = {"retry_inspect","retry_open","retry_buy","retry_next","retry_button","retry_back"}


def cold_blocked(state, action, target):
    if action == "use_trick":
        return target == 3
    if action != "activate_control":
        return False
    if (state.get("discard") or {}).get("required",0)>0:
        return False
    return any(x["index"] == target and x.get("trick_id")==3 for x in state.get("controls",[]))


def resolve(state, action, state_id, target, slot):
    blocked = (not state.get("active") or state["event_scene"]) and action not in CONTROL | PANEL
    if blocked or not state_id or state.get("state_id") != state_id:
        raise ValueError("No active battle, event in progress or stale state. Read battle_state again.")
    if cold_blocked(state,action,target):
        raise ValueError("使用冷静会损失永久上限，已禁止。可在弃牌阶段弃掉。")
    if action in COIN:
        flip=state.get("coin_flip",{})
        if (not state.get("coin_stop_supported") or flip.get("mode")!="spinning"
                or target is not None or slot is not None):
            raise ValueError("Requires a spinning Heaven/Hell coin. Omit target and slot.")
        return flip["slot"]
    if state.get("coin_flip"):
        raise ValueError("Wait for Heaven/Hell to settle or choose a coin outcome")
    if action in PANEL | STAGE:
        if target is not None or slot is not None:
            raise ValueError("Panel and stage actions take no target")
        if action not in state.get("panel_commands",[]) and {"action":action} not in state.get("action_candidates",[]):
            raise ValueError("Action not present in this state")
        return 0
    if action in CONTROL:
        if slot is not None or not any(c["index"]==target for c in state.get("controls",[])):
            raise ValueError("Invalid control index")
        return target
    if action in OFFER:
        if ("offered_drinks" not in state and "fam_offer" not in state) or target is not None or slot is not None:
            raise ValueError("Offer actions require the offer screen and no target or slot")
        return 0
    if "offered_drinks" in state or not target or target < 1:
        raise ValueError("Wait for a playable target")
    if action in GLASS:
        if slot is not None or not any(g["slot"] == target for g in state["glasses"]):
            raise ValueError("Use target for the 1-based glass slot")
        return target
    if action not in CARD:
        raise ValueError("Unknown battle action")
    cards = state["hand" if action == "play_drink" else "tricks"]
    matches = [i for i,c in enumerate(cards,1) if c and c["id"] == target and slot in (None,i)]
    if len(matches) != 1:
        raise ValueError("No unique matching card. For duplicates also pass the 1-based slot.")
    card = cards[matches[0]-1]
    if card.get("sealed") or not card.get("selectable", True):
        raise ValueError("Trick unavailable")
    return matches[0]


def _read_response(reply,deadline):
    """Retry only reading our unique response, never the requested action."""
    while time.monotonic()<deadline:
        try:
            if reply.exists():
                return reply.read_text(encoding="utf8",errors="replace")
        except (PermissionError,FileNotFoundError):
            # Windows may briefly hold a sharing lock after the Mod renames
            # the completed reply. The original receipt stays authoritative.
            pass
        time.sleep(.025)
    return None


def _remove_transient(path):
    for attempt in range(6):
        try:
            path.unlink(missing_ok=True)
            return
        except PermissionError:
            if attempt==5:
                raise
            time.sleep(.025)


def exchange(command, target, world, phase, turn, widget, gi, data, timeout=3.0):
    if command not in OFFER | GLASS | CARD | CONTROL | PANEL | STAGE | COIN.keys() | ROUTE | RETRY | {"ping","inspect"}:
        raise ValueError("Not a PGST command")
    import msvcrt
    ROOT.mkdir(exist_ok=True)
    tag = uuid4().hex
    tmp = ROOT / (tag+".writing")
    req = ROOT / "request"
    reply = ROOT / (tag+".reply")
    with (ROOT / "channel.lock").open("a+b") as lock:
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        try:
            args = (tag, int(time.time())+(4 if command in COIN else 2), command, target or 0, world, phase, turn, widget, gi, data)
            tmp.write_text(" ".join(map(str,args)), encoding="ascii")
            tmp.replace(req)
            end = time.monotonic()+timeout
            result=_read_response(reply,end)
            if result is not None:
                if result.startswith("ok "):
                    return result[3:]
                raise RuntimeError(f"PGST mod: {result}. Recheck state before retrying.")
            if req.exists():
                raise TimeoutError("PGST mod did not claim request. Check bridge_status after restart.")
            raise TimeoutError("Mod claimed request but outcome unknown. Do not retry without checking state.")
        finally:
            for path in (tmp, req, reply):
                _remove_transient(path)


def dispatch(game, state, action, target, slot):
    match = game.subsystem(game.world+0x9f0, "BCS_MainGameSubsystem")
    if not match:
        raise ValueError("Match ended")
    if action in COIN:
        index,coin,glass,ability=game.coin_target
        if slot!=index or game.pointers(game.q(match+0x1e8)+0x310)[slot-1]!=glass:
            raise ValueError("Coin glass changed")
        return exchange(action,slot,game.world,state["phase"],state["turn"],
                        coin,glass,ability,timeout=5.5)
    data = 0
    if action in CONTROL:
        data = game.controls[slot]
    elif action in GLASS:
        data = game.pointers(game.q(match+0x1e8)+0x310)[slot-1]
    elif action in CARD:
        addr = match+0x1f0 if action == "play_drink" else game.pr+0x300
        data = game.pointers(addr)[slot-1]
        if not data or game.i(data+52) != target:
            raise ValueError("Card changed")
    return exchange(action, target, game.world, state["phase"], state["turn"],
                    game.widget_address, game.gi, data)
