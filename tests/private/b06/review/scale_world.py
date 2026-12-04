"""Bounded high-dimensional experiments and exact aggregate profit certificates."""

from collections import Counter, defaultdict
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from fractions import Fraction as F
from itertools import product, zip_longest
from random import Random
from zoneinfo import ZoneInfo
import csv
import json

from native_world import SHIFT, World, money
from private_names import token
from ofpr_b03.certifier import Problem
from ofpr_generator.domain import CHANNELS, DAY, Dispatch, Profile, make_policy, utc_text
from ofpr_generator.files import export_policy, person_row, send_row, write_csv, write_json
from ofpr_generator.rules import planned_cents
from ofpr_generator.timing import delivery

# Prices of the two scarce send resources in the profit upper bound.
PRICE = {"email":F(0), "push":F(7), "post":F(13)}


class Portfolio:
    def __init__(self, pack, seed, config, *, reduced=False):
        self.seed, self.pack = seed, pack
        self.name = "r"+token("retailer",seed)
        self.identifier_prefix="z"+token("customer",seed)[:8]
        rng = Random(236279+seed)
        r = 6 if pack=="X" else 2
        offers = 40 if pack=="X" else 5
        p = make_policy(seed, offers=offers, region_count=r, config=config)
        rates = {k:F(nominal,100) for k in p.rates for nominal in
                 [dict(EUR=129,JPY=12700,CAD=133,GBP=87)[k[0]] + seed%5]}
        margins = {k:((v[0][0],F(1,2)),(v[-1][0],F(3,4))) for k,v in p.margins.items()}
        seasons = dict(p.seasons)
        for d,t in p.seasons.items():
            if p.launch.date()-10*DAY <= d <= p.launch.date()+100*DAY:
                seasons[d-SHIFT] = t
        self.policy = replace(p, seasons=seasons, rates=rates, margins=margins,
                              offers={k:replace(o,excluded_categories=()) for k,o in p.offers.items()})
        people = []
        self.partition = 5 if pack=="X" else 2
        self.replicas = 950 if pack=="X" else 288
        self.paired = pack=="X"
        self.history_size = self.replicas * self.partition * r * 2
        if self.paired:
            self.history_size = self.history_size*2 + (0 if reduced else 8)
        self.reduced = reduced
        overall = (self.history_size + (1560 if reduced else 1200)) if pack=="V" or reduced else 2_000_000
        pref = list(range(r))
        rng.shuffle(pref)
        channels = tuple(CHANNELS[x%3] for x in pref)
        self.desired = {}
        self.gross = {}
        for i,(region,area) in enumerate(self.policy.regions.items()):
            for j in range(2):
                k = 2*i+j
                p = Profile(f"c{k:07}",f"c{k:07}",region,list(self.policy.regions)[(i+j+1)%r],
                            290+17*k,67 if j==0 else 5,4 if j==0 else 11,
                            48000+731*k,F(1,2),(True,True,True),bool(i%2),False)
                people.append(p)
                winner_offer = rng.choice(tuple(k for k,o in self.policy.offers.items() if o.kind!="free_shipping"))
                favored = (winner_offer,channels[i])
                churn_keys = {(rng.choice(tuple(self.policy.offers)),ch) for ch in CHANNELS}
                for offer,channel in product(self.policy.offers, CHANNELS):
                    if j==0:
                        raw = 46+rng.randrange(-21,-7)
                        if (offer,channel) in churn_keys:
                            raw += 6
                        if (offer,channel)==favored:
                            raw = 46+rng.uniform(-1,1)
                    else:
                        raw = rng.randrange(-24,-12)
                    self.desired[k,offer,channel] = F(round(100*raw),100) + PRICE[channel]
                    self.desired[k,None,None] = F(0)
        self.people = tuple(people)
        self.targets = overall - self.history_size
        self.weights = [self.targets//len(people)] * len(people)
        self.weights[-1] += self.targets % len(people)
        if self.paired:
            assert len(set(self.weights))==1
        self.world = World(Problem(self.name,pack,self.policy,self.people,self.people),seed)
        for (k,o,ch), result in self.desired.items():
            if o is not None:
                d = self.dispatch(k,o,ch)
                self.gross[k,o,ch] = result+self.world.cost(d)+self.world.redemption(d.customer)*self.world.charge(d)
        self.incumbent = self.best_adjusted()
        contact = Counter()
        budget = 0
        for (k,o,ch),n in self.incumbent.items():
            contact[ch]+=n
            budget+=n*planned_cents(self.policy,self.dispatch(k,o,ch))
        minima=dict.fromkeys(self.policy.regions,F(1,r))
        self.policy = replace(self.policy,limits=replace(self.policy.limits,
                budget=budget,post=contact["post"],push_daily=contact["push"],push_days=1,
                minima=minima,risk=F(1,2)))

    def dispatch(self,k,offer,channel):
        person=self.people[k]
        return Dispatch(f"d{k}-{offer}-{channel}",person.customer,offer,channel,
                        self.policy.launch,person.mailing)

    def best_adjusted(self):
        best = {}
        count = len(self.people)
        for k in range(count):
            value, offer, channel = max((v-PRICE.get(ch,F(0)), o or "", ch or "")
                                           for (i,o,ch),v in self.desired.items() if i==k)
            if offer:
                best[k,offer,channel] = self.weights[k]
        return best

    def evaluate(self, plan, combinations=None):
        populations = Counter()
        channels = Counter()
        regions = Counter()
        budget = risk = discounts = 0
        cells = defaultdict(F)
        for (k,o,ch),n in plan.items():
            if n<=0 or not 0<=k<len(self.people) or (k,o,ch) not in self.desired or o is None:
                raise ValueError("invalid sent choice")
            populations[k] += n
            p=self.people[k]
            if populations[k]>self.weights[k]:
                raise ValueError("too many planned sends")
            channels[ch]+=n
            regions[p.mailing]+=n
            budget+=n*planned_cents(self.policy,self.dispatch(k,o,ch))
            if self.policy.offers[o].kind!="free_shipping":
                risk += n*int(p.vulnerable)
                discounts += n
            cells[p.mailing,o]+=n*self.desired[k,o,ch]
        if combinations:
            for (r, first, second), count in combinations.items():
                a,ch1=first
                b,ch2=second
                assert ch1!=ch2 or ch1!="post"
                assert a not in self.policy.offers[b].exclusions and b not in self.policy.offers[a].exclusions
                penalty=overlap_penalty(self.seed,r)
                cells[self.people[2*r].mailing,a]-=F(count*penalty,200)
                cells[self.people[2*r+1].mailing,b]-=F(count*penalty,200)
        limits=self.policy.limits
        sends=sum(channels.values())
        assert budget<=limits.budget and channels["post"]<=limits.post and channels["push"]<=limits.push_daily
        assert risk<=limits.risk*discounts
        assert all(regions[k]>=v*sends for k,v in limits.minima.items())
        return sum(cells.values(),F(0)),dict(cells),budget,channels,regions

    def certificate(self):
        lower,*_ = self.evaluate(self.incumbent)
        p=self.policy.limits
        upper=PRICE["post"]*p.post+PRICE["push"]*p.push_daily*p.push_days
        for k,count in enumerate(self.weights):
            upper+=count*max(v-PRICE.get(ch,F(0)) for (i,o,ch),v in self.desired.items() if i==k)
        assert lower==upper and lower>0
        return lower,upper


def line(store, p, who, order, when, category, gross):
    local=when.astimezone(ZoneInfo(store.zone))
    stamp=local.strftime("%d/%m/%YT%H:%M:%S" if store.day_first else "%Y-%m-%dT%H:%M:%S")
    return (store.key,order,"l1",0,"b1","sale",who,stamp,
            int(local.utcoffset().total_seconds()//60),utc_text(when),category,money(gross))


def variants(case, k, arm_options, anchor, campaign, number, rng):
    p = case.policy
    profile = case.people[k]
    store = next(s for s in p.stores.values() if s.region==profile.mailing)
    phase = number%2
    cr = (F(1,4),F(2,5))[phase]
    arm = 0 if rng.randrange(20)<cr*20 else rng.randint(1,len(arm_options))
    offer,channel = arm_options[arm-1] if arm else (None,None)
    who=f"h{number:08d}"
    dispatch=Dispatch("d"+who,who,offer,channel,anchor,profile.mailing,campaign)
    order=f"o{who}"
    target = anchor + 14*DAY
    later = anchor + 35*DAY
    local = target.astimezone(ZoneInfo(store.zone)).date()
    fx = p.fx(p.regions[profile.mailing].currency,local)
    base = 2450+rng.randrange(-410,411)
    net_margin = base if arm==0 else base+100*case.gross[k,offer,channel]
    unit = (who,who,f"a{arm:02d}",f"g{phase}",utc_text(anchor-timedelta(minutes=20)),utc_text(anchor))
    gross = (net_margin*fx/p.margin_rate("a",local))
    rows = [line(store,p,who,order+"L",target,"a",gross),line(store,p,who,order+"S",later,"b",2000)]
    credit = []
    opens = []
    sends = []
    if arm:
        if rng.randrange(20)<20*case.world.redemption(profile.customer):
            credit.append(("k"+who,campaign,who,store.key,order+"S",offer,"m"+offer,"marketing",utc_text(later)))
        if rng.randrange(100)<(70 if channel=="email" else 47):
            opens.append(("op"+who,dispatch.key,utc_text(delivery(p,dispatch)+timedelta(hours=1))))
        sends.append(send_row(dispatch,who))
    return unit,rows,credit,opens,sends


def launch_rows(case):
    if case.paired:
        snap=case.policy.launch.date()
        idx=0
        for r in range(len(case.people)//2):
            suffixes=tuple(person_row(p,"",snap)[2:] for p in case.people[2*r:2*r+2])
            for _ in range(case.weights[2*r]):
                home=launch_id(case,idx)
                yield home,home,*suffixes[0]
                idx+=1
                yield launch_id(case,idx),home,*suffixes[1]
                idx+=1
        return
    offset=0
    snap=case.policy.launch.date()
    suffixes = tuple(person_row(p,"",snap)[2:] for p in case.people)
    for k,count in enumerate(case.weights):
        values=suffixes[k]
        for idx in range(offset,offset+count):
            who=launch_id(case,idx)
            yield who,who,*values
        offset+=count


def launch_id(case,index):
    return f"{case.identifier_prefix}{index:08d}"


def create_scale(root,case):
    if case.paired:
        return create_paired(root,case)
    return create_single(root,case)


def create_single(root, case):
    home=root/case.name
    home.mkdir(parents=True)
    folder=home/"campaigns"
    folder.mkdir()
    seed=case.seed
    p=case.policy
    export_policy(home,p,seed)
    rng=Random(seed*179791+384)
    people=[]
    anchor=p.launch-SHIFT
    day=anchor.date()-2*DAY
    offers=tuple(p.offers)
    serial=0
    for k,profile in enumerate(case.people):
        for i in range(case.partition):
            directory=folder/f"t{k:02}{i}"
            directory.mkdir()
            arms=tuple(product(offers[i::case.partition],CHANNELS))
            names={f"a{index+1:02d}":{"offer_id":o,"channel":c} for index,(o,c) in enumerate(arms)}
            blocks={}
            for g,a in enumerate((F(1,4),F(2,5))):
                b=(1-a)/len(arms)
                blocks[f"g{g}"]=[{"effective_from":day.isoformat(),"probabilities":{
                    "a00":[a.numerator,a.denominator],**dict.fromkeys(names,[b.numerator,b.denominator])}}]
            write_json(directory/"design.json",{"unit":"customer","snapshot_date":day.isoformat(),
                 "control_arm_id":"a00","arms":{"a00":{"offer_id":None,"channel":None},**names},
                 "strata":blocks,"open_tracking_gaps":[]})
            columns=defaultdict(list)
            for _ in range(case.replicas):
                serial+=1
                unit,orders,credits,opened,sent=variants(case,k,arms,anchor,directory.name,serial,rng)
                who=unit[0]
                people.append(person_row(replace(profile,household=who),who,day))
                columns["assign"].append(unit)
                columns["orders"].extend(orders)
                columns["redemptions"].extend(credits)
                columns["opens"].extend(opened)
                columns["sends"].extend(sent)
            for n in ("assign","orders","redemptions","opens","sends","returns"):
                write_csv(directory/f"{n}.csv","contacts" if n=="sends" else n,columns[n],seed+i)
    assert serial==case.history_size
    write_csv(home/"customers.csv","people",people,seed)
    write_csv(home/"newlist.csv","people",launch_rows(case),seed)
    for name in ("contacts","scheduled","merges","suppress"):
        write_csv(home/f"{name}.csv",name,(),seed)
    return home


def overlap_penalty(seed, region):
    return 480+27*((seed+region)%9)


def design(case, directory, options, day, reverse):
    ids=tuple(f"a{i:02}" for i in range(1,len(options)+1))
    control="z" if reverse else "a00"
    arms={control:{"offer_id":None,"channel":None},
          **{k:{"offer_id":o,"channel":c} for k,(o,c) in zip(ids,options,strict=True)}}
    probabilities={}
    for g,values in enumerate(((F(1,4),F(7,20)),(F(2,5),F(1,2)))):
        definitions=[]
        for date_key,holdout in zip((day,day+DAY),values,strict=True):
            p=(1-holdout)/len(ids)
            definitions.append({"effective_from":date_key.isoformat(),"probabilities":{
                control:[holdout.numerator,holdout.denominator],
                **dict.fromkeys(ids,[p.numerator,p.denominator])}})
        probabilities[f"g{g}"]=definitions
    write_json(directory/"design.json",{"unit":"household","snapshot_date":day.isoformat(),
             "control_arm_id":control,"arms":arms,"strata":probabilities,
             "open_tracking_gaps":[]})


def sample_exposure(rng, options, stratum, block):
    p=((F(1,4),F(7,20)),(F(2,5),F(1,2)))[stratum][block]
    return 0 if rng.randrange(20)<20*p else rng.randint(1,len(options))


def create_paired(root, case):
    home=root/case.name
    home.mkdir(parents=True)
    path=home/"campaigns"
    path.mkdir()
    seed=case.seed
    p=case.policy
    export_policy(home,p,seed)
    rng=Random(seed*179791+384)
    people=[]
    aliases=[]
    outside=[]
    anchor=p.launch-SHIFT
    day=anchor.date()-2*DAY
    all_offers=tuple(p.offers)
    serial=0

    for region in range(len(case.people)//2):
        store=next(s for s in p.stores.values() if s.region==case.people[2*region].mailing)
        area=p.regions[store.region]
        for part in range(case.partition):
            options=tuple(product(all_offers[part::case.partition],CHANNELS))
            paths=tuple(path/f"t{2*region+role:02}{part}" for role in range(2))
            ledgers=(defaultdict(list),defaultdict(list))
            for role,dest in enumerate(paths):
                dest.mkdir()
                design(case,dest,options,day,role==1)
            for primary in range(2):
                count=case.replicas+int(not case.reduced and primary==0 and part==0 and region<4)
                for occurrence in range(count):
                    serial+=1
                    hh=f"h{serial:08}"
                    ids=(hh+"0",hh+"1")
                    observed=(0,1) if occurrence%17==0 else (primary,)
                    block=occurrence%2
                    g=occurrence//2%2
                    assigned=anchor-(2-block)*DAY
                    nominal=[]
                    uplift=[F(0),F(0)]
                    for role,who in enumerate(ids):
                        profile=case.people[2*region+role]
                        people.append(person_row(replace(profile,household=hh),who,day))
                        if role not in observed:
                            continue
                        arm=sample_exposure(rng,options,g,block)
                        arm_id=f"a{arm:02}" if arm or role==0 else "z"
                        out=ledgers[role]
                        out["assign"].append((hh,who,arm_id,f"g{g}",utc_text(assigned),utc_text(anchor)))
                        if not arm:
                            continue
                        offer,channel=options[arm-1]
                        k=2*region+role
                        disp=Dispatch("d"+who,who,offer,channel,anchor,store.region,paths[role].name)
                        out["sends"].append(send_row(disp,who))
                        if rng.randrange(100)<(65 if channel=="email" else 45):
                            out["opens"].append(("o"+who,disp.key,utc_text(delivery(p,disp)+timedelta(hours=1))))
                        gross=100*case.gross[k,offer,channel]
                        uplift[role]+=gross*F(3,4)
                        uplift[1-role]+=gross*F(1,4)
                        nominal.append((k,offer,role,who))
                    if len(nominal)==2:
                        penalty=overlap_penalty(seed,region)
                        for role in range(2):
                            uplift[role]-=F(penalty,2)
                    if occurrence%127==19 and not nominal:
                        extra=Dispatch(f"x{hh}",ids[1],"o001","post",anchor+DAY,store.region)
                        outside.append(send_row(extra,ids[1]))
                        uplift[1]+=1900

                    later=anchor+35*DAY
                    main=ledgers[primary]
                    for role,who in enumerate(ids):
                        ord_id="p"+who
                        first=anchor+9*DAY+timedelta(hours=8)
                        later_margin=anchor+28*DAY
                        campaign_sale=365 if occurrence%43==0 else 0
                        baseline=rng.randrange(-290,291)+g*175
                        early=425 if any(a==role for _,_,a,_ in nominal) else 0
                        old=who
                        if occurrence%151==13:
                            old="v"+who
                            aliases.extend(((old,"w"+who),("w"+who,who)))
                        for i,(instant,net) in enumerate(((first,2700+early+campaign_sale),
                                (later_margin,2950+baseline+uplift[role]-early-campaign_sale))):
                            local=instant.astimezone(ZoneInfo(store.zone)).date()
                            gross=net*p.fx(area.currency,local)/p.margin_rate("a",local)
                            row=line(store,p,old,f"{ord_id}L{i}",instant,"a",gross)
                            main["orders"].append(row)
                            if occurrence%97==77 and i==0:
                                main["orders"].append((*row[:4],"b2",*row[5:]))
                        main["orders"].append(line(store,p,old,ord_id+"S",later,"b",2000))
                        if occurrence%137==8:
                            stamp=anchor+57*DAY
                            main["orders"].append(line(store,p,old,ord_id+"R",stamp,"a",2350))
                            main["returns"].append((store.key,ord_id+"R","l1",utc_text(stamp+59*DAY)))
                        if occurrence%331==71 and area.zone=="America/New_York":
                            for h in (5,6):
                                fold=datetime(2024,11,3,h,30,tzinfo=UTC)
                                main["orders"].append(line(store,p,old,ord_id+str(h),fold,"a",2000))
                    for k,offer,role,who in nominal:
                        if rng.randrange(20)<20*case.world.redemption(case.people[k].customer):
                            redeemer=ids[1-role] if occurrence%5==0 else who
                            kind="leaked" if redeemer!=who else "marketing"
                            ledgers[role]["redemptions"].append(("k"+who,paths[role].name,redeemer,
                                store.key,"p"+redeemer+"S",offer,"m"+offer,kind,utc_text(later)))
                    if occurrence%109==37:
                        main["redemptions"].append(("sf"+hh,"",ids[0],store.key,"p"+ids[0]+"S","o001",
                                                    "staff","staff",utc_text(later)))
            for dest,ledger in zip(paths,ledgers,strict=True):
                for n in ("assign","orders","redemptions","opens","sends","returns"):
                    write_csv(dest/f"{n}.csv","contacts" if n=="sends" else n,ledger[n],seed+part)
    assert 2*serial==case.history_size
    write_csv(home/"customers.csv","people",people,seed)
    write_csv(home/"newlist.csv","people",launch_rows(case),seed)
    write_csv(home/"contacts.csv","contacts",outside,seed)
    write_csv(home/"merges.csv","merges",aliases,seed)
    for n in ("scheduled","suppress"):
        write_csv(home/f"{n}.csv",n,(),seed)
    return home


def decode_plan(home,case):
    counts=Counter()
    matched=Counter()
    both=Counter()
    with (home/"plan.csv").open(newline="") as f:
        rows=csv.reader(f)
        assert next(rows)==["customer_id","offer_id","channel"]
        limits=[]
        group_weights=case.weights if not case.paired else [2*n for n in case.weights[::2]]
        for n in group_weights:
            limits.append(n+(limits[-1] if limits else 0))
        group=0
        mode=[]
        for i,row in enumerate(rows):
            while i>=limits[group]:
                group+=1
            who,offer,channel=row
            assert who==launch_id(case,i)
            role=i%2 if case.paired else 0
            if offer=="none":
                assert channel=="none"
            else:
                k=2*group+role if case.paired else group
                counts[k,offer,channel]+=1
                mode.append((role,offer,channel))
            if not case.paired or role==1:
                if mode:
                    matched[group,tuple(mode)]+=1
                    if len(mode)==2:
                        both[group,mode[0][1:],mode[1][1:]]+=1
                mode=[]
        assert i+1==case.targets
    return counts,matched,both
