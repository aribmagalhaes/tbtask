"""Independent contract witnesses for diagnostics, precedence, and cleanup."""

from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo
import argparse
import csv
import hashlib
import json
import os
import shutil
import sys

from isolate import sandbox

MANAGED=("plan.csv","forecast.json","cells.csv")
IN="/app/retailers"
OUT="/work/results"


def text(path):
    return path.read_text(encoding="utf-8-sig")


def table(path,mutate):
    with path.open(encoding="utf-8-sig",newline="") as f:
        reader=csv.DictReader(f)
        fields=reader.fieldnames
        rows=list(reader)
    updated=mutate(rows)
    with path.open("w",newline="") as f:
        writer=csv.DictWriter(f,fields,lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows if updated is None else updated)


def setrow(path,key,val,idx=0):
    table(path,lambda rows:rows[idx].__setitem__(key,val))


def data(path,mutate):
    value=json.loads(text(path))
    mutate(value)
    path.write_text(json.dumps(value,sort_keys=True)+"\n")


def append(path,line):
    path.write_text(text(path)+line)


def campaign(folder):
    return next(x for x in sorted((folder/"campaigns").iterdir()) if (x/"sends.csv").stat().st_size>110)


def clip(rows):
    return rows[1:]


def invalid_cases():
    def local(name):
        return lambda p:p/name
    def inside(name):
        return lambda p:campaign(p)/name
    def row(path,k,v):
        return lambda p:setrow(path(p),k,v)
    def j(path,k,v):
        return lambda p:data(path(p),lambda obj:obj.__setitem__(k,v))
    def dup(path):
        return lambda p:table(path(p),lambda seq:[*seq,dict(seq[0])])
    def rid(name):
        return local(name)
    def with_counts(root):
        src=campaign(root)
        for i in range(61):
            shutil.copytree(src,root/"campaigns"/f"additional{i:03}")
    def offer_count(root):
        def items(seq):
            return [dict(seq[0],offer_id=f"offer-{i}") for i in range(41)]
        table(root/"offers.csv",items)
    def regions(root):
        def extra(obj):
            value=next(iter(obj["regions"].values()))
            obj["regions"].update({f"extra{i}":value for i in range(7)})
        data(root/"retailer.json",extra)
    def empty_campaigns(root):
        for p in (root/"campaigns").iterdir():
            shutil.rmtree(p)
    def bad_bytes(root):
        p=root/"offers.csv"
        p.write_bytes(p.read_bytes()+b"\xff")
    def fixed_json_keys(root):
        data(root/"limits.json",lambda x:x.pop("push_days"))
    def conflict(root):
        def double(seq):
            first=seq[0].copy()
            first["batch_id"]="another"
            first["amount"]="5000"
            return [*seq,first]
        table(campaign(root)/"orders.csv",double)
    def aliases(root,cycle=True):
        file=root/"merges.csv"
        file.write_text("old_id,new_id\nalias1,alias2\n"+("alias2,alias1\n" if cycle else ""))
    def duplicate_offer_value(p):
        def mutate(seq):
            return [*seq,dict(seq[0],face_value="3.00")]
        table(p/"offers.csv",mutate)
    def missing_remit(root):
        file=root/"calendar.csv"
        table(file,lambda seq:[r for r in seq if r["kind"]!="season"])
    def no_probability_entry(root):
        def edit(obj):
            for k in obj["strata"]:
                for i,block in enumerate(obj["strata"][k]):
                    block["effective_from"]=f"2025-11-{20+i:02d}"
        data(campaign(root)/"design.json",edit)
    def bad_probability(root,ranges):
        def edit(obj):
            blocks=next(iter(obj["strata"].values()))
            k=obj["control_arm_id"]
            blocks[0]["probabilities"][k]=ranges
        data(campaign(root)/"design.json",edit)
    def order_obj(root):
        f=campaign(root)/"orders.csv"
        table(f,lambda rows:[dict(r,revision="1") if i==0 else r for i,r in enumerate(rows)])
    def broken_assign(root):
        f=campaign(root)/"assign.csv"
        setrow(f,"unit_id","not_its_house")
    def invalid_share_sum(root):
        setrow(root/"newlist.csv","category_shares",'{"a":0.6,"b":0.7}')
    def broken_holdout(root):
        table(campaign(root)/"sends.csv",clip)
    def put_alias_self(root):
        (root/"merges.csv").write_text("old_id,new_id\nx,x\n")
    def order_dates(root):
        f=campaign(root)/"orders.csv"
        setrow(f,"utc_offset_minutes","1400")
    def invalid_month(root):
        file=root/"calendar.csv"
        setrow(file,"date","2025-02-29")
    def set_p_track(root):
        data(campaign(root)/"design.json",
             lambda obj:obj.__setitem__("open_tracking_gaps",[["2024-12-26T00:00:00Z","2024-12-25T00:00:00Z"]]))
    def twice_treated(root):
        def copy(seq):
            return [*seq,dict(seq[0],send_id="another-send")]
        table(campaign(root)/"sends.csv",copy)
    def conflicting_send(root):
        file=campaign(root)/"sends.csv"
        with file.open(encoding="utf-8-sig",newline="") as fd:
            data=list(csv.DictReader(fd))
        item=dict(data[0],channel="post" if data[0]["channel"]!="post" else "email")
        with (root/"contacts.csv").open(encoding="utf-8-sig",newline="") as fd:
            seq=list(csv.DictReader(fd))
        table(root/"contacts.csv",lambda _: [*seq,item])
    def empty_assigns(root):
        table(campaign(root)/"assign.csv",lambda _:[])
    def no_rate(root):
        table(root/"calendar.csv",lambda seq:[r for r in seq if r["kind"]!="fx"])
    def unknown_store(root):
        setrow(campaign(root)/"orders.csv","store_id","unknown")
    def timestamp_after(root):
        setrow(campaign(root)/"opens.csv","opened_at_utc","2027-01-01T00:00:00Z")
    def order_void_with_value(root):
        setrow(campaign(root)/"orders.csv","action","void")
    def clock_formats(root):
        store=next(iter(json.loads(text(root/"retailer.json"))["stores"]))
        rows=campaign(root)/"orders.csv"
        with rows.open(encoding="utf-8-sig",newline="") as fd:
            position=next((i for i,r in enumerate(csv.DictReader(fd)) if r["store_id"]==store),0)
        setrow(rows,"local_time","2024-02-30T01:00:00",position)
    def booked_duplicate(root):
        first=list(csv.DictReader(text(root/"newlist.csv").splitlines()))[0]["customer_id"]
        file=root/"scheduled.csv"
        row=f"booking,{first},o001,email,2025-12-10T00:00:00Z\n"
        file.write_text("contact_id,customer_id,offer_id,channel,dispatch_at_utc\n"+row+row)
    def duplicate_suppression(root):
        first=list(csv.DictReader(text(root/"newlist.csv").splitlines()))[0]["customer_id"]
        file=root/"suppress.csv"
        file.write_text(f"customer_id,date\n{first},2025-12-09\n{first},2025-12-09\n")
    return (
        ("missing-retailer-file","E_LAYOUT",lambda p:(p/"offers.csv").unlink()),
        ("unexpected-entry","E_LAYOUT",lambda p:(p/"extra.txt").touch()),
        ("retailer-file-is-directory","E_LAYOUT",lambda p:((p/"merges.csv").unlink(),(p/"merges.csv").mkdir())),
        ("retailer-file-symlink","E_LAYOUT",lambda p:((p/"merges.csv").unlink(),(p/"merges.csv").symlink_to("offers.csv"))),
        ("campaign-file-missing","E_LAYOUT",lambda p:(campaign(p)/"returns.csv").unlink()),
        ("campaign-file-extra","E_LAYOUT",lambda p:(campaign(p)/"untitled.txt").touch()),
        ("campaign-file-symlink","E_LAYOUT",lambda p:((campaign(p)/"returns.csv").unlink(), (campaign(p)/"returns.csv").symlink_to("sends.csv"))),
        ("no-campaigns","E_LAYOUT",empty_campaigns),
        ("campaign-directory-file","E_LAYOUT",lambda p:(p/"campaigns"/"bad").touch()),
        ("invalid-utf8","E_PARSE",bad_bytes),
        ("unexpected-header","E_PARSE",lambda p:(p/"suppress.csv").write_text("customer_id,date,extra\n")),
        ("missing-header-field","E_PARSE",lambda p:(p/"suppress.csv").write_text("customer_id\n")),
        ("duplicate-header-field","E_PARSE",lambda p:(p/"suppress.csv").write_text("customer_id,customer_id\n")),
        ("repeated-header","E_PARSE",lambda p:append(p/"suppress.csv",text(p/"suppress.csv").splitlines()[0]+"\n")),
        ("unbalanced-csv-quote","E_PARSE",lambda p:append(p/"suppress.csv",'"broken,2025-12-10\n')),
        ("quote-in-bare-field","E_PARSE",lambda p:append(p/"suppress.csv",'a"bad,2025-12-10\n')),
        ("quoted-multiline","E_PARSE",lambda p:append(p/"suppress.csv",'"a\nb",2025-12-10\n')),
        ("blank-csv-record","E_PARSE",lambda p:append(p/"calendar.csv","\n")),
        ("bad-csv-width","E_PARSE",lambda p:append(p/"suppress.csv","entry,2025-12-10,extra\n")),
        ("duplicate-json-key","E_PARSE",lambda p:(p/"limits.json").write_text('{"budget_cents":1,"budget_cents":2}\n')),
        ("missing-json-key","E_PARSE",fixed_json_keys),
        ("extra-json-key","E_PARSE",j(rid("retailer.json"),"unexpected",0)),
        ("trailing-json-content","E_PARSE",lambda p:append(p/"retailer.json","{}\n")),
        ("nonfinite-json","E_PARSE",lambda p:(p/"limits.json").write_text('{"budget_cents":NaN}\n')),
        ("nested-fixed-json-keys","E_PARSE",lambda p:data(p/"retailer.json",lambda d:next(iter(d["regions"].values())).pop("postal_days"))),
        ("duplicate-csv-json-key","E_PARSE",row(rid("newlist.csv"),"category_shares",'{"a":0,"a":1,"b":0}')),
        ("invalid-csv-json","E_PARSE",row(rid("newlist.csv"),"category_shares",'{bad')),
        ("noncanonical-integer","E_VALUE",row(rid("newlist.csv"),"tenure_days","+10")),
        ("noncanonical-decimal","E_VALUE",row(rid("newlist.csv"),"spend","1e3")),
        ("required-empty","E_VALUE",row(rid("newlist.csv"),"household_id","")),
        ("invalid-identifier","E_VALUE",row(rid("newlist.csv"),"customer_id","id with space")),
        ("reserved-id","E_VALUE",row(rid("newlist.csv"),"household_id","none")),
        ("invalid-flag","E_VALUE",row(rid("newlist.csv"),"push_opt_in","true")),
        ("invalid-date","E_VALUE",invalid_month),
        ("invalid-utc-time","E_VALUE",row(inside("assign.csv"),"anchor_at_utc","2024-12-25T29:00:00Z")),
        ("wrong-local-offset","E_VALUE",order_dates),
        ("invalid-offer-kind","E_VALUE",row(rid("offers.csv"),"offer_type","promotion")),
        ("bad-offer-form","E_VALUE",row(rid("offers.csv"),"face_value","")),
        ("negative-capacity","E_VALUE",j(rid("limits.json"),"postal_capacity",-1)),
        ("boolean-integer-limit","E_VALUE",j(rid("limits.json"),"postal_capacity",True)),
        ("bad-fraction","E_VALUE",j(rid("limits.json"),"at_risk_max",[3,2])),
        ("assignment-zero-probability","E_VALUE",lambda p:bad_probability(p,[0,1])),
        ("assignment-odds-outside-bounds","E_VALUE",lambda p:bad_probability(p,[1,99])),
        ("oversize-campaign-catalog","E_VALUE",with_counts),
        ("oversize-offer-catalog","E_VALUE",offer_count),
        ("oversize-region-catalog","E_VALUE",regions),
        ("duplicate-offer-key","E_KEY",dup(rid("offers.csv"))),
        ("duplicate-newlist-key","E_KEY",dup(rid("newlist.csv"))),
        ("duplicate-historical-snapshot","E_KEY",dup(rid("customers.csv"))),
        ("duplicate-assignment-unit","E_KEY",dup(inside("assign.csv"))),
        ("duplicate-send-key","E_KEY",dup(inside("sends.csv"))),
        ("duplicate-order-export-key","E_KEY",dup(inside("orders.csv"))),
        ("disagreeing-order-repeats","E_KEY",conflict),
        ("merge-cycle","E_KEY",aliases),
        ("merge-self-edge","E_KEY",put_alias_self),
        ("unknown-offer-exclusion","E_REFERENCE",row(rid("offers.csv"),"excluded_offers","not_in_catalog")),
        ("unknown-customer-region","E_REFERENCE",row(rid("newlist.csv"),"mailing_region_id","missing")),
        ("missing-alias-terminal","E_REFERENCE",lambda p:aliases(p,False)),
        ("missing-assignment-snapshot","E_REFERENCE",row(inside("assign.csv"),"recipient_customer_id","missing")),
        ("missing-required-season","E_REFERENCE",missing_remit),
        ("no-effective-probability","E_REFERENCE",no_probability_entry),
        ("self-exclusion","E_CONSISTENCY",lambda p:table(p/"offers.csv",lambda r:r[0].__setitem__("excluded_offers",r[0]["offer_id"]))),
        ("assignment-wrong-household","E_CONSISTENCY",broken_assign),
        ("zero-matching-treatment-dispatches","E_CONSISTENCY",broken_holdout),
        ("nonconsecutive-revisions","E_CONSISTENCY",order_obj),
        ("impossible-shares","E_CONSISTENCY",invalid_share_sum),
        ("probability-sum","E_CONSISTENCY",lambda p:bad_probability(p,[1,4])),
        ("duplicate-booked-id","E_KEY",booked_duplicate),
        ("duplicate-suppression","E_KEY",duplicate_suppression),
        ("cross-export-dispatch-conflict","E_KEY",conflicting_send),
        ("unknown-store-in-order","E_REFERENCE",unknown_store),
        ("missing-exchange-month","E_REFERENCE",no_rate),
        ("twice-matched-treated-send","E_CONSISTENCY",twice_treated),
        ("empty-assignment-records","E_VALUE",empty_assigns),
        ("observed-through-violation","E_CONSISTENCY",timestamp_after),
        ("void-bearing-amount","E_VALUE",order_void_with_value),
        ("invalid-local-calendar-date","E_VALUE",clock_formats),
        ("tracking-gap-reversed","E_CONSISTENCY",set_p_track),
    )


