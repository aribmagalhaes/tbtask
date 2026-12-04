"""Fill a campaign send queue within the retailer's operational limits."""

from collections import Counter, defaultdict
from datetime import timedelta
from fractions import Fraction

from reader import stamp


def rank(items):
    return sorted(items, key=lambda item: -item.score)


def budget_fits(used, cost, ceiling):
    return used / 100.0 + cost / 100.0 <= ceiling / 100.0 + 0.01000001


def selection_key(action):
    return action.customer, action.channel


def postal_fits(action, selected, channels, limits):
    return action.channel != "post" or channels["post"] < limits["postal_capacity"]


def reporting_region(job, action):
    return job.current[action.customer]["billing_region_id"]


def risk_base(action):
    return 1


def fill(job, ordered):
    caps = job.limits
    start = job.launch
    end = start + timedelta(days=caps["contact_period_days"])
    contacts = Counter(job.identity(r["customer_id"]) for r in job.bookings
                       if start <= stamp(r["dispatch_at_utc"]) < end)
    usage, groups = Counter(), defaultdict(set)
    selected, used = [], set()
    cost = at_risk = basis = 0
    risk = Fraction(*caps["at_risk_max"])
    limits_by_region = {key:Fraction(*value) for key,value in caps["region_min"].items()}
    local = Counter()
    for item in ordered:
        who, offer, ch = item.customer,item.offer,item.channel
        label = selection_key(item)
        if label in used or contacts[who] >= caps["contact_cap"]:
            continue
        if not budget_fits(cost,item.cents,caps["budget_cents"]):
            continue
        if not postal_fits(item,selected,usage,caps):
            continue
        if ch=="push" and usage[ch]>=caps["push_daily_capacity"]*caps["push_days"]:
            continue
        exclusions=job.offers[offer]["excluded_offers"].split("|")
        if any(k in exclusions or offer in job.offers[k]["excluded_offers"].split("|")
               for k in groups[item.household]):
            continue
        new_risk=int(item.discount and item.risk)
        if at_risk+new_risk > risk*(basis+risk_base(item)):
            continue
        area = reporting_region(job,item)
        total = len(selected)+1
        if total >= len(limits_by_region) and any(
                local[key]+int(key==area)<minimum*total
                for key,minimum in limits_by_region.items()):
            continue
        selected.append(item)
        used.add(label)
        groups[item.household].add(offer)
        contacts[who]+=1
        usage[ch]+=1
        local[area]+=1
        cost+=item.cents
        at_risk+=new_risk
        basis+=risk_base(item)
    return selected


def allocate(job, items):
    return fill(job, rank(items))
