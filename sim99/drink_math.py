"""Integer drink arithmetic shared by the simulator and public decision rules."""


def capped(value):
    return max(-99,min(99,value))


def halved(total):
    # Only positive totals enter BP_DrinkResultEffect_MultiplyAlco.
    return total//2 if total>0 else total


def received(meter, goal, amount, invert, reset):
    """One batch applied to the opponent. Return the signed notification."""
    if invert:
        amount = -min(meter, amount) if amount > 0 else capped(-amount)
    if reset and goal <= meter+amount < goal+10:
        return max(0,goal-6)-meter
    return amount


def transferred(meter, goal, drink, gift, invert=False, reset=False, *, first=False):
    """Kiss sends a separate, nonnegative amount. Only the drink notifies.

    'first' chooses the alternative ordering for sensitivity analysis. The
    caller is given the completed change and the distinct drink callback.
    """
    gift=max(0,gift)
    start=meter
    if gift and first:
        meter=max(0,meter+received(meter,goal,gift,invert,reset))
    notice=received(meter,goal,drink,invert,reset)
    meter=max(0,meter+notice)
    if gift and not first:
        meter=max(0,meter+received(meter,goal,gift,invert,reset))
    return meter-start,notice


def adjusted(kind,value,modifiers=()):
    # 4DA9B50 truncates and bounds the multiplier result before 4DA9910.
    out=capped(value)
    if not modifiers:
        return out
    for change in modifiers:
        before=capped(out)
        next_amount=before+change
        # Only water has bIgnorePerGlassAlcoholEffects in this build.
        # It ignores decreases, but an increase is still effective.
        if kind!=30 or next_amount>before:
            out=next_amount
    return capped(out) if kind==30 else max(0,capped(out))
