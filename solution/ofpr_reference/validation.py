"""Deterministic syntax, scalar, key and relationship checks before planning."""

from collections import Counter
from datetime import date,datetime
from fractions import Fraction
from pathlib import Path
import csv
import json
import os
import re
import stat
from zoneinfo import ZoneInfo,ZoneInfoNotFoundError

from .ledger import (CAMPAIGN_FILES,RETAILER_FILES,CSV_FIELDS,IDENTIFIER,LayoutError,ParseError,
                     KeyConflict,merge_map,timestamp,wall_time)

ORDER=("E_LAYOUT","E_PARSE","E_VALUE","E_KEY","E_REFERENCE","E_CONSISTENCY")
LINE=re.compile(r'(?:[^"\r\n,]*|"(?:[^"\r\n]|"")*")(?:,(?:[^"\r\n,]*|"(?:[^"\r\n]|"")*"))*\Z')
UINT=re.compile(r"[0-9]+\Z")
SIGNED=re.compile(r"-?[0-9]+\Z")
DEC=re.compile(r"[0-9]+(?:\.[0-9]+)?\Z")
GROUP=re.compile(r"[0-9]{1,3}(?:,[0-9]{3})+(?:\.[0-9]+)?\Z")
UTC_COLS={"assigned_at_utc","anchor_at_utc","dispatch_at_utc","opened_at_utc","redeemed_at_utc",
          "changed_at_utc","returned_at_utc"}
DATE_COLS={"snapshot_date","date"}
BOOLEAN={"email_opt_in","push_opt_in","post_opt_in","at_risk","abuse"}
INTS={"revision","reserve_cents","min_tenure_days","tenure_days","recency_days","frequency","points"}
DECIMALS={"spend","face_value","rate","cap","liability_per_point","breakage"}
OPTIONAL={"tenure_days","recency_days","frequency","spend","category_shares","face_value","rate","cap","points",
          "liability_per_point","breakage","excluded_categories","excluded_offers","campaign_id","offer_id","amount"}
ENUMS={"channel":{"email","push","post"},"action":{"sale","edit","void"},
       "code_kind":{"marketing","staff","leaked"},"offer_type":{"coupon","points_boost","free_shipping"},
       "kind":{"launch","season","margin","fx"}}
JSON_SCHEMAS={
    "retailer.json":{"format_version","home_currency","category_ids","observed_through_utc","regions","stores"},
    "limits.json":{"budget_cents","postal_capacity","push_daily_capacity","push_days","contact_period_days",
                   "contact_cap","region_min","at_risk_max"},
    "design.json":{"unit","snapshot_date","control_arm_id","arms","strata","open_tracking_gaps"},
}
FIELDS={
    "regions":{"timezone","currency","postal_days","send_cost"},
    "stores":{"region_id","timezone","date_format","grouped_amounts","shipping_threshold","shipping_charge"},
    "arms":{"offer_id","channel"},
}
KEYS={"offers.csv":("offer_id",),"calendar.csv":("kind","date","key"),"merges.csv":("old_id",),
      "scheduled.csv":("contact_id",),"suppress.csv":("customer_id","date"),"assign.csv":("unit_id",),
      "orders.csv":("store_id","order_id","line_id","revision","batch_id"),
      "returns.csv":("store_id","order_id","line_id"),"opens.csv":("open_id",),
      "contacts.csv":("send_id",),"sends.csv":("send_id",),"redemptions.csv":("redemption_id",)}


def pairs(values):
    out=dict(values)
    if len(out)!=len(values):
        raise ParseError("duplicate JSON key")
    return out


def forbidden_constant(_):
    raise ParseError("nonfinite JSON")


def object_text(text):
    return json.loads(text,object_pairs_hook=pairs,parse_float=Fraction,parse_constant=forbidden_constant)


def require_shape(obj,keys):
    if type(obj) is not dict or set(obj)!=keys:
        raise ParseError("fixed keys")


def records(path):
    with path.open("r",encoding="utf-8-sig",newline="") as f:
        header=f.readline()
        if not header:
            raise ParseError("empty CSV")
        expected=set(CSV_FIELDS[path.name].split())
        names=next(csv.reader([header],strict=True))
        if len(names)!=len(expected) or set(names)!=expected:
            raise ParseError("invalid columns")
        def lines():
            for line in f:
                data=line.removesuffix("\n").removesuffix("\r") if line.endswith("\r\n") else line.removesuffix("\n")
                if not data or not LINE.fullmatch(data):
                    raise ParseError("CSV quoting")
                yield data
        for values in csv.reader(lines(),strict=True):
            if len(values)!=len(names) or values==names:
                raise ParseError("record shape")
            yield dict(zip(names,values,strict=True))


