"""Independent plan validation and exact protected scoring."""

from collections import Counter
from fractions import Fraction as F
from itertools import zip_longest
from pathlib import Path
import csv
import json
import re
import stat

ASCII_FIELDS=re.compile(rb"[!-~]+\Z")

from production import build, benchmark, counted_reference, house_plan
from qualify_native import published
from scale_world import Portfolio, launch_id
from ofpr_reference.ledger import Ledger
from ofpr_reference.native import Retailer

MONEY=re.compile(r"(?:0|[1-9][0-9]*|-(?:[1-9][0-9]*|0))\.[0-9]{2}\Z")
PLAN=b"customer_id,offer_id,channel\n"
CELLS=b"region_id,offer_id,expected_profit,lower_90,upper_90\n"
FIELDS=("expected_profit","lower_90","upper_90")
OUTPUTS=("plan.csv","cells.csv","forecast.json")


class SubmissionError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise SubmissionError(message)


def row_lines(path,header,fields):
    with path.open("rb") as f:
        require(f.readline(1025)==header,"bad CSV header")
        while line:=f.readline(1025):
            require(len(line)<=1024 and line.endswith(b"\n"),"unterminated or oversized row")
            line=line[:-1]
            require(ASCII_FIELDS.fullmatch(line),"noncanonical CSV row")
            raw=line.decode("ascii").split(",")
            require(len(raw)==fields and all(raw),"wrong CSV row shape")
            if b'"' in line:
                identities=3 if fields==3 else 2
                for index,token in enumerate(raw):
                    if '"' not in token:
                        continue
                    require(index<identities and len(token)>2 and token[0]==token[-1]=='"'
                            and '"' not in token[1:-1],"improper quoting")
                    raw[index]=token[1:-1]
            yield raw


def cents(raw):
    require(isinstance(raw,str) and MONEY.fullmatch(raw) and raw!="-0.00","noncanonical monetary token")
    return int(F(raw)*100)


def unique_dict(pairs):
    result=dict(pairs)
    require(len(result)==len(pairs),"duplicate JSON member")
    return result


def reject_constant(_):
    raise SubmissionError("nonfinite JSON constant")


def bounded_output(path,maximum):
    st=path.lstat()
    require(stat.S_ISREG(st.st_mode) and st.st_size<=maximum,"unsafe or oversized result file")


def output(path,max_plan):
    require(path.is_dir() and not path.is_symlink(),"missing or unsafe retailer output directory")
    for name,max_size in (("plan.csv",max_plan),("cells.csv",100_000),("forecast.json",65536)):
        bounded_output(path/name,max_size)
    forecasts={}
    last=None
    for area,offer,p,low,high in row_lines(path/"cells.csv",CELLS,5):
        key=(area,offer)
        require(last is None or last<key,"cell order or duplicate cell")
        last=key
        forecasts[key]=tuple(map(cents,(p,low,high)))
    js=(path/"forecast.json").read_bytes()
    require(js.endswith(b"\n") and not js.startswith(b"\xef\xbb\xbf") and b"\r" not in js,"bad forecast encoding")
    parsed=json.loads(js.decode("utf-8"),parse_float=str,object_pairs_hook=unique_dict,
                      parse_constant=reject_constant)
    require(type(parsed) is dict and set(parsed)=={*FIELDS,"planned_cost","channel_capacity_used","region_share"},
            "forecast keys")
    # Distinguish quoted decimals from raw JSON numbers.
    raw=json.loads(js.decode("utf-8"),parse_float=F,object_pairs_hook=unique_dict,parse_constant=reject_constant)
    for key in (*FIELDS,"planned_cost"):
        require(type(raw[key]) is F,"monetary information must be a numeric JSON token")
    forecasts["total"]=tuple(cents(parsed[k]) for k in FIELDS)
    require(cents(parsed["planned_cost"])>=0,"negative planned cost")
    require(forecasts["total"][0]==sum(t[0] for k,t in forecasts.items() if k!="total"),"cell reconciliation")
    require(all(a<=p<=b for p,a,b in forecasts.values()),"interval ordering")
    return forecasts,cents(parsed["planned_cost"]),parsed


def exact_counts(report,channels,regions,required_regions):
    distribution=report["channel_capacity_used"]
    require(type(distribution) is dict and set(distribution)=={"email","push","post"}
        and all(type(v) is int for v in distribution.values()),"channel integer counts")
    require(distribution=={ch:channels[ch] for ch in ("email","push","post")},"inconsistent channel counts")
    share=report["region_share"]
    require(type(share) is dict and set(share)==set(required_regions),"region share roster")
    n=sum(channels.values())
    for key,row in share.items():
        require(type(row) is dict and set(row)=={"numerator","denominator"}
            and all(type(v) is int for v in row.values()),"region share types")
        require(row=={"numerator":regions[key],"denominator":n or 1},"inconsistent share")
    return n


def decode_scale(path,case):
    choices=Counter()
    joint=Counter()
    both=Counter()
    paired=case.paired
    widths=tuple(2*n for n in case.weights[::2]) if paired else case.weights
    group=0
    boundary=widths[0]
    mode=[]
    count=0
    for i,(who,offer,channel) in enumerate(row_lines(path,PLAN,3)):
        require(i<case.targets and who==launch_id(case,i),"missing, repeated or unordered customer")
        count+=1
        if i==boundary:
            group+=1
            boundary+=widths[group]
        role=i%2 if paired else 0
        if offer=="none":
            require(channel=="none","incomplete no-send pair")
        else:
            k=2*group+role if paired else group
            require((k,offer,channel) in case.desired,"ineligible choice")
            choices[k,offer,channel]+=1
            mode.append((role,offer,channel))
        if not paired or role==1:
            if mode:
                joint[group,tuple(mode)]+=1
                if len(mode)==2:
                    both[group,mode[0][1:],mode[1][1:]]+=1
            mode=[]
    require(count==case.targets,"plan row count")
    return choices,joint,both


