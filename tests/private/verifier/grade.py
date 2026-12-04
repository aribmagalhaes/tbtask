"""Protected entry point. Candidate receives documented inputs; verifier retains truth."""

from concurrent.futures import ProcessPoolExecutor
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory,NamedTemporaryFile
import argparse
import json
import os
import shutil
import signal
from time import monotonic

from isolate import sandbox
from production import digest,generate,read_roster
from rejection_cases import rejection_suite
from scoring import Case,require,verdict
from native_world import prepare,World,create


def atomic(path,value):
    path.parent.mkdir(parents=True,exist_ok=True)
    with NamedTemporaryFile(dir=path.parent,mode="w",encoding="utf-8",delete=False) as stream:
        stage=Path(stream.name)
        stream.write(value)
        stream.flush()
        os.fsync(stream.fileno())
    try:
        os.replace(stage,path)
    finally:
        stage.unlink(missing_ok=True)


def status(record):
    return {k:v.decode(errors="replace") if type(v) is bytes else v for k,v in record.items()}


def readonly_candidate(candidate,docs,root):
    offerplan=candidate/"offerplan"
    executable=offerplan/"bin"/"offerplan"
    require(offerplan.is_dir() and not offerplan.is_symlink() and (offerplan/"bin").is_dir()
            and not (offerplan/"bin").is_symlink() and executable.is_file()
            and not executable.is_symlink() and os.access(executable,os.X_OK),"candidate executable missing")
    shutil.copytree(offerplan,root/"offerplan",symlinks=True)
    shutil.copytree(docs,root/"docs")


def score_work(row):
    spec,cfg,source,output=row
    return Case(spec,cfg,source).measure(output)


def interrupted(_signal,_frame):
    raise TimeoutError("verifier elapsed time ceiling")


@contextmanager
def phase(timing,key):
    start=monotonic()
    try:
        yield
    finally:
        timing[key]=monotonic()-start


def output_hashes(output,rows):
    managed=("plan.csv","cells.csv","forecast.json")
    hashes={}
    for row in rows:
        if not row["well_formed"]:
            continue
        name=row["retailer"]
        for leaf in managed:
            path=output/name/leaf
            with path.open("rb") as stream:
                h=sha256()
                for chunk in iter(lambda:stream.read(1024*1024),b""):
                    h.update(chunk)
            hashes[f"{name}/{leaf}"]=h.hexdigest()
    return hashes


