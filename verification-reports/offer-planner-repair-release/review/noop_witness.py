"""Independently score unchanged legacy on a frozen compact pack."""

from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory
import argparse
import json

from grade import status
from isolate import sandbox
from production import one,read_roster
from scoring import Case

p=argparse.ArgumentParser()
for k in ("candidate","config","roster","receipt"):
    p.add_argument("--"+k,type=Path,required=True)
a=p.parse_args()
cfg=json.loads(a.config.read_text())
specs=[s for s in read_roster(a.roster) if s["pack"]=="A"]
with TemporaryDirectory(prefix="ofpr-noop-witness-") as t:
    root=Path(t)
    inputs=root/"inputs"
    inputs.mkdir()
    for s in specs:
        one((s,a.config,inputs))
    work=root/"work"
    (work/"results").mkdir(parents=True)
    launch=sandbox(cfg["paths"]["executable"],cfg,a.candidate,inputs,work)
    assert launch["returncode"]==0 and not (launch["stdout"] or launch["stderr"] or launch["failure"]),launch
    results=[Case(s,a.config,inputs).measure(work/"results") for s in specs]
    assert all(r["feasible"] and not r["profit_pass"] for r in results)
    assert max(Fraction(r["profit_ratio"]) for r in results)<Fraction(97,100)
a.receipt.write_text(json.dumps(dict(pack="A",cases=results,invocation=status(launch)),indent=2,sort_keys=True)+"\n")
print([(r["retailer"],r["profit_ratio"]) for r in results],flush=True)
