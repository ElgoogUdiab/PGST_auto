import tempfile
import unittest
import struct
from pathlib import Path
from unittest.mock import patch

from lupa import LuaRuntime
from pgst_mcp import bridge
from pgst_mcp import actions
from pgst_mcp import card_rules as rules
from types import SimpleNamespace
import sys
if sys.platform != "win32":
    raise unittest.SkipTest("Windows bridge harness")
from pgst_mcp.live import Live, Unavailable


class RuleTests(unittest.TestCase):
    def test_fam_catalog(self):
        self.assertEqual(set(rules.FAM),set(range(1,20))-{10})
        for i in rules.FAM:
            self.assertTrue(rules.fam_rule(i)["effect"])
            self.assertNotIn("advice", rules.fam_rule(i))
        self.assertIsNone(rules.fam_rule(10)["effect"])

    def test_fam_offer(self):
        game=SimpleNamespace(world=100,gi=50,widget_address=8,proposed_rules=lambda n:[7,19][:n])
        state=dict(active=True,event_scene=False,hand=[],tricks=[],offered_drinks=[],phase=2,turn=3)
        packet="v3\ncontrol\t1\tButton\tHelpNav_FamTrick\t\t0\t0\ncontrol\t2\tButton\tHelpNav_FamTrick2\t\t0\t0\nlabel\tTextBox_UseCoin_Left_01\t200"
        with patch.object(bridge,"exchange",return_value=packet):
            actions.inspect(game,state)
        self.assertNotIn("offered_drinks",state)
        self.assertEqual(state["fam_offer"],dict(expected_count=2,ids=[7,19],change_cost=200))

    def test_rank_boundaries(self):
        for i in rules.NAMES:
            levels=rules.trick_info(i,limit=35)["levels"]
            self.assertEqual(len(levels),4)
            for n,level in enumerate(levels):
                value=level["threshold"]
                self.assertEqual(rules.trick_info(i,value,35)["threshold_estimate"],level)
                self.assertEqual(rules.trick_info(i,value-1,35)["threshold_estimate"],levels[n-1] if n else None)
        self.assertEqual(rules.trick_info(9,34,35)["threshold_estimate"]["level"],"MAX")
        self.assertEqual(rules.trick_info(4,31,35,-3,2)["threshold_estimate"]["level"],"Lv.3")
        self.assertEqual(rules.trick_info(4,60,65,0,1)["threshold_estimate"]["level"],"Lv.2")
        self.assertIsNone(rules.trick_info(4,29,35,20,2)["threshold_estimate"])

    def test_special_sources(self):
        self.assertEqual(set(rules.SOURCE),set(range(4,11)))
        self.assertEqual(rules.drink_info(90)["special_card_id"],4)
        self.assertEqual(rules.trick_info(104)["alcohol_delta"],-4)
        self.assertEqual(rules.trick_info(203)["alcohol_delta"],3)


class Actions(unittest.TestCase):
    def test_resolve(self):
        state = dict(active=True, state_id="live", event_scene=False, glasses=[dict(slot=1)],
                     hand=[dict(id=2),dict(id=2)], tricks=[dict(id=5, sealed=True)])
        for cmd, target, slot in [("use_trick",5,None), ("play_drink",2,None),
                                  ("choose_glass",3,None), ("accept_offer",None,None)]:
            self.assertRaises(ValueError, bridge.resolve, state,cmd,"live",target,slot)
        self.assertEqual(bridge.resolve(state,"play_drink","live",2,2),2)
        self.assertEqual(bridge.resolve(state,"choose_glass","live",1,None),1)
        state["offered_drinks"] = []
        self.assertEqual(bridge.resolve(state,"accept_offer","live",None,None),0)
        self.assertRaises(ValueError, bridge.resolve,state,"change_offer","old",None,None)
        state["event_scene"] = True
        self.assertRaises(ValueError, bridge.resolve,state,"change_offer","live",None,None)

    def test_no_loader(self):
        with tempfile.TemporaryDirectory() as root, patch.object(bridge,"ROOT",Path(root)):
            self.assertRaises(TimeoutError,bridge.exchange,"ping",0,0,0,0,0,0,0,0.05)
            self.assertFalse((Path(root)/"request").exists())

    def test_sparse_collection(self):
        buf = bytearray(100)
        struct.pack_into("<QiiI", buf, 0, 64, 3, 4, 5)
        struct.pack_into("<ii", buf, 40, 3, 128)
        struct.pack_into("<iii", buf, 64, 11, 12, 13)
        game = object.__new__(Live)
        game.read = lambda x,n: buf[x:x+n]
        self.assertEqual(game.rows(0, "<i", True), [(11,), (13,)])
        buf[8] = 5
        self.assertRaises(Unavailable, game.rows, 0, "<i", True)


