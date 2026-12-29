-- PGST 1.0.2. Only fixed game actions are accepted. No dynamic Lua or function names.
local helpers = require("UEHelpers")
local root = assert(os.getenv("LOCALAPPDATA")) .. "\\PGST_MCP\\"
local function valid(o) return o and o:IsValid() end
local function addr(o) return valid(o) and o:GetAddress() or 0 end
local function find_in_world(class, world)
    for _, obj in ipairs(FindAllOf(class) or {}) do
        if valid(obj) and addr(obj:GetWorld()) == world then return obj end
    end
end

local function choose_model(class, field, data)
    local match
    for _, vm in ipairs(FindAllOf(class) or {}) do
        if valid(vm) and addr(vm[field]:Get()) == addr(data) then
            assert(not match, "ambiguous view model")
            match = vm
        end
    end
    return assert(match, "card is not currently presented")
end

local function try(fn, default)
    local ok, result = pcall(fn)
    if ok and result ~= nil then return result end
    return default
end

local function class(o)
    return valid(o) and o:GetClass():GetFName():ToString() or ""
end

local function visible(o)
    if not valid(o) then return false end
    for _ = 1, 24 do
        if not o:IsVisible() then return false end
        local parent = o:GetParent()
        if not valid(parent) then return true end
        o = parent
    end
    return false
end

