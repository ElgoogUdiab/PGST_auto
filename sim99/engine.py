"""Seeded campaign referee. No policy is given the shuffled row or future draws."""
from __future__ import annotations

from dataclasses import dataclass,field,replace
from random import Random

from .data import require
from .partner_rules import distribution
from .deck import deal, replenish, initial
from .economy import (
    CONST, ROUNDS, Run, SKILL, advance_gauge, deck_income, offer_cost, searches,
    stage as arrival, supply, victory_income, ICE, SOUL
)
from .resolve import (
    Context, ACTIVE, END, active_ranks, altered, condition, delta, gain_factor,
    rank_at, raw_worlds, resolve, tax, trigger_chance, modifiers
)


def stream(seed,n,retry,t,kind,index=0):
    """Separate local chance streams by fight, attempt, turn and event."""
    return Random(((((seed*128+n)*64+retry)*512+t)*32+kind)*64+index)


@dataclass(frozen=True,slots=True)
class View:
    run:Run
    t:int
    ctx:Context
    hand:tuple
    sealed:tuple
    coins:int
    gauge:int
    positive:int
    offer:tuple=()
    worlds:tuple=()
    opened:tuple=()
    rolls:int=0
    price:int=0

    @property
    def gear(self):
        return self.run.gear

    @property
    def ranks(self):
        return active_ranks(self.gear,self.hand,self.ctx.a,self.ctx.limit,self.ctx.rules,self.sealed)


@dataclass(slots=True)
class Fight:
    n:int
    outcome:str="timeout"
    turns:int=0
    coins:int=0
    positive:int=0
    paid:int=0
    tax:int=0
    rule_fee:int=0
    deck_reward:int=0
    reward:int=0
    discards:int=0
    checks:int=0
    coin_calls:int=0
    disadvantaged:int=0
    no_safe:int=0
    reason:str=""
    max_excess:int=0
    final_self:int=0
    final_foe:int=0
    overflow:int=0
    multiplier:int=1
    cap_loss:int=0
    decisions:int=0
    initial_hand:tuple=()
    leftover:tuple|None=None
    trace:list=field(default_factory=list)
    final:View|None=None


def modify(hand,t,rules,gear,rng,*,a=0,limit=None,coins=0):
    """Hand and expiry move together. Passive effects travel with the card."""
    sealed=()
    if 7 in rules:
        active=tuple(sorted(dict(gear.ranks)))
        for j,(k,expiry) in enumerate(hand):
            if k<100:
                hand[j]=(rng.choice(active),expiry)
    if 15 in rules and hand:
        hand[rng.randrange(len(hand))]=(201,t+2)
    if 12 in rules and hand:
        # Eligible types are grouped before the random draw. Cold Head can be kept.
        caps = dict(gear.ranks)
        all_keys = sorted({k for k, e in hand if k in SKILL})
        keys = [k for k in all_keys if coins >= tax(rules) and
                rank_at(k, a, limit or gear.limit, caps.get(k,0),
                        gear.offset + (20 if 9 in rules else 0))] or all_keys
        if keys:
            keep=rng.choice(keys)
            # A single independent redraw from the same list, not a ban.
            if keep==1 and rng.random()<1/3:
                keep=rng.choice(keys)
            sealed=tuple(j for j,(k,_) in enumerate(hand) if k<100 and k!=keep)
    if 18 in rules and hand:
        # Asset not selected by the 99 tables in this build.
        sealed=tuple(j for j,(k,_) in enumerate(hand) if k<100 and rng.randrange(2))
    return sealed


def carry(hand,t):
    """Rebase remaining passive duration after the final drink."""
    return tuple((k, None if e is None else e-t-1) for k,e in hand if e is None or e > t+1)


@dataclass(frozen=True, slots=True)
class Move:
    skill: int
    target: tuple[int, ...] | int


@dataclass(frozen=True, slots=True)
class Prompt:
    """Only public information. Cup targets in the Python API start at zero."""
    kind: str
    view: View
    ids: tuple = ()
    count: int = 0
    outcome: str = ""
    stock: tuple = ()
    bought: tuple = ()