class Case:
    def __init__(self,spec,cfg,inputs):
        self.item=build(spec,cfg)
        self.pack=spec["pack"]
        self.settings=json.loads(cfg.read_text())
        self.scale=isinstance(self.item,Portfolio)
        self.name=self.item.name if self.scale else self.item.job.name
        self.source=inputs/self.name
        if self.scale:
            self.lower,self.upper=self.item.certificate()
            self.model=counted_reference(self.source,self.item,self.settings)
            self.target_count=self.item.targets
        else:
            self.lower=self.upper=benchmark(self.item.job,self.item)
            self.model=Retailer(Ledger(self.source,self.settings))
            self.target_count=len(self.item.job.targets)
        t=self.settings["profit"]
        require(self.lower>0 and F(0)<=self.upper-self.lower<=F(*t["benchmark_gap_ceiling"])*self.lower,
                "invalid protected certificate")

    def measure(self, root):
        directory=root/self.name
        try:
            return self.validate(directory)
        except (OSError, ValueError, KeyError, TypeError, IndexError, AssertionError, StopIteration, RecursionError) as ex:
            return {"retailer":self.name,"pack":self.pack,"well_formed":False,"feasible":False,
                    "profit_pass":False,"reason":str(ex) or type(ex).__name__}

    def validate(self,path):
        forecasts,cost,report=output(path,200*self.target_count+1024)
        if self.scale:
            choices,joint,both=decode_scale(path/"plan.csv",self.item)
            value,truth,actual,channels,regions=self.item.evaluate(choices,both)
            config_regions=self.item.policy.regions
            role={p.tenure:k//(2 if self.item.paired else 1) for k,p in enumerate(self.item.people)}
            index={role[int(rows[0]["tenure_days"])]:key for key,(rows,_) in self.model.groups.items()}
            selected=Counter({(index[k],mode):n for (k,mode),n in joint.items()})
            total,cells,*_=self.model.predict(selected)
            baseline={"total":total,**cells}
        else:
            chosen=[]
            wanted=sorted(self.model.targets)
            for row,customer in zip_longest(row_lines(path/"plan.csv",PLAN,3),wanted):
                require(row is not None and row[0]==customer,"missing, repeated or unordered customer")
                _,offer,ch=row
                if offer=="none":
                    require(ch=="none","incomplete no-send pair")
                    continue
                selected=next((a for a in self.model.menu(self.model.targets[customer])
                               if (a.offer,a.channel)==(offer,ch)),None)
                require(selected is not None,"ineligible choice")
                chosen.append(selected)
            value,truth=house_plan(self.item.job,self.item,chosen)
            actual=sum(a.cents for a in chosen)
            channels=Counter(a.channel for a in chosen)
            regions=Counter(a.region for a in chosen)
            config_regions=self.item.policy.regions
            _,(total,cells)=self.model.predict(chosen)
            baseline={"total":total,**cells}
        sends=exact_counts(report,channels,regions,config_regions)
        require(cost==actual,"incorrect planned cost")
        require(sends or forecasts=={"total":(0,0,0)},"nonzero no-send forecast")
        expected={"total":value,**truth}
        require(forecasts.keys()==expected.keys()==baseline.keys(),"incorrect used cells")
        ratios=value/self.lower
        return {"retailer":self.name,"pack":self.pack,"well_formed":True,"feasible":True,
                "profit_pass":ratios>=F(*self.settings["profit"]["plan_floor"]),"profit":str(value),
                "bound_lower":str(self.lower),"bound_upper":str(self.upper),"profit_ratio":str(ratios),
                "hits":sum(lo<=expected[k]*100<=hi for k,(_,lo,hi) in forecasts.items()),
                "n":len(expected),"width":sum(hi-lo for _,lo,hi in forecasts.values()),
                "reference_width":sum(x[2]-x[1] for x in baseline.values()),"sends":sends}


def verdict(rows,cfg):
    contract=cfg["forecast"]
    failures=sorted({r["pack"] for r in rows if not r["profit_pass"]})
    n=sum(r.get("n",0) for r in rows)
    hits=sum(r.get("hits",0) for r in rows)
    width=sum(r.get("width",0) for r in rows)
    comparator=sum(r.get("reference_width",0) for r in rows)
    coverage=F(hits,n or 1)
    return {"pass":not failures and n>0 and F(*contract["coverage_floor"])<=coverage<=F(*contract["coverage_ceiling"])
            and width<=F(*contract["width_multiplier_ceiling"])*comparator,
            "packs_with_invalid_or_underfloor_plan":failures,"pooled_coverage":str(coverage),"hits":hits,"n":n,
            "width":width,"same_plan_reference_width":comparator,
            "coverage_pass":n>0 and F(*contract["coverage_floor"])<=coverage<=F(*contract["coverage_ceiling"]),
            "width_pass":width<=F(*contract["width_multiplier_ceiling"])*comparator}


def attributable_packs(control,treatment,cfg):
    """For interval-only failures replace just the tested pack in the complete suite."""
    injured=set(verdict(treatment,cfg)["packs_with_invalid_or_underfloor_plan"])
    for pack in {r["pack"] for r in control}:
        after=[new if old["pack"]==pack else old for old,new in zip(control,treatment,strict=True)]
        if not verdict(after,cfg)["pass"]:
            injured.add(pack)
    return sorted(injured)
