"""Calibrate and qualify the ordinary CSV launcher on disjoint native cases."""

import argparse
import csv
import json
import os
import subprocess
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from fractions import Fraction as F
from itertools import combinations, product
from math import factorial, sqrt
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

import numpy as np

from native_world import PACKS, World, create, prepare
from ofpr_b03.certifier import capacities, search
from ofpr_b03.exhaustive import direct
from ofpr_generator.domain import Dispatch
from ofpr_reference.ledger import Ledger
from ofpr_reference.native import Retailer


def benchmark(job, world):
    tables=world.table()
    cert=search(tables,capacities(job))
    flat=F(0)
    for variant in product(*tables):
        plan=tuple(d for row in variant for d in row.actions)
        if direct(job,plan):
            flat=max(flat,sum((row.value for row in variant),F(0)))
    assert cert.lower==cert.upper==flat and flat>0
    return flat


def attribute(actions, value, keys):
    n=len(actions)
    credits={}
    for d in actions:
        result=value(())*0
        rest=tuple(a for a in actions if a!=d)
        for i in range(n):
            factor=F(factorial(i)*factorial(n-i-1),factorial(n))
            for group in combinations(rest,i):
                result=result+float(factor)*(value((*group,d))-value(group)) if isinstance(result,np.ndarray) else (
                    result+factor*(value((*group,d))-value(group)))
        r=keys(d)
        credits[r]=credits.get(r,0)+result
    return credits


def house_plan(job, world, chosen):
    by_house=defaultdict(list)
    for a in chosen:
        by_house[a.house].append(Dispatch(f"m-{a.who}-{a.offer}-{a.channel}",a.who,a.offer,a.channel,
                                         job.policy.launch,a.region))
    value=F(0)
    cells=defaultdict(F)
    for actions in by_house.values():
        group=tuple(actions)
        value+=world.value(group)
        for key, cell in attribute(group,world.value,lambda d:(d.region,d.offer)).items():
            cells[key]+=cell
    assert value==sum(cells.values(),F(0))
    assert direct(job,tuple(d for group in by_house.values() for d in group))
    return value,dict(cells)


def independent_width(model, actions, forecasts):
    houses=defaultdict(list)
    for d in actions:
        houses[d.house].append(d)
    total=np.zeros(32)
    cells=defaultdict(lambda:np.zeros(32))
    for house,active in houses.items():
        def observed(group):
            if not group:
                return np.zeros(32)
            fit=model.bundles.fit(house,group)
            if fit is None:
                raise ArithmeticError("selected household contrast lacks experimental support")
            return fit.influence
        total+=observed(tuple(active))
        for key,vec in attribute(tuple(active),observed,lambda d:(d.region,d.offer)).items():
            cells[key]+=vec
    critical=1.6448536269514722
    norm=lambda z:sqrt(float(np.dot(z,z))*32/31)
    spread=norm(total),{k:norm(v) for k,v in cells.items()}
    width=0
    for key,row in forecasts.items():
        se=spread[0] if key=="total" else spread[1][key]
        delta=se*100*critical
        width+=round(row[0]+delta)-round(row[0]-delta)
    return width


def published(folder, model):
    selection=[]
    with (folder/"plan.csv").open(newline="") as f:
        rows=list(csv.DictReader(f))
    assert [r["customer_id"] for r in rows]==sorted(model.targets)
    for row in rows:
        offer,channel=row["offer_id"],row["channel"]
        if offer=="none":
            assert channel=="none"
            continue
        who=row["customer_id"]
        action=next(a for a in model.menu(model.targets[who]) if a.offer==offer and a.channel==channel)
        selection.append(action)
    report=json.loads((folder/"forecast.json").read_text(),parse_float=F)
    args=("expected_profit","lower_90","upper_90")
    predictions={"total":tuple(int(report[k]*100) for k in args)}
    with (folder/"cells.csv").open(newline="") as f:
        for row in csv.DictReader(f):
            key=row["region_id"],row["offer_id"]
            assert key not in predictions
            predictions[key]=tuple(int(F(row[k])*100) for k in args)
    assert all(lo<=point<=hi for point,lo,hi in predictions.values())
    assert predictions["total"][0]==sum(row[0] for key,row in predictions.items() if key!="total")
    assert F(report["planned_cost"])*100==sum(a.cents for a in selection)
    n=len(selection)
    channel=Counter(a.channel for a in selection)
    assert report["channel_capacity_used"]=={k:channel[k] for k in ("email","push","post")}
    groups=Counter(a.region for a in selection)
    assert report["region_share"]=={k:{"numerator":groups[k],"denominator":n or 1} for k in model.region_keys}
    return tuple(selection),predictions


