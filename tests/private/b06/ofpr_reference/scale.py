"""Stream repeated observed household profiles through counted decisions."""

from collections import Counter, defaultdict
from itertools import combinations, groupby
import json

import numpy as np

from .estimation import Fit, attribute
from .ledger import IDENTIFIER, Ledger, merge_map, row_stream
from .native import Retailer
from .planning import Option, exact


def records(path):
    for _house, rows in groupby(row_stream(path/"newlist.csv"), lambda row:row["household_id"]):
        yield tuple(rows)


def signature(rows):
    return tuple(tuple(value for key,value in row.items() if key not in ("customer_id","household_id"))
                 for row in rows)


def read_cohorts(path, config):
    """Compress a strictly ordered population whose prior records are disjoint."""
    file=path/"newlist.csv"
    if not file.is_file() or file.is_symlink() or file.stat().st_size<64_000:
        return None
    snapshots=set()
    snapshot_days=set()
    for row in row_stream(path/"customers.csv"):
        snapshot_days.add(row["snapshot_date"])
        snapshots.update((row["customer_id"],row["household_id"]))
    aliases=merge_map(list(row_stream(path/"merges.csv")))
    if not set(aliases.values())<=snapshots:
        return None
    for name in ("contacts.csv","scheduled.csv","suppress.csv"):
        if any(aliases.get(row["customer_id"],row["customer_id"]) not in snapshots
               for row in row_stream(path/name)):
            return None
    snapshots.update(aliases)
    groups={}
    count=0
    previous=""
    last_house=""
    for rows in records(path):
        house=rows[0]["household_id"]
        if house<=last_house or len(rows)>3 or house=="none" or not IDENTIFIER.fullmatch(house):
            return None
        last_house=house
        for row in rows:
            who=row["customer_id"]
            if who<=previous or who=="none" or who in snapshots or not IDENTIFIER.fullmatch(who):
                return None
            previous=who
        key=signature(rows)
        if key not in groups:
            groups[key]=[rows,0]
        groups[key][1]+=1
        count+=len(rows)
        if len(groups)>24:
            return None
    if count<256:
        return None
    launch_dates={row["snapshot_date"] for rows,_ in groups.values() for row in rows}
    if len(launch_dates)!=1 or launch_dates & snapshot_days:
        return None
    ledger=Ledger(path,config,target_rows=(row for rows,_ in groups.values() for row in rows))
    if count+len(ledger.known_people)-sum(len(r) for r,_ in groups.values())>config["retailers"]["maximum_customers"]:
        raise ValueError("customer maximum")
    return ledger,groups


def efficient_options(options, values):
    """Remove choices dominated in cost within identical side-constraint usage."""
    buckets=defaultdict(list)
    for option,point in zip(options,values,strict=True):
        buckets[option.usage[1:]].append((option,point))
    keep=[]
    for bucket in buckets.values():
        high=-float("inf")
        for mode,point in sorted(bucket,key=lambda item:(item[0].usage[0],-item[1])):
            if point>high:
                keep.append((mode,point))
                high=point
    return keep


def priced_start(tables,scores,capacity,population):
    """Try feasible incumbents along the two channel capacity prices."""
    max_point=max(max(items) for items in scores)/max(population.values())
    channel_prices=np.linspace(0,max(1.0,max_point),41)
    point_sets=np.array([(post,push) for post in channel_prices for push in channel_prices])
    usage=np.zeros((len(point_sets),len(capacity)),dtype=np.int64)
    values=np.zeros(len(point_sets))
    parts=[]
    for table,score in zip(tables,scores,strict=True):
        resources=np.array([m.usage for m in table],dtype=np.int64)
        points=np.asarray(score)
        winner=(points[None,:]-point_sets@resources[:,1:3].T).argmax(axis=1)
        parts.append(winner)
        usage+=resources[winner]
        values+=points[winner]
    feasible=np.flatnonzero(np.all(usage<=np.asarray(capacity),axis=1))
    if feasible.size==0:
        return (0,)*len(tables),0.0
    winner=feasible[values[feasible].argmax()]
    return tuple(int(part[winner]) for part in parts),float(values[winner])