class LuaMod(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)/"PGST_MCP"
        self.root.mkdir()
        self.lua = LuaRuntime()
        self.lua.globals().testdir = tmp.name
        self.lua.execute("""
            os.getenv=function() return testdir end
            function LoopInGameThreadWithDelay(_, fn) poll=fn end
            function obj(n)
                return {IsValid=function() return true end,GetAddress=function() return n end,
                        GetWorld=function() return obj(100) end}
            end
            function yes() return true end
            function called() calls=calls+1 end
            function wrap(d) return {Get=function() return d end, get=function() return d end} end
            function arr(d) return {d, ForEach=function(_,f) f(1,wrap(d)) end} end
            calls=0
            b=obj(4)
            b.GetIsEnabled=yes
            b.CanBeNavigated=yes
            b.SetFocus=called
            ui=obj(8)
            ui.GetClass=function() return {GetFName=function() return {ToString=function() return "WB_Choise_C" end} end} end
            ui.NavButtonLeft=b
            ui.NavButtonRight=b
            ui.BndEvt__WB_Choise_NavButtonLeft_K2Node_ComponentBoundEvent_7_OnPressedEvent__DelegateSignature=called
            ui.BndEvt__WB_Choise_NavButtonRight_K2Node_ComponentBoundEvent_6_OnPressedEvent__DelegateSignature=called
            pc=obj(11)
            pc.Pawn=obj(13)
            pc.UINavPC={ActiveWidget=ui}
            package.preload.UEHelpers=function() return {GetPlayerController=function() return pc end} end
            game=obj(1)
            game.CurrentPhase=2
            game.CurrentTurn=3
            game.Player=pc.Pawn
            game.MainGameDirector=obj(7)
            d=obj(23)
            d.DrinkID=10
            d.SkillItemID=10
            d.bCanSelect=true
            d.Select=called
            game.PlayerDrinkHand=arr(d)
            game.GlassPlacementHandler={GlassesOnBoard=arr(d),IsValid=yes}
            vm=obj(14)
            vm.DrinkData=wrap(d)
            vm.SourceSkillItem=wrap(d)
            vm.CanFocus=yes
            vm.CanSelectActiveSkill=yes
            vm.Selected=called
            progress=obj(44)
            progress.GetOuter=function() return obj(50) end
            progress.CurrentSkillItems=arr(d)
            sel=obj(21)
            sel.IsSelectionEnabled=yes
            sel.RegisteredActors={ForEach=function(_,f) f(wrap(d)) end}
            sel.SetSelectedActor=function(_,v) selected=v end
            sel.GetSelectedActor=function() return selected end
            function FindFirstOf() return progress end
            function FindAllOf(k)
                if k=="BCS_MainGameSubsystem" then return {game} end
                if k=="BCS_ActorSelectionSubsystem" then return {sel} end
                if k=="GA_SkillEffect_SelectGlass_ChangeDrinkByCoinflip_C" then return {} end
                return {vm}
            end
        """)
        self.lua.execute((Path(__file__).resolve().parents[1]/"mod/PGST/Scripts/main.lua").read_text(encoding="utf8"))

    def run_request(self, action, target=0, widget=8, phase=2, data=23):
        tag = "a"*32
        request = self.root/"request"
        exp = self.lua.eval("os.time()")+2
        request.write_text(f"{tag} {exp} {action} {target} 100 {phase} 3 {widget} 50 {data}")
        self.lua.globals().poll()
        self.lua.globals().poll()
        self.assertFalse(request.exists())
        reply = self.root/(tag+".reply")
        msg = reply.read_text()
        reply.unlink()
        return msg

    def test_offer(self):
        for action in bridge.OFFER:
            self.assertTrue(self.run_request(action).startswith("ok "))
        self.assertEqual(self.lua.globals().calls,4)

    def setup_bar(self, witnessed=True):
        self.setup_before_start()
        self.lua.execute("""
            progress.CurrentRound=16
            progress.CurrentLevelWinCount=15
            progress.CurrentGameLevel=5
            progress.IsInChallengeMode=yes
            progress.CurrentCoins=999
            function no() return false end
            function txt(t) return {ToString=function() return t end} end
            souls=obj(72)
            souls.GetOuter=progress.GetOuter
            souls.CanAcquireSoul=yes
            souls.FindSoulByID=function() return obj(75) end
            souls.GetEffectiveRequiredCoin=function() return 50 end
            dlg=obj(73)
            dlg.IsDialogueVisible=no
            dlg.IsWaitingForNext=no
            dlg.GetDialogueRequestId=function() return 3 end
            search=obj(74)
            search.bIsWon=true
            search.IsCanSearch=yes
            search.CurrentCanSearchCount=3
            shop=obj(76)
            shop.GetClass=cls("BP_InteractObjectReward_C")
            shop.bIsInteracted=true
            shop.CanAcceptInteractInput=yes
            shop.InteractPointData={SoulID=txt("SOULS_UNIQUE_GREED01"),RequiredCoin=50,
                bIsSpendSearchCost=true,bIsSkipRewardChoiceUI=false}
            shop.Interacted=called
            search.FindInteractObject=function(_,id)
                assert(id~=12)
                if id==7 then return shop end
            end
            oldFind=FindAllOf
            function FindAllOf(k)
                if k=="BCS_SearchModeSubsystem" then return {search} end
                if k=="BCS_DialogueSubsystem" then return {dlg} end
                return oldFind(k)
            end
            function FindFirstOf(k)
                if k=="BCS_SoulSubsystem" then return souls end
                return progress
            end
        """)
        if witnessed:
            self.assertTrue(self.run_request("inspect").startswith("ok v3"))
        self.lua.execute("""
            progress.CurrentLevelWinCount=16
            pc.Pawn=obj(92)
            pc.Pawn.GetClass=cls("BP_Player_Search_C")
            pc.UINavPC.ActiveWidget=nil
        """)

    def read_bar(self):
        from pgst_mcp import challenge as expedition
        packet=self.run_request("route_inspect",phase=16)
        self.assertTrue(packet.startswith("ok v5"),packet)
        s,h=expedition.parse(packet[3:])
        return s["spots"][0],h["token"]

    def test_old_marker_needs_native_checks_and_witnessed_battle(self):
        self.setup_bar()
        x,token=self.read_bar()
        self.assertTrue(x["interacted"] and x["ready"] and x["seen_fight"])
        self.assertFalse(x["used"])
        for flag in ("shop.CanAcceptInteractInput","souls.CanAcquireSoul","search.IsCanSearch"):
            self.lua.execute(flag+"=no")
            self.assertIn("route changed",self.run_request("route_open",7,0,16,token))
            x,t=self.read_bar()
            self.assertFalse(x["ready"])
            self.assertIn("spot unavailable",self.run_request("route_open",7,0,16,t))
            self.lua.execute(flag+"=yes")
            _,token=self.read_bar()
        self.assertEqual(self.lua.globals().calls,0)
        self.assertEqual(self.run_request("route_open",7,0,16,token),"ok interacted")
        x,t=self.read_bar()
        self.assertTrue(x["used"])
        self.assertIn("spot unavailable",self.run_request("route_open",7,0,16,t))
        self.assertEqual(self.lua.globals().calls,1)
        self.lua.execute("""
            shop["WB Choise"]=ui
            search.CurrentInteractingObject=shop
            pc.UINavPC.ActiveWidget=ui
            ui.GetClass=cls("WB_Choise_C")
        """)
        x,t=self.read_bar()
        self.assertTrue(x["bound"])
        self.assertEqual(self.run_request("route_buy",7,8,16,t),"ok purchase_callback")
        _,t=self.read_bar()
        self.assertIn("purchase not pending",self.run_request("route_buy",7,8,16,t))
        self.assertEqual(self.lua.globals().calls,2)
        # Same actor, new battle, new reward. The game's persistent marker
        # stays set while our previous-round purchase cannot block this one.
        self.lua.execute("""
            progress.CurrentRound=17
            pc.UINavPC.ActiveWidget=nil
            explorer=pc.Pawn
            pc.Pawn=game.Player
            search.CurrentInteractingObject=nil
            shop["WB Choise"]=nil
            shop.InteractPointData.SoulID=txt("SOULS_UNIQUE_WRATH02")
        """)
        self.assertTrue(self.run_request("inspect",widget=0).startswith("ok v3"))
        self.lua.execute("pc.Pawn=explorer;progress.CurrentLevelWinCount=17")
        from pgst_mcp import challenge as expedition
        data,h=expedition.parse(self.run_request("route_inspect",phase=17)[3:])
        x=data["spots"][0]
        self.assertTrue(x["interacted"] and x["ready"] and not x["used"])
        self.assertEqual(self.run_request("route_open",7,0,17,h["token"]),"ok interacted")
        self.assertEqual(self.lua.globals().calls,3)

    def test_mid_exploration_stays_conservative(self):
        self.setup_bar(witnessed=False)
        x,t=self.read_bar()
        self.assertTrue(x["used"])
        self.assertFalse(x["ready"] or x["seen_fight"])
        self.assertIn("spot unavailable",self.run_request("route_open",7,0,16,t))
        self.lua.execute("shop.bIsInteracted=false")
        x,t=self.read_bar()
        self.assertTrue(x["ready"])
        self.lua.execute("shop.InteractPointData.bIsSkipRewardChoiceUI=true")
        self.assertFalse(self.read_bar()[0]["ready"])

    def test_changed_phase_and_widget(self):
        self.assertIn("phase changed",self.run_request("accept_offer",phase=1))
        self.assertIn("widget changed",self.run_request("change_offer",widget=7))
        self.assertEqual(self.lua.globals().calls,0)

    def test_cards(self):
        self.lua.execute("pc.UINavPC.ActiveWidget=nil")
        self.assertEqual(self.run_request("choose_glass",1,0),"ok glass_callback")
        self.assertEqual(self.run_request("play_drink",10,0),"ok drink_callback")
        self.assertEqual(self.run_request("use_trick",10,0),"ok trick_callback")
        self.assertIn("drink left hand",self.run_request("play_drink",11,0))
        self.assertEqual(self.lua.globals().calls,3)

    def setup_before_start(self):
        self.lua.execute("""
            function cls(n) return function() return {GetFName=function() return {ToString=function() return n end} end} end end
            ui.GetClass=cls("WB_MainGame_BeforeStart_V2_C")
            ui.WB_ChoiseHandItem_Right=b
            ui.BndEvt__WB_MainGame_BeforeStart_V2_WB_ChoiseHandItem_Right_K2Node_ComponentBoundEvent_1_OnPressedRight__DelegateSignature=called
            ui.CurrentComponent=b
            ui.OnReturn=called
            ui.OnNext=called
            ui.OnPrevious=called
            b.GetClass=cls("WB_MainGame_SkillCard_C")
            b.GetFName=function() return {ToString=function() return "Card" end} end
            b.ParentWidget=ui
            b.SkillData=d
            b.GetParent=function() return nil end
            b.IsVisible=yes
            b.SetFocus=function() ui.CurrentComponent=b end
            b.OnButtonPressed=called
            b.OnButtonReleased=function() end
            b.OnButtonClicked=function() end
            function FindAllOf(k)
                if k=="BCS_MainGameSubsystem" then return {game} end
                if k=="BCS_ActorSelectionSubsystem" then return {sel} end
                if k=="UINavComponent" then return {b} end
                return {}
            end
        """)

    def test_inspect_and_duel(self):
        self.setup_before_start()
        packet=self.run_request("inspect")
        self.assertTrue(packet.startswith("ok v3"),packet)
        state=dict(active=True,event_scene=False,hand=[dict(id=10)],tricks=[dict(id=10)],
                   glasses=[dict(slot=1)],phase=2,turn=3,state_id="current")
        game=SimpleNamespace(world=100,gi=50,widget_address=8)
        with patch.object(bridge,"exchange",return_value=packet[3:]):
            actions.inspect(game,state)
        self.assertEqual(game.controls,{1:4})
        self.assertTrue(state["tricks"][0]["has_control"])
        self.assertEqual(bridge.resolve(state,"start_duel","current",None,None),0)
        self.assertEqual(bridge.resolve(state,"activate_control","current",1,None),1)
        self.assertRaises(ValueError,bridge.resolve,state,"activate_control","current",2,None)
        self.assertEqual(self.run_request("start_duel"),"ok duel_callback")
        self.assertEqual(self.run_request("use_trick",10),"ok control_callback")
        self.assertEqual(self.lua.globals().calls,2)

    def test_panel_and_discard(self):
        self.setup_before_start()
        self.lua.execute("ui.bDiscardMode=true;ui.DiscardSelection={CanConfirm=yes};ui.ConfirmDiscard=called")
        self.assertIn("not at duel start",self.run_request("start_duel"))
        self.assertEqual(self.run_request("confirm_discard"),"ok discard_callback")
        for action in bridge.PANEL:
            self.assertEqual(self.run_request(action),"ok panel_callback")
        self.lua.execute("ui.DiscardSelection.CanConfirm=function() return false end")
        self.assertIn("incomplete",self.run_request("confirm_discard"))
        self.assertEqual(self.lua.globals().calls,4)

    def setup_coin(self):
        self.setup_before_start()
        self.lua.execute("""
            coin=obj(8)
            coin.GetClass=cls("WB_CoinFlip_C")
            coin.IsInViewport=yes
            coin.IsVisible=yes
            coin.bUseFallbackResult=false
            coin["IsCurrentFront?"]=function() return front end
            ability=obj(23)
            ability.GetClass=cls("GA_SkillEffect_SelectGlass_ChangeDrinkByCoinflip_C")
            ability["WB CoinFlip"]=coin
            ability["Selected Glass"]=obj(50)
            ability.OnNext_10400D394E25648B290DC0BE82B7438F=called
            game.GlassPlacementHandler.GlassesOnBoard={ability["Selected Glass"]}
            oldFind=FindAllOf
            function FindAllOf(k)
                if k=="GA_SkillEffect_SelectGlass_ChangeDrinkByCoinflip_C" then return {ability} end
                return oldFind(k)
            end
            function ExecuteInGameThreadAfterFrames(n,fn) nextFrame=fn end
        """)

    def test_coin_front_choice_and_duplicate(self):
        self.setup_coin()
        packet=self.run_request("inspect")
        game=SimpleNamespace(world=100,gi=50,widget_address=8)
        state=dict(active=True,event_scene=False,glasses=[dict(slot=1)],tricks=[],phase=2,turn=3,state_id="s")
        with patch.object(bridge,"exchange",return_value=packet[3:]):
            actions.inspect(game,state)
        self.assertEqual(game.coin_target,(1,8,50,23))
        self.assertEqual(bridge.resolve(state,"coin_water","s",None,None),1)
        self.assertRaises(ValueError,bridge.resolve,state,"coin_water","s",1,None)
        self.assertRaises(ValueError,bridge.resolve,state,"choose_glass","s",1,None)
        self.lua.execute("front=true")
        self.assertEqual(self.run_request("coin_water",1),"ok stopped_front")
        self.assertIn("already stopped",self.run_request("coin_spirit",1))
        self.assertEqual(self.lua.globals().calls,1)

    def test_wait_for_back_and_recheck(self):
        self.setup_coin()
        self.lua.execute("front=true")
        tag="b"*32
        exp=self.lua.eval("os.time()")+3
        (self.root/"request").write_text(f"{tag} {exp} coin_spirit 1 100 2 3 8 50 23")
        self.lua.globals().poll()
        self.assertEqual(self.lua.globals().calls,0)
        self.lua.execute("nextFrame(); front=false; nextFrame()")
        self.assertEqual((self.root/(tag+".reply")).read_text(),"ok stopped_back")
        self.assertEqual(self.lua.globals().calls,1)

    def test_no_stop_on_stale_or_fallback(self):
        self.setup_coin()
        self.lua.execute("coin.bUseFallbackResult=true")
        self.assertIn("fallback",self.run_request("coin_water",1))
        self.assertIn("changed",self.run_request("coin_water",1,9))
        self.lua.execute("coin.IsInViewport=function() return false end")
        self.assertIn("no longer active",self.run_request("coin_water",1))
        self.assertEqual(self.lua.globals().calls,0)

    def test_cancel_if_turn_changes_between_frames(self):
        self.setup_coin()
        tag="c"*32
        exp=self.lua.eval("os.time()")+3
        (self.root/"request").write_text(f"{tag} {exp} coin_water 1 100 2 3 8 50 23")
        self.lua.execute("front=false; poll(); game.CurrentTurn=4; front=true; nextFrame()")
        self.assertIn("phase changed",(self.root/(tag+".reply")).read_text())
        self.assertEqual(self.lua.globals().calls,0)