def valid_id(s):
    return type(s) is str and s!="none" and IDENTIFIER.fullmatch(s) is not None


def iso(s):
    if type(s) is not str or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}",s):
        raise ValueError("ISO date")
    return date.fromisoformat(s)


def is_fraction(obj):
    return type(obj) is list and len(obj)==2 and all(type(x) is int for x in obj) and 0<=obj[0]<=obj[1] and obj[1]>0


def date_field(text):
    if re.fullmatch(r"[0-9]{2}/[0-9]{2}/[0-9]{4}T[0-9]{2}:[0-9]{2}:[0-9]{2}",text):
        datetime.strptime(text,"%d/%m/%YT%H:%M:%S")
    elif re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}",text):
        datetime.fromisoformat(text)
    else:
        raise ValueError("local timestamp")


def scalar(row,filename):
    for key,v in row.items():
        if key in OPTIONAL and not v:
            if key=="offer_id" and filename=="offers.csv":
                raise ValueError("without offer identifier")
            continue
        if key in UTC_COLS:
            timestamp(v)
        elif key in DATE_COLS:
            iso(v)
        elif key=="local_time":
            date_field(v)
        elif key=="utc_offset_minutes" and (not SIGNED.fullmatch(v) or not -1440<int(v)<1440):
            raise ValueError("invalid offset")
        elif key in ENUMS and v not in ENUMS[key]:
            raise ValueError("enumeration")
        elif key in BOOLEAN and v not in ("0","1"):
            raise ValueError("boolean")
        elif key in INTS and not UINT.fullmatch(v):
            raise ValueError("integer")
        elif key in DECIMALS and not DEC.fullmatch(v):
            raise ValueError("decimal")
        elif key in ("rate","breakage") and Fraction(v)>1:
            raise ValueError("probability")
        elif key=="amount" and not (DEC.fullmatch(v) or GROUP.fullmatch(v)):
            raise ValueError("order amount")
        elif key=="category_shares":
            obj=object_text(v)
            if type(obj) is not dict:
                raise ParseError("shares must be a JSON object")
            if any(not valid_id(k) or type(x) not in (int,Fraction) or x<0 for k,x in obj.items()):
                raise ValueError("invalid category component")
        elif key.endswith("_id") or key in ("code","old_id","new_id"):
            if not valid_id(v):
                raise ValueError("identifier")
        elif key in ("excluded_categories","excluded_offers"):
            items=v.split("|")
            if len(set(items))!=len(items) or not all(map(valid_id,items)):
                raise ValueError("identifier list")


