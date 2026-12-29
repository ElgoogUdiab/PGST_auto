import unittest
from types import SimpleNamespace

from pgst_mcp import retry as route
from tests import test_bridge as test_pgst


def result(**changes):
    return dict(dict(game_level=5,run_round=36,level_wins=35,lp=3,turn=30,
                     match_instance="same",state_id="settled",active=True,mode="battle",
                     inspection="ok",xp=1007,player_level=14,coins=166,
                     player=dict(busted=True,limit=33,alcohol=34,total_consumed=1110),
                     bartender=dict(busted=False,limit=124,alcohol=113)), **changes)


def visit(**changes):
    return dict(dict(round=36,wins=35,state_id="visit",exploring=True,won=False,
                     coins=166,lp=2,xp=1110,level=15,buttons=[],labels=[],dialogue="",
                     widget="",waiting=False,request=3,busy=False,event=False,
                     owned={},back=True,mirror=dict(soul=route.ICE[0],cost=10,ready=True,
                                                   bound=False,available=True)),**changes)


def panel():
    s=visit(widget="WB_Choise_C",buttons=[dict(name="NavButtonRight",index=1)],
            labels=[dict(name="TextBox_Right",text="喝下"),dict(name="TextBox_Left",text="不喝"),
                    dict(name="TextBox_UseCoin_Right_01",text="10")])
    s["mirror"].update(bound=True,ready=False)
    return s


class RetryRules(unittest.TestCase):
    def setUp(self):
        self.loss=route.Loss.from_state(result())
        self.q=route.Recovery(self.loss)

    def test_only_ordinary_bust_with_lp(self):
        self.assertTrue(route.ordinary(result()))
        for changes in (dict(lp=0),dict(run_round=37),dict(game_level=4),dict(coin_flip=True),
                        dict(active=False),dict(inspection="unknown"),dict(match_instance=None),
                        dict(bartender=dict(busted=True,alcohol=124,limit=124)),
                        dict(player=dict(busted=True,alcohol=43,limit=33)),
                        dict(player=dict(busted=True,alcohol=0,limit=0))):
            self.assertFalse(route.ordinary(result(**changes)))

    def test_wait_for_candle_and_growth(self):
        for r in (visit(lp=3),visit(xp=1007),visit(level=14),visit(busy=True),
                  visit(widget="WB_Unknown"),visit(mirror=None),visit(event=True)):
            self.assertEqual(self.q.decide(r),route.decision())
        self.assertEqual(self.q.decide(visit()),route.decision("open",12))

    def test_use_a_candle_on_the_same_level_as_a_new_one(self):
        old=result(run_round=11,level_wins=10,lp=1,xp=221,player_level=5,
                   player=dict(busted=True,alcohol=34,limit=33,total_consumed=222))
        loss=route.Loss.from_state(old)
        self.assertTrue(loss.growth_ok(visit(lp=1,xp=222,level=6)))
        self.assertFalse(loss.growth_ok(visit(lp=0,xp=222,level=6)))

    def test_10_coin_purchase_receipt_precedes_free_door(self):
        self.q.remember(visit(),"open",12)
        self.assertEqual(self.q.decide(visit()),route.decision())
        self.q.remember(panel(),"buy",12)
        self.assertFalse(self.q.paid)
        self.assertEqual(self.q.decide(visit(coins=156)),route.decision())
        self.assertEqual(self.q.decide(visit(owned={route.ICE[0]:1})),route.decision())
        good=visit(coins=156,owned={route.ICE[0]:1})
        self.q.remember(good,"back",15)
        self.assertTrue(self.q.paid and self.q.left)
        self.assertEqual(self.q.decide(good),route.decision())
        with self.assertRaises(ValueError):
            self.q.remember(good,"back",15)

    def test_no_choice_when_price_or_actor_changes(self):
        self.q.remember(visit(),"open",12)
        for key,value in (("bound",False),("available",False),("cost",0),("soul",route.ICE[1])):
            v=panel()
            v["mirror"][key]=value
            with self.assertRaises(ValueError):
                self.q.decide(v)
        v=panel()
        v["labels"][-1]["text"]="100"
        with self.assertRaises(ValueError):
            self.q.decide(v)
        with self.assertRaises(ValueError):
            self.q.remember(panel(),"buy",13)

    def test_second_and_third_chain(self):
        for i in (1,2):
            q=route.Recovery(self.loss)
            r=visit(owned={k:1 for k in route.ICE[:i]})
            r["mirror"]["soul"]=route.ICE[i]
            self.assertEqual(q.decide(r),route.decision("open",12))
        for owned in ({route.ICE[1]:1},{route.ICE[0]:2},dict.fromkeys(route.ICE,1)):
            with self.assertRaises(ValueError):
                route.Recovery(self.loss).decide(visit(owned=owned))

    def test_no_credit_and_no_paid_skip(self):
        r=route.Recovery(route.Loss.from_state(result(coins=9)))
        self.assertEqual(r.decide(visit(coins=9,back=False)),route.decision())
        r.remember(visit(coins=9),"back",15)
        self.assertFalse(r.paid or r.sent or r.opened)

    def test_requires_witnessed_selection_in_same_process(self):
        g=SimpleNamespace(pid=1,world=2,gi=3)
        server=route.Server()
        server.observe(g,result())
        self.assertIsNone(server.loss)
        server.sent(g,result(),"choose_glass")
        server.observe(g,result())
        self.assertEqual(server.loss,self.loss)
        server.observe(g,result(bartender=dict(busted=True,alcohol=131,limit=124)))
        self.assertIsNone(server.loss)
        server.sent(g,result(),"choose_glass")
        server.observe(SimpleNamespace(pid=4,world=2,gi=3),result())
        self.assertIsNone(server.loss)

    def test_invalid_door_or_replayed_dialogue(self):
        self.assertRaises(ValueError,route.parse,"v6\t1\nback\t9\t1\nback\t9\t1")
        self.assertRaises(ValueError,route.parse,"v5\t1\nback\t9\t1")
        r=visit(waiting=True,dialogue="test",exploring=False)
        self.q.remember(r,"next",0)
        with self.assertRaises(ValueError):
            self.q.remember(dict(r,state_id="different"),"next",0)
        with self.assertRaises(ValueError):
            self.q.decide(visit(won=True))


