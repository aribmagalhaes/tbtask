"""Adversarial-format checks for the independent scorer."""

from fractions import Fraction as F
from pathlib import Path
from tempfile import TemporaryDirectory
import argparse
import json
import shutil

from production import read_roster
from scoring import Case,verdict


def replace(path,old,new):
    body=path.read_bytes()
    if old not in body:
        raise ValueError(old)
    path.write_bytes(body.replace(old,new,1))


def update(path,fn):
    body=path.read_text()
    path.write_text(fn(body))


def malformed(case,source):
    with TemporaryDirectory(prefix="ofpr-output-check-") as loc:
        p=Path(loc)
        dst=p/case.name
        results=[]
        good=case.measure(source)
        assert good["profit_pass"],good
        mutations=(
            ("wrong-plan-header",lambda d:replace(d/"plan.csv",b"customer_id",b"customer")),
            ("missing-row",lambda d:update(d/"plan.csv",lambda s:"".join(s.splitlines(keepends=True)[:-1]))),
            ("duplicate-row",lambda d:update(d/"plan.csv",lambda s:s+s.splitlines(keepends=True)[1])),
            ("wrong-row-order",lambda d:update(d/"plan.csv",lambda s:"".join([s.splitlines(keepends=True)[0],
                  *reversed(s.splitlines(keepends=True)[1:])]))),
            ("wrong-id",lambda d:update(d/"plan.csv",lambda s:s.split("\n",1)[0]+"\ninvalid,"+s.split("\n",1)[1].split(",",1)[1])),
            ("bad-channel",lambda d:update(d/"plan.csv",lambda s:s.split("\n",1)[0]+"\n"+
                 ",".join([*s.splitlines()[1].split(",")[:2],"carrier"])+ "\n"+"\n".join(s.splitlines()[2:])+"\n")),
            ("crlf",lambda d:replace(d/"plan.csv",b"\n",b"\r\n")),
            ("bom",lambda d:(d/"plan.csv").write_bytes(b"\xef\xbb\xbf"+(d/"plan.csv").read_bytes())),
            ("unexpected-cell",lambda d:update(d/"cells.csv",lambda s:s+"zz,zz,0.00,-1.00,1.00\n")),
            ("missing-cell",lambda d:update(d/"cells.csv",lambda s:s.split("\n",1)[0]+"\n")),
            ("quoted-forecast-number",lambda d:update(d/"forecast.json",lambda s:__import__("re").sub(
                r'"planned_cost":(-?[\d.]+)',r'"planned_cost":"\1"',s))),
            ("forecast-exponent",lambda d:update(d/"forecast.json",lambda s:__import__("re").sub(
                r'"planned_cost":(-?[\d.]+)',r'"planned_cost":\1e0',s))),
            ("negative-zero",lambda d:update(d/"forecast.json",lambda s:__import__("re").sub(
                r'"planned_cost":(-?[\d.]+)',r'"planned_cost":-0.00',s))),
            ("duplicate-forecast-key",lambda d:replace(d/"forecast.json",b"{",b'{"lower_90":0.00,')),
            ("nonfinite",lambda d:update(d/"forecast.json",lambda s:__import__("re").sub(
                r'"planned_cost":(-?[\d.]+)',r'"planned_cost":NaN',s))),
            ("inconsistent-cost",lambda d:update(d/"forecast.json",lambda s:__import__("re").sub(
                r'"planned_cost":(-?[\d.]+)',r'"planned_cost":99999.00',s))),
            ("noninteger-channel-count",lambda d:update(d/"forecast.json",lambda s:__import__("re").sub(
                r'"email":([0-9]+)',r'"email":\1.0',s))),
            ("reserved-file-symlink",lambda d:((d/"plan.csv").unlink(),
                 (d/"plan.csv").symlink_to(source/case.name/"plan.csv"))),
            ("reserved-file-directory",lambda d:((d/"plan.csv").unlink(),(d/"plan.csv").mkdir())),
        )
        for name,modify in mutations:
            shutil.copytree(source/case.name,dst)
            modify(dst)
            failed=case.measure(p)
            results.append({"test":name,"caught":not failed["profit_pass"],"reason":failed.get("reason")})
            shutil.rmtree(dst)
        dst.symlink_to(source/case.name,target_is_directory=True)
        results.append({"test":"retailer-result-symlink","caught":not case.measure(p)["profit_pass"]})
        return results


def main():
    p=argparse.ArgumentParser()
    for k in ("config","inputs","gold","roster","receipt"):
        p.add_argument("--"+k,type=Path,required=True)
    a=p.parse_args()
    target=next(s for s in read_roster(a.roster) if s["pack"]=="W")
    case=Case(target,a.config,a.inputs)
    measured=malformed(case,a.gold)
    a.receipt.write_text(json.dumps(measured,sort_keys=True,indent=2)+"\n")
    assert all(r["caught"] for r in measured)
    print(len(measured),"malformed output assertions passed")


if __name__=="__main__":
    main()