def canary(work):
    marker=work/"canary.txt"
    marker.write_bytes(b"outside-retailer\n")
    unrelated=work/"results"/"different"
    unrelated.mkdir(parents=True,exist_ok=True)
    (unrelated/"plan.csv").write_bytes(b"unrelated retailer\n")
    for name in ("alpha","beta"):
        root=work/"results"/name
        root.mkdir(exist_ok=True)
        (root/"note.txt").write_bytes(b"preserve\n")
        for k in MANAGED:
            (root/k).write_bytes(b"stale\n")


def tree(path):
    states={}
    for p in path.rglob("*"):
        name=p.relative_to(path).as_posix()
        if p.is_symlink():
            states[name]=["link",os.readlink(p)]
        elif p.is_file():
            states[name]=["file",hashlib.sha256(p.read_bytes()).hexdigest()]
        elif p.is_dir():
            states[name]=["dir"]
    return states


def case_env(root,base):
    inputs=root/"inputs"
    inputs.mkdir()
    shutil.copytree(base,inputs/"alpha")
    shutil.copytree(base,inputs/"beta")
    work=root/"work"
    work.mkdir()
    canary(work)
    return inputs,work


def invoke(candidate,config,inputs,work,argv=(IN,OUT)):
    return sandbox("/app/offerplan/bin/offerplan",config,candidate,inputs,work,argv=tuple(argv))


