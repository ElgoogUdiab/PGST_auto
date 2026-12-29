"""Mechanics and information-set tests using numerical PGST data only."""
from dataclasses import replace
from itertools import combinations_with_replacement
from random import Random
import unittest

from pgst_mcp.card_rules import DRINKS, SPECIAL
from sim99.deck import distribution, mods, offers, initial
from sim99.economy import (
    DATA, DRINK, LEVEL, Run, ROUNDS, SKILL, SOUL, XP, deck_income, level_at,
    stage, supply, victory_income, weights_for_series
)
from sim99.engine import modify
from sim99.economy import advance_gauge, offer_cost
from sim99.partner_rules import distribution as proposals
from sim99.drink_math import adjusted, halved, transferred, received
from pgst_mcp.retry import XP as RECEIPT_XP, LP as RECEIPT_LP
from sim99.resolve import (
    Context, condition, observations, raw_worlds, rank_at,
    resolve
)


class DataTests(unittest.TestCase):
    def test_native_lock_draws_types_and_can_reroll_check_once(self):
        g=Run(owned=frozenset(("SOULS_UNIQUE_GREED01","SOULS_UNIQUE_SLOTH01")))
        hand=[(4,None),(5,None),(1,None)]
        for i in range(12):
            self.assertEqual(modify(hand,3,(12,),g.gear,Random(i),a=7),(0,1))
        from unittest.mock import Mock
        rng=Mock()
        rng.choice.side_effect=[1,3]
        rng.random.return_value=.1
        hand=[(1,None),(3,None),(1,None)]
        self.assertEqual(modify(hand,3,(12,),g.gear,rng,a=7),(0,2))
        self.assertEqual(rng.choice.call_count,2)
        rng.choice.assert_called_with([1,3])
        debuff=[(1,None)]
        modify(debuff,4,(15,),g.gear,Random(0))
        self.assertEqual(debuff,[(201,6)])
    def test_rule_turn_rolls_and_overflow(self):
        self.assertEqual([offer_cost(10,j,1,()) for j in range(3)],[0,50,100])
        self.assertEqual([offer_cost(10,j,1,(1,)) for j in range(4)],[0,0,100,200])
        self.assertEqual([offer_cost(14,j,1,(1,)) for j in range(3)],[0,0,120])
        self.assertEqual([offer_cost(11,j,2,(19,11)) for j in range(4)],[0,0,0,60])
        gauge=advance_gauge(2,(),2)
        self.assertEqual(gauge,4)
        gauge=advance_gauge(gauge,(14,9),1)
        self.assertEqual(advance_gauge(gauge,(),1),3)
        self.assertEqual(advance_gauge(5,(2,),2),8)

    def test_versioned_economy(self):
        self.assertEqual(len(LEVEL),20)
        self.assertEqual(XP,RECEIPT_XP)
        self.assertEqual(tuple(r["lp"] for r in LEVEL),RECEIPT_LP)
        self.assertEqual([i+1 for i in range(1,20) if LEVEL[i]["lp"]>LEVEL[i-1]["lp"]],[3,6,10])
        self.assertEqual(level_at(32),1)
        self.assertEqual(level_at(33),2)
        self.assertEqual(level_at(70),2)
        self.assertEqual(level_at(71),3)
        for i,row in enumerate(ROUNDS,1):
            self.assertGreater(row["limit"],0)
            self.assertEqual(row["price"],50 if i<=10 else 60)
            self.assertEqual(stage(i),4 if i%9==0 else 1 if i<27 else 2 if i<54 else 3)
        self.assertEqual(len(SOUL),54)
        self.assertEqual({k:d["degree"] for k,d in DRINK.items()},{k:d[1] for k,d in DRINKS.items()})
        self.assertEqual({k:d["gift"] for k,d in DRINK.items() if d["gift"]},{k:v[0] for k,v in SPECIAL.items()})
        self.assertEqual([r["clock"] for r in SKILL[5]["effects"]],[50,70,90,100])
        self.assertEqual([r["multiply"] for r in SKILL[4]["effects"]],[2,3,4,5])
        self.assertEqual(rank_at(9,20,24,3,0),1)
        self.assertEqual(rank_at(9,19,24,3,0),0)
        self.assertEqual(rank_at(9,19,24,3,-3),3)

    def test_rewards_from_public_log(self):
        self.assertEqual(deck_income(((10,1),(10,1),(20,5))),10)
        self.assertEqual(deck_income(((20,5),(20,5),(20,5))),30)
        self.assertEqual(deck_income(((20,5),(50,1),(90,5))),31)
        self.assertEqual(deck_income(((20,5),(50,1),(90,5)),2),62)
        self.assertEqual(deck_income(((20,10),(20,10),(90,10)),2),140)
        self.assertEqual(deck_income(((30,-3),(40,9),(40,9))),22)
        self.assertEqual(deck_income(((30,-3),)*3),0)
        self.assertEqual(victory_income(10,38,34),96)
        self.assertEqual(victory_income(11,21,16,2),128)
        self.assertEqual(victory_income(6,44,34),150)

    def test_two_roll_scales_and_all_distributions(self):
        self.assertAlmostEqual(dict(distribution((10,20,50),10))[50],50/140)
        self.assertAlmostEqual(dict(distribution((10,20,50,60),10))[10],80/180)
        self.assertAlmostEqual(dict(distribution((10,20,50,60),10,((50,2.),)))[50],100/230)
        for mask in range(128):
            pool=(10,20)+tuple(k for j,k in enumerate(sorted(SPECIAL)) if mask&(1<<j))
            full=dict(offers(pool))
            self.assertAlmostEqual(sum(full.values()),1)
            self.assertEqual(set(full),set(combinations_with_replacement(pool,3)))
        self.assertEqual([round(p,4) for ids,p in offers((10,20),(),(11,))],[.05,.45,.45,.05])
        self.assertEqual(dict(distribution((10,20,50),10,(),(4,))).get(10,0),0)
        self.assertEqual(dict(distribution((10,20),20,(),(6,))),{120:1})
        self.assertAlmostEqual(dict(distribution((10,20),10,(),(3,)))[30],.65)
        self.assertAlmostEqual(dict(distribution((10,20),20,(),(3,)))[30],.30)
        self.assertAlmostEqual(dict(distribution((10,20,50),10,(),(3,)))[30],.30+.70*45/140)
        self.assertEqual(dict(distribution((10,20),20,(),(8,))),{20:.5,40:.5})
        self.assertAlmostEqual(dict(distribution((10,20,80),20,(),(8,)))[80],50/140)

    def test_conditional_fam_table(self):
        for stage_id in (1,2,3,4):
            for b in (0,10,19):
                prices=proposals(stage_id,(10,20,50,80),b,20)
                self.assertAlmostEqual(sum(p for _,_,p in prices),1)
                self.assertTrue(all(not {5,10,16}&set(ids) for ids,_,_ in prices))
                self.assertAlmostEqual(sum(p for ids,_,p in prices if len(ids)==2),
                                       DATA["fam"][str(stage_id)]["pair_chance"]*b/20)
        self.assertEqual(mods()[19]["tax"],100)
        self.assertEqual(mods()[9]["offset"],20)

    def test_soul_prerequisites_rates_and_temporary_duration(self):
        run=Run(wins=1,coins=999)
        self.assertFalse(run.eligible("SOULS_UNIQUE_GREED02"))
        for i in range(1,5):
            run=run.buy(f"SOULS_UNIQUE_GREED0{i}")
        self.assertEqual(dict(run.gear.ranks)[4],3)
        self.assertIn(90,run.gear.pool)
        self.assertFalse(run.eligible("SOULS_UNIQUE_GREED01"))
        for family in ("BLESSED01","MISER01","REJECTION01","GREED05","DRUNKARD01"):
            run=run.buy("SOULS_COMMON_"+family)
        self.assertEqual((run.gear.limit,run.gear.income,run.gear.offset,run.gear.free),(21,2,-3,2))
        self.assertIn((90,2.),run.gear.boosts)
        self.assertEqual(len(initial(run.gear,Random(1))),1)
        after=run.settle("win",4,999)
        self.assertEqual((after.gear.limit,after.gear.income,after.gear.offset,after.gear.free),(15,1,0,1))
        self.assertEqual(after.pending,())
        self.assertEqual(dict(after.gear.ranks)[4],3)
        choices=supply(run,Random(9))
        self.assertEqual(len(set(choices)),3)
        self.assertTrue(all(run.eligible(k) for k in choices))
        group=weights_for_series(["SOULS_UNIQUE_FAITH01","SOULS_UNIQUE_HOPE01"])
        self.assertEqual((len(group),group[0][1]),(1,10))

    def test_deferred_xp_and_draw_retains_temporary_equipment(self):
        before=Run(wins=8,xp=69,coins=300).buy("SOULS_COMMON_DRUNKARD01")
        rematch=before.settle("draw",17,256,cap_loss=10)
        self.assertEqual((rematch.wins,rematch.retry,rematch.xp,rematch.banked,rematch.lp),
                         (8,1,69,17,0))
        self.assertEqual(rematch.pending,before.pending)
        self.assertEqual(rematch.gear.limit,before.gear.limit-10)
        self.assertTrue(rematch.settle("loss",2,300).dead)
        after=rematch.settle("win",7,300)
        self.assertEqual((after.xp,after.lp,after.banked,after.penalty,after.pending),(93,1,0,0,()))


    def test_distinct_reveal_posterior_and_conversion(self):
        w=raw_worlds(((20,5),(20,5),(10,1)))
        groups=list(observations(w,(),1,0,4))
        self.assertAlmostEqual(sum(p for p,ws,opened in groups),1)
        self.assertAlmostEqual(sum(p for p,ws,opened in groups if len(opened)==2),.9)
        self.assertTrue(all(set(row[i] for row in ws)=={ws[0][i]} for _,ws,opened in groups for i in opened))
        visible={0:(30,-3)}
        converted=condition(w,visible,-8,0,1)
        self.assertEqual(len(converted),6)
        self.assertEqual({r[1][0] for r in converted},{10,20})

    def test_overkill_reset_penalty_and_discard(self):
        ctx=Context(8,8,22,10,rules=(14,))
        row=((10,1),(20,5),(40,9))
        self.assertEqual(resolve(ctx,row,0,(0,),0,False,1).enemy,4)
        self.assertTrue(resolve(ctx,row,5,(0,),4,True,1).overkill)
        ctx=replace(ctx,rules=(17,))
        self.assertEqual(resolve(ctx,row,0,(0,),0,False,1).limit,12)
        self.assertEqual(resolve(ctx,row,0,(2,),0,False,1).limit,22)
        self.assertEqual(resolve(ctx,row,6,(0,),0,False,1).limit,22)
        s=resolve(Context(14,0,15,30),((20,12),)*3,0,(1,),0,False,0)
        self.assertEqual(s.state,"overloss")

    def test_transfer_uses_positive_part_and_its_own_effects(self):
        water=((30,-3),(20,5),(10,1))
        q=resolve(Context(16,9,18,42),water,9,(0,),1,False,1)
        self.assertEqual((q.mine,q.enemy,q.positive),(16,14,0))
        self.assertEqual(transferred(9,42,5,-3),(5,5))
        # A 5-point gift under reversal reduces the enemy, the ordinary
        # glass is a separate 1-point reduction.
        q=resolve(Context(16,9,18,42,rules=(13,)),water,9,(1,),1,False,2)
        self.assertEqual((q.mine,q.enemy,q.positive),(16,3,0))
        self.assertEqual(received(2,40,15,True,False),-2)
        self.assertEqual(received(2,40,-198,True,False),99)

    def test_transfer_uses_distinct_rule_14_batches(self):
        # 25 + 5 reaches 30, falls back to 24. The next 10 remains below
        # 40 and resets again. Summing first would report a false victory.
        self.assertEqual(transferred(25,30,5,10,False,True),(-1,-1))
        self.assertEqual(transferred(25,30,5,10,False,True,first=True),(4,5))
        self.assertEqual(transferred(25,30,5,16,False,True),(15,-1))
        row=((20,10),(20,5),(10,1))
        q=resolve(Context(16,25,18,30,rules=(14,)),row,9,(0,),1,False,1)
        self.assertEqual((q.enemy,q.state),(24,"live"))

    def test_zero_notification_differs_from_missed_drink(self):
        ctx=Context(14,5,17,30,rules=(17,))
        world=((20,5),(10,1),(30,-3))
        k=resolve(ctx,world,9,(0,),1,False,1)
        self.assertEqual((k.limit,k.enemy,k.positive),(7,11,0))
        self.assertEqual(resolve(ctx,world,9,(0,),1,False,2).limit,17)
        self.assertEqual(resolve(ctx,world,6,(0,),1,False,1).limit,17)
        self.assertEqual(resolve(replace(ctx,empty_notice=True),world,6,(0,),1,False,1).limit,7)
        inverted=replace(ctx,rules=(17,13))
        self.assertEqual(resolve(inverted,world,0,(1,),0,False,0).limit,17)

    def test_positive_double_truncates_and_negative_does_not_halve(self):
        row=((20,10),(10,1),(20,5))
        ctx=Context(6,0,15,40)
        self.assertEqual(resolve(ctx,row,2,(0,1),3,True,2).mine,11)
        self.assertEqual(resolve(ctx,row,2,(0,1),3,False,2).mine,17)
        water=((30,-3),(30,-3),(20,5))
        self.assertEqual(resolve(ctx,water,2,(0,1),3,True,2).mine,0)
        self.assertEqual([halved(x) for x in (-6,-3,0,1,5,9,18)],[-6,-3,0,0,2,4,9])

    def test_water_and_per_glass_modifiers(self):
        self.assertEqual(adjusted(10,1,(-4,)),0)
        self.assertEqual(adjusted(30,-3,(-4,)),-3)
        self.assertEqual(adjusted(30,-3,(1,-2)),-2)
        self.assertEqual(adjusted(30,-375,(1,)),-98)
        self.assertEqual(adjusted(20,200,(2,)),99)
        q=resolve(Context(8,0,20,40,bonus=-1,effects=(1,-2)),
                  ((10,1),(30,-3),(20,5)),2,(0,1),3,False,2)
        self.assertEqual((q.mine,q.enemy),(6,5))