def battle(run, seed, *, lost=False, trace=False):
    require(not (run.complete or run.dead),"finished campaign")
    n=run.wins+1
    stage=ROUNDS[n-1]
    gear=run.gear
    stats=Fight(n,coins=run.coins)
    limit,goal=gear.limit,stage["limit"]
    a=b=gauge=0
    def rng(kind,index=0):
        return stream(seed,n,run.retry,t,kind,index)
    def add(amount):
        stats.overflow+=max(0,stats.coins+amount-CONST["max_coins"])
        stats.coins=min(CONST["max_coins"],stats.coins+amount)
        require(stats.coins>=0,"negative balance")
    def stop(reason):
        stats.outcome=reason
        stats.final_self=a
        stats.final_foe=b
        return stats
    def log(kind,**detail):
        if trace:
            stats.trace.append(dict(t=t,event=kind,a=a,b=b,coins=stats.coins,**detail))

    t=0
    if run.held is not None:
        require(run.retry>0,"unexpected carried cards")
        hand=list(run.held)
    else:
        hand=[(k,None) for k in initial(gear,rng(0))]
    stats.initial_hand=tuple(hand)
    if limit<=0:
        # Consecutive draws under rule 17 can exhaust the cap completely.
        # Preserve the carried hand for audit. No drink, turn or win occurred.
        stats.reason="exhausted_limit"
        return stop("stop")
    for t in range(192):
        stats.turns=t+1
        hand[:]=[(k,e) for k,e in hand if e is None or e>t]
        rules=()
        if gauge>=CONST["gauge"]:
            force=False
            for changes in range(5):
                rows=distribution(arrival(n,lost),gear.pool,b,goal,force)
                ids,price,_=rng(1,changes).choices(rows,weights=[r[-1] for r in rows])[0]
                visible=View(run,t,Context(a,b,limit,goal),tuple(k for k,e in hand),(),
                             stats.coins,gauge,stats.positive)
                action=yield Prompt("rules", replace(visible,price=price,rolls=changes), ids=ids)
                require(action in ("change","accept"),"expected a proposal decision")
                change = action == "change"
                require(not change or (changes < 4 and price <= stats.coins),"illegal rule change")
                force = len(ids) == 2
                log("rule",ids=ids,price=price,change=change)
                if not change:
                    rules=ids
                    break
                add(-price)
                stats.rule_fee+=price
            if 6 in rules:
                b//=2
        sealed=modify(hand,t,rules,gear,rng(2),a=a,limit=limit,coins=stats.coins)
        residual=gauge-CONST["gauge"]*int(bool(rules))
        mult=gain_factor(gear,rules)
        def frame():
            ids=tuple(k for k,e in hand)
            return View(run,t,Context(a,b,limit,goal,delta(ids),rules,effects=modifiers(ids)),ids,sealed,
                        stats.coins,residual,stats.positive)
        # A fresh deal is independent of any revealed cup from a previous offer.
        for rolls in range(8):
            price=offer_cost(n,rolls,gear.free,rules)
            offer=deal(gear,rules,b,rng(3,rolls))
            worlds=raw_worlds(offer)
            view=replace(frame(),offer=offer,worlds=worlds,rolls=rolls,price=price)
            action=yield Prompt("offer",view)
            log("offer",offer=offer,price=price,choice=action)
            if action=="stop":
                stats.reason="refused_offer"
                stats.no_safe+=1
                return stop("stop")
            if action=="accept":
                break
            require(action=="change" and rolls<7 and price<=stats.coins,"illegal drink change")
            stats.paid+=price
            add(-price)
        bonus=deck_income(offer,mult)
        stats.deck_reward+=bonus
        add(bonus)
        row=list(offer)
        rng(4,rolls).shuffle(row)
        row=tuple(row)
        opened=set()
        for step in range(len(hand)+1):
            current=replace(frame(),offer=offer,worlds=worlds,opened=tuple(sorted(opened)),
                            rolls=rolls,price=price)
            request=yield Prompt("board",current)
            stats.decisions+=1
            if request is None:
                stats.reason="refused_board"
                stats.no_safe+=1
                return stop("stop")
            k,target=request.skill,request.target
            levels=current.ranks
            lv=levels.get(abs(k),0)
            log("move",skill=k,target=target,opened=tuple((j,row[j]) for j in sorted(opened)),
                hand=current.hand,rules=rules,sealed=sealed)
            if k:
                require(abs(k) in ACTIVE and lv and stats.coins>=tax(rules),"invalid or unaffordable skill")
                j=next(i for i,(x,_) in enumerate(hand) if x==abs(k) and i not in sealed)
                hand.pop(j)
                sealed=tuple(idx-(idx>j) for idx in sealed)
                add(-tax(rules))
                stats.tax+=tax(rules)
            if k in (1,4,8,-8):
                require(target in (0,1,2),"invalid target")
                if k==1:
                    stats.checks+=1
                    require(target not in opened,"already inspected")
                    extra=sorted(set(range(3))-opened-{target})
                    random=rng(5,step)
                    if extra and random.random()<SKILL[1]["effects"][lv-1]["extra_check"]/100:
                        opened.add(random.choice(extra))
                if abs(k)==8:
                    stats.coin_calls+=1
                row=altered(row,k,target,lv)
                opened.add(target)
                visible={j:row[j] for j in opened}
                worlds=condition(worlds,visible,k,target,lv)
                continue
            require(k in END and isinstance(target,tuple) and set(target)<={0,1,2} and
                    len(set(target))==len(target)==1+int(k==2),"invalid final selection")
            hit=rng(7).random()<trigger_chance(k,lv)
            other=rng(8).choice(sorted(set(range(3))-set(target)))
            ctx=current.ctx
            result=resolve(ctx,row,k,target,lv,hit,other)
            a,b=result.mine,result.enemy
            stats.positive+=result.positive
            if result.limit!=limit:
                stats.cap_loss+=limit-result.limit
                limit=result.limit
            gauge=advance_gauge(gauge,rules,result.enemy_cups)
            residual=gauge
            log("settled",outcome=result.state,positive=stats.positive,gauge=gauge)
            stats.multiplier=mult
            if result.state in ("win","draw"):
                stats.reward=victory_income(a,b,goal,mult)
                add(stats.reward)
            if result.state!="live":
                if result.state=="draw":
                    stats.leftover=carry(hand,t)
                stats.max_excess=max(0,a-limit)
                stats.final=frame()
                return stop(result.state)
            if k==9:
                hand=[(1,None)]*SKILL[9]["effects"][lv-1]["keep_checks"]
            elif k==6:
                perks=SKILL[6]["effects"][lv-1]
                if rng(9).random()<perks.get("draw_chance",0)/100:
                    hand.extend([(1,None)]*perks["draw_count"])
            else:
                draws=rng(10)
                after=[v for v,e in hand]
                replenish(after,(row[j][0] for j in target),draws)
                hand.extend((v,None) for v in after[len(hand):])
            if len(hand)>gear.capacity:
                count=len(hand)-gear.capacity
                drop=yield Prompt("discard",frame(),count=count)
                require(len(drop)==len(set(drop))==count and set(drop)<=set(range(len(hand))),
                        "invalid discard")
                for idx in sorted(drop,reverse=True):
                    hand.pop(idx)
                stats.discards+=count
                # The Fam effect has ended. A battle-long income soul remains.
                add(int(count*CONST["discard"]*gear.income))
            if limit-a<=1 and not any(k in (6,8,9) for k,e in hand):
                stats.disadvantaged+=1
            break
        else:
            raise AssertionError("too many card transitions")
    return stats