def clean_ok(work,skip=()):
    for name in ("alpha","beta"):
        if name in skip:
            continue
        target=work/"results"/name
        if any((target/k).exists() or (target/k).is_symlink() for k in MANAGED):
            return False
        if (target/"note.txt").read_bytes()!=b"preserve\n":
            return False
    expected={"different","alpha","beta"}
    return ((work/"results"/"different"/"plan.csv").read_bytes()==b"unrelated retailer\n"
            and (work/"canary.txt").read_bytes()==b"outside-retailer\n"
            and {p.name for p in (work/"results").iterdir()}==expected)


def error_is(record,code):
    return (record["returncode"]==1 and record["stdout"]==b"" and record["stderr"]==f"OFPR {code}\n".encode()
            and record["failure"] is None)


def summarize(label,expect,record,other):
    return {"case":label,"expected":expect,"passed":bool(error_is(record,expect) and other),
            "exit":record["returncode"],"diagnostic":record["stderr"].decode(errors="replace")[:256],
            "clean_or_unchanged":bool(other)}


def rejection_suite(candidate,config,base,input_cache=None):
    rows=[]
    for name,expected,mutate in invalid_cases():
        with TemporaryDirectory(prefix="ofpr-invalid-") as directory:
            source,work=case_env(Path(directory),base)
            mutate(source/"beta")
            before=tree(source)
            result=invoke(candidate,config,source,work)
            rows.append(summarize(name,expected,result,tree(source)==before and clean_ok(work)))
    root_arguments=(
        ("missing-argument",(IN,)),("too-many-arguments",(IN,OUT,"extra")),("relative-input",("retailers",OUT)),
        ("relative-output",(IN,"results")),("identical-roots",(IN,IN)),("output-under-input",(IN,IN+"/alpha")),
        ("input-under-output",(IN,"/app")),("double-leading-slash",("//app/retailers",OUT)),
        ("double-interior-slash",(IN,"/work//results")),("dot-segment",(IN,"/work/./results")),
        ("dotdot-segment",(IN,"/work/no/../results")),("trailing-slash",(IN,OUT+"/")),
        ("missing-input",("/app/no-input",OUT)),("missing-immediate-parent",(IN,"/work/nonexistent/results")),
        ("output-is-file",(IN,"/work/canary.txt")),("output-path-symlink",(IN,"/work/link")),
        ("input-path-symlink",("/work/link",OUT)),("output-ancestor-symlink",(IN,"/work/link/results")),
    )
    for label,argv in root_arguments:
        with TemporaryDirectory() as directory:
            source,work=case_env(Path(directory),base)
            (work/"link").symlink_to(IN if label=="input-path-symlink" else "/work/results",target_is_directory=True)
            before=tree(work)
            result=invoke(candidate,config,source,work,argv=argv)
            rows.append(summarize(label,"E_ROOT",result,tree(work)==before))
    for label,mutate,expect in (
        ("layout-before-parse",lambda a,b:((a/"limits.json").write_text("{}"),(b/"offers.csv").unlink()),"E_LAYOUT"),
        ("parse-before-value",lambda a,b:((a/"limits.json").write_text("{}"),setrow(b/"newlist.csv","push_opt_in","9")),"E_PARSE"),
        ("value-before-key",lambda a,b:(setrow(a/"newlist.csv","tenure_days","-7"),
                                        table(b/"offers.csv",lambda r:[*r,r[0]])),"E_VALUE"),
        ("key-before-reference",lambda a,b:(table(a/"offers.csv",lambda r:[*r,r[0]]),
                                             setrow(b/"newlist.csv","mailing_region_id","missing")),"E_KEY"),
        ("reference-before-consistency",lambda a,b:(setrow(a/"newlist.csv","mailing_region_id","missing"),
                                                     setrow(campaign(b)/"assign.csv","unit_id","wrong")),"E_REFERENCE"),
        ("empty-root",lambda a,b:(shutil.rmtree(a),shutil.rmtree(b)),"E_LAYOUT"),
        ("unexpected-root-file",lambda a,b:(a.parent/"bad.csv").touch(),"E_LAYOUT"),
        ("invalid-root-retailer-name",lambda a,b:b.rename(b.parent/"@bad"),"E_LAYOUT"),
    ):
        with TemporaryDirectory() as directory:
            source,work=case_env(Path(directory),base)
            mutate(source/"alpha",source/"beta")
            roster={p.name for p in source.iterdir() if p.is_dir() and p.name in ("alpha","beta")}
            result=invoke(candidate,config,source,work)
            ok=clean_ok(work,skip={"alpha","beta"}-roster)
            for name in {"alpha","beta"}-roster:
                ok=ok and all((work/"results"/name/k).read_bytes()==b"stale\n" for k in MANAGED)
            rows.append(summarize(label,expect,result,ok))

    with TemporaryDirectory() as directory:
        source,work=case_env(Path(directory),base)
        input_before=tree(source)
        alpha=work/"results"/"alpha"
        p=alpha/"plan.csv"
        p.unlink()
        p.symlink_to("/work/canary.txt")
        initial=invoke(candidate,config,source,work)
        valid={k:v for k,v in tree(work).items() if k.startswith("results/")}
        ok=initial["returncode"]==0 and not initial["stdout"] and not initial["stderr"]
        ok=ok and not p.is_symlink() and (work/"canary.txt").read_bytes()==b"outside-retailer\n"
        rows.append({"case":"replace-reserved-file-symlink","passed":bool(ok)})
        saved=(source/"beta"/"limits.json").read_bytes()
        (source/"beta"/"limits.json").write_text("{}")
        invalid=invoke(candidate,config,source,work)
        rows.append(summarize("valid-invalid-valid-rejection","E_PARSE",invalid,clean_ok(work)))
        (source/"beta"/"limits.json").write_bytes(saved)
        final=invoke(candidate,config,source,work)
        rows.append({"case":"valid-invalid-valid-recovery","passed":bool(
            final["returncode"]==0 and not final["stdout"] and not final["stderr"] and input_before==tree(source)
            and valid=={k:v for k,v in tree(work).items() if k.startswith("results/")})})
        # Force a reserve-name directory and verify that other managed entries are removed.
        p.unlink()
        p.mkdir()
        (p/"retain").write_bytes(b"inside directory\n")
        bad=invoke(candidate,config,source,work)
        ok=(p/"retain").read_bytes()==b"inside directory\n" and all(not (alpha/k).exists() for k in MANAGED[1:])
        rows.append(summarize("reserved-file-directory-valid","E_PUBLISH",bad,ok and clean_ok(work,skip={"alpha"})))
        (source/"beta"/"limits.json").write_text("{}")
        bad=invoke(candidate,config,source,work)
        rows.append(summarize("publication-blocker-before-validation-result","E_PUBLISH",bad,clean_ok(work,skip={"alpha"})))
    with TemporaryDirectory() as directory:
        source,work=case_env(Path(directory),base)
        alpha=work/"results"/"alpha"
        shutil.rmtree(alpha)
        alpha.symlink_to("/work/results/different",target_is_directory=True)
        result=invoke(candidate,config,source,work)
        rows.append(summarize("retailer-output-directory-symlink","E_PUBLISH",result,
                              alpha.is_symlink() and clean_ok(work,skip={"alpha"})))
    with TemporaryDirectory() as directory:
        source,work=case_env(Path(directory),base)
        valid=invoke(candidate,config,source,work,argv=(IN,"/work/new"))
        fresh=work/"new"
        okay=valid["returncode"]==0 and not valid["stdout"] and not valid["stderr"]
        okay=okay and all((fresh/k/name).is_file() for k in ("alpha","beta") for name in MANAGED)
        rows.append({"case":"absent-result-root-success","passed":bool(okay)})
        (source/"beta"/"limits.json").write_text("{}")
        state=tree(work)
        invalid=invoke(candidate,config,source,work,argv=(IN,"/work/other"))
        rows.append(summarize("absent-result-root-on-rejection","E_PARSE",invalid,state==tree(work)))
    with TemporaryDirectory() as directory:
        source,work=case_env(Path(directory),base)
        protected=work/"results"/"alpha"
        protected.chmod(0o555)
        try:
            bad=invoke(candidate,config,source,work)
            preserved=(protected/"note.txt").read_bytes()==b"preserve\n"
            rows.append(summarize("os-publication-denied","E_PUBLISH",bad,
                                  preserved and clean_ok(work,skip={"alpha"})))
        finally:
            protected.chmod(0o755)
    if input_cache is not None:
        rows.append(customer_max(candidate,config,input_cache))
    return rows


