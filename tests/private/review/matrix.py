"""Build gate proof with one protected scoring path for every planner."""

from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from fractions import Fraction as F
from pathlib import Path
from tempfile import TemporaryDirectory
import argparse
import json
import os
import shutil

from production import build,read_roster
from scale_world import Portfolio
from scoring import Case,attributable_packs,verdict
from isolate import sandbox
from wrong import CASH_EFFECTS,WRONG,Challenger,scale_opposite,write_choices


def one(args):
    spec,cfg,inputs,gold,legacy,knocks,prior=args
    if prior is not None:
        supplemented=dict(prior,knockouts={})
        for key,(path,logs) in knocks.items():
            if spec["pack"] not in logs:
                supplemented["knockouts"][key]=prior["reference"]
                continue
            if (path/prior["id"]).is_dir():
                case=Case(spec,cfg,inputs)
                supplemented["knockouts"][key]=case.measure(path)
            else:
                supplemented["knockouts"][key]={"retailer":prior["id"],"pack":prior["pack"],
                    "well_formed":False,"feasible":False,"profit_pass":False,"reason":"missing retailer output directory"}
        return supplemented
    case=Case(spec,cfg,inputs)
    initial=case.measure(gold)
    if not initial["profit_pass"]:
        raise ArithmeticError(initial)
    tested={}
    with TemporaryDirectory(prefix="ofpr-b07-challenger-") as temporary:
        root=Path(temporary)
        if case.scale:
            scale_opposite(case,root/case.name)
            marketing=case.measure(root)
            tested={k:marketing if k in ("redemption","redeeming_responders") else initial for k in WRONG}
        else:
            engine=Challenger(case)
            paths={}
            for k in WRONG:
                actions=engine.selected(k)
                key=(k if k in CASH_EFFECTS else "",tuple(sorted((d.customer,d.offer,d.channel) for d in actions)))
                if key not in paths:
                    write_choices(case,root/case.name,actions,effect=k,engine=engine)
                    paths[key]=case.measure(root)
                tested[k]=paths[key]
    altered={key:case.measure(path) if case.pack in logs else initial
             for key,(path,logs) in knocks.items()}
    return {"pack":case.pack,"id":case.name,"reference":initial,"wrong":tested,
            "legacy":case.measure(legacy/case.pack/"results"),"knockouts":altered}


def finite_legacy(roster,config,candidate,source,root):
    settings=json.loads(config.read_text())
    rows={}
    for pack in "VAHWCNKX":
        here=root/pack
        if (here/"invocation.json").is_file():
            rows[pack]=json.loads((here/"invocation.json").read_text())
            continue
        inputs=here/"inputs"
        inputs.mkdir(parents=True,exist_ok=True)
        (here/"results").mkdir(exist_ok=True)
        for spec in (x for x in roster if x["pack"]==pack):
            item=build(spec,config)
            name=item.name if isinstance(item,Portfolio) else item.job.name
            shutil.copytree(source/name,inputs/name,copy_function=os.link,dirs_exist_ok=True)
        outcome=sandbox("/app/offerplan/bin/offerplan",settings,candidate,inputs,here,timeout=240)
        clean={k:v.decode(errors="replace") if type(v) is bytes else v for k,v in outcome.items()}
        rows[pack]=clean
        (here/"invocation.json").write_text(json.dumps(clean,indent=2,sort_keys=True)+"\n")
        print("Legacy",pack,clean,flush=True)
    return rows


def assemble(result,settings,knock,legacy):
    gold=[r["reference"] for r in result]
    control=verdict(gold,settings)
    tests={}
    gate={}
    feasible=[]
    for key in WRONG:
        compared=[x["wrong"][key] for x in result]
        written=verdict(compared,settings)
        written["attributable_packs"]=attributable_packs(gold,compared,settings)
        written["feasible_underfloor"]=[r["retailer"] for r in compared if r["feasible"] and not r["profit_pass"]]
        feasible.extend((key,r["pack"],r["retailer"],r["profit_ratio"]) for r in compared if r["feasible"] and not r["profit_pass"])
        tests[key]=written
    knocks={}
    for key in knock:
        compared=[x["knockouts"][key] for x in result]
        knocks[key]={"aggregate":verdict(compared,settings),
                     "tested_packs":sorted(knock[key][1]),
                     "invocations":knock[key][1],
                     "attributable_packs":attributable_packs(gold,compared,settings)}
    legacy_bad=sorted(set(verdict([r["legacy"] for r in result],settings)["packs_with_invalid_or_underfloor_plan"])|
                      {p for p,record in legacy.items() if record["returncode"]!=0 or record["failure"]})
    catches={pack:sum(pack in r["attributable_packs"] for r in tests.values()) for pack in "VAHWCNKX"}
    gate={"reference":control["pass"],"legacy":len(legacy_bad)>=7 and len(legacy)==8,
          "wrong":len(tests)==20 and all(r["attributable_packs"] and not r["pass"] for r in tests.values()),
          "nonvisible_packs":all(catches[p]>=2 for p in "AHWCNKX"),
          "knockouts":bool(knocks) and all(len(r["attributable_packs"])>=2 for r in knocks.values())}
    return {"gates":gate,"reference":control,"legacy_failed_packs":legacy_bad,"legacy_invocations":legacy,
           "wrong":tests,"pack_catches":catches,"knockouts":knocks,"feasible_wrong":feasible,"retailers":result}


def main():
    parser=argparse.ArgumentParser()
    for k in ("roster","config","inputs","gold","legacy-root","candidate","receipt"):
        parser.add_argument(f"--{k}",type=Path,required=True)
    parser.add_argument("--workers",type=int,default=2)
    parser.add_argument("--knockouts",type=Path)
    parser.add_argument("--cached-paired-x",type=Path)
    parser.add_argument("--run-legacy",action="store_true")
    args=parser.parse_args()
    roster=read_roster(args.roster)
    if args.run_legacy:
        finite_legacy(roster,args.config,args.candidate,args.inputs,args.legacy_root)
        return
    knock={} if args.knockouts is None else {k.name:(k/"results",json.loads((k/"invocations.json").read_text()))
                                    for k in args.knockouts.iterdir() if k.is_dir()}
    settings=json.loads(args.config.read_text())
    cached=[]
    if args.cached_paired_x:
        cached=[r for r in json.loads(args.cached_paired_x.read_text())["retailers"] if r["pack"]=="X"]
        assert len(cached)==3
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        result=[]
        rows=((s,args.config,args.inputs,args.gold,args.legacy_root,knock,
               cached.pop(0) if cached and s["pack"]=="X" else None) for s in roster)
        for row in pool.map(one,rows,chunksize=1):
            result.append(row)
            print(row["pack"],row["id"],flush=True)
    legacy={p:json.loads((args.legacy_root/p/"invocation.json").read_text())
            for p in "VAHWCNKX" if (args.legacy_root/p/"invocation.json").exists()}
    final=assemble(result,settings,knock,legacy)
    args.receipt.write_text(json.dumps(final,indent=2,sort_keys=True)+"\n")
    print(json.dumps({k:v for k,v in final.items() if k not in ("retailers","feasible_wrong","legacy_invocations")},indent=2))


if __name__=="__main__":
    main()