@dataclass(frozen=True, slots=True)
class Outcome:
    status: str
    run: Run
    ledger: list
    final: View | None

    @property
    def turns(self):
        return sum(row["turns"] for row in self.ledger)


def campaign(seed, *, through=99, start=None, after5=True, trace=False):
    """Incremental campaign. The seed and all non-public randomness stay here."""
    run = Run() if start is None else start
    require(type(seed) is int and type(after5) is bool and isinstance(run,Run)
            and not run.dead and not run.retry and run.wins < through <= 99, "bad start")
    ledger = []
    lost = False
    final = None
    while run.wins < through:
        n = run.wins + 1
        if run.retry >= 12:
            return Outcome("retry_limit",run,ledger,final)
        fight = yield from battle(run,seed,lost=lost,trace=trace)
        final = fight.final
        row=dict(n=n,attempt=run.retry+1,level=run.level,xp=run.xp,coins=run.coins,lp=run.lp,
                 limit=run.gear.limit,goal=ROUNDS[n-1]["limit"],outcome=fight.outcome,turns=fight.turns,
                 earned=fight.positive,left=fight.coins,rerolls=fight.paid,rule_cost=fight.rule_fee,
                 tax=fight.tax,reward=fight.reward,deficit=fight.disadvantaged,excess=fight.max_excess,
                 cap_loss=fight.cap_loss,penalty=run.penalty,banked=run.banked,
                 mine=fight.final_self,foe=fight.final_foe,discarded=fight.discards,deck=fight.deck_reward,
                 coin_calls=fight.coin_calls)
        row.update(overflow=fight.overflow, multiplier=fight.multiplier,
                   initial_hand=fight.initial_hand, checks=fight.checks, table=arrival(n,lost))
        if fight.outcome=="draw":
            row["held"]=fight.leftover
        if fight.reason:
            row["reason"]=fight.reason
        if trace:
            row["trace"]=fight.trace
        ledger.append(row)
        if fight.outcome in ("stop","timeout"):
            return Outcome(fight.outcome,run,ledger,final)

        loss = fight.outcome in ("loss","overloss")
        if loss and not run.lp:
            run = run.settle("fatal",fight.positive,fight.coins)
            return Outcome(fight.outcome,run,ledger,final)
        if n<99 or fight.outcome!="win":
            yield Prompt("result",final,outcome=fight.outcome)

        if loss:
            lost = True
            key = next((k for k in ICE if k not in run.owned), None)
            eligible = key and fight.coins >= SOUL[key]["cost"]
            previous = run
            run = run.settle("loss",fight.positive,fight.coins,buy_ice=False)
            if eligible and (yield Prompt("mirror",lobby(run),stock=(key,))):
                run = replace(run, coins=run.coins-SOUL[key]["cost"], owned=run.owned|{key},
                              lp=0 if key==ICE[-1] else run.lp)
            row["mirror"] = sorted(run.owned-previous.owned)
            yield Prompt("return",lobby(run),bought=tuple(row["mirror"]))
            if fight.outcome == "overloss":
                chance = CONST["trip_after" if after5 else "trip"]
                if stream(seed,n,previous.retry,0,27).random() < chance:
                    row["outcome"]="trip"
                    return Outcome("trip",replace(run,dead=True,lp=0),ledger,final)
                row["outcome"]="door"
        else:
            run=run.settle(fight.outcome,fight.positive,fight.coins,
                           cap_loss=fight.cap_loss,hand=fight.leftover)
        if fight.outcome=="win" and n<99:
            lost = False
            stock=supply(run,stream(seed,n,0,0,20),count=3)
            count=searches(fight.final_self)
            bought=[]
            while True:
                key=yield Prompt("shop",lobby(run),stock=stock,count=count,bought=tuple(bought))
                if not key:
                    break
                require(count>0 and key in stock and key not in bought,"invalid purchase")
                run=run.buy(key)
                # A successful soul purchase waives the search debit, never its price.
                bought.append(key)
            row.update(searches=count,stock=stock,bought=tuple(bought))
        row.update(next_xp=run.xp,next_lp=run.lp,next_coins=run.coins)
    return Outcome("win" if run.complete else "partial",run,ledger,final)


def lobby(run):
    goal = ROUNDS[min(run.wins,98)]["limit"]
    return View(run,0,Context(0,0,run.gear.limit,goal),(),(),run.coins,0,0)


def play(seed, controller, **kwargs):
    """Batch entry point. The callback receives the same prompts as the MCP adapter."""
    steps = campaign(seed, **kwargs)
    try:
        q = next(steps)
    except StopIteration as done:
        return done.value
    while True:
        answer = controller(q)
        try:
            q = steps.send(answer)
        except StopIteration as done:
            return done.value