def json_parts(path,errors,config):
    data=object_text(path.read_text(encoding="utf-8-sig"))
    require_shape(data,JSON_SCHEMAS[path.name])
    for spec,keys in FIELDS.items():
        if spec not in data:
            continue
        if type(data[spec]) is not dict:
            errors.add("E_VALUE")
            continue
        for row in data[spec].values():
            require_shape(row,keys)
    if path.name=="retailer.json":
        if type(data["format_version"]) is not int or data["format_version"]!=config["contract_version"]:
            errors.add("E_VALUE")
        if type(data["home_currency"]) is not str or not re.fullmatch("[A-Z]{3}",data["home_currency"]):
            errors.add("E_VALUE")
        cats=data["category_ids"]
        if type(cats) is not list or not cats or not all(map(valid_id,cats)) or len(set(cats))!=len(cats):
            errors.add("E_VALUE")
        timestamp(data["observed_through_utc"])
        for rid,r in data["regions"].items():
            require_shape(r["send_cost"],{"email","push","post"})
            if (not valid_id(rid) or not re.fullmatch("[A-Z]{3}",r["currency"]) or type(r["postal_days"]) is not int
                or not 3<=r["postal_days"]<=5 or any(type(x) not in (int,Fraction) or x<0 for x in r["send_cost"].values())):
                errors.add("E_VALUE")
            ZoneInfo(r["timezone"])
        for sid,r in data["stores"].items():
            ZoneInfo(r["timezone"])
            if (not valid_id(sid) or r["date_format"] not in ("iso","day_first") or type(r["grouped_amounts"]) is not bool
                or any(type(r[k]) not in (int,Fraction) or r[k]<0 for k in ("shipping_threshold","shipping_charge"))):
                errors.add("E_VALUE")
            if r["region_id"] not in data["regions"]:
                errors.add("E_REFERENCE")
        if not data["regions"] or len(data["regions"])>config["retailers"]["maximum_regions"] or not data["stores"]:
            errors.add("E_VALUE")
    elif path.name=="limits.json":
        for k in ("budget_cents","postal_capacity","push_daily_capacity","push_days","contact_period_days","contact_cap"):
            if type(data[k]) is not int or data[k]<int(k in ("push_days","contact_period_days")):
                errors.add("E_VALUE")
        if not is_fraction(data["at_risk_max"]) or type(data["region_min"]) is not dict or not all(
            map(is_fraction,data["region_min"].values())):
            errors.add("E_VALUE")
    else:
        iso(data["snapshot_date"])
        if data["unit"] not in ("customer","household") or not valid_id(data["control_arm_id"]):
            errors.add("E_VALUE")
        control=data["control_arm_id"]
        arms=data["arms"]
        if control not in arms:
            errors.add("E_REFERENCE")
        if len(arms)<2 or type(data["strata"]) is not dict or not data["strata"]:
            errors.add("E_VALUE")
        for key,obj in arms.items():
            if not valid_id(key):
                errors.add("E_VALUE")
            if key==control:
                if obj!={"offer_id":None,"channel":None}:
                    errors.add("E_CONSISTENCY")
            elif not valid_id(obj["offer_id"]) or obj["channel"] not in ("post","push","email"):
                errors.add("E_VALUE")
        for _,blocks in data["strata"].items():
            if type(blocks) is not list or not blocks:
                errors.add("E_VALUE")
                continue
            prior=None
            for row in blocks:
                require_shape(row,{"effective_from","probabilities"})
                when=iso(row["effective_from"])
                if prior is not None and when<=prior:
                    errors.add("E_CONSISTENCY")
                prior=when
                q=row["probabilities"]
                if type(q) is not dict or set(q)!=set(arms):
                    errors.add("E_REFERENCE")
                    continue
                if any(not is_fraction(x) or x[0]==0 for x in q.values()):
                    errors.add("E_VALUE")
                    continue
                if sum(Fraction(*x) for x in q.values())!=1:
                    errors.add("E_CONSISTENCY")
                if control in q and not Fraction(1,50)<=Fraction(*q[control])<=Fraction(1,2):
                    errors.add("E_VALUE")
        gaps=data["open_tracking_gaps"]
        if type(gaps) is not list:
            errors.add("E_VALUE")
        else:
            times=[]
            for pair in gaps:
                if type(pair) is not list or len(pair)!=2:
                    errors.add("E_VALUE")
                    continue
                a,b=map(timestamp,pair)
                if a>=b:
                    errors.add("E_CONSISTENCY")
                times.append((a,b))
            times.sort()
            if any(y[0]<x[1] for x,y in zip(times,times[1:])):
                errors.add("E_CONSISTENCY")
    return data


def check_layout(folder,names,subdir=None):
    if {p.name for p in folder.iterdir()}!=names:
        raise LayoutError(folder)
    for item in folder.iterdir():
        st=item.lstat()
        mode=stat.S_ISDIR if item.name==subdir else stat.S_ISREG
        if not mode(st.st_mode) or not os.access(item,os.R_OK):
            raise LayoutError(item)