class RetryLua(unittest.TestCase):
    def setUp(self):
        self.mod=test_pgst.LuaMod("test_offer")
        self.mod.setUp()
        self.addCleanup(self.mod.doCleanups)
        self.mod.setup_bar()
        self.lua=self.mod.lua
        self.lua.execute("""
            progress.CurrentLevelWinCount=15
            progress.CurrentCoins=166
            search.bIsWon=false
            search.CurrentCanSearchCount=0
            search.IsCanSearch=no
            shop.InteractPointData={SoulID=txt("SOULS_UNIQUE_ICE01"),RequiredCoin=10,
                bIsSpendSearchCost=false,bIsSkipRewardChoiceUI=false}
            souls.GetEffectiveRequiredCoin=function() return 10 end
            door=obj(78)
            door.GetClass=cls("BP_InteractObjectReward_C")
            door.CanAcceptInteractInput=yes
            door.Interacted=called
            door.InteractPointData={SoulID=txt("None"),RequiredCoin=0,bIsSpendSearchCost=false}
            search.FindInteractObject=function(_,id)
                assert(id==12 or id==15)
                if id==12 then return shop else return door end
            end
        """)

    def read(self):
        packet=self.mod.run_request("retry_inspect",phase=16)
        self.assertTrue(packet.startswith("ok v6"),packet)
        r,h=route.parse(packet[3:])
        return r,h["token"]

    def test_mirror_purchase_and_door_have_distinct_receipts(self):
        r,t=self.read()
        self.assertTrue(r["mirror"]["ready"] and r["back"])
        self.assertIn("return unavailable",self.mod.run_request("retry_back",15,0,16,t))
        _,t=self.read()
        self.assertEqual(self.mod.run_request("retry_open",12,0,16,t),"ok mirror_open")
        self.lua.execute("""
            shop["WB Choise"]=ui
            search.CurrentInteractingObject=shop
            pc.UINavPC.ActiveWidget=ui
            ui.GetClass=cls("WB_Choise_C")
        """)
        r,t=self.read()
        self.assertTrue(r["mirror"]["bound"])
        self.assertEqual(self.mod.run_request("retry_buy",12,8,16,t),"ok mirror_buy")
        _,t=self.read()
        self.assertIn("mirror purchase changed",self.mod.run_request("retry_buy",12,8,16,t))
        self.lua.execute("""
            pc.UINavPC.ActiveWidget=nil
            search.CurrentInteractingObject=nil
            progress.CurrentCoins=156
        """)
        _,t=self.read()
        self.assertEqual(self.mod.run_request("retry_back",15,0,16,t),"ok return_to_bar")
        _,t=self.read()
        self.assertIn("return unavailable",self.mod.run_request("retry_back",15,0,16,t))
        self.assertEqual(self.lua.globals().calls,3)

    def test_wrong_price_changed_state_or_won_is_inert(self):
        _,t=self.read()
        self.lua.execute("progress.CurrentCoins=165")
        self.assertIn("route changed",self.mod.run_request("retry_open",12,0,16,t))
        self.lua.execute("souls.GetEffectiveRequiredCoin=function() return 11 end")
        self.assertRaises(ValueError,self.read)
        self.lua.execute("search.bIsWon=true")
        self.assertIn("not a loss",self.mod.run_request("retry_inspect",phase=16))
        self.assertEqual(self.lua.globals().calls,0)

    def test_only_a_zero_cost_door_is_accepted(self):
        self.lua.execute("progress.CurrentCoins=1; door.InteractPointData.RequiredCoin=10")
        r,t=self.read()
        self.assertFalse(r["back"])
        self.assertIn("return unavailable",self.mod.run_request("retry_back",15,0,16,t))
        self.lua.execute("door.InteractPointData.RequiredCoin=0")
        _,t=self.read()
        self.assertEqual(self.mod.run_request("retry_back",15,0,16,t),"ok return_to_bar")
        self.assertEqual(self.lua.globals().calls,1)

    def test_v6_final_draw_is_separate_from_ending(self):
        from pgst_mcp import challenge as expedition
        self.lua.execute("""
            progress.CurrentLevelWinCount=98
            progress.CurrentRound=99
            pc.Pawn=game.Player
            pc.Pawn.GetClass=cls("BP_Drinker_Player_C")
            pc.GetClass=cls("BP_PlayerController_MainGame_C")
            pc.InpActEvt_IA_Common_Next_K2Node_EnhancedInputActionEvent_5=called
            dlg.IsDialogueVisible=yes
            dlg.IsWaitingForNext=yes
            dlg.CurrentDialogueText=txt("ordinary")
        """)
        self.assertTrue(self.mod.run_request("inspect",widget=0).startswith("ok v3"))
        def token():
            packet=self.mod.run_request("route_inspect",phase=99)
            self.assertTrue(packet.startswith("ok v5"),packet)
            return expedition.parse(packet[3:])[1]["token"]
        self.assertIn("route changed",self.mod.run_request("route_next",0,0,99,token()))
        self.assertEqual(self.mod.run_request("route_draw",0,0,99,token()),"ok dialogue_next")
        self.assertIn("pending final draw",self.mod.run_request("route_draw",0,0,99,token()))
        self.lua.execute("progress.CurrentLevelWinCount=99")
        self.assertIn("pending final draw",self.mod.run_request("route_draw",0,0,99,token()))
        self.assertEqual(self.lua.globals().calls,1)