def grade(candidate,docs,roster_path,hashes,input_cache=None):
    config=docs/"grading_config.json"
    cfg=json.loads(config.read_text())
    specs=read_roster(roster_path)
    expected=json.loads(hashes.read_text())
    cpus=len(os.sched_getaffinity(0))
    workers=min(cpus,cfg["limits"]["cpu_cores"])
    scoring_workers=min(2,workers)
    timing={}
    trace={"timing":timing,"generation_workers":0 if input_cache else workers,
           "scoring_worker_limit":scoring_workers,
           "input_manifest_sha256":sha256(hashes.read_bytes()).hexdigest()}
    signal.signal(signal.SIGALRM,interrupted)
    signal.alarm(cfg["limits"]["grader_seconds"])
    private=TemporaryDirectory(prefix="ofpr-grade-")
    try:
        root=Path(private.name)
        isolated=root/"candidate"
        with phase(timing,"candidate_staging_seconds"):
            readonly_candidate(candidate,docs,isolated)
            work=root/"work"
            (work/"results").mkdir(parents=True)
        source=input_cache if input_cache is not None else root/"input"
        with phase(timing,"generation_seconds"):
            if input_cache is None:
                generate(specs,config,source,workers=workers)
        with phase(timing,"input_validation_seconds"):
            require(digest(source)==expected,"protected generation hash mismatch")
        launch=sandbox(cfg["paths"]["executable"],cfg,isolated,source,work)
        clean=status(launch)
        trace["invocation"]=clean
        timing["launch_seconds"]=launch["namespace_start_seconds"]
        timing["candidate_execution_seconds"]=launch["post_namespace_execution_seconds"]
        if launch["returncode"] or launch["stdout"] or launch["stderr"] or launch["failure"]:
            return dict(trace,**{"pass":False,"reason":"candidate execution failed"})
        output=work/"results"
        with phase(timing,"scoring_seconds"):
            if not {k.split("/")[0] for k in expected}<={p.name for p in output.iterdir()}:
                return dict(trace,**{"pass":False,"reason":"result roster mismatch"})
            with ProcessPoolExecutor(max_workers=scoring_workers) as pool:
                scored=list(pool.map(score_work,((s,config,source,output) for s in specs)))
            trace.update(verdict(scored,cfg))
            trace["per_retailer"]=scored
            trace["output_hashes"]=output_hashes(output,scored)
        with phase(timing,"input_integrity_recheck_seconds"):
            require(digest(source)==expected,"input integrity failure")
        if trace["pass"]:
            with phase(timing,"determinism_recheck_seconds"):
                # instruction.md: "Repeated invocations on the same inputs must
                # produce identical output bytes." rejection_cases.py's
                # valid-invalid-valid fixture only exercises this on a small
                # synthetic world, never the real scored roster, so it would
                # miss nondeterminism in the NumPy-heavy scale.py path on a
                # large retailer. Re-run the same valid invocation once more
                # against the already-validated inputs (read-only; unchanged
                # by the first run) and diff the managed output files, byte
                # by byte, against the first run's hashes. A missing file on
                # the repeat run (output_hashes() raises FileNotFoundError
                # against the first run's well_formed set) is itself a form
                # of nondeterminism, not a crash: it gets the same clear
                # reason as a hash mismatch instead of an opaque traceback.
                repeat_work=root/"work-repeat"
                (repeat_work/"results").mkdir(parents=True)
                again=status(sandbox(cfg["paths"]["executable"],cfg,isolated,source,repeat_work))
                if again["returncode"] or again["stdout"] or again["stderr"] or again["failure"]:
                    trace["pass"]=False
                    trace["reason"]="candidate execution failed on determinism re-check"
                else:
                    try:
                        repeat_hashes=output_hashes(repeat_work/"results",scored)
                    except FileNotFoundError:
                        trace["determinism_recheck_match"]=False
                    else:
                        trace["determinism_recheck_match"]=repeat_hashes==trace["output_hashes"]
                    if not trace["determinism_recheck_match"]:
                        trace["pass"]=False
                        trace["reason"]="nondeterministic output across repeated invocations"
        if trace["pass"]:
            with phase(timing,"rejection_and_recovery_seconds"):
                base=create(root/"validation",World(prepare("W",407203,config),407203),replicas=40)
                rows=rejection_suite(isolated,cfg,base,input_cache=source)
                trace["rejection_witnesses"]=rows
                trace["pass"]=all(r["passed"] for r in rows)
        return trace
    finally:
        try:
            with phase(timing,"cleanup_seconds"):
                private.cleanup()
        finally:
            signal.alarm(0)


def main():
    p=argparse.ArgumentParser()
    for key in ("candidate","docs","roster","hashes","reward"):
        p.add_argument("--"+key,type=Path,required=True)
    p.add_argument("--input-cache",type=Path)
    p.add_argument("--private-receipt",type=Path)
    a=p.parse_args()
    start=monotonic()
    atomic(a.reward,"0.0\n")
    try:
        result=grade(a.candidate.resolve(),a.docs.resolve(),a.roster.resolve(),a.hashes.resolve(),
                     None if a.input_cache is None else a.input_cache.resolve())
    except Exception as error:
        result={"pass":False,"reason":f"{type(error).__name__}: {error}"}
    result["verifier_elapsed_seconds"]=monotonic()-start
    if a.private_receipt is not None:
        atomic(a.private_receipt,json.dumps(result,sort_keys=True,indent=2)+"\n")
    atomic(a.reward,"1.0\n" if result["pass"] else "0.0\n")


if __name__=="__main__":
    main()
