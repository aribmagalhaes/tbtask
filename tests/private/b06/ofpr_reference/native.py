"""Fit and apply the reference to native retailer folders."""

from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from fractions import Fraction as F
from hashlib import blake2s
from itertools import combinations
from zoneinfo import ZoneInfo

import numpy as np

from .estimation import Blocks, Fit, attribute, attribute_sampled, forecast, weighted_contrast
from .bundles import Bundles
from .ledger import CHANNELS, DAY, Ledger, end_delivery, timestamp
from .planning import Option, select

BUCKETS=32
DRAWS=192
# Above this many selected actions in one household, exact Shapley attribution
# (2**n joint() calls) switches to permutation-sampled attribution (O(n) calls
# per sample) to keep a single invocation within its time budget. 14 selected
# actions in one household is already far beyond anything the documented
# business rules (postal/push/household caps) make plausible, so every
# realistic household takes the unchanged exact path below.
EXACT_ATTRIBUTION_LIMIT=14


@dataclass(frozen=True, slots=True)
class Action:
    who: str
    offer: str
    channel: str
    region: str
    house: str
    cents: int
    usage: tuple


def cluster(who):
    return int.from_bytes(blake2s(who.encode(),digest_size=4).digest(),"big")%BUCKETS


def weekly(day):
    return day-DAY*((day.weekday()+1)%7)


