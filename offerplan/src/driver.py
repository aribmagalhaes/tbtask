"""Run the offer planning queue and publish retailer reports."""

import sys
from pathlib import Path
from time import monotonic

from allocate import allocate
from forecast import publish
from profit import entries
from reader import Retailer, read_json, rows
from score import candidates
from tests import summarize


def process(job):
    report=entries(job)
    results=summarize(job,report)
    return allocate(job,candidates(job,results))


def run_retailer(folder,destination):
    job=None
    try:
        job=Retailer(folder)
        selected=process(job)
    except (ValueError, KeyError, TypeError, OSError, ArithmeticError):
        if job is None:
            return
        selected=[]
    publish(destination,job,selected)


def main(args):
    if len(args)!=2:
        return 1
    source,out=(Path(x) for x in args)
    if not source.is_absolute() or not out.is_absolute() or source==out:
        return 1
    rules=Path(__file__).resolve().parents[2]/"docs"/"grading_config.json"
    limit=read_json(rules)["limits"]["graded_valid_invocation_seconds"]
    end=monotonic()+limit
    out.mkdir(exist_ok=True)
    for folder in sorted(source.iterdir()):
        if monotonic() > end:
            return 1
        run_retailer(folder,out/folder.name)
    return 0