local function controls(widget)
    local result, seen = {}, {}
    if not valid(widget) then return result end
    local function add(c)
        if not valid(c) or seen[addr(c)] or addr(c.ParentWidget) ~= addr(widget) then return end
        if not c:GetIsEnabled() or not c:CanBeNavigated() or not visible(c) then return end
        seen[addr(c)] = true
        result[#result+1] = c
    end
    for _,kind in ipairs({"UINavComponent","WB_MainGame_SkillCard_C","WB_UINavButton_NoImage_C"}) do
        for _, c in ipairs(FindAllOf(kind) or {}) do pcall(add, c) end
    end
    pcall(function() add(widget.CurrentComponent) end)
    table.sort(result, function(a,b) return addr(a)<addr(b) end)
    return result
end

local function active(nav)
    if valid(nav.ActiveSubWidget) then return nav.ActiveSubWidget end
    return nav.ActiveWidget
end

-- Use the live control's own event handlers. A press can replace the widget.
local function activate(nav, widget, button)
    assert(valid(button) and visible(button) and button:CanBeNavigated() and button:GetIsEnabled(), "disabled control")
    button:SetFocus()
    assert(addr(active(nav)) == addr(widget) and addr(widget.CurrentComponent) == addr(button), "focus not acquired")
    button:OnButtonPressed()
    if valid(button) and valid(widget) and addr(active(nav)) == addr(widget) then
        button:OnButtonReleased()
        if valid(button) and valid(widget) and addr(active(nav)) == addr(widget) and
            addr(widget.CurrentComponent) == addr(button) and button:GetIsEnabled() then
            button:OnButtonClicked()
        end
    end
    return "control_callback"
end

local function belongs(o, root)
    for _=1,24 do
        if not valid(o) then return false end
        if addr(o) == addr(root) then return true end
        o = o:GetOuter()
    end
    return false
end

local function skill_card(widget, data)
    local match
    for _, c in ipairs(controls(widget)) do
        if class(c) == "WB_MainGame_SkillCard_C" and addr(c.SkillData) == addr(data) then
            assert(not match, "ambiguous skill control")
            match = c
        end
    end
    return match
end

local function selectable(sel, glass)
    if not valid(sel) or not sel:IsSelectionEnabled() or not valid(glass) or valid(glass.SelectedBy) then return false end
    local registered = false
    sel.RegisteredActors:ForEach(function(key, _)
        if addr(key:get()) == addr(glass) then registered = true end
    end)
    return registered
end

-- Only the Heaven/Hell ability owns both this widget and this selected glass.
-- The normal round-start toss also uses WB_CoinFlip and must never be stopped here.
local coinClass = "GA_SkillEffect_SelectGlass_ChangeDrinkByCoinflip_C"
local lastStop
local function coinTarget(game, world)
    local found
    for _,ability in ipairs(FindAllOf(coinClass) or {}) do
        if valid(ability) and class(ability)==coinClass then
            local coin = ability["WB CoinFlip"]
            local glass = ability["Selected Glass"]
            if valid(coin) and class(coin)=="WB_CoinFlip_C" and addr(coin:GetWorld())==world
                and coin:IsInViewport() and coin:IsVisible() and valid(glass)
                and valid(game.GlassPlacementHandler) then
                local board = game.GlassPlacementHandler.GlassesOnBoard
                for i=1,#board do
                    if addr(board[i])==addr(glass) then
                        assert(not found, "ambiguous Heaven/Hell target")
                        found = {ability=ability, coin=coin, glass=glass, slot=i}
                    end
                end
            end
        end
    end
    if not found then lastStop=nil end
    return found
end

local function coinMode(hit)
    if lastStop==addr(hit.coin) then return "settling" end
    if hit.coin.bUseFallbackResult~=false then return "fallback" end
    return "spinning"
end

local function stopCoin(game, world, command, slot, widget, glass, ability)
    local hit=assert(coinTarget(game,world),"coin no longer active")
    assert(hit.slot==slot and addr(hit.coin)==widget and addr(hit.glass)==glass
        and addr(hit.ability)==ability, "coin target changed")
    assert(coinMode(hit)=="spinning", "fallback or already stopped")
    local front=hit.coin["IsCurrentFront?"](hit.coin)
    assert(type(front)=="boolean","coin face unavailable")
    if front~=(command=="coin_water") then return "wait_face" end
    -- Use the ability's ordinary WaitNextInput continuation. It reads the same
    -- widget synchronously. Do not write IsFront, the animation, or DrinkData.
    lastStop=widget
    hit.ability:OnNext_10400D394E25648B290DC0BE82B7438F()
    return front and "stopped_front" or "stopped_back"
end

-- Bounded, tab-delimited data. Text never becomes a Lua function name or command.
-- Reward actors can survive a change of round. Their bIsInteracted is
-- diagnostic. Keep a one-use ledger for the current challenge round only.
local bar
local function barFor(world,gi,round)
    if not bar or bar.world~=world or bar.gi~=gi or bar.round~=round then
        bar={world=world,gi=gi,round=round,opened={},seenFight=false}
    end
    return bar
end
local function inspect(game, widget, world)
    local rows = {"v3"}
    local function row(...)
        local cells = {...}
        for i,v in ipairs(cells) do cells[i] = tostring(v):gsub("[%c]", " ") end
        if #rows < 256 then rows[#rows+1] = table.concat(cells,"\t") end
    end
    local function text(fn)
        return try(function() return fn():ToString() end,"")
    end
    local hit=coinTarget(game,world)
    if hit then
        row("coin",coinMode(hit),hit.slot,addr(hit.coin),addr(hit.glass),addr(hit.ability))
        return table.concat(rows,"\n")
    end
    if valid(widget) then
        for _,c in ipairs(controls(widget)) do
            local id = class(c) == "WB_MainGame_SkillCard_C" and try(function() return c.SkillData.SkillItemID end,0) or 0
            row("control",addr(c),class(c),c:GetFName():ToString(),
                text(function() return c.ComponentText end),id,addr(c)==addr(widget.CurrentComponent) and 1 or 0)
        end
        for _,kind in ipairs({"TextBlock","RichTextBlock"}) do
            for _,o in ipairs(FindAllOf(kind) or {}) do
                if try(function() return belongs(o,widget) and visible(o) end,false) then
                    local label = text(function() return o:GetText() end)
                    if label == "" then label = text(function() return o.Text end) end
                    if label ~= "" then row("label",o:GetFName():ToString(),label) end
                end
            end
        end
        if class(widget)=="WB_MainGame_BeforeStart_V2_C" or try(function() return widget.bDiscardMode end,false) then
            if widget.bDiscardMode then
                row("discard",try(function() return widget.DiscardSelection:CanConfirm() end,false) and 1 or 0,
                    try(function() return widget.DiscardSelection:GetSelectedCount() end,0),
                    try(function() return widget.DiscardSelection:GetRequiredCount() end,0))
            elseif try(function() return widget.WB_ChoiseHandItem_Right:GetIsEnabled() and visible(widget.WB_ChoiseHandItem_Right) end,false) then
                row("duel",1)
            end
        end
    end
    if class(widget)=="WB_Choise_C" then
        game.DrinkDeck:ForEach(function(i,item)
            local d=item:get()
            if valid(d) then row("offer",i,d.DrinkID,text(function() return d.DrinkName end),
                text(function() return d.Description end),0) end
        end)
        return table.concat(rows,"\n")
    end
    local sel = find_in_world("BCS_ActorSelectionSubsystem",world)
    if valid(game.GlassPlacementHandler) then
        game.GlassPlacementHandler.GlassesOnBoard:ForEach(function(i,item)
            local g = item:get()
            if try(function() return selectable(sel,g) end,false) then row("glass",i) end
        end)
    end
    game.PlayerDrinkHand:ForEach(function(i,item)
        local d=item:get()
        if valid(d) then
            local usable = try(function()
                return choose_model("BCS_ViewModel_DrinkCard","DrinkData",d):CanFocus()
            end,false)
            row("drink",i,d.DrinkID,text(function() return d.DrinkName end),
                text(function() return d.Description end),usable and 1 or 0)
        end
    end)
    local progress=FindFirstOf("BCS_PlayerProgressSubsystem")
    if valid(progress) then
        if progress.CurrentGameLevel==5 and valid(game.Player) and
            progress.CurrentLevelWinCount==progress.CurrentRound-1 and progress:IsInChallengeMode() then
            local run=barFor(world,addr(progress:GetOuter()),progress.CurrentRound)
            run.seenFight=true
            if (run.left or run.lastDraw) and game.CurrentTurn==0 and not game.bIsEventScene
                    and addr(helpers.GetPlayerController().Pawn)==addr(game.Player)
                    and class(widget)=="WB_Choise_C" then
                run.left=nil
                run.mirror=nil
                run.lastDraw=nil
            end
        end
        progress.CurrentSkillItems:ForEach(function(i,item)
            local d = item:get()
            if valid(d) then
                local vm=try(function() return choose_model("BCS_ViewModel_SkillItemCard","SourceSkillItem",d) end)
                local usable=try(function() return valid(vm) and vm:CanSelectActiveSkill() end,false)
                row("trick",i,d.SkillItemID,text(function() return d.ItemName end),
                    text(function() return vm:GeDescriptionMain() end),usable and 1 or 0)
            end
        end)
    end
    return table.concat(rows,"\n")
end

-- Challenge only. Keep a private, one-use snapshot for the next callback.
local routeSnapshot
local function route(pc,command,target,world,round,request,ui,gi,token)
    local retry=command:match("^retry_")~=nil
    local search=assert(find_in_world("BCS_SearchModeSubsystem",world),"no exploration subsystem")
    local progress=FindFirstOf("BCS_PlayerProgressSubsystem")
    assert(valid(progress) and addr(progress:GetOuter())==gi and progress:IsInChallengeMode()
        and progress.CurrentGameLevel==5 and progress.CurrentRound==round and round>=1 and round<=99,
        "challenge changed")
    local souls=FindFirstOf("BCS_SoulSubsystem")
    assert(valid(souls) and addr(souls:GetOuter())==gi,"soul subsystem changed")
    local dlg=assert(find_in_world("BCS_DialogueSubsystem",world),"no dialogue")
    local nav=pc.UINavPC
    local w=active(nav)
    local exploring=class(pc.Pawn)=="BP_Player_Search_C"
    local current=search.CurrentInteractingObject
    local dialogue=dlg:IsDialogueVisible()
    local waiting=dlg:IsWaitingForNext()
    local rid=dlg:GetDialogueRequestId()
    local rows={}
    local function row(...)
        local cells={...}
        for j,v in ipairs(cells) do cells[j]=tostring(v):gsub("[%c]"," ") end
        rows[#rows+1]=table.concat(cells,"\t")
    end
    local function txt(x) return try(function() return x:ToString() end,"") end
    local function bit(b) return b and 1 or 0 end
    row("route",addr(w),class(w),addr(pc.Pawn),bit(exploring),bit(search.bIsWon),
        search.CurrentCanSearchCount,bit(search.bIsEventScene),rid,bit(dialogue),bit(waiting),
        txt(dlg.CurrentDialogueText),addr(current),progress.CurrentCoins,progress.CurrentLevelWinCount)
    local points={}
    local ledger=barFor(world,gi,round)
    if retry then
        -- Only the mirror and the free return door exist on this channel.
        -- Never share a displayed choice or a one-use receipt with the bar.
        assert(ledger.seenFight and progress.CurrentLevelWinCount==round-1,"unverified challenge loss")
        if exploring then
            assert(search.bIsWon==false,"not a loss search")
            local mirror=search:FindInteractObject(12)
            local door=search:FindInteractObject(15)
            if valid(mirror) and class(mirror)=="BP_InteractObjectReward_C" then
                local d=mirror.InteractPointData
                local key=txt(d.SoulID)
                if key:match("^SOULS_UNIQUE_ICE0[123]$") then
                    local asset=souls:FindSoulByID(d.SoulID)
                    local cost=valid(asset) and souls:GetEffectiveRequiredCoin(asset) or -1
                    local can=valid(asset) and souls:CanAcquireSoul(d.SoulID)
                    local bound=valid(w) and addr(mirror["WB Choise"])==addr(w)
                    local ready=can and cost==10 and mirror:CanAcceptInteractInput()
                        and not d.bIsSkipRewardChoiceUI and not d.bIsSpendSearchCost
                    row("mirror",addr(mirror),key,cost,bit(ready),bit(bound),bit(can))
                    points[12]={a=mirror,ready=ready,bound=bound,cost=cost,key=key,can=can}
                end
            end
            if valid(door) and class(door)=="BP_InteractObjectReward_C" then
                local d=door.InteractPointData
                local key=txt(d.SoulID)
                local free=(key=="" or key=="None") and d.RequiredCoin==0
                    and not d.bIsSpendSearchCost and door:CanAcceptInteractInput()
                row("back",addr(door),bit(free))
                points[15]={a=door,ready=free}
            end
        end
    elseif exploring then
        local searchable=search.CurrentCanSearchCount>0 and search:IsCanSearch()
        local function spot(a,id)
            if class(a)~="BP_InteractObjectReward_C" then return end
            local d=a.InteractPointData
            local key=txt(d.SoulID)
            local stool=id==13
            if not stool and (id<3 or id>11 or not key:match("^SOULS_")) then return end
            local cost=d.RequiredCoin
            local asset=nil
            local can=stool
            if not stool then
                asset=souls:FindSoulByID(d.SoulID)
                can=valid(asset) and souls:CanAcquireSoul(d.SoulID)
                if valid(asset) then cost=souls:GetEffectiveRequiredCoin(asset) end
            end
            local accepts=a:CanAcceptInteractInput()
            local used=not stool and (ledger.opened[id]~=nil or
                (a.bIsInteracted and not ledger.seenFight))
            local ready=can and accepts and (stool or
                (searchable and not used and not d.bIsSkipRewardChoiceUI))
            local bound=valid(w) and addr(a["WB Choise"])==addr(w)
            row("spot",id,addr(a),key,cost,bit(ready),bit(bound),bit(used),
                txt(d.RewardChoiceTitle),txt(d.RewardChoiceDescriptionMain),bit(d.bIsSpendSearchCost),
                txt(d.ChoiceAcceptText),txt(d.ChoiceRejectText),bit(d.bIsSkipRewardChoiceUI),
                bit(a.bIsInteracted),bit(can),bit(accepts),bit(searchable),bit(ledger.seenFight))
            points[id]={a=a,ready=ready,bound=bound,cost=cost,key=key,stool=stool,can=can}
        end
        for id=3,13 do
            if id~=12 then
                local a=search:FindInteractObject(id)
                if valid(a) then spot(a,id) end
            end
        end
    end
    if valid(w) then
        for _,c in ipairs(controls(w)) do
            row("button",addr(c),c:GetFName():ToString(),txt(c.ComponentText))
        end
        for _,kind in ipairs({"TextBlock","RichTextBlock"}) do
            for _,o in ipairs(FindAllOf(kind) or {}) do
                if try(function() return belongs(o,w) and visible(o) end,false) then
                    local label=try(function() return o:GetText():ToString() end,"")
                    if label~="" then row("text",o:GetFName():ToString(),label) end
                end
            end
        end
    end
    table.sort(rows)
    local signature=table.concat(rows,"\n")
    if command=="route_inspect" or command=="retry_inspect" then
        if not routeSnapshot or routeSnapshot.signature~=signature or routeSnapshot.retry~=retry then
            routeSnapshot={signature=signature,retry=retry,token=math.floor(os.clock()*1000000)+1}
        end
        return (retry and "v6\t" or "v5\t")..routeSnapshot.token.."\n"..signature
    end
    local lastDraw=command=="route_draw"
    if lastDraw then
        assert(round==99 and progress.CurrentLevelWinCount==98 and ledger.seenFight
             and not exploring and not valid(current) and not valid(w) and target==0
             and dialogue and waiting and ledger.lastDraw~=rid,"not a pending final draw")
    end
    assert((round<99 or retry or lastDraw) and routeSnapshot and routeSnapshot.retry==retry and routeSnapshot.token==token and
        routeSnapshot.signature==signature and rid==request and addr(w)==ui,"route changed")
    routeSnapshot=nil
    if command=="route_next" or command=="retry_next" or lastDraw then
        assert(not valid(w) and dialogue and waiting,"not a standalone dialogue")
        -- The controller notifies both the ability system and Chobi's message listener.
        assert(class(pc)=="BP_PlayerController_MainGame_C","controller changed")
        if lastDraw then ledger.lastDraw=rid end
        pc:InpActEvt_IA_Common_Next_K2Node_EnhancedInputActionEvent_5({},0,0,nil)
        return "dialogue_next"
    end
    if (command=="route_button" or command=="retry_button") and class(w)=="WB_LevelUpOk_C" then
        for _,c in ipairs(controls(w)) do
            if addr(c)==target and c:GetFName():ToString()=="OkButton" and txt(c.ComponentText)=="OK" then
                return activate(nav,w,c)
            end
        end
        error("missing level confirmation")
    end
    if retry then
        assert(exploring and search.bIsWon==false,"outside loss exploration")
        if command=="retry_button" and (class(w)=="WB_SoulTrickResult_C" or class(w)=="WB_SoulResult_C") then
            assert(ledger.mirror and ledger.mirror.sent,"no mirror purchase")
            for _,c in ipairs(controls(w)) do
                if addr(c)==target and c:GetFName():ToString()=="OkButton"
                    and txt(c.ComponentText)=="OK" then return activate(nav,w,c) end
            end
            error("missing mirror OK")
        end
        local entry=assert(points[target],"unknown recovery point")
        if command=="retry_open" then
            assert(target==12 and not ledger.mirror and not ledger.left and not valid(w)
                and not valid(current) and not dialogue and not search.bIsEventScene and entry.ready
                and entry.cost==10 and progress.CurrentCoins>=10,"mirror unavailable")
            ledger.mirror={actor=addr(entry.a),key=entry.key,coins=progress.CurrentCoins}
            entry.a:Interacted()
            return "mirror_open"
        end
        if command=="retry_buy" then
            local opened=ledger.mirror
            assert(target==12 and opened and not opened.sent and not ledger.left
                and opened.actor==addr(entry.a) and opened.key==entry.key and entry.cost==10
                and opened.coins==progress.CurrentCoins and progress.CurrentCoins>=10
                and entry.can and entry.bound and class(w)=="WB_Choise_C" and
                (not valid(current) or addr(current)==addr(entry.a)),"mirror purchase changed")
            assert(visible(w.NavButtonRight) and w.NavButtonRight:GetIsEnabled(),"mirror purchase disabled")
            opened.sent=true
            w:BndEvt__WB_Choise_NavButtonRight_K2Node_ComponentBoundEvent_6_OnPressedEvent__DelegateSignature()
            return "mirror_buy"
        end
        if command=="retry_back" then
            local opened=ledger.mirror
            local paid=opened and opened.sent and progress.CurrentCoins==opened.coins-10
            assert(target==15 and not ledger.left and entry.ready and not valid(w) and not valid(current)
                and not dialogue and not search.bIsEventScene and
                (paid or (not opened and progress.CurrentCoins<10)),"return unavailable")
            ledger.left=true
            entry.a:Interacted()
            return "return_to_bar"
        end
        error("unknown recovery command")
    end
    assert(exploring and search.bIsWon,"not exploring after a win")
    if command=="route_open" then
        local entry=assert(points[target],"unknown spot")
        assert(entry.ready and not valid(w) and not valid(current) and not waiting and
            not search.bIsEventScene and (entry.stool or (search:IsCanSearch() and entry.cost>=0
            and entry.cost<=progress.CurrentCoins)), "spot unavailable")
        if not entry.stool then
            ledger.opened[target]={actor=addr(entry.a),key=entry.key,cost=entry.cost,coins=progress.CurrentCoins}
        end
        entry.a:Interacted()
        return "interacted"
    end
    if command=="route_buy" then
        local entry=assert(points[target],"unknown purchase")
        local opened=ledger.opened[target]
        assert(opened and not opened.sent and opened.actor==addr(entry.a) and opened.key==entry.key
            and opened.cost==entry.cost and opened.coins==progress.CurrentCoins,"purchase not pending")
        assert(not entry.stool and entry.can and entry.bound and class(w)=="WB_Choise_C" and
            entry.cost>=0 and entry.cost<=progress.CurrentCoins and
            (not valid(current) or addr(current)==addr(entry.a)),"purchase changed")
        assert(visible(w.NavButtonRight) and w.NavButtonRight:GetIsEnabled(),"purchase disabled")
        opened.sent=true
        w:BndEvt__WB_Choise_NavButtonRight_K2Node_ComponentBoundEvent_6_OnPressedEvent__DelegateSignature()
        return "purchase_callback"
    end
    if command=="route_button" then
        if class(w)=="WB_SoulTrickResult_C" or class(w)=="WB_SoulResult_C" then
            for _,c in ipairs(controls(w)) do
                if addr(c)==target and c:GetFName():ToString()=="OkButton" then return activate(nav,w,c) end
            end
            error("missing OK")
        end
        assert(class(w)=="WB_ChoiseSimple_C" and points[13] and
            addr(current)==addr(points[13].a),"not a challenge stool choice")
        for _,c in ipairs(controls(w)) do
            if addr(c)==target and txt(c.ComponentText)=="挑战下一轮" then return activate(nav,w,c) end
        end
    end
    error("unknown challenge action")
end

local function dispatch(command, target, world, phase, turn, widget_id, actor_id, data_id)
    local pc = helpers.GetPlayerController()
    assert(valid(pc) and addr(pc:GetWorld()) == world, "world changed")
    if command == "ping" then return "connected_v6" end
    if command:match("^route_") or command:match("^retry_") then
        return route(pc,command,target,world,phase,turn,widget_id,actor_id,data_id)
    end
    local game = find_in_world("BCS_MainGameSubsystem", world)
    assert(game and game.CurrentPhase == phase and game.CurrentTurn == turn, "phase changed")
    local nav = pc.UINavPC
    local widget = nav.ActiveSubWidget
    if not valid(widget) then widget = nav.ActiveWidget end
    if command=="coin_water" or command=="coin_spirit" then
        assert(valid(game.Player) and addr(pc.Pawn)==addr(game.Player)
            and valid(game.MainGameDirector) and not game.bIsEventScene,"not in player battle")
        return stopCoin(game,world,command,target,widget_id,actor_id,data_id)
    end
    assert(addr(widget) == widget_id, "widget changed")
    if command == "inspect" then return inspect(game, widget, world) end
    assert(not coinTarget(game,world),"finish Heaven/Hell first")
    local ui_only = command=="focus_control" or command=="activate_control" or
        command=="return_panel" or command=="next_panel" or command=="previous_panel"
    if not ui_only then
        assert(valid(game.MainGameDirector) and valid(game.Player) and addr(pc.Pawn)==addr(game.Player), "not controlling player")
        assert(not game.bIsEventScene, "event in progress")
    end
    if command == "start_duel" then
        assert(class(widget) == "WB_MainGame_BeforeStart_V2_C" and not widget.bDiscardMode, "not at duel start")
        local right = widget.WB_ChoiseHandItem_Right
        assert(visible(right) and right:GetIsEnabled(), "duel not available")
        widget:BndEvt__WB_MainGame_BeforeStart_V2_WB_ChoiseHandItem_Right_K2Node_ComponentBoundEvent_1_OnPressedRight__DelegateSignature()
        return "duel_callback"
    elseif command == "confirm_discard" then
        assert(valid(widget) and widget.bDiscardMode and
            widget.DiscardSelection:CanConfirm(), "discard selection incomplete")
        widget:ConfirmDiscard()
        return "discard_callback"
    elseif command == "focus_control" or command == "activate_control" then
        for _,c in ipairs(controls(widget)) do
            if addr(c) == data_id then
                if command == "focus_control" then c:SetFocus() return "focus_requested" end
                return activate(nav,widget,c)
            end
        end
        error("control unavailable")
    elseif command == "return_panel" or command == "next_panel" or command == "previous_panel" then
        assert(valid(widget), "no active panel")
        if command == "return_panel" then widget:OnReturn()
        elseif command == "next_panel" then widget:OnNext()
        else widget:OnPrevious() end
        return "panel_callback"
    end
    local choice = valid(widget) and widget:GetClass():GetFName():ToString() == "WB_Choise_C"
    if command == "focus_change" or command == "focus_accept" or
        command == "change_offer" or command == "accept_offer" then
        assert(choice, "not at offer")
        local left = command == "focus_change" or command == "change_offer"
        local button = left and widget.NavButtonLeft or widget.NavButtonRight
        assert(valid(button) and button:GetIsEnabled() and button:CanBeNavigated(), "button disabled")
        if command == "focus_change" or command == "focus_accept" then
            button:SetFocus()
            return "focus_requested"
        end
        -- Invoke the Blueprint callback bound to the corresponding UINav component.
        if left then
            widget:BndEvt__WB_Choise_NavButtonLeft_K2Node_ComponentBoundEvent_7_OnPressedEvent__DelegateSignature()
        else
            widget:BndEvt__WB_Choise_NavButtonRight_K2Node_ComponentBoundEvent_6_OnPressedEvent__DelegateSignature()
        end
        return "offer_callback"
    end
    assert(not choice and target > 0 and data_id > 0, "no battle target")
    if command == "choose_glass" or command == "focus_glass" then
        local sel = find_in_world("BCS_ActorSelectionSubsystem", world)
        assert(sel and sel:IsSelectionEnabled(), "selection not active")
        local glasses = game.GlassPlacementHandler.GlassesOnBoard
        assert(target <= #glasses, "invalid slot")
        local glass = glasses[target]
        assert(addr(glass) == data_id and not valid(glass.SelectedBy), "glass unavailable")
        assert(selectable(sel,glass), "glass not selectable")
        sel:SetSelectedActor(glass)
        assert(addr(sel:GetSelectedActor()) == data_id, "focus rejected")
        if command == "focus_glass" then return "focus_requested" end
        glass:Select(game.Player)
        return "glass_callback"
    elseif command == "play_drink" then
        local data
        game.PlayerDrinkHand:ForEach(function(_, item)
            local d = item:get()
            if addr(d) == data_id and d.DrinkID == target then data = d end
        end)
        assert(data, "drink left hand")
        local vm = choose_model("BCS_ViewModel_DrinkCard", "DrinkData", data)
        assert(vm:CanFocus(), "drink not available")
        vm:Selected()
        return "drink_callback"
    elseif command == "use_trick" then
        local progress = FindFirstOf("BCS_PlayerProgressSubsystem")
        assert(valid(progress) and addr(progress:GetOuter()) == actor_id, "game instance changed")
        local data
        progress.CurrentSkillItems:ForEach(function(_, item)
            local d = item:get()
            if addr(d) == data_id and d.SkillItemID == target then data = d end
        end)
        assert(data and not data.bIsSealed and data.bCanSelect, "trick unavailable")
        local control = skill_card(widget,data)
        if control then return activate(nav,widget,control) end
        local vm = choose_model("BCS_ViewModel_SkillItemCard", "SourceSkillItem", data)
        assert(vm:CanSelectActiveSkill(), "trick condition unmet")
        vm:Selected()
        return "trick_callback"
    end
    error("unknown command")
end

local function reply(id, ok, msg)
    local out = io.open(root..id..".tmp", "wb")
    if out then
        if #tostring(msg)>65536 then ok=false msg="response too large" end
        out:write(ok and "ok " or "error ", tostring(msg))
        out:close()
        os.rename(root..id..".tmp", root..id..".reply")
    end
end

-- A request is claimed before dispatch. Never replay it after a timeout or reload.
local pending
local function poll()
    local f = io.open(root.."request", "rb")
    if not f then return end
    local line = f:read(512)
    f:close()
    if not line then return end
    local id, expiry, cmd, target, world, phase, turn, ui, gi, data =
        line:match("^(%x+) (%d+) ([a-z_]+) (%d+) (%d+) (%-?%d+) (%-?%d+) (%d+) (%d+) (%d+)$")
    if not id or #id ~= 32 then return end
    local claimed = root..id..".claimed"
    if not os.rename(root.."request", claimed) then return end
    local check = io.open(claimed, "rb")
    if not check then return end
    local actual = check:read(512)
    check:close()
    os.remove(claimed)
    if actual ~= line or tonumber(expiry) < os.time() or tonumber(expiry) > os.time()+4 then return end
    if pending then return reply(id,false,"coin stop in progress") end
    local function step()
        if os.time()>tonumber(expiry) then
            pending=nil
            return reply(id,false,"coin expired without stopping")
        end
        local ok,msg=pcall(dispatch,cmd,tonumber(target),tonumber(world),tonumber(phase),
            tonumber(turn),tonumber(ui),tonumber(gi),tonumber(data))
        if ok and msg=="wait_face" then
            pending=id
            ok,msg=pcall(ExecuteInGameThreadAfterFrames,1,step)
            if ok then return end
        end
        pending=nil
        reply(id,ok,msg)
    end
    step()
end
LoopInGameThreadWithDelay(50, poll)
print("[PGST] Bridge ready\n")