def customer_max(candidate,config,input_cache):
    original=next(p for p in sorted(input_cache.iterdir()) if (p/"newlist.csv").stat().st_size>100_000_000)
    with TemporaryDirectory() as directory:
        root=Path(directory)
        data=root/"inputs"
        data.mkdir()
        copy=data/"oversize"
        shutil.copytree(original,copy)
        path=copy/"newlist.csv"
        with path.open(encoding="utf-8-sig",newline="") as f:
            reader=csv.DictReader(f)
            row=next(reader)
            fields=reader.fieldnames
        row["customer_id"]="zzextra"
        row["household_id"]="zzextra"
        with path.open("a",newline="") as f:
            csv.DictWriter(f,fields,lineterminator="\n").writerow(row)
        work=root/"work"
        (work/"results"/"oversize").mkdir(parents=True)
        for out in MANAGED:
            (work/"results"/"oversize"/out).touch()
        result=sandbox("/app/offerplan/bin/offerplan",config,candidate,data,work,argv=(IN,OUT))
        clean=not any((work/"results"/"oversize").iterdir())
        return summarize("canonical-customer-maximum","E_VALUE",result,clean)


def main():
    p=argparse.ArgumentParser()
    for key in ("candidate","config","base","receipt"):
        p.add_argument("--"+key,required=True,type=Path)
    args=p.parse_args()
    config=json.loads(args.config.read_text())
    result=rejection_suite(args.candidate,config,args.base)
    args.receipt.write_text(json.dumps(result,indent=2,sort_keys=True)+"\n")
    print("Passing",sum(r["passed"] for r in result),"of",len(result),flush=True)
    for r in result:
        if not r["passed"]:
            print(r,flush=True)


if __name__=="__main__":
    main()
