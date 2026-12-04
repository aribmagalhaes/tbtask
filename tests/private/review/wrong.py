"""One-assumption challenger portfolios for the frozen experiments."""

from collections import Counter,defaultdict
import csv
from dataclasses import replace
from fractions import Fraction as F
from itertools import product
from math import inf

from native_world import World
from ofpr_b03.certifier import capacities,search,Mode,action_usage
from ofpr_b03.exhaustive import direct
from ofpr_generator.domain import DAY
from ofpr_reference.cli import output_files
from ofpr_reference.native import Action
from ofpr_reference.scale import signature
from ofpr_reference.ledger import end_delivery
from scale_world import Portfolio
from qualify_native import attribute

WRONG=("redemption","redeeming_responders","opened_only","short_window","revenue","spend",
       "pooled_segments","unadjusted_assignments","additive_households","recipient_only",
       "ignore_exposure","ignore_redemption_cost","ignore_dispatch_cost","charge_on_assignment",
       "billing_region","omit_region_min","omit_risk_share","independent_household_caps",
       "prefix_greedy","whole_currency_budget")


CASH_EFFECTS={"revenue","recipient_only","ignore_exposure","ignore_redemption_cost",
              "ignore_dispatch_cost","charge_on_assignment"}


def derived_mode(world,actions,local=None):
    source=world.job if local is None else local
    usage=tuple(action_usage(source,d,world.people[d.customer]) for d in actions)
    vector=tuple(sum(row[i] for row in usage) for i in range(len(capacities(source))))
    return Mode(actions,vector,world.value(actions))


def untreated_difference(case,house,actions,fitted):
    if not actions:
        return F(0)
    b=case.model.bundles
    now=fitted[tuple(a.key for a in actions)]
    future=b.future[house]
    roles=b.roles(future)
    context=b.key(roles,future,b.ledger.launch,set(),True)
    active=tuple(sorted((roles.index(a.customer),a.offer,a.channel) for a in actions))
    keys={i for i,_,_ in active}
    pool={True:[],False:[]}
    when_end=12*7*DAY
    for nominated,planned in b.samples.get(context,{}).items():
        if not keys<=set(nominated) or not planned.get(active) or not planned.get(()) :
            continue
        for arm,flag in (((),False),(active,True)):
            for members,anchor,_weight,_bucket,_stratum in planned[arm]:
                starts=[end_delivery({"instant":anchor,"channel":ch,"mailing_region_id":future[roles[i]]["mailing_region_id"]},
                                     b.ledger.regions) for i,_,ch in active]
                pool[flag].append(sum(b.series.value(who,min(starts),max(starts)+when_end) for who in members))
    if all(pool.values()):
        return sum(pool[True])/len(pool[True])-sum(pool[False])/len(pool[False])
    return now


class Challenger:
    def __init__(self,case):
        self.case=case
        self.world=case.item
        self.job=case.item.job
        self.tables=self.world.table()
        self.capacity=capacities(self.job)
        self.singleton={m.actions[0].key:m.value for tab in self.tables for m in tab if len(m.actions)==1}
        self.pool=defaultdict(list)
        for tab in self.tables:
            for m in tab:
                if len(m.actions)==1:
                    (d,)=m.actions
                    self.pool[d.offer,d.channel].append(m.value)
        self.pool={k:sum(v,F(0))/len(v) for k,v in self.pool.items()}
        self.background_free=World(replace(self.job,history=(),bookings=()),self.world.ticket)
        self.maximize_spend=1+2*sum(max(abs(m.value) for m in t) for t in self.tables)

    def score(self,key,mode):
        w=self.world
        d=mode.actions
        value=mode.value
        if key=="redemption":
            return sum(w.redemption(a.customer) for a in d)
        if key=="redeeming_responders":
            return sum(w.redemption(a.customer)*(1+(w.people[a.customer].frequency or 0)) for a in d)
        if key=="opened_only":
            return sum(self.singleton[a.key]/(F(7,10) if a.channel=="email" else F(1,2)) for a in d)
        if key=="short_window":
            return sum(6-w.cost(a) for a in d)
        if key=="revenue":
            return F(sum(w.lifts(d).values()),50)
        if key=="spend":
            return self.maximize_spend*mode.usages[0]+value
        if key=="pooled_segments":
            return sum(self.pool[a.offer,a.channel] for a in d)
        if key=="unadjusted_assignments":
            if self.job.pack!="A" or not d:
                return value
            return untreated_difference(self.case,w.people[d[0].customer].household,d,
                                       {tuple(a.key for a in d):value})
        if key=="additive_households":
            return sum(self.singleton[a.key] for a in d)
        if key=="recipient_only":
            extra=0
            for a in d:
                if len(w.members[w.people[a.customer].household])==1:
                    continue
                kind=w.policy.offers[a.offer].kind
                repeat=sum(n.offer and w.policy.offers[n.offer].kind==kind and n.instant<w.policy.launch
                           for n in w.background[a.customer])
                extra+=w.signal[a.customer,a.offer,a.channel]//6-20*repeat
            return value-F(extra,100)
        if key=="ignore_exposure":
            return self.background_free.value(d)
        if key=="ignore_redemption_cost":
            return value+sum(w.redemption(a.customer)*w.charge(a) for a in d)
        if key=="ignore_dispatch_cost":
            return value+sum(w.cost(a) for a in d)
        if key=="charge_on_assignment":
            return value-sum((1-w.redemption(a.customer))*w.charge(a) for a in d)
        return value

    def selected(self,key):
        w=self.world
        caps=self.capacity
        tables=self.tables
        if key=="omit_region_min":
            caps=(*caps[:3],*([10**8]*len(self.job.policy.regions)),caps[-1])
        if key=="omit_risk_share":
            caps=(*caps[:-1],10**8)
        if key=="billing_region":
            edited=[]
            p=self.job.policy
            for modes in tables:
                options=[]
                for mode in modes:
                    q=tuple(sum(f.numerator-f.denominator*int(w.people[a.customer].billing==k)
                                for a in mode.actions) for k,f in sorted(p.limits.minima.items()))
                    options.append(replace(mode,usages=(*mode.usages[:3],*q,mode.usages[-1])))
                edited.append(tuple(options))
            tables=edited
        if key=="independent_household_caps":
            options=[]
            for modes in tables:
                people={a.customer for m in modes for a in m.actions}
                raw=[(None,*(m.actions[0] for m in modes if len(m.actions)==1 and m.actions[0].customer==person))
                     for person in sorted(people)]
                options.append(tuple(derived_mode(w,tuple(d for d in actions if d)) for actions in product(*raw)))
            tables=options
        if key=="whole_currency_budget":
            caps=(100*round(F(caps[0],100)),*caps[1:])
        if key=="prefix_greedy":
            selected=()
            for table in tables:
                opts=[m for m in table if m.value>0 and direct(self.job,(*selected,*m.actions))]
                if opts:
                    selected+=max(opts,key=lambda m:m.value).actions
            return selected
        objective=tuple(tuple(self.score(key,m) for m in modes) for modes in tables)
        return search(tables,caps,objective).actions


