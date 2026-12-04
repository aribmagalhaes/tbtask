"""Check B06 pack evidence independently of the installed launcher output."""

import argparse
from collections import Counter
import csv
from dataclasses import replace
from fractions import Fraction as F
from itertools import product
import json
from pathlib import Path

from native_world import World
from ofpr_b03.exhaustive import direct
from ofpr_generator.domain import CHANNELS, Dispatch
from production import build, read_roster
from scale_world import Portfolio


def csv_rows(path):
    with path.open(encoding="utf-8-sig",newline="") as f:
        yield from csv.DictReader(f)


def compact_menu(item):
    job=item.job
    caps=job.policy.limits
    free=replace(job.policy,limits=replace(caps,budget=10**20,push_daily=len(job.targets),
                    post=len(job.targets),minima=dict.fromkeys(caps.minima,F(0)),risk=F(1)))
    relaxed=replace(job,policy=free)
    independently_allowed=set()
    houses=sorted({p.household for p in job.targets})
    for house in houses:
        people=[p for p in job.targets if p.household==house]
        menu=[(None,*(Dispatch(f"m-{p.customer}-{o}-{ch}",p.customer,o,ch,job.policy.launch,p.mailing)
                      for o in job.policy.offers for i,ch in enumerate(CHANNELS) if p.optins[i])) for p in people]
        for choices in product(*menu):
            actions=tuple(d for d in choices if d is not None)
            if direct(relaxed,actions):
                independently_allowed.add((house,tuple(sorted(d.key for d in actions))))
    reported={(house,tuple(sorted(d.key for d in option.actions)))
              for house,table in zip(houses,item.table(),strict=True) for option in table}
    assert independently_allowed==reported
    return {"local_modes":len(reported)}


def large(folder,case):
    before=Counter()
    at_launch=Counter()
    ids=set()
    for row in csv_rows(folder/"customers.csv"):
        who=row["customer_id"]
        assert who not in ids
        ids.add(who)
        before[row["household_id"]]+=1
    past=len(ids)
    last_house=""
    last_customer=""
    span=0
    count=0
    household_count=0
    for row in csv_rows(folder/"newlist.csv"):
        who,house=row["customer_id"],row["household_id"]
        assert who not in ids and who>last_customer
        last_customer=who
        if house!=last_house:
            assert house>last_house and (span==0 or span==(2 if case.paired else 1))
            span=0
            household_count+=1
        last_house=house
        span+=1
        count+=1
        at_launch[row["mailing_region_id"]]+=1
    assert count==case.targets and past==case.history_size
    assert span==(2 if case.paired else 1)
    assert len(at_launch)==len(case.policy.regions)

    folders=tuple(sorted((folder/"campaigns").iterdir()))
    offer_entries={r["offer_id"]:r for r in csv_rows(folder/"offers.csv")}
    assert len(offer_entries)==len(case.policy.offers)
    assert len(folders)==len(case.people)*case.partition
    treatments=set()
    roles=Counter()
    overlap=Counter()
    lead=Counter()
    code_types=Counter()
    fold_offsets=set()
    for node in folders:
        design=json.loads((node/"design.json").read_text())
        channels={(v["offer_id"],v["channel"]) for k,v in design["arms"].items()
                  if k!=design["control_arm_id"]}
        treatments.update(channels)
        roles.update([design["unit"]])
        overlap.update(r["unit_id"] for r in csv_rows(node/"assign.csv"))
        code_types.update(r["code_kind"] for r in csv_rows(node/"redemptions.csv"))
        lead["returns"]+=sum(1 for _ in csv_rows(node/"returns.csv"))
        for r in csv_rows(node/"orders.csv"):
            if r["local_time"]=="2024-11-03T01:30:00":
                fold_offsets.add(r["utc_offset_minutes"])
            lead["duplicate_batch_rows"]+=r["batch_id"]=="b2"
    assert treatments==set(product(offer_entries,CHANNELS))
    extra=sum(1 for _ in csv_rows(folder/"contacts.csv"))
    aliases=sum(1 for _ in csv_rows(folder/"merges.csv"))
    exposed_twice=sum(n>1 for n in overlap.values())
    if case.paired:
        assert max(before.values())==2 and exposed_twice>0
        assert code_types["leaked"] and code_types["staff"] and extra and aliases
        assert fold_offsets=={"-240","-300"} and lead["returns"] and lead["duplicate_batch_rows"]
    return {"distinct_customers":past+count,"target_households":household_count,"campaigns":len(folders),
            "regional_target_counts":dict(at_launch),"offer_channel_support":len(treatments),
            "randomization_units":dict(roles),"jointly_randomized_historical_units":exposed_twice,
            "late_returns":lead["returns"],"repeated_order_batches":lead["duplicate_batch_rows"],
            "redemption_records_by_kind":dict(code_types),"extra_channel_contacts":extra,
            "alias_links":aliases,"fold_offsets":sorted(fold_offsets)}


def main():
    p=argparse.ArgumentParser()
    for cmd in ("roster","config","root","receipt"):
        p.add_argument("--"+cmd,type=Path,required=True)
    a=p.parse_args()
    output={}
    for spec in read_roster(a.roster):
        item=build(spec,a.config)
        if isinstance(item,Portfolio):
            name=item.name
            evidence=large(a.root/name,item)
        else:
            name=item.job.name
            evidence=compact_menu(item)
        output[name]={"pack":spec["pack"],**evidence}
        print(spec["pack"],name,flush=True)
    a.receipt.write_text(json.dumps(output,sort_keys=True,indent=2)+"\n")


if __name__=="__main__":
    main()
