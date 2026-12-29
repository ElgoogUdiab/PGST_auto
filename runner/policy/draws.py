"""Continuation model for DP valuation. The referee draws both cards as one batch."""
from collections import Counter
from pgst_mcp.card_rules import SPECIAL
from . import planner


def draws(sim, cards, drinks):
    """Enumerate extra draws exactly for one or two cups, with hand decay."""
    if not drinks:
        yield 1., cards
        return
    k, *rest = drinks
    base = cards + ((SPECIAL[k][0],) if k in SPECIAL else ())
    weights = sim.draw_weights(k)
    chances = [weights.get(str(j), 0) * sim.cards.get(j, {}).get(
        "hand_count_draw_decay", 1 if j == 1 else .7) ** base.count(j) for j in (1, 2, 3)]
    total = sum(chances)
    if not total:
        yield from draws(sim, base, rest)
    for j, chance in enumerate(chances, 1):
        if chance:
            for p, result in draws(sim, base + (j,), rest):
                yield p * chance / total, result


def after_turn(sim, spent, drinks, room, *, inactive=()):
    hand = sim.hand.copy()
    hand.subtract(spent)
    if any(n < 0 for n in hand.values()):
        raise ValueError("候选方案消耗了不存在的手牌")
    cards = tuple(hand.elements())
    if 6 in spent:
        level = sim.level(6, sim.a)
        extra = {1: ((1., 0),), 2: ((.5, 0), (.5, 1)), 3: ((1., 1),), 4: ((1., 2),)}
        outcomes = ((p, cards + (1,) * n) for p, n in extra[level])
    else:
        outcomes = draws(sim, cards, drinks)
    for prob, new in outcomes:
        removed = max(0, len(new) - sim.capacity)
        if removed:
            order = planner.discard_order([dict(id=k) for k in new], room, inactive=inactive)
            drop = {next(order) for _ in range(removed)}
            new = tuple(k for j, k in enumerate(new) if j not in drop)
        yield prob, Counter(new), removed
