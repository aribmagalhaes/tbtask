"""Materialize the finite production roster and evaluate its installed reference."""

import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import csv
from dataclasses import replace
from fractions import Fraction as F
from hashlib import sha256
from pathlib import Path
import json
import os
import resource
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic

from native_world import World, create, prepare
from qualify_native import benchmark, house_plan, independent_width, published
from ofpr_b03.certifier import capacities, search
from ofpr_b03.exhaustive import direct
from ofpr_generator.domain import Limits
from ofpr_generator.files import COLUMNS,person_row
from ofpr_reference.ledger import Ledger
from ofpr_reference.native import Retailer
from ofpr_reference.scale import Counted, signature
from pack_k import measure
from pack_checks import compact as inspect_compact
from scale_world import Portfolio, create_scale, decode_plan, launch_id
from private_names import token


def restore_limits(limits):
    return Limits(**dict(limits,minima={k:F(v) for k,v in limits["minima"].items()},risk=F(limits["risk"])))


def build(spec, cfg):
    pack,seed=spec["pack"],spec["seed"]
    if pack in ("V","X"):
        return Portfolio(pack,seed,cfg)
    limits=restore_limits(spec["limits"]) if "limits" in spec else None
    job=prepare(pack,seed,cfg,limits)
    return World(replace(job,name="r"+token("retailer",seed,spec.get("suffix",""))),seed)


def read_roster(path):
    specs=json.loads(path.read_text())
    expected=dict.fromkeys("VAHWCNKX",3)
    assert Counter(r["pack"] for r in specs)==expected
    return specs


def one(params):
    spec,cfg,root=params
    world=build(spec,cfg)
    if isinstance(world,Portfolio):
        folder=create_scale(root,world)
    else:
        folder=create(root,world)
    return folder.name


def generate(specs,cfg,root,workers):
    root.mkdir(parents=True,exist_ok=True)
    if any(root.iterdir()):
        raise ValueError("input destination must be empty")
    with ProcessPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(one,((r,cfg,root) for r in specs),chunksize=1))


def digest(root):
    files=sorted(x for x in root.rglob("*") if x.is_file())
    hashes={}
    for p in files:
        with p.open("rb") as f:
            hashes[p.relative_to(root).as_posix()]=sha256_file(f)
    return hashes


def sha256_file(f):
    digest=sha256()
    for block in iter(lambda:f.read(1024*1024),b""):
        digest.update(block)
    return digest.hexdigest()


def forecast_fields(results):
    args=("expected_profit","lower_90","upper_90")
    report=json.loads((results/"forecast.json").read_text(),parse_float=F)
    forecasts={"total":tuple(round(report[key]*100) for key in args)}
    with (results/"cells.csv").open(newline="") as f:
        rows=list(csv.DictReader(f))
    keys=[(r["region_id"],r["offer_id"]) for r in rows]
    assert sorted(set(keys))==keys
    forecasts.update((key,tuple(round(F(row[field])*100) for field in args))
                     for key,row in zip(keys,rows,strict=True))
    assert forecasts["total"][0]==sum(forecasts[k][0] for k in keys)
    assert all(lo<=point<=hi for point,lo,hi in forecasts.values())
    assert {x.name for x in results.iterdir()}=={"plan.csv","cells.csv","forecast.json"}
    return forecasts,report


def counted_reference(root, case, config):
    """Read all historical evidence with one expected launch representative per group."""
    groups={}
    column_names=COLUMNS["people"].split()
    width=2 if case.paired else 1
    offset=0
    for start in range(0,len(case.people),width):
        household=launch_id(case,offset)
        people=[]
        for role in range(width):
            profile=replace(case.people[start+role],household=household)
            raw=person_row(profile,launch_id(case,offset+role),case.policy.launch.date())
            people.append(dict(zip(column_names,map(str,raw),strict=True)))
        key=signature(people)
        count=case.weights[start]
        groups[key]=(tuple(people),count)
        offset+=width*count
    data=Ledger(root,config,target_rows=(row for group,_ in groups.values() for row in group))
    return Counted(root,data,groups)