def write_choices(case,dir,choices,*,effect=None,engine=None):
    dir.mkdir(parents=True,exist_ok=True)
    w=case.item
    model=case.model
    actions=[]
    for d in choices:
        q=w.people[d.customer]
        model.menu(model.targets[d.customer])
        cents=model.costs[d.region,d.offer,d.channel]
        actions.append(Action(d.customer,d.offer,d.channel,d.region,q.household,cents,action_usage(w.job,d,q)))
    try:
        p=model.predict(actions)
    except (KeyError,ArithmeticError,ValueError):
        # A plan containing mutually illegal sends still has correctly formatted metadata.
        p=(actions,((0,0,0,0),{(d.region,d.offer):(0,0,0,0) for d in actions}))
    if effect in CASH_EFFECTS and actions:
        by_house=defaultdict(list)
        for d in choices:
            by_house[w.people[d.customer].household].append(d)
        correction=defaultdict(F)
        for contacts in by_house.values():
            def changed_profit(group):
                mode=derived_mode(w,group)
                return engine.score(effect,mode)-mode.value
            for k,delta in attribute(tuple(contacts),changed_profit,lambda d:(d.region,d.offer)).items():
                correction[k]+=delta
        who,(whole,cells)=p
        jumps={k:round(100*v) for k,v in correction.items()}
        def move(row,jump):
            a,b,c,se=row
            return a+jump,b+jump,c+jump,se
        p=who,(move(whole,sum(jumps.values())),{k:move(v,jumps[k]) for k,v in cells.items()})
    output_files(dir,model,p)


def scale_opposite(case,destination):
    """Redemption ranking gives each matched two-profile cohort to the loyal buyer."""
    model=case.model
    w=case.item
    plan=model.plan()
    if w.paired:
        moved=Counter()
        for (group,mode),n in plan.items():
            moved[group,tuple((1,offer,channel) for i,offer,channel in mode)]=n
    else:
        lookup={}
        for key,(rows,_) in model.groups.items():
            region=rows[0]["mailing_region_id"]
            if int(rows[0]["frequency"])>8:
                lookup[region]=key
        moved=Counter()
        for (group,mode),n in plan.items():
            region=model.groups[group][0][0]["mailing_region_id"]
            moved[lookup[region],mode]=n
    destination.mkdir(parents=True,exist_ok=True)
    # The verifier projection uses canonical field order; the emitted table can permute columns.
    with (case.source/"newlist.csv").open(encoding="utf-8-sig",newline="") as src:
        order=csv.DictReader(src).fieldnames
    keys={}
    for key,(rows,count) in model.groups.items():
        keys[key]=signature(tuple({name:row[name] for name in order} for row in rows))
    saved_groups,saved_actions=model.groups,model.actions
    model.groups={keys[k]:g for k,g in saved_groups.items()}
    model.actions={(keys[k],role):a for (k,role),a in saved_actions.items()}
    try:
        model.write(destination,Counter({(keys[k],mode):n for (k,mode),n in moved.items()}))
    finally:
        model.groups,model.actions=saved_groups,saved_actions
