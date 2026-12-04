"""Run the statistical reference through the task's native file interface."""

import argparse
import csv
import json
import os
import sys
from collections import Counter
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory

from .ledger import CHANNELS, IDENTIFIER, KeyConflict, LayoutError, Ledger, ParseError
from .native import Retailer
from .scale import Counted, read_cohorts
from .validation import ORDER, stage

OUTPUTS=("plan.csv","forecast.json","cells.csv")


def money(cents):
    prefix="-" if cents<0 else ""
    return f"{prefix}{abs(cents)//100}.{abs(cents)%100:02d}"


def csv_file(path, header, rows):
    with path.open("w",encoding="utf-8",newline="") as dest:
        output=csv.writer(dest,lineterminator="\n")
        output.writerow(header)
        output.writerows(rows)


def output_files(dest, model, result):
    chosen,(whole,cells)=result
    selected={a.who:a for a in chosen}
    csv_file(dest/"plan.csv",("customer_id","offer_id","channel"),
             ((who,selected[who].offer,selected[who].channel) if who in selected else (who,"none","none")
              for who in sorted(model.targets)))
    csv_file(dest/"cells.csv",("region_id","offer_id","expected_profit","lower_90","upper_90"),
             ((*key,*(money(cents) for cents in values[:3])) for key,values in sorted(cells.items())))
    channels=Counter(a.channel for a in chosen)
    regions=Counter(a.region for a in chosen)
    shares={r:{"numerator":regions[r],"denominator":len(chosen) or 1} for r in model.region_keys}
    properties=("expected_profit","lower_90","upper_90","planned_cost")
    numbers=(*whole[:3],sum(a.cents for a in chosen))
    metadata=[f'"{key}":{money(value)}' for key,value in zip(properties,numbers,strict=True)]
    metadata.append('"channel_capacity_used":'+json.dumps({k:channels[k] for k in CHANNELS},
                                                           separators=(",",":")))
    metadata.append('"region_share":'+json.dumps(shares,separators=(",",":")))
    (dest/"forecast.json").write_text("{"+",".join(metadata)+"}\n",encoding="utf-8")


def root(value):
    path=Path(value)
    return (path.is_absolute() and (str(PurePosixPath(value))==value)
            and not value.startswith("//") and not value.endswith("/.")
            and ".." not in path.parts and not any(p.is_symlink() for p in (path,*path.parents)))


def erase(out, names):
    obstruction=False
    for name in names:
        d=out/name
        if d.is_symlink() or (d.exists() and not d.is_dir()):
            obstruction=True
            continue
        for filename in OUTPUTS:
            path=d/filename
            if path.is_dir() and not path.is_symlink():
                obstruction=True
            else:
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    obstruction=True
    return obstruction


def run(inputs, results, config):
    a,b=Path(inputs),Path(results)
    if (not root(inputs) or not root(results) or not a.is_dir() or
            a==b or a in b.parents or b in a.parents or (b.exists() and not b.is_dir()) or
            not b.parent.is_dir() or not os.access(a,os.R_OK|os.X_OK) or
            not os.access(b if b.exists() else b.parent,os.W_OK|os.X_OK)):
        return "E_ROOT"
    entries=tuple(sorted(a.iterdir()))
    names=tuple(p.name for p in entries if p.is_dir() and not p.is_symlink()
                and IDENTIFIER.fullmatch(p.name) and p.name!="none")
    possible=bool(entries)
    possible=possible and len(names)==len(entries)
    if not possible:
        return "E_PUBLISH" if erase(b,names) else "E_LAYOUT"
    diagnostics=set().union(*(stage(folder,config) for folder in entries))
    if diagnostics:
        return "E_PUBLISH" if erase(b,names) else min(diagnostics,key=ORDER.index)
    try:
        with TemporaryDirectory(dir=b if b.is_dir() else b.parent,prefix=".offerplan-") as staged:
            base=Path(staged)
            errors=[]
            for folder in entries:
                try:
                    counted = read_cohorts(folder,config)
                    data = Ledger(folder,config) if counted is None else counted[0]
                except (LayoutError, FileNotFoundError, IsADirectoryError):
                    errors.append("E_LAYOUT")
                    continue
                except (ParseError, csv.Error, json.JSONDecodeError, UnicodeError):
                    errors.append("E_PARSE")
                    continue
                except KeyConflict:
                    errors.append("E_KEY")
                    continue
                except KeyError:
                    errors.append("E_REFERENCE")
                    continue
                except ValueError:
                    errors.append("E_VALUE")
                    continue
                except (AssertionError, StopIteration):
                    errors.append("E_CONSISTENCY")
                    continue
                if errors:
                    continue
                dest=base/folder.name
                dest.mkdir()
                if counted is None:
                    model=Retailer(data)
                    output_files(dest,model,model.plan())
                else:
                    model=Counted(folder,*counted)
                    model.write(dest,model.plan())
            if errors:
                order=("E_LAYOUT","E_PARSE","E_VALUE","E_KEY","E_REFERENCE","E_CONSISTENCY")
                return "E_PUBLISH" if erase(b,names) else min(errors,key=order.index)
            for name in names:
                target=b/name
                if target.is_symlink() or (target.exists() and not target.is_dir()) or any(
                        (target/k).is_dir() and not (target/k).is_symlink() for k in OUTPUTS):
                    erase(b,names)
                    return "E_PUBLISH"
            b.mkdir(exist_ok=True)
            for name in names:
                (b/name).mkdir(exist_ok=True)
                for key in OUTPUTS:
                    (base/name/key).replace(b/name/key)
    except OSError:
        erase(b,names)
        return "E_PUBLISH"
    return None


def main():
    p=argparse.ArgumentParser()
    p.add_argument("inputs")
    p.add_argument("results")
    p.add_argument("--config",type=Path,default=Path("/app/docs/grading_config.json"))
    a=p.parse_args()
    code=run(a.inputs,a.results,json.loads(a.config.read_text()))
    if code is not None:
        print("OFPR",code,file=sys.stderr)
    return int(code is not None)


if __name__=="__main__":
    raise SystemExit(main())