def stage(folder,config):
    """Return all detected classes; unresolved prerequisites skip dependent checks."""
    errors=set()
    try:
        check_layout(folder,RETAILER_FILES,"campaigns")
        campaigns=tuple(sorted((folder/"campaigns").iterdir()))
        if not campaigns or any(not valid_id(p.name) or p.is_symlink() or not p.is_dir() for p in campaigns):
            raise LayoutError(folder)
        for campaign in campaigns:
            check_layout(campaign,CAMPAIGN_FILES)
    except (OSError,LayoutError):
        return {"E_LAYOUT"}
    configret=config["retailers"]
    if len(campaigns)>configret["maximum_campaigns"]:
        errors.add("E_VALUE")
    objects={}
    files=sorted((p for p in folder.rglob("*") if p.is_file()),key=lambda p:(p.suffix!=".json",p))
    for p in files:
        if p.suffix!=".json":
            continue
        try:
            objects[p]=json_parts(p,errors,config)
        except (ParseError,json.JSONDecodeError,UnicodeError):
            errors.add("E_PARSE")
        except (ValueError,TypeError,KeyError,AttributeError,ZoneInfoNotFoundError):
            errors.add("E_VALUE")
        except OSError:
            errors.add("E_LAYOUT")
    # Merge terminals are needed for streaming canonical identities. Scan the
    # entire layout even when a dependent check cannot yet be resolved.
    try:
        aliases=merge_map(list(records(folder/"merges.csv")))
    except KeyConflict:
        errors.add("E_KEY")
        aliases=None
    except (ParseError,json.JSONDecodeError,UnicodeError,csv.Error):
        errors.add("E_PARSE")
        aliases=None
    except OSError:
        errors.add("E_LAYOUT")
        aliases=None
    saved={}
    catalog=objects.get(folder/"retailer.json",{})
    store_info=catalog.get("stores",{})
    historical=set()
    targets=set()
    earlier=set()
    for p in files:
        if p.suffix!=".csv" or p.name=="merges.csv":
            continue
        try:
            seen=set()
            fields=KEYS.get(p.name,())
            saved[p]=[] if p.name in ("offers.csv","calendar.csv","suppress.csv","scheduled.csv") else None
            observed=0
            profile_cache=set()
            person=p.name in ("customers.csv","newlist.csv")
            profile_fields=()
            for r in records(p):
                observed+=1
                try:
                    if person:
                        if not profile_fields:
                            profile_fields=tuple(k for k in r if k not in ("customer_id","household_id"))
                        person_id,house=r["customer_id"],r["household_id"]
                        if not valid_id(person_id) or not valid_id(house):
                            errors.add("E_VALUE")
                        group=tuple(r[k] for k in profile_fields)
                        check_profile=group not in profile_cache
                        if check_profile and len(profile_cache)<4096:
                            profile_cache.add(group)
                        if aliases is not None:
                            who=aliases.get(person_id,person_id)
                            if p.name=="newlist.csv":
                                if who in targets:
                                    errors.add("E_KEY")
                                targets.add(who)
                            else:
                                identity=who,r["snapshot_date"]
                                if identity in historical:
                                    errors.add("E_KEY")
                                historical.add(identity)
                                earlier.add(who)
                        if not check_profile:
                            continue
                    scalar(r,p.name)
                    if person and catalog and not {r["mailing_region_id"],r["billing_region_id"]}<=catalog["regions"].keys():
                        errors.add("E_REFERENCE")
                    if p.name=="orders.csv":
                        store=store_info.get(r["store_id"])
                        if store:
                            if "," in r["amount"] and not store["grouped_amounts"]:
                                errors.add("E_VALUE")
                            wall_time(r,store)
                        if bool(r["amount"])==(r["action"]=="void"):
                            errors.add("E_VALUE")
                    if p.name=="offers.csv":
                        form=r["offer_type"]
                        keys={"face_value","rate","cap","points","liability_per_point","breakage"}
                        found={k for k in keys if r[k]}
                        allowed=({"face_value"} if "face_value" in found else {"rate","cap"}) if form=="coupon" else (
                                  {"points","liability_per_point","breakage"} if form=="points_boost" else set())
                        if found!=allowed or ("points" in found and int(r["points"])<1):
                            errors.add("E_VALUE")
                    if r.get("category_shares"):
                        shares=object_text(r["category_shares"])
                        if catalog and set(shares)!=set(catalog["category_ids"]):
                            errors.add("E_REFERENCE")
                        elif sum(shares.values()) not in (0,1):
                            errors.add("E_CONSISTENCY")
                    if fields:
                        key=tuple(r[x] for x in fields)
                        if key in seen:
                            errors.add("E_KEY")
                        seen.add(key)
                    if saved[p] is not None:
                        saved[p].append(r)
                except (ParseError,json.JSONDecodeError,UnicodeError):
                    errors.add("E_PARSE")
                except (ValueError,ZoneInfoNotFoundError,KeyError,TypeError):
                    errors.add("E_VALUE")
            if p.name=="assign.csv" and observed==0:
                errors.add("E_VALUE")
        except (ParseError,json.JSONDecodeError,UnicodeError,csv.Error):
            errors.add("E_PARSE")
        except OSError:
            errors.add("E_LAYOUT")
    if any(x in errors for x in ("E_LAYOUT","E_PARSE","E_VALUE")):
        return errors
    policy=objects.get(folder/"limits.json",{})
    if catalog and policy and set(catalog["regions"])!=set(policy["region_min"]):
        errors.add("E_REFERENCE")
    catalog_rows=saved.get(folder/"offers.csv") or []
    if not catalog_rows or len(catalog_rows)>configret["maximum_offers"]:
        errors.add("E_VALUE")
    offers={r["offer_id"] for r in catalog_rows}
    cats=set(catalog.get("category_ids",()))
    for r in catalog_rows:
        others=set(r["excluded_offers"].split("|"))-{""}
        if not others<=offers or not (set(r["excluded_categories"].split("|"))-{""})<=cats:
            errors.add("E_REFERENCE")
        if r["offer_id"] in others:
            errors.add("E_CONSISTENCY")
    if aliases is not None:
        if len(targets)+sum(w not in targets for w in earlier)>configret["maximum_customers"]:
            errors.add("E_VALUE")
        if any(t not in targets and t not in earlier for t in aliases.values()):
            errors.add("E_REFERENCE")
    return errors
