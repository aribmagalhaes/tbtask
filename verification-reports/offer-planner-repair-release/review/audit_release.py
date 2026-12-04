"""Check the exact prompt bytes, public boundary, and Harbor assembly."""

from hashlib import sha256
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo
import argparse
import json
import re
import tomllib


FOOTER=b"If /app is unavailable, attach your outputs in a zip file with a direct working independent downloadable link.\n"
BANNED=(r"inverse propensity",r"uplift model",r"causal forest",r"doubly robust",r"knapsack",r"lagrangian",
        r"branch.and.bound",r"bootstrap",r"shrinkage",r"worked examples?",r"sample plans?",
        r"golden",r"seed roster",r"module knockouts?",r"[0-9]+ (?:legacy )?(?:defects|bugs)")
UPSTREAM_DIGEST="be7125d8e307c9a5b5024198a2a24893ab5a9a8ece2cc69f765b93e6951cedfe"

STAGING_MARKER = b'The full valid invocation receives all hidden retailers at once.'
STAGING_RULE = b'For automated grading, `/app/offerplan` and `/app/offerplan/bin` must be real directories. The launcher at `/app/offerplan/bin/offerplan` must be a regular executable file. None of these three paths may be a symbolic link.\n\n'

def hash_bytes(data):
    return sha256(data).hexdigest()


def audit(root,b04,public):
    task=root/"task"
    prompt=(root/"OFPR-1_Final_Prompt.md").read_bytes()
    assert prompt==(task/"instruction.md").read_bytes() and prompt.endswith(FOOTER)
    ptext=prompt.decode("ascii")
    assert all(c in "\n\t" or " "<=c<="~" for c in ptext)
    count=len(re.findall(r"[^\s]+",ptext))-sum(line.startswith("```") for line in ptext.splitlines())-1
    assert 450<=count<=460,count
    assert not any(re.search(p,ptext,re.I) for p in BANNED)
    assert hash_bytes(b04.read_bytes())==UPSTREAM_DIGEST
    config=tomllib.loads((task/"task.toml").read_text())
    assert config["schema_version"]=="1.3" and config["artifacts"]==["/app/offerplan"]
    assert config["verifier"]["environment_mode"]=="separate"
    c=json.loads((task/"tests/public-docs/grading_config.json").read_text())
    assert c["limits"]==dict(agent_seconds=28800,graded_valid_invocation_seconds=3600,
                             grader_seconds=9000,cpu_cores=4,memory_bytes=8_000_000_000)
    assert config["agent"]["timeout_sec"]==c["limits"]["agent_seconds"]
    assert config["verifier"]["timeout_sec"]==c["limits"]["grader_seconds"]
    assert c["profit"]["plan_floor"]==[97,100] and c["retailers"]["hidden_count"]==24
    assert c["forecast"]["coverage_floor"]==[43,50] and c["forecast"]["coverage_ceiling"]==[47,50]
    assert c["forecast"]["width_multiplier_ceiling"]==[3,2]
    for mode in (config["environment"],config["verifier"]["environment"]):
        assert mode["cpus"]==4 and mode["memory_mb"]==8000 and mode["network_mode"]=="no-network"
    assert "COPY app/ /app/" in (task/"environment/Dockerfile").read_text()
    assert "COPY . /tests/" in (task/"tests/Dockerfile").read_text()
    assert "/logs/verifier" in (task/"tests/test.sh").read_text()
    fixed={}
    with ZipFile(b04) as original:
        items={i.filename for i in original.infolist() if not i.is_dir()}
        assert items=={f.relative_to(task/"environment").as_posix()
                       for f in (task/"environment/app").rglob("*") if f.is_file()}
        with ZipFile(public,"w",compression=ZIP_DEFLATED,compresslevel=9) as out:
            info=ZipInfo("instruction.md",(2026,11,29,0,0,0))
            info.create_system=3
            info.external_attr=0o100644<<16
            out.writestr(info,prompt,compress_type=ZIP_DEFLATED,compresslevel=9)
            for name in sorted(items):
                payload=original.read(name)
                if name == "app/docs/grading.md":
                    assert payload.count(STAGING_MARKER) == 1
                    payload = payload.replace(STAGING_MARKER, STAGING_RULE + STAGING_MARKER, 1)
                f=task/"environment"/name
                assert f.read_bytes()==payload
                if f.suffix==".md":
                    content=payload.decode("ascii")
                    assert not any(re.search(p,content,re.I) for p in BANNED)
                if name.startswith("app/docs/"):
                    assert (task/"tests/public-docs"/f.name).read_bytes()==payload
                out.writestr(original.getinfo(name),payload,compress_type=ZIP_DEFLATED,compresslevel=9)
                fixed[name]=hash_bytes(payload)
    with ZipFile(public) as verified:
        assert verified.testzip() is None
        assert verified.read("instruction.md")==prompt
        assert set(verified.namelist())==items|{"instruction.md"}
    assert 5_000_000<=public.stat().st_size<=10_000_000
    return dict(prompt_word_count=count,prompt_sha256=hash_bytes(prompt),published_prompt_copies_identical=True,
                public_file_count=len(items)+1,upstream_payload_count=len(items),public_scan_passed=True,
                public_zip_sha256=hash_bytes(public.read_bytes()),public_zip_bytes=public.stat().st_size,
                separate_verifier_config=True,protected_paths_in_public=False,
                explicit_formats=["plan.csv","forecast.json","cells.csv"])


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    for k in ("root","b04","public","receipt"):
        parser.add_argument("--"+k,type=Path,required=True)
    opt=parser.parse_args()
    report=audit(opt.root,opt.b04,opt.public)
    opt.receipt.write_text(json.dumps(report,indent=2,sort_keys=True)+"\n")
    print(json.dumps(report,indent=2,sort_keys=True))
