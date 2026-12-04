"""Splice a freshly scored Pack V into the byte-verified unchanged matrix."""

from collections import Counter
from pathlib import Path
import argparse
import json
import os
import shutil

from isolate import sandbox
from matrix import assemble,one
from production import build,read_roster
from grade import status


def transfer(source,dest,names):
    dest.mkdir()
    for name in names:
        shutil.copytree(source/name,dest/name,copy_function=os.link)


def main():
    p=argparse.ArgumentParser()
    for k in ("sources","stage","config","roster","upstream","previous-matrix","reference","legacy","output"):
        p.add_argument("--"+k,type=Path,required=True)
    a=p.parse_args()
    a.stage.mkdir()
    config=json.loads(a.config.read_text())
    roster=[r for r in read_roster(a.roster) if r["pack"]=="V"]
    names=[build(s,a.config).name for s in roster]
    data=a.stage/"data"
    transfer(a.sources,data,names)
    reference=a.stage/"oracle"
    work=a.stage/"legacy"/"V"
    recovered={}
    for candidate,location in ((a.reference,reference),(a.legacy,work)):
        (location/"results").mkdir(parents=True)
        rec=sandbox("/app/offerplan/bin/offerplan",config,candidate,data,location,timeout=160)
        recovered["reference" if candidate==a.reference else "legacy"]=status(rec)
    assert recovered["reference"]["returncode"]==0 and not recovered["reference"]["stderr"]
    previous=json.loads(a.previous_matrix.read_text())
    for case in names:
        for file in ("plan.csv","cells.csv","forecast.json"):
            frozen=a.upstream/"refwork/results"/case/file
            assert frozen.read_bytes()==(reference/"results"/case/file).read_bytes(),(case,file)
    restored={}
    for key,prior in previous["knockouts"].items():
        folder=a.upstream/"knockouts"/key
        invocations=prior["invocations"].copy()
        output=folder/"results"
        if "V" in prior["tested_packs"]:
            target=a.stage/key
            (target/"results").mkdir(parents=True)
            record=sandbox("/app/offerplan/bin/offerplan",config,folder/"candidate",data,target,timeout=100)
            invocations["V"]=status(record)
            output=target/"results"
        restored[key]=(output,invocations)
    new={}
    for spec in roster:
        row=one((spec,a.config,a.sources,reference/"results",a.stage/"legacy",restored,None))
        new[row["id"]]=row
    table=[new[r["id"]] if r["pack"]=="V" else r for r in previous["retailers"]]
    legacy=previous["legacy_invocations"].copy()
    legacy["V"]=recovered["legacy"]
    result=assemble(table,config,restored,legacy)
    result["pack_v_correction"]={"reference_output_bytes_identical":True,"new_launches":recovered,
                                  "case_ids":sorted(new)}
    assert all(result["gates"].values()),result["gates"]
    a.output.write_text(json.dumps(result,sort_keys=True,indent=2)+"\n")
    print(result["gates"],result["pack_catches"],len(result["feasible_wrong"]),flush=True)


if __name__=="__main__":
    main()
