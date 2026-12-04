"""Finite randomized historical panels for matched causal and decision contrasts."""

from collections import Counter
from dataclasses import dataclass, replace
from datetime import timedelta
from fractions import Fraction as F
from hashlib import blake2s
from math import sqrt
from zoneinfo import ZoneInfo

import numpy as np

from ofpr_generator.domain import CHANNELS, DAY, opportunity, shopping_times, sunday
from ofpr_generator.simulator import (
    arrival, conditional_draw, contacts, integer_uniform, lifecycle, net_order,
)

SHIFT = 350 * DAY


@dataclass(frozen=True, slots=True)
class Observation:
    n: int
    mean: float
    variance_of_mean: float


def seed_for(label):
    return int.from_bytes(blake2s(label.encode(), digest_size=8).digest(), "big")


def shifted_policy(policy, spans):
    """Match declared historical seasons on the corresponding weekly lattice."""
    seasons = dict(policy.seasons)
    for begin, end in spans:
        for t in shopping_times(begin, end):
            for region in policy.regions.values():
                zone = ZoneInfo(region.zone)
                present = sunday(t.astimezone(zone).date())
                earlier = sunday((t - SHIFT).astimezone(zone).date())
                seasons[earlier] = policy.seasons[present]
            for store in policy.stores.values():
                zone = ZoneInfo(store.zone)
                present = sunday(t.astimezone(zone).date())
                earlier = sunday((t - SHIFT).astimezone(zone).date())
                seasons[earlier] = policy.seasons[present]
    return replace(policy, launch=policy.launch-SHIFT, seasons=seasons, sale_weeks=frozenset())


def summarize(values):
    if len(values) < 2:
        raise ValueError("arm has too few realized experimental units")
    return Observation(len(values), float(values.mean()), float(values.var(ddof=1)/len(values)))


def observe(policy, profiles, sends, spans, measured, n, rng):
    """Draw outcomes for one assigned group from historical shopping and send records.

    Units within an arm have independent realized exposure and accounting events.
    Amounts are repriced using the launch calendar from the private matched design.
    No replicate is observed under more than one assigned treatment.
    """
    hp=shifted_policy(policy,spans)
    old_sends=tuple(replace(d, instant=d.instant-SHIFT) for d in sends)
    historical=contacts(hp,profiles,old_sends)
    for d in sends:
        prior=next(c for c in historical if c.source.key==d.key)
        assert prior.when+SHIFT==arrival(policy,d)
    engaged={c.source.key:integer_uniform(rng,n)<c.probability for c in historical}
    values=np.zeros(n)
    for q in profiles:
        if q.customer not in measured or q.dormant:
            continue
        for low,high in spans:
            for t in shopping_times(low,high):
                old=opportunity(hp,q,t-SHIFT)
                new=opportunity(policy,q,t)
                assert (old.store,old.category,old.baseline,old.premium,old.low_basket,old.high_basket)==(
                        new.store,new.category,new.baseline,new.premium,new.low_basket,new.high_basket)
                pu=integer_uniform(rng,n)
                tu=integer_uniform(rng,n)
                odds={c.source.key:integer_uniform(rng,n) for c in historical}
                paid, large, redeemed=conditional_draw(hp,q,old,historical,engaged,pu,tu,odds)
                mods=(lifecycle(integer_uniform(rng,n)),lifecycle(integer_uniform(rng,n)))
                values+=net_order(new,paid,large,redeemed,mods)
    for c in historical:
        d=c.source
        if d.customer not in measured or not any(lo<=c.when+SHIFT<hi for lo,hi in spans):
            continue
        r=policy.regions[d.region]
        date=(d.instant+SHIFT).astimezone(ZoneInfo(r.zone)).date()
        values-=float(F(r.send_cents[CHANNELS.index(d.channel)],100)/policy.fx(r.currency,date))
    return summarize(values)


def experiment(policy, profiles, choices, spans, *, label, units=65536, probabilities=None,
               measured=None, strata=None):
    # Unit assignment and outcome streams are independent. Only realized-arm outcomes are retained.
    number=len(choices)
    weights=tuple(probabilities) if probabilities is not None else (F(1,number),)*number
    if sum(weights)!=1 or any(p<=0 for p in weights):
        raise ValueError("invalid positive assignment probabilities")
    from math import lcm

    denominator=lcm(*(r.denominator for r in weights))
    cumulative=np.cumsum([int(r*denominator) for r in weights],dtype=np.int64)
    draws=np.random.default_rng(seed_for(label+"|assignment")).integers(denominator,size=units)
    assigned=np.searchsorted(cumulative,draws,side="right")
    sizes=np.bincount(assigned,minlength=number)
    ids={p.customer for p in profiles} if measured is None else set(measured)
    arm_results=[]
    for i,(arm,n) in enumerate(zip(choices,sizes,strict=True)):
        rng=np.random.default_rng(seed_for(f"{label}|outcomes|{i}"))
        arm_results.append(observe(policy,profiles,arm,spans,ids,int(n),rng))
    span_start=min(start for start,_ in spans)
    span_end=max(end for _,end in spans)
    record={
        "name":label,"profiles":[p.customer for p in profiles],"measured":sorted(ids),
        "unit":"household" if len(profiles)>1 else "customer",
        "stratum":strata,"assignment_probabilities":[str(f) for f in weights],
        "historical_start_utc":(span_start-SHIFT).isoformat(),
        "historical_end_exclusive_utc":(span_end-SHIFT).isoformat(),
        "launch_utc":policy.launch.isoformat(),
        "arm_actions":[[d.key for d in arm] for arm in choices],
        "observed_arms":[{"n":o.n,"profit_mean":o.mean,"variance_of_mean":o.variance_of_mean}
                         for o in arm_results],
    }
    return tuple(arm_results),record


def estimate(records, coeff):
    mean=sum(weight*record.mean for weight,record in zip(coeff,records,strict=True))
    se=sqrt(sum(weight**2*record.variance_of_mean for weight,record in zip(coeff,records,strict=True)))
    return mean,se


def agreement(mean, se, target, *, direction=1, minimum=0):
    projected=float(target)
    z=(mean-projected)/se
    lower=direction*mean-4*se
    if abs(z)>5.5 or lower<=minimum:
        raise AssertionError({
            "projected":projected,"observed":mean,"se":se,"z":z,
            "direction":direction,"directional_lower":lower,"required":minimum,
        })
    return {"true":str(target),"observed":mean,"se":se,"z":z,
            "four_se_directional_lower":lower}
