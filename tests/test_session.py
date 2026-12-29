"""Deterministic referee and full public-session regression fixtures."""
from dataclasses import replace
from random import Random
import unittest

from sim99 import Move, Run, campaign, play
from sim99.backend import Simulator
from sim99.deck import replenish
from sim99.economy import ICE, SKILL, SOUL
from sim99.engine import carry
from sim99.draw_batch import distribution
from sim99.resolve import Context, resolve


def fixture(q):
    if q.kind == "board":
        return Move(0,(0,))
    if q.kind == "discard":
        return tuple(range(q.count))
    if q.kind == "mirror":
        return True
    if q.kind in ("offer","rules"):
        return "accept"


def act(game, action, target=None, **kwargs):
    return game.battle_act(action, game.battle_state()["state_id"], target, **kwargs)["after"]


def advance(game):
    state = game.battle_state()
    if state["action_candidates"]:
        return game.battle_act(state_id=state["state_id"], **state["action_candidates"][0])
    visit = game.challenge_state()
    if visit["action_candidates"]:
        item = visit["action_candidates"][-1]
        return game.challenge_act(visit["state_id"], **item)
    retry = game.retry_state()
    return game.retry_act(retry["state_id"], **retry["action_candidates"][0])


class CampaignTests(unittest.TestCase):
    def test_matches_both_paths_through_three_draws_and_a_retry(self):
        direct = play(5, fixture)
        game = Simulator(5)
        for _ in range(500):
            if game.battle_state().get("terminal"):
                break
            advance(game)
        self.assertEqual(game.outcome, direct)
        self.assertEqual((direct.status,direct.run.wins,direct.turns),("loss",7,50))
        self.assertEqual([r["outcome"] for r in direct.ledger if r["n"]==4],["draw"]*3+["win"])
        self.assertEqual(direct.ledger[8]["mirror"],[ICE[0]])
        self.assertEqual(direct.ledger[9]["n"],6)

    def test_fresh_start_opening_and_stale_guard(self):
        game = Simulator(1)
        first = game.battle_state()
        self.assertEqual((first["coins"],first["tricks"],first["player"]["limit"]),(300,[],15))
        self.assertEqual(first,game.battle_state())
        self.assertEqual([c["id"] for c in first["offered_drinks"]],[10,20,20])
        hidden = act(game,"accept_offer")
        self.assertNotIn("offered_drinks",hidden)
        self.assertNotIn("worlds",hidden)
        self.assertTrue(all(not g["opened"] and g["drink"] is None and
                            g["modified_alcohol"] is None for g in hidden["glasses"]))
        with self.assertRaisesRegex(ValueError,"Stale"):
            game.battle_act("accept_offer",first["state_id"])
        with self.assertRaises(ValueError):
            act(game,"choose_glass",1)
        with self.assertRaises(ValueError):
            game.retry_state()
        self.assertEqual(hidden,game.battle_state())

    def test_unilateral_bust_uses_previous_candle(self):
        self.assertTrue(Run(xp=70).settle("loss",1,100).dead)
        run = Run(wins=8,xp=71,lp=1)
        before = play(64,fixture,through=9,start=run,after5=False)
        after = play(64,fixture,through=9,start=run)
        self.assertEqual(before.status,"trip")
        self.assertEqual(after.ledger[0]["outcome"],"door")
        self.assertEqual([r["table"] for r in after.ledger],[4,1])
        self.assertEqual(after.ledger[0]["mirror"],[ICE[0]])
        self.assertEqual(play(61,fixture,through=9,start=run).status,"trip")

    def test_declining_a_mirror_is_available_to_numeric_queries(self):
        a=play(5,lambda q: False if q.kind=="mirror" else fixture(q))
        self.assertEqual(a.ledger[8]["mirror"],[])
        self.assertEqual(a.ledger[8]["next_coins"],a.ledger[8]["left"])

    def test_fresh_and_explicit_partial_have_different_starting_points(self):
        prefix=play(5,fixture,through=3)
        self.assertEqual(prefix.status,"partial")
        rest=play(5,fixture,start=prefix.run)
        self.assertEqual(rest.ledger,play(5,fixture).ledger[len(prefix.ledger):])
        with self.assertRaises(ValueError):
            next(campaign(3,start=replace(prefix.run,retry=1)))

    def test_no_exploration_debit_and_verified_purchase(self):
        game=Simulator(0)
        for _ in range(30):
            if game.phase=="shop":
                break
            advance(game)
        before=game.challenge_state()
        target=before["action_candidates"][0]["target"]
        self.assertNotEqual(target,13)
        game.challenge_act(before["state_id"],"open",target)
        offer=game.challenge_state()
        with self.assertRaises(ValueError):
            game.challenge_act(offer["state_id"],"buy",target+1)
        game.challenge_act(offer["state_id"],"buy",target)
        result=game.challenge_state()
        key=offer["pending"]["soul"]
        self.assertEqual(result["owned"][key],1)
        self.assertEqual(result["coins"],before["coins"]-SOUL[key]["cost"])
        self.assertEqual(result["remaining"],before["remaining"])
        self.assertEqual(result["verified"],dict(soul=key,cost=SOUL[key]["cost"]))
        with self.assertRaises(ValueError):
            game.challenge_act(offer["state_id"],"buy",target)

    def test_coin_outcome_receipt_reveals_only_target(self):
        for command,expected in (("coin_water",30), ("coin_spirit",40)):
            state = Run(wins=14,xp=1100,lp=3,owned=frozenset(["SOULS_UNIQUE_PRIDE01"]))
            game = Simulator(0,start=state,through=15)
            for _ in range(13):
                advance(game)
            act(game,"use_trick",8)
            spinning=act(game,"choose_glass",2)
            with self.assertRaises(ValueError):
                act(game,"choose_glass",3)
            result=game.battle_act(command,spinning["state_id"])
            self.assertTrue(result["coin_result"]["verified"])
            self.assertEqual(result["coin_result"]["actual_id"],expected)
            row=result["after"]["glasses"]
            self.assertEqual([g["opened"] for g in row],[False,True,False])
            self.assertEqual(row[1]["drink"]["id"],expected)

    def test_duplicate_cards_and_spinning_coin(self):
        game=Simulator(1)
        act(game,"accept_offer")
        # Substitute a public frame to isolate input handling.
        q=game.q
        frame=replace(q.view,ctx=replace(q.view.ctx,a=6),hand=(8,8,3))
        game.q=replace(q,view=frame)
        with self.assertRaises(ValueError):
            act(game,"use_trick",8)
        with self.assertRaises(ValueError):
            act(game,"activate_control",3)
        act(game,"use_trick",8,slot=2)
        spinning=act(game,"choose_glass",1)
        self.assertEqual(spinning["coin_flip"],dict(mode="spinning",slot=1))
        self.assertEqual([a["action"] for a in spinning["action_candidates"]],["coin_water","coin_spirit"])

    def test_batch_draws_keep_pre_draw_weights(self):
        law=distribution((0,0,0),2)
        self.assertAlmostEqual(law[0,2,0],.04)
        self.assertAlmostEqual(law[1,1,0],.28)
        self.assertAlmostEqual(sum(law.values()),1.)
        for seed in range(100):
            cards=[2,3]
            rng=Random(seed)
            replenish(cards,(10,20),Random(seed))
            fixed=[70,20*SKILL[2]["decay"],10*SKILL[3]["decay"]]
            self.assertEqual(cards[2:],rng.choices((1,2,3),fixed,k=2))

    def test_draw_hand_expiry_and_simultaneous_bust(self):
        self.assertEqual(carry(((2,None),(201,4),(103,5)),3),((2,None),(103,1)))
        pair=resolve(Context(14,8,15,9),((20,15),)*3,0,(0,),0,False,1)
        self.assertEqual(pair.state,"draw")

    def test_wrong_actions_do_not_advance(self):
        s=Simulator(2)
        before=s.battle_state()
        for name in ["skip","use_trick","choose_glass","coin_water"]:
            with self.assertRaises(ValueError):
                act(s,name,3)
        self.assertEqual(before,s.battle_state())
