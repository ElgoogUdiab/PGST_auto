"""Convert the read-only game-thread reply into targets for a single snapshot."""
from . import bridge


def inspect(game, state):
    game.controls = {}
    packet = bridge.exchange("inspect", 0, game.world, state["phase"], state["turn"],
                             game.widget_address, game.gi, 0)
    lines = packet.split("\n")
    if lines[0] != "v3":
        raise ValueError("Mod needs update")
    state["coin_stop_supported"]=True
    game.coin_target=None
    controls, labels, actions = [], [], []
    matched_offers = set()
    def add(action, **kw):
        if (state["active"] and not state["event_scene"]) or action in bridge.CONTROL:
            actions.append(dict(action=action, **kw))
    if "offered_drinks" in state:
        for action in sorted(bridge.OFFER):
            add(action)
    for line in lines[1:]:
        kind, *v = line.split("\t")
        if kind=="coin":
            mode,index,coin,glass,ability=v
            slot=int(index)
            if not state["coin_stop_supported"] or mode not in ("spinning","fallback","settling"):
                raise ValueError("Unknown coin mode")
            if not any(g["slot"]==slot for g in state["glasses"]):
                raise ValueError("Coin glass changed")
            game.coin_target=(slot,int(coin),int(glass),int(ability))
            state["coin_flip"]=dict(mode=mode,slot=slot)
            actions.clear()
            if mode=="spinning":
                for action in sorted(bridge.COIN):
                    add(action)
            state.update(controls=[], labels=[], action_candidates=actions, panel_commands=[], inspection="ok")
            return
        elif kind == "label":
            labels.append(dict(name=v[0], text=v[1]))
        elif kind == "control":
            pointer, cls, name, text, skill, focused = v
            index = len(controls)+1
            game.controls[index] = int(pointer)
            controls.append(dict(index=index, name=name, type=cls, label=text,
                                 trick_id=int(skill) or None, focused=focused=="1"))
            for command in sorted(bridge.CONTROL):
                add(command, target=index)
        elif kind == "duel":
            add("start_duel")
        elif kind == "discard":
            state["discard"] = dict(selected=int(v[1]), required=int(v[2]), can_confirm=v[0]=="1")
            if v[0]=="1":
                add("confirm_discard")
        elif kind == "glass":
            slot = int(v[0])
            if any(g["slot"]==slot for g in state["glasses"]):
                for action in sorted(bridge.GLASS):
                    add(action, target=slot)
        elif kind in ("drink","trick","offer"):
            slot, actual_id, name, description, selectable = v
            if kind=="offer":
                # Lua reports deck positions, while the public offer is an unordered combination.
                cards = state.get("offered_drinks", [])
                i = next((j for j,c in enumerate(cards,1)
                          if j not in matched_offers and c["id"]==int(actual_id)),0)
                matched_offers.add(i)
            else:
                cards = state["hand" if kind=="drink" else "tricks"]
                i = int(slot)
            if not 1 <= i <= len(cards) or not cards[i-1] or cards[i-1]["id"] != int(actual_id):
                raise ValueError("Cards changed while sampling")
            cards[i-1].update(name=name or None, description=description or None, can_select=selectable=="1")
        else:
            raise ValueError("Unknown bridge response")
    names={c["name"] for c in controls}
    if "offered_drinks" in state and "HelpNav_FamTrick" in names:
        expected=2 if "HelpNav_FamTrick2" in names else 1
        cost=next((int(x["text"]) for x in labels if x["name"]=="TextBox_UseCoin_Left_01"
                   and x["text"].isdigit()),None)
        state["fam_offer"]=dict(expected_count=expected,ids=game.proposed_rules(expected),
                                change_cost=cost)
        # The old drink deck remains in memory while negotiating rules.
        state.pop("offered_drinks")
    for key, action in (("tricks","use_trick"),("hand","play_drink")):
        for i,card in enumerate(state[key],1):
            if not card or card.get("sealed") or not card.get("selectable",True):
                continue
            via_widget = key=="tricks" and any(c["trick_id"]==card["id"] for c in controls)
            if via_widget:
                card["has_control"] = True
            if (card.get("can_select") or via_widget) and not state.get("discard") and "offered_drinks" not in state:
                add(action, target=card["id"], slot=i)
    state.update(controls=controls, labels=labels, action_candidates=actions,
                 panel_commands=sorted(bridge.PANEL) if game.widget_address and not game.coin_target else [],
                 inspection="ok")
