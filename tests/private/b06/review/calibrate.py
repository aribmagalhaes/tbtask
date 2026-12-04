"""Reproduce the interval multiplier frozen before the final qualification."""

from fractions import Fraction
from math import ceil
from pathlib import Path
import argparse
import json


def calibration(receipt,history):
    values=[]
    for name,multiplier in receipt["pilots"]:
        for r in json.loads((history/name).read_text())["retailers"]:
            if r["pack"] in receipt["excluded_packs"]:
                continue
            for f in r["forecasts"].values():
                measured=abs(100*Fraction(f["profit"])-f["point_cents"])
                width=max(f["point_cents"]-f["low_cents"],f["high_cents"]-f["point_cents"])
                values.append(multiplier*float(measured/width))
    values.sort()
    rank=ceil(Fraction(9,10)*(len(values)+1))
    return len(values),rank,values[rank-1]


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("receipt",type=Path)
    receipt_path=p.parse_args().receipt
    measured=json.loads(receipt_path.read_text())
    assert calibration(measured,receipt_path.parent/"history")==(measured["calibration_count"],measured["rank"],measured["multiplier"])
    print(measured["multiplier"])