class CoinVerification(unittest.TestCase):
    def test_open_water_can_outlive_stop_callback(self):
        from pgst_mcp import game as pgst
        game=SimpleNamespace(coin_target=(1,8,50,23),world=100,base=0,
            subsystem=lambda *a:123,q=lambda a:100,pointers=lambda a:[50],
            flag=lambda a:True,i=lambda addr:3)
        def frame(b):
            return dict(turn=3,inspection="ok",glasses=[dict(slot=1,opened=True,drink=dict(id=b))])
        with patch.object(pgst,"sample",side_effect=[frame(30),frame(30),frame(40)]) as sample, \
                patch.object(pgst.time,"sleep"):
            result=pgst.verify_coin(game,frame(30),"stopped_back","coin_spirit",1,0)
        self.assertEqual(sample.call_count,3)
        self.assertTrue(result["coin_result"]["verified"])
        self.assertEqual(result["coin_result"]["actual_id"],40)

    def test_confirm_only_actual_result(self):
        from pgst_mcp import game as pgst
        game=SimpleNamespace(coin_target=(1,8,50,23),world=100,base=0,
            subsystem=lambda *a:123, q=lambda a:100, pointers=lambda a:[50], flag=lambda a:True)
        for result,expected in [(30,"verified"),(40,"mismatch")]:
            game.i=lambda addr:3 if addr==123+0x37c else result
            with patch.object(pgst,"sample",return_value={"inspection":"ok",
                    "glasses":[{"slot":1,"opened":True,"drink":{"id":result}}]}):
                reply=pgst.verify_coin(game,{"turn":3},"stopped_front","coin_water",1,0)
                self.assertEqual(reply["coin_result"]["status"],expected)
                self.assertEqual(reply["coin_result"]["verified"],result==30)

    def test_reclosed_coin_target_is_private(self):
        from pgst_mcp import game as pgst
        game=SimpleNamespace(coin_target=(1,8,50,23),world=100,base=0,
            subsystem=lambda *a:123, q=lambda a:100, pointers=lambda a:[50],
            flag=lambda a:True, i=lambda addr:3)
        after={"inspection":"ok","glasses":[dict(slot=1,opened=False,drink=None)]}
        with patch.object(pgst,"sample",return_value=after), patch.object(pgst.time,"monotonic",side_effect=[0,7]):
            result=pgst.verify_coin(game,{"turn":3},"stopped_front","coin_water",1,0)
        self.assertIsNone(result["coin_result"]["actual_id"])
        self.assertFalse(result["coin_result"]["verified"])