def bands(profile):
    frequency=int(profile["frequency"] or 0)
    tenure=int(profile["tenure_days"] or 0)
    recency=int(profile["recency_days"] or 0)
    return (min(tenure//120,4),min(frequency//3,4),
            sum(recency>=x for x in (14,30,42,75)),
            min(int(float(profile["spend"] or 0)/200),5))


class Series:
    def __init__(self, atoms):
        temporary=defaultdict(list)
        for (who, when),amount in atoms.items():
            temporary[who].append((when,float(amount)))
        self.rows={}
        for who,values in temporary.items():
            times=tuple(t for t,_ in sorted(values))
            prefix=np.r_[0.0,np.cumsum([v for _,v in sorted(values)])]
            self.rows[who]=(times,prefix)

    def value(self, who, start, end):
        if who not in self.rows:
            return 0.0
        times,values=self.rows[who]
        return float(values[bisect_left(times,end)]-values[bisect_left(times,start)])


class Histories:
    """Build comparable exposure features for historical and planned contacts."""

    def __init__(self, ledger):
        self.ledger=ledger
        self.contacts=defaultdict(list)
        for d in ledger.sends.values():
            kind=ledger.offers[d["offer_id"]]["offer_type"] if d["offer_id"] else ""
            self.contacts[d["customer_id"]].append((d["instant"],kind,d["campaign_id"]))
        for history in self.contacts.values():
            history.sort()
        self.booked=defaultdict(list)
        for d in ledger.bookings:
            when=timestamp(d["dispatch_at_utc"])
            who=ledger.canonical(d["customer_id"])
            kind=ledger.offers[d["offer_id"]]["offer_type"] if d["offer_id"] else ""
            self.booked[who].append((when,kind,""))

    def base(self, profile, instant, cohort, own, episode):
        r=profile["mailing_region_id"]
        day=instant.astimezone(ZoneInfo(self.ledger.regions[r]["timezone"])).date()
        season=self.ledger.calendar.get(("season",weekly(day),"local"),"")
        previous=defaultdict(int)
        near=0
        for who in cohort:
            extra=self.booked[who] if not episode else ()
            for when,kind,origin in (*self.contacts[who],*extra):
                if episode and origin==episode:
                    continue
                if own==who and instant-28*DAY<=when<instant:
                    previous[kind]+=1
                if -10*DAY<when-instant<10*DAY:
                    near+=1
        key=(r,season,*bands(profile),min(len(cohort),4),min(near,3))
        return key,previous


class Effects:
    def __init__(self, ledger, histories, y):
        self.ledger=ledger
        self.data=defaultdict(dict)
        self.cache={}
        self.support={}
        rng=np.random.default_rng(231485)
        self.weights=rng.multinomial(BUCKETS,np.repeat(1/BUCKETS,BUCKETS),size=DRAWS)
        width=ledger.config["profit"]["window_weeks"]*7*DAY
        for campaign,(design,rows) in sorted(ledger.designs.items()):
            day=date.fromisoformat(design["snapshot_date"])
            control=design["control_arm_id"]
            arms={k:(v["offer_id"],v["channel"]) for k,v in design["arms"].items()
                  if k!=control}
            for assignment in rows:
                who=ledger.canonical(assignment["recipient_customer_id"])
                profile=ledger.snapshots[who,day]
                if profile["abuse"]!="0":
                    continue
                members=ledger.households[day,profile["household_id"]]
                arm=assignment["arm_id"]
                anchor=timestamp(assignment["anchor_at_utc"])
                assigned=timestamp(assignment["assigned_at_utc"]).date().isoformat()
                blocks=design["strata"][assignment["stratum_id"]]
                probability=next(r["probabilities"][arm] for r in reversed(blocks) if r["effective_from"]<=assigned)
                propensity=probability[1]/probability[0]
                cohort=tuple(members)
                features,previous=histories.base(profile,anchor,cohort,who,campaign)
                block=cluster(profile["household_id"])
                by_channel={}
                for offer,channel in (arms.values() if arm==control else (arms[arm],)):
                    if channel not in by_channel:
                        start=end_delivery({"instant":anchor,"channel":channel,
                                            "mailing_region_id":profile["mailing_region_id"]},ledger.regions)
                        by_channel[channel]=sum(y.value(person,start,start+width) for person in cohort)
                    kind=ledger.offers[offer]["offer_type"]
                    key=(*features,min(previous[kind],4))
                    stats=self.data[offer,channel].setdefault(key,np.zeros((6,BUCKETS)))
                    offset=0 if arm==control else 2
                    stats[offset,block]+=propensity*by_channel[channel]
                    stats[offset+1,block]+=propensity
                    stats[4+offset//2,block]+=propensity**2
        self.pack={}
        for key,groups in self.data.items():
            features=tuple(groups)
            self.pack[key]=(features,np.stack(tuple(groups.values())))
        self.data.clear()

    def fit(self, offer, channel, target):
        cache_key=offer,channel,target
        if cache_key in self.cache:
            return self.cache[cache_key]
        loaded=self.pack.get((offer,channel))
        if loaded is None:
            return Fit(0.0,np.zeros(DRAWS))
        features,data=loaded
        # Keep weighted tail support while using a narrower neighborhood in
        # region, calendar, purchasing history, household and contact context.
        expanded=sum((
            weight*np.fromiter((row[i]!=target[i] if i<2 else abs(row[i]-target[i])
                                for row in features),dtype=float,count=len(features))
            for i,weight in enumerate((.95,.8,.19,.64,1.25,.22,.37,.56,.41))))
        kernel=np.exp(-expanded)
        merged=np.einsum("i,ijk->jk",kernel,data[:,:4])
        squares=np.einsum("i,ijk->j",kernel**2,data[:,4:])
        sums=merged[[1,3]].sum(axis=1)
        self.support[cache_key]=tuple(np.divide(sums**2,squares,out=np.zeros(2),where=squares>0))
        prior=data.sum(axis=0)
        c,t=prior[1].sum(),prior[3].sum()
        if c and t and merged[1].sum() and merged[3].sum():
            anchor=prior[2].sum()/t-prior[0].sum()/c
            fit=weighted_contrast(Blocks(*merged),self.weights,anchor,prior=8.0)
        else:
            fit=Fit(0.0,np.zeros(DRAWS))
        self.cache[cache_key]=fit
        return fit


class Retailer:
    interval_multiplier = 1.4852396297076327

    def __init__(self, ledger):
        self.ledger=ledger
        self.policy=ledger.limits
        self.region_keys=tuple(sorted(ledger.regions))
        self.minima=tuple(F(*self.policy["region_min"][r]) for r in self.region_keys)
        self.risk=F(*self.policy["at_risk_max"])
        self.capacity=(self.policy["budget_cents"],self.policy["postal_capacity"],
                       self.policy["push_daily_capacity"]*self.policy["push_days"],
                       *(0 for _ in self.region_keys),0)
        self.targets={p["customer_id"]:p for p in ledger.targets.values()}
        self.members=defaultdict(list)
        as_of={c:r for (c,day),r in ledger.snapshots.items() if day==ledger.launch.date()}
        as_of.update({c:r for (c,_),r in ledger.targets.items()})
        for who,row in as_of.items():
            self.members[row["household_id"]].append(who)
        self.suppressed={ledger.canonical(r["customer_id"]) for r in ledger.suppression
                         if r["date"]<=str(ledger.launch.date())}
        self.booked=defaultdict(set)
        for b in ledger.bookings:
            when=timestamp(b["dispatch_at_utc"])
            if ledger.launch<=when<ledger.launch+self.policy["contact_period_days"]*DAY:
                self.booked[ledger.canonical(b["customer_id"])].add(b["contact_id"])
        self.recent=ledger.recent()
        self.histories=Histories(ledger)
        observed = Series(ledger.profit_atoms())
        self.effects=Effects(ledger,self.histories,observed)
        membership={house:{who:as_of[who] for who in people} for house,people in self.members.items()}
        self.bundles=Bundles(ledger,observed,membership)
        self.context={}
        self.costs={}
        for r,area in ledger.regions.items():
            local=ledger.launch.astimezone(ZoneInfo(area["timezone"])).date()
            for channel in CHANNELS:
                cost=round(F(area["send_cost"][channel])*100/ledger.fx(r,local))
                for offer,item in ledger.offers.items():
                    self.costs[r,offer,channel]=cost+int(item["reserve_cents"])

    def menu(self, row):
        import json

        l=self.ledger
        raw=row["customer_id"]
        who=l.canonical(raw)
        if who in self.suppressed or len(self.booked[who])>=self.policy["contact_cap"] or not row["tenure_days"]:
            return ()
        house,r=row["household_id"],row["mailing_region_id"]
        features,prior=self.histories.base(row,l.launch,self.members[house],who,None)
        self.context[raw]=(features,prior)
        values=[]
        shares=json.loads(row["category_shares"],parse_float=F) if row["category_shares"] else {}
        for name, offer in sorted(l.offers.items()):
            kind=offer["offer_type"]
            if (who,kind) in self.recent or int(offer["min_tenure_days"])>int(row["tenure_days"]):
                continue
            exclusions=offer["excluded_categories"]
            if exclusions and (not shares or any(shares[k]!=0 for k in exclusions.split("|"))):
                continue
            for ch in CHANNELS:
                if row[f"{ch}_opt_in"]!="1":
                    continue
                cents=self.costs[r,name,ch]
                if cents>self.capacity[0]:
                    continue
                variable=(cents,int(ch=="post"),int(ch=="push"),
                    *(bound.numerator-bound.denominator*(region==r)
                      for region,bound in zip(self.region_keys,self.minima,strict=True)),
                    (self.risk.denominator*(row["at_risk"]=="1")-self.risk.numerator)
                    *(kind!="free_shipping"))
                values.append(Action(raw,name,ch,r,house,cents,variable))
        return tuple(values)

    def single(self,a,additional=0):
        features,prior=self.context[a.who]
        kind=self.ledger.offers[a.offer]["offer_type"]
        key=(*features[:-1],min(features[-1]+additional,3),min(prior[kind],4))
        return self.effects.fit(a.offer,a.channel,key)

    def joint(self, actions):
        if not actions:
            return Fit(0.0,np.zeros(DRAWS))
        supported=self.bundles.fit(actions[0].house,actions)
        if supported is not None:
            return supported
        if len(actions)==1:
            return self.single(actions[0])
        # Average response across insertion orders to use estimated additional
        # contacts once per household without treating repeated members as IID.
        points=0.0
        draws=np.zeros(DRAWS)
        for a in actions:
            for preceding in range(len(actions)):
                fit=self.single(a,preceding)
                points+=fit.point/len(actions)
                draws+=fit.draws/len(actions)
        return Fit(points,draws)

    def options(self):
        by_house=defaultdict(list)
        catalog=self.ledger.offers
        exclusions={k:set(x["excluded_offers"].split("|"))-{""} for k,x in catalog.items()}
        for who,row in sorted(self.targets.items()):
            menu=self.menu(row)
            if menu:
                menu=sorted(menu,key=lambda a:(-self.joint((a,)).point,a.offer,a.channel))
                if len(menu)>7 and len(self.members[row["household_id"]])>1:
                    best_by_channel={ch:next((a for a in menu if a.channel==ch),None) for ch in CHANNELS}
                    menu=tuple(dict.fromkeys((*menu[:4],*(a for a in best_by_channel.values() if a))))
                by_house[row["household_id"]].append(menu)
        tables=[]
        scores=[]
        for _,menus in sorted(by_house.items()):
            list_now=[(Option((),(0,)*len(self.capacity)),0.0)]
            for menu in menus:
                added=[]
                for option,_score in list_now:
                    for a in menu:
                        if any(old.offer in exclusions[a.offer] or a.offer in exclusions[old.offer]
                               or (old.channel==a.channel=="post") for old in option.actions):
                            continue
                        usage=tuple(x+y for x,y in zip(option.usage,a.usage,strict=True))
                        if any(usage[i]>self.capacity[i] for i in range(3)):
                            continue
                        actions=(*option.actions,a)
                        added.append((Option(actions,usage),self.joint(actions).point))
                list_now.extend(added)
                if len(list_now)>224:
                    list_now=[list_now[0],*sorted(list_now[1:],key=lambda item:-item[1])[:223]]
            tables.append(tuple(o for o,_ in list_now))
            scores.append(tuple(v for _,v in list_now))
        return tuple(tables),tuple(scores)

    def plan(self):
        tables,scores=self.options()
        winner,_=select(tables,self.capacity,scores)
        chosen=tuple(d for t,i in zip(tables,winner,strict=True) for d in t[i].actions)
        return self.predict(chosen)

    def predict(self, chosen):
        """Reference forecast on a fixed feasible plan for the width comparator."""
        by_house=defaultdict(list)
        for d in chosen:
            by_house[d.house].append(d)
            if d.who not in self.context:
                self.menu(self.targets[d.who])
        entries=[]
        for _,contacts in sorted(by_house.items()):
            if len(contacts)<=EXACT_ATTRIBUTION_LIMIT:
                subsets=[actions for n in range(len(contacts)+1) for actions in combinations(contacts,n)]
                options=tuple(Option(a,()) for a in subsets)
                fits=tuple(self.joint(a) for a in subsets)
                index=len(options)-1
                full_fit,household_cells=fits[index],attribute(options,fits,index)
            else:
                full_fit,household_cells=attribute_sampled(contacts,self.joint)
            entries.append((full_fit,household_cells,len(contacts)))
        return chosen,forecast(entries,self.interval_multiplier)
