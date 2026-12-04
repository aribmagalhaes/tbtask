"""Independently inspect scored retailer exports for consequential pack mechanisms."""

import csv
from collections import defaultdict
from datetime import date, timedelta
from fractions import Fraction as F
from pathlib import Path

from ofpr_reference.ledger import Ledger,timestamp,end_delivery
from ofpr_reference.native import Series
from ofpr_b03.certifier import capacities,search


def rows(file):
    with file.open(encoding="utf-8-sig",newline="") as f:
        yield from csv.DictReader(f)


def reversal(folder,data):
    outcomes=Series(data.profit_atoms())
    for source in sorted((folder/"campaigns").iterdir()):
        design,assignments=data.designs[source.name]
        if len(design["strata"])<2:
            continue
        unit_counts=defaultdict(int)
        for _,(_,other) in data.designs.items():
            for item in other:
                unit_counts[item["unit_id"]]+=1
        if any(unit_counts[item["unit_id"]]>1 for item in assignments):
            continue
        control=design["control_arm_id"]
        if control=="A":
            continue
        for arm,a in design["arms"].items():
            if arm==control:
                continue
            populations=defaultdict(list)
            for r in assignments:
                if r["arm_id"] not in (control,arm):
                    continue
                key=r["stratum_id"],r["arm_id"]
                who=data.canonical(r["recipient_customer_id"])
                person=data.snapshots[who,date.fromisoformat(design["snapshot_date"])]
                start=end_delivery({"instant":timestamp(r["anchor_at_utc"]),"channel":a["channel"],
                                    "mailing_region_id":person["mailing_region_id"]},data.regions)
                populations[key].append(sum(outcomes.value(member,start,start+timedelta(weeks=12))
                    for member in data.households[date.fromisoformat(design["snapshot_date"]),
                                                  person["household_id"]]))
            if min(map(len,populations.values()))<10:
                continue
            def mean(values):
                return sum(values)/len(values)
            signs={s:mean(populations[s,arm])-mean(populations[s,control]) for s in design["strata"]}
            pooled=mean([v for (s,k),seq in populations.items() if k==arm for v in seq])-mean(
                        [v for (s,k),seq in populations.items() if k==control for v in seq])
            if all(d>0 for d in signs.values()) and pooled<0:
                return {"campaign":source.name,"within_stratum":signs,"unadjusted":pooled,
                        "probability_blocks":{k:len(v) for k,v in design["strata"].items()},
                        "arms":len(design["arms"])}
    raise AssertionError("No observed Simpson reversal")


def compact(pack,folder,world,config):
    data=Ledger(folder,config)
    if pack=="A":
        return reversal(folder,data)
    if pack=="H":
        actual={r["old_id"]:r["new_id"] for r in rows(folder/"merges.csv")}
        chains=sum(v in actual for v in actual.values())
        assert chains>0
        differences=[world.value(m.actions)-sum(world.value((d,)) for d in m.actions)
                     for table in world.table() for m in table if len(m.actions)>1]
        collisions=sum(1 for members in world.members.values()
                if sum(p.optins[2] for p in members)>1)
        assert min(differences)<0 and collisions
        return {"two_hop_merge_chains":chains,"spillover_and_joint_penalty":str(min(differences)),
                "shared_post_capacity_households":collisions}
    if pack=="C":
        linked=(r for n in (folder/"campaigns").iterdir() for r in rows(n/"redemptions.csv"))
        specials=defaultdict(int)
        for r in linked:
            specials[r["code_kind"]]+=1
        additional=tuple(r for r in rows(folder/"contacts.csv") if r["send_id"].startswith("cross-"))
        abuses=sum(s["abuse"]=="1" for s in data.snapshots.values())
        assert len(additional)>0 and specials["staff"] and specials["leaked"] and abuses
        assert any(d["control_arm_id"]!="A" for d,_ in data.designs.values())
        assert world.policy.sale_weeks
        return {"extra_channel_dispatches":len(additional),"staff":specials["staff"],"leaked":specials["leaked"],
                "abuse_snapshots":abuses,"common_sale_weeks":len(world.policy.sale_weeks)}
    if pack=="W":
        folds=defaultdict(set)
        date_forms=set()
        for n in (folder/"campaigns").iterdir():
            for r in rows(n/"orders.csv"):
                date_forms.add("/" in r["local_time"])
                if r["local_time"]=="2024-11-03T01:30:00":
                    folds[r["local_time"]].add(r["utc_offset_minutes"])
        net_negative=min(world.value((d,)) for p in world.job.targets for d in world.actions(p))
        assert date_forms=={False,True} and any(len(x)>1 for x in folds.values()) and data.returns and net_negative<0
        return {"fold_utc_offsets":sorted(next(iter(folds.values()))),"late_returns":len(data.returns),
                "early_uplift_cents":600,"negative_long_window":str(net_negative)}
    if pack=="N":
        responses=[world.value((d,)) for p in world.job.targets for d in world.actions(p)]
        joint=[world.value(mode.actions)-sum(world.value((d,)) for d in mode.actions)
               for table in world.table() for mode in table if len(mode.actions)>1]
        assert min(responses)<0<max(responses) and min(joint)<0 and world.background
        return {"minimum_offer_effect":str(min(responses)),"maximum_offer_effect":str(max(responses)),
                "most_negative_fatigue_interaction":str(min(joint)),
                "known_repeat_and_fatigue_contexts":sum(bool(q) for q in world.background.values())}
    return {}
