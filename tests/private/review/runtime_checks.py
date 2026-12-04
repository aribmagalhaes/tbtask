"""Exercise read boundaries, offline launch, timeout, tree memory and reward replacement."""

from pathlib import Path
from tempfile import TemporaryDirectory
import argparse
import json
import os
import subprocess
import sys

from grade import atomic,status
from isolate import sandbox

MAIN="/app/offerplan/bin/offerplan"


def script(root,body):
    executable=root/"candidate/offerplan/bin/offerplan"
    executable.write_text("#!/usr/bin/env python3\n"+body)
    executable.chmod(0o755)


def candidates(config):
    with TemporaryDirectory(prefix="ofpr-boundary-") as t:
        p=Path(t)
        (p/"candidate/offerplan/bin").mkdir(parents=True)
        (p/"candidate/docs").mkdir()
        (p/"inputs").mkdir()
        (p/"work/results").mkdir(parents=True)
        (p/"inputs/input").write_text("visible")
        (p/"private-secret").write_text("protected")
        call=lambda **k:sandbox(MAIN,config,p/"candidate",p/"inputs",p/"work",**k)
        script(p,f'''
import errno,os,socket
from pathlib import Path
assert Path("/app/retailers/input").read_text()=="visible"
assert not Path({str(p/"private-secret")!r}).exists()
assert not Path("/logs/verifier/reward.txt").exists()
assert len(os.sched_getaffinity(0))<={config["limits"]["cpu_cores"]}
for name in ("/app/retailers/input","/app/offerplan/bin/offerplan"):
    try:
        Path(name).write_text("overwritten")
    except OSError as e:
        assert e.errno in (errno.EROFS,errno.EACCES)
    else:
        raise RuntimeError("protected mount was writable")
try:
    socket.socket()
except OSError as e:
    assert e.errno==errno.EPERM
else:
    raise RuntimeError("network capability available")
Path("/app/results/probe").write_text("allowed")
''')
        isolated=call(timeout=5)
        assert isolated["returncode"]==0 and not isolated["stderr"],isolated
        assert (p/"inputs/input").read_text()=="visible" and (p/"work/results/probe").read_text()=="allowed"

        script(p,"from time import sleep\nsleep(20)\n")
        timeout=call(timeout=.25)
        assert timeout["failure"]=="timeout" and timeout["elapsed_seconds"]<2,timeout

        script(p,'''
import subprocess,sys
from time import sleep
workers=[subprocess.Popen([sys.executable,"-c","from time import sleep; x=bytearray(55_000_000); sleep(10)"]) for _ in range(2)]
for p in workers:
    p.wait()
''')
        memory=call(timeout=5,memory=115_000_000)
        assert memory["failure"]=="memory" and memory["sampled_tree_rss_bytes"]>115_000_000,memory
        stage=p/"reward"
        unrelated=p/"protected"
        unrelated.write_text("unrelated")
        stage.symlink_to(unrelated)
        atomic(stage,"0\n")
        assert stage.read_text()=="0\n" and not stage.is_symlink() and unrelated.read_text()=="unrelated"
        atomic(stage,"1\n")
        assert stage.read_text()=="1\n"
        return {"isolated_boundary":status(isolated),"timeout":status(timeout),
                "tree_memory":status(memory),"atomic_reward":True}


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("config",type=Path);p.add_argument("receipt",type=Path)
    args=p.parse_args()
    result=candidates(json.loads(args.config.read_text()))
    args.receipt.write_text(json.dumps(result,sort_keys=True,indent=2)+"\n")
    print(json.dumps(result,indent=2))