def execute(params):
    pack,seed,cfg,launcher,stage=params
    with TemporaryDirectory(prefix="b05-native-") as path:
        root=Path(path)
        job=prepare(pack,seed,cfg)
        world=World(job,seed)
        ref_input=root/"retailers"
        home=create(ref_input,world)
        exact=benchmark(job,world)
        settings=json.loads(cfg.read_text())
        data=Ledger(home,settings)
        model=Retailer(data)
        if stage=="tune":
            chosen,(total,rows)=model.plan()
            profit,cells=house_plan(job,world,chosen)
            standardized=[]
            for (point,_lo,_hi,se),y in [(total,profit),*((rows[k],y) for k,y in cells.items())]:
                if se:
                    standardized.append(abs(float(y)-point/100)/se)
            return {"pack":pack,"seed":seed,"standardized":standardized,"ratio":str(profit/exact)}
        results=root/"results"
        started=monotonic()
        cli=subprocess.run((str(launcher),str(ref_input),str(results)),capture_output=True,
                           env={**os.environ,"PYTHONHASHSEED":"831"},timeout=60)
        elapsed=monotonic()-started
        if cli.returncode or cli.stderr or cli.stdout:
            return {"pack":pack,"seed":seed,"reason":"launcher failure","stderr":cli.stderr.decode(),"exit":cli.returncode}
        chosen,outputs=published(results/job.name,model)
        profit,cells=house_plan(job,world,chosen)
        targets={"total":profit,**cells}
        assert targets.keys()==outputs.keys()
        get_width=lambda:independent_width(model,chosen,outputs)
        try:
            analytical=get_width()
        except ArithmeticError:
            return {"pack":pack,"seed":seed,"reason":"selected contrast unsupported","ratio":str(profit/exact)}
        ledger={}
        for key,point in outputs.items():
            y=targets[key]
            rendered=key if isinstance(key,str) else "/".join(key)
            ledger[rendered]={"point_cents":point[0],"lower_cents":point[1],"upper_cents":point[2],"truth":str(y),
                              "covered":point[1]<=y*100<=point[2]}
        ratio=profit/exact
        return {"pack":pack,"seed":seed,"reason":"profit below 98.5%" if ratio<F(985,1000) else None,
                "ratio":str(ratio),"oracle_lower":str(exact),"oracle_upper":str(exact),
                "forecasts":ledger,"analytic_width_cents":analytical,"launcher_seconds":elapsed}


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--config",required=True,type=Path)
    parser.add_argument("--receipt",required=True,type=Path)
    parser.add_argument("--launcher",type=Path)
    parser.add_argument("--stage",choices=("tune","qualify"),required=True)
    parser.add_argument("--per-pack",type=int)
    parser.add_argument("--seed-base",type=int)
    parser.add_argument("--require-first-wave",action="store_true")
    args=parser.parse_args()
    limit=args.per_pack or (8 if args.stage=="tune" else 25)
    rows=[]
    count=Counter()
    started=monotonic()
    seed_base=args.seed_base or (85000 if args.stage=="tune" else 205000)
    with ProcessPoolExecutor(max_workers=4) as pool:
        for batch in range(5):
            if batch and args.require_first_wave:
                break
            stride=limit if batch==0 else 2
            base=seed_base+batch*10000
            work=[(pack,base+8*k+i,args.config,args.launcher,args.stage)
                  for k in range(stride) for i,pack in enumerate(PACKS) if count[pack]<limit]
            for row in pool.map(execute,work,chunksize=1):
                size=count[row["pack"]]
                row["counted"]=not row.get("reason") and size<limit
                if row["counted"]:
                    count[row["pack"]]+=1
                elif not row.get("reason"):
                    row["reason"]="pack quota already filled"
                rows.append(row)
                if len(rows)%25==0:
                    print("Native cases",len(rows),dict(count),flush=True)
            if all(count[p]==limit for p in PACKS):
                break
    if args.stage=="tune":
        factors=[x for row in rows for x in row["standardized"]]
        empirical=float(np.quantile(factors,.9,method="higher"))
        report={"cases":rows,"seed_base":seed_base,"empirical_multiplier":empirical,
                "interval_multiplier":max(1.782287555649159,empirical)}
    else:
        chosen=[r for r in rows if r["counted"]]
        forecasts=[a for r in chosen for a in r["forecasts"].values()]
        n=len(forecasts)
        hits=sum(a["covered"] for a in forecasts)
        width=sum(a["upper_cents"]-a["lower_cents"] for a in forecasts)
        analytic=sum(a["analytic_width_cents"] for a in chosen)
        cover=F(hits,n or 1)
        gates={"profit_case_count":len(chosen)==8*limit,"interval_coverage":F(88,100)<=cover<=F(92,100),
               "width":width<=F(3,2)*analytic,"launcher_runtime":sum(r["launcher_seconds"] for r in chosen)<1200}
        report={"cases":rows,"seed_base":seed_base,"admitted_by_pack":dict(count),"gates":gates,"elapsed_seconds":monotonic()-started,
                "rejections":dict(Counter(r["reason"] for r in rows if not r["counted"])),
                "min_profit_ratio":str(min(F(r["ratio"]) for r in chosen)),"forecast_count":n,"forecast_hits":hits,
                "coverage":str(cover),"width_ratio":str(F(width,analytic)),"mean_width_cents":width/n,
                "launcher_seconds_total":sum(r["launcher_seconds"] for r in chosen)}
    args.receipt.write_text(json.dumps(report,sort_keys=True,indent=2)+"\n")
    print(json.dumps({k:v for k,v in report.items() if k!="cases"},indent=2),flush=True)
    if args.stage=="qualify" and limit==25 and not all(report["gates"].values()):
        raise SystemExit(1)


if __name__=="__main__":
    main()