def score(spec,cfg,root,result_root):
    obj=build(spec,cfg)
    settings=json.loads(cfg.read_text())
    if isinstance(obj,Portfolio):
        name=obj.name
        lower,upper=obj.certificate()
        choices,joint,both=decode_plan(result_root/name,obj)
        value,cells,cost,channels,regions=obj.evaluate(choices,both)
        points,report=forecast_fields(result_root/name)
        assert report["planned_cost"]==F(cost,100)
        assert report["channel_capacity_used"]=={k:channels[k] for k in ("email","post","push")}
        assert report["region_share"]=={k:{"numerator":regions[k],"denominator":sum(regions.values()) or 1}
                                        for k in obj.policy.regions}
        ref=counted_reference(root/name,obj,settings)
        # The assignment to cohort is determined from the emitted profile, independently of planned rows.
        signature_by_profile={p.tenure:i for i,p in enumerate(obj.people)}
        by_index={(signature_by_profile[int(rows[0]["tenure_days"])]//(2 if obj.paired else 1)):key
                  for key,(rows,n) in ref.groups.items()}
        packed=Counter({(by_index[k],mode):n for (k,mode),n in joint.items()})
        _,_,_,_,_,width=ref.predict(packed)
        observed={k:sum(n for (g,_,_),n in choices.items() if g==k) for k in range(len(obj.people))}
        meta={"targets":obj.targets,"customers":obj.targets+obj.history_size,
              "campaigns":obj.partition*len(obj.people),"offers":len(obj.policy.offers),
              "regions":len(obj.policy.regions),"sends":sum(observed.values()),
              "budgets": {"limit":obj.policy.limits.budget,"used":cost},
              "cap_usage": {k:channels[k] for k in ("email","post","push")}}
        assert len(ref.model.ledger.designs)==meta["campaigns"]
        assert sum(n*len(rows) for rows,n in ref.groups.values())==obj.targets
        if obj.pack=="X":
            assert (meta["customers"],meta["campaigns"],meta["offers"],meta["regions"])==(2000000,60,40,6)
            assert meta["sends"]>800000 and channels["email"] and channels["post"] and channels["push"]
    else:
        name=obj.job.name
        lower=upper=benchmark(obj.job,obj)
        model=Retailer(Ledger(root/name,settings))
        chosen,points=published(result_root/name,model)
        value,cells=house_plan(obj.job,obj,chosen)
        width=independent_width(model,chosen,points)
        meta={"sends":len(chosen),"campaigns":len(model.ledger.designs),
              "pack_witness":inspect_compact(spec["pack"],root/name,obj,settings)}
    values={"total":value,**cells}
    assert values.keys()==points.keys()
    forecasts={}
    for key,y in values.items():
        w,lo,hi=points[key]
        forecasts[key if isinstance(key,str) else "/".join(key)]={
            "point_cents":w,"low_cents":lo,"high_cents":hi,"profit":str(y),"hit":lo<=100*y<=hi}
    width_actual=sum(x[2]-x[1] for x in points.values())
    return {"pack":spec["pack"],"seed":spec["seed"],"id":name,"reference_profit":str(value),
            "lower":str(lower),"upper":str(upper),"profit_ratio":str(value/lower),
            "width":width_actual,"analytical_width":width,"forecasts":forecasts,"shape":meta}


def measure_pair(cfg,specs):
    spec1,spec2,slack=(x for x in specs if x["pack"]=="K")
    a,b,c=(build(x,cfg) for x in (spec1,spec2,slack))
    ta,tb,tc=(obj.table() for obj in (a,b,c))
    x,y,z=(search(tab,capacities(obj.job)) for obj,tab in ((a,ta),(b,tb),(c,tc)))
    cap_a,cap_b,cap_c=(obj.policy.limits for obj in (a,b,c))
    assert a.ticket==b.ticket and cap_a.budget+1==cap_b.budget
    assert replace(cap_a,budget=cap_b.budget)==cap_b and ta==tb
    assert x.lower*F(104,100)<=y.lower and not direct(a.job,y.actions)
    actions={d.customer for d in set(x.actions)^set(y.actions)}
    assert len(actions)>=2
    post,push,cost,regions,risk=measure(b.job,y.actions)
    assert (post,push,cost,risk)==(cap_b.post,cap_b.push_daily*cap_b.push_days,cap_b.budget,cap_b.risk)
    assert all(F(regions[k],len(y.actions))==quota for k,quota in cap_b.minima.items())
    spend=measure(c.job,z.actions)[2]
    assert spend<cap_c.budget
    wrong=tuple(tuple(10**6*m.usages[0]+m.value for m in modes) for modes in tc)
    candidate=search(tc,capacities(c.job),wrong).actions
    by_house={p.customer:p.household for p in c.job.targets}
    wrong_value=sum(c.value(tuple(d for d in candidate if by_house[d.customer]==h))
                    for h in set(by_house.values()))
    assert wrong_value<z.lower*F(97,100)
    return {"budgets":[cap_a.budget,cap_b.budget,cap_c.budget],"best_values":list(map(str,(x.lower,y.lower,z.lower))),
            "affected_customers":sorted(actions),"postal_binding":True,"push_binding":True,
            "quota_binding":True,"risk_binding":True,"slack_used_cents":spend,
            "budget_first_ratio":str(wrong_value/z.lower)}


def score_one(arguments):
    return score(*arguments)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("mode",choices=("generate","qualify"))
    parser.add_argument("--roster",type=Path,required=True)
    parser.add_argument("--config",type=Path,required=True)
    parser.add_argument("--root",type=Path,required=True)
    parser.add_argument("--launcher",type=Path)
    parser.add_argument("--receipt",type=Path)
    parser.add_argument("--hashes",type=Path)
    parser.add_argument("--workers",type=int,default=4,choices=range(1,5))
    parser.add_argument("--from-existing",action="store_true")
    parser.add_argument("--skip-replay",action="store_true")
    args=parser.parse_args()
    specs=read_roster(args.roster)
    start=monotonic()
    if not args.from_existing:
        names=generate(specs,args.config,args.root,args.workers)
        print("Generated",len(names),"retailers",flush=True)
    files=digest(args.root)
    if args.hashes:
        if args.hashes.exists():
            assert json.loads(args.hashes.read_text())==files
        else:
            args.hashes.write_text(json.dumps(files,indent=2,sort_keys=True)+"\n")
    if args.mode=="generate":
        return

    pair_result=measure_pair(args.config,specs)
    matched=[build(s,args.config).job.name for s in specs if s.get("suffix")]
    keys1={k.split("/",1)[1]:v for k,v in files.items() if k.startswith(matched[0]+"/")}
    keys2={k.split("/",1)[1]:v for k,v in files.items() if k.startswith(matched[1]+"/")}
    assert keys1.keys()==keys2.keys()
    assert [k for k in keys1 if keys1[k]!=keys2[k]]==["limits.json"]
    pair_result["only_input_difference"]="limits.json"
    with TemporaryDirectory(prefix="ofpr-b06-results-",dir=args.root.parent) as scratch:
        results=Path(scratch)/"results"
        launched=monotonic()
        proc=subprocess.run([str(args.launcher),str(args.root),str(results)],capture_output=True,
                            timeout=3600,env={**os.environ,"PYTHONHASHSEED":"831","OPENBLAS_NUM_THREADS":"1"})
        elapsed=monotonic()-launched
        use=resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
        print("Launcher finished",elapsed,"seconds",use,"peak KiB",flush=True)
        if proc.returncode or proc.stderr or proc.stdout:
            raise RuntimeError((proc.returncode,proc.stderr.decode(),proc.stdout.decode()))
        rows=[]
        with ProcessPoolExecutor(max_workers=min(args.workers,2)) as pool:
            work=((spec,args.config,args.root,results) for spec in specs)
            for row in pool.map(score_one,work,chunksize=1):
                rows.append(row)
                print(row["pack"],row["seed"],float(F(row["profit_ratio"])),flush=True)
    n=sum(len(x["forecasts"]) for x in rows)
    hits=sum(f["hit"] for x in rows for f in x["forecasts"].values())
    pooled=F(hits,n)
    width=F(sum(r["width"] for r in rows),sum(r["analytical_width"] for r in rows))
    deterministic=None
    if not args.skip_replay:
        with TemporaryDirectory(prefix="ofpr-b06-replay-",dir=args.root.parent) as scratch:
            generate(specs,args.config,Path(scratch),args.workers)
            deterministic=(files==digest(Path(scratch)))
    status={
        "case_count":len(rows)==24,
        "certificates":all(F(x["lower"])>0 and 0<=F(x["upper"])-F(x["lower"])<=F(x["lower"])/200 for x in rows),
        "reference_profit":all(F(x["profit_ratio"])>=F(985,1000) for x in rows),
        "reference_interval_coverage":F(88,100)<=pooled<=F(92,100),
        "reference_analytical_width":width<=F(3,2),
        "determinism":deterministic,
        "launcher_resource":elapsed<3600 and use*1024<8_000_000_000 and len(os.sched_getaffinity(0))<=4,
    }
    record={"checks":status,"coverage":str(pooled),"coverage_hit_count":hits,
            "intervals":n,"width_ratio":str(width),"pack_k_witnesses":pair_result,"retailers":rows,
            "elapsed_seconds":monotonic()-start,"launch_seconds":elapsed,"peak_child_rss_kib":use,
            "files":len(files),"cpus":sorted(os.sched_getaffinity(0))}
    args.receipt.write_text(json.dumps(record,indent=2,sort_keys=True)+"\n")
    print(json.dumps(status,sort_keys=True),flush=True)
    if any(result is False for result in status.values()):
        raise SystemExit(1)


if __name__=="__main__":
    main()