class FairGlasses(unittest.TestCase):
    def test_known_but_closed_never_reads_contents(self):
        game=object.__new__(Live)
        game.flag=lambda address: address==100+0x2ee
        game.q=game.read=game.card=lambda *args:self.fail("Hidden drink accessed")
        cup=game.glass_state(100,2,100)
        self.assertTrue(cup["focused"])
        self.assertFalse(cup["known"] or cup["opened"])
        for key in ("drink","multiplier","modified_alcohol"):
            self.assertIsNone(cup[key])

    def test_reveal_and_hide_again(self):
        game=object.__new__(Live)
        game.q=lambda address:123
        game.card=lambda ptr:dict(id=40,alcohol=9)
        game.read=lambda *args:struct.pack("<f",3)
        game.flag=lambda address:True
        self.assertEqual(game.glass_state(100,2,100)["modified_alcohol"],27)
        flags=iter([True,False])
        game.flag=lambda address:next(flags)
        self.assertIsNone(game.glass_state(100,2,100)["drink"])

    def test_offer_metadata_matches_by_id_including_duplicates(self):
        game=SimpleNamespace(world=1,gi=2,widget_address=3)
        state=dict(active=True,event_scene=False,phase=0,turn=0,tricks=[],hand=[],
                   offered_drinks=[dict(id=i) for i in (10,10,90)])
        packet="v3\noffer\t1\t90\tC\t\t0\noffer\t2\t10\tA\t\t0\noffer\t3\t10\tA\t\t0"
        with patch.object(bridge,"exchange",return_value=packet):
            actions.inspect(game,state)
        self.assertEqual([c["name"] for c in state["offered_drinks"]],["A","A","C"])
