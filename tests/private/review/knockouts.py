"""One-stage native reference ablations, scored as ordinary submissions."""

from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
import argparse
import json
import os
import shutil

from isolate import sandbox
from production import build,read_roster
from scale_world import Portfolio

REGISTRY={
    "cash_ledger":("native.py","observed = Series(ledger.profit_atoms())","observed = Series({})"),
    "counterfactual":("estimation.py","draws = fraction * (b_active - b_control) + (1 - fraction) * anchor",
                      "point += fraction * control\n    draws = fraction * b_active + (1 - fraction) * anchor"),
    "household_bundle":("native.py","supported=self.bundles.fit(actions[0].house,actions)","supported=None"),
    "global_allocation":("native.py","winner,_=select(tables,self.capacity,scores)",
                         "winner=tuple(max(range(len(row)),key=row.__getitem__) for row in scores)"),
    "interval_calibration":("native.py","interval_multiplier = ","interval_multiplier = 0 * "),
    "canonical_identity":("ledger.py","return self.alias.get(person, person)","return person"),
}


def knockout(params):
    tag,root,cfg,source,install,roster=params
    candidate=root/tag/"candidate"
    subprocess=__import__("subprocess")
    (candidate/"docs").mkdir(parents=True)
    shutil.copyfile(cfg,candidate/"docs/grading_config.json")
    subprocess.run([str(install),str(candidate)],check=True)
    dest=candidate/"offerplan/reference/ofpr_reference"
    file,search,replacement=REGISTRY[tag]
    modified=dest/file
    text=modified.read_text()
    assert text.count(search)==1
    modified.write_text(text.replace(search,replacement))
    if tag=="counterfactual":
        # The same baseline is subtracted during stratum centering and fit.
        file=dest/"bundles.py"
        original=file.read_text()
        marker="center = {k:total/weight for k,(total,weight) in totals.items()}"
        assert original.count(marker)==1
        file.write_text(original.replace(marker,"center = dict.fromkeys(totals,0.0)"))
    config=json.loads(cfg.read_text())
    logs={}
    aggregate=root/tag/"results"
    aggregate.mkdir()
    packs="HX" if tag=="canonical_identity" else "VAHWCNK"
    for pack in packs:
        work=root/tag/pack
        (work/"results").mkdir(parents=True)
        mounted=work/"inputs"
        mounted.mkdir()
        for s in roster:
            if s["pack"]!=pack:
                continue
            item=build(s,cfg)
            name=item.name if isinstance(item,Portfolio) else item.job.name
            shutil.copytree(source/name,mounted/name,copy_function=os.link)
        result=sandbox("/app/offerplan/bin/offerplan",config,candidate,mounted,work,timeout=240)
        logs[pack]={k:v.decode(errors="replace") if type(v) is bytes else v for k,v in result.items()}
        for path in (work/"results").iterdir():
            if path.is_dir() and not path.is_symlink():
                path.rename(aggregate/path.name)
        print(tag,pack,result["returncode"],result["failure"],flush=True)
    (root/tag/"invocations.json").write_text(json.dumps(logs,indent=2,sort_keys=True)+"\n")
    return tag


def main():
    p=argparse.ArgumentParser()
    for key in ("root","config","inputs","install","roster"):
        p.add_argument(f"--{key}",type=Path,required=True)
    p.add_argument("--one",choices=REGISTRY)
    a=p.parse_args()
    a.root.mkdir(exist_ok=True)
    roster=read_roster(a.roster)
    work=((t,a.root,a.config,a.inputs,a.install,roster) for t in ((a.one,) if a.one else REGISTRY))
    with ProcessPoolExecutor(max_workers=2) as executor:
        print(list(executor.map(knockout,work,chunksize=1)),flush=True)


if __name__=="__main__":
    main()