class Counted:
    def __init__(self,source,ledger,groups):
        self.source=source
        self.groups=groups
        self.model=Retailer(ledger)
        self.actions={}
        self.roles={}
        self.population={}
        for key,(rows,count) in groups.items():
            for i,row in enumerate(rows):
                self.roles[row["customer_id"]]=i
                self.actions[key,i]={(d.offer,d.channel):d for d in self.model.menu(row)}
            self.population[key]=count

    def plan(self):
        model=self.model
        by_house={t[0]["household_id"]:key for key,(t,_) in self.groups.items()}
        raw,scores=model.options()
        info={by_house[t[1].actions[0].house]:(t,v) for t,v in zip(raw,scores,strict=True) if len(t)>1}
        tables,points=[],[]
        keys=tuple(self.groups)
        for key in keys:
            count=self.population[key]
            t,v=info.get(key,((Option((),(0,)*len(model.capacity)),),(0.,)))
            modes=tuple(Option(m.actions,tuple(count*x for x in m.usage)) for m in t)
            values=tuple(count*x for x in v)
            items=efficient_options(modes,values)
            tables.append(tuple(x for x,_ in items))
            points.append(tuple(v for _,v in items))
        seed=priced_start(tables,points,model.capacity,self.population)
        choices,_=exact(tables,model.capacity,points,limit=260_000,start=seed)
        totals=Counter()
        for key,i,table in zip(keys,choices,tables,strict=True):
            contacts=table[i].actions
            mode=tuple(sorted((self.roles[d.who],d.offer,d.channel) for d in contacts))
            if mode:
                totals[key,mode]=self.population[key]
        return totals

    def predict(self,chosen):
        cells=defaultdict(lambda:[0.,np.zeros(192)])
        influence=defaultdict(lambda:np.zeros(32))
        total_draws=np.zeros(192)
        total_influence=np.zeros(32)
        cost=0
        channels,regions=Counter(),Counter()
        for (key,mode),count in chosen.items():
            contacts=tuple(self.actions[key,i][o,ch] for i,o,ch in mode)
            for d in contacts:
                cost+=count*d.cents
                channels[d.channel]+=count
                regions[d.region]+=count
            subsets=tuple(group for n in range(len(contacts)+1) for group in combinations(contacts,n))
            opts=tuple(Option(group,()) for group in subsets)
            fits=tuple(self.model.joint(group) for group in subsets)
            points=attribute(opts,fits,len(opts)-1)
            total_draws+=count*fits[-1].draws
            if fits[-1].influence is not None:
                total_influence+=count*fits[-1].influence
            block=tuple(Fit(m.point,m.influence if m.influence is not None else np.zeros(32)) for m in fits)
            for k,(value,draws) in points.items():
                cells[k][0]+=count*value
                cells[k][1]+=count*draws
            for k,(_,vec) in attribute(opts,block,len(opts)-1).items():
                influence[k]+=count*vec

        def interval(middle,draws):
            radius=self.model.interval_multiplier*float(np.std(draws,ddof=1))*100
            return middle,round(middle-radius),round(middle+radius)

        cell_rows={k:interval(round(value*100),draws) for k,(value,draws) in cells.items()}
        point=sum(row[0] for row in cell_rows.values())
        total=interval(point,total_draws)
        width=0
        for center,vec in [(point,total_influence),*((cell_rows[k][0],influence[k]) for k in cell_rows)]:
            radius=1.6448536269514722*float(np.linalg.norm(vec))*100*(32/31)**0.5
            width+=round(center+radius)-round(center-radius)
        return total,cell_rows,cost,channels,regions,width

    def write(self,destination,chosen):
        from .cli import csv_file,money

        whole,rows,cost,channels,regions,_=self.predict(chosen)
        modes=defaultdict(list)
        for (key,mode),count in chosen.items():
            modes[key].append(({i:(o,ch) for i,o,ch in mode},count))
        occurrence=Counter()

        def decisions():
            for household in records(self.source):
                key=signature(household)
                i=occurrence[key]
                occurrence[key]+=1
                active={}
                for placement,count in modes[key]:
                    if i<count:
                        active=placement
                        break
                    i-=count
                for role,row in enumerate(household):
                    yield row["customer_id"],*active.get(role,("none","none"))

        csv_file(destination/"plan.csv",("customer_id","offer_id","channel"),decisions())
        csv_file(destination/"cells.csv",("region_id","offer_id","expected_profit","lower_90","upper_90"),
                 ((*key,*(money(c) for c in values)) for key,values in sorted(rows.items())))
        labels=("expected_profit","lower_90","upper_90","planned_cost")
        fields=[f'"{key}":{money(val)}' for key,val in zip(labels,(*whole,cost),strict=True)]
        fields.append('"channel_capacity_used":'+json.dumps(
            {k:channels[k] for k in ("email","push","post")},separators=(",",":")))
        fields.append('"region_share":'+json.dumps(
            {r:{"numerator":regions[r],"denominator":sum(regions.values()) or 1}
             for r in self.model.region_keys},separators=(",",":")))
        (destination/"forecast.json").write_text("{"+",".join(fields)+"}\n",encoding="utf-8")
