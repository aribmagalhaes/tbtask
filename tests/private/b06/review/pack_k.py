"""Finite search for structural Pack K witnesses before roster qualification."""

from collections import Counter
from dataclasses import replace
from fractions import Fraction as F

from native_world import World, prepare
from ofpr_b03.certifier import capacities, search
from ofpr_b03.exhaustive import direct
from ofpr_generator.rules import planned_cents


def measure(job, plan):
    post = sum(d.channel=="post" for d in plan)
    push = sum(d.channel=="push" for d in plan)
    cost = sum(planned_cents(job.policy,d) for d in plan)
    regions = Counter(d.region for d in plan)
    risk_people = {p.customer for p in job.targets if p.vulnerable}
    eligible = tuple(d for d in plan if job.policy.offers[d.offer].kind!="free_shipping")
    share = F(sum(d.customer in risk_people for d in eligible),len(eligible)) if eligible else F(0)
    return post,push,cost,regions,share


def pair(config, seeds):
    for seed in seeds:
        job=prepare("K",seed,config)
        world=World(job,seed)
        table=world.table()
        caps=capacities(job)
        cutoff=sorted({sum(planned_cents(job.policy,d) for d in cert.actions)
                       for budget in range(110,391,10)
                       if (cert:=search(table,(budget,*caps[1:]))).lower>0})
        for budget in cutoff:
            below=search(table,(budget-1,*caps[1:]))
            above=search(table,(budget,*caps[1:]))
            if (not below.lower or above.lower<below.lower*F(104,100)
                    or len({d.customer for d in set(below.actions)^set(above.actions)})<2):
                continue
            measured=measure(job,above.actions)
            post,push,_,regions,share=measured
            if not post or not push or not share:
                continue
            tight=replace(job.policy.limits, budget=budget,post=post,push_daily=push,push_days=1,
                          minima={k:F(regions[k],len(above.actions)) for k in job.policy.regions},risk=share)
            a,b=(prepare("K",seed,config,replace(tight,budget=n)) for n in (budget-1,budget))
            c1,c2=(search(World(j,seed).table(),capacities(j)) for j in (a,b))
            if not c1.lower or c2.lower!=above.lower or c2.lower<c1.lower*F(104,100):
                continue
            if len({d.customer for d in set(c1.actions)^set(c2.actions)})<2:
                continue
            assert direct(a,c1.actions) and direct(b,c2.actions) and not direct(a,c2.actions)
            return seed,a.policy.limits,b.policy.limits
    raise ArithmeticError("bounded Pack K pair search exhausted")


def slack(config,seeds):
    for seed in seeds:
        job=prepare("K",seed,config)
        table=World(job,seed).table()
        supported=capacities(job)
        certificate=search(table,supported)
        used=measure(job,certificate.actions)[2]
        if used>=supported[0]-8 or certificate.lower<=0:
            continue
        budget_first=tuple(tuple(10**6*mode.usages[0]+mode.value for mode in modes) for modes in table)
        alternative=search(table,supported,budget_first)
        by_house={p.customer:p.household for p in job.targets}
        groups=Counter(by_house[d.customer] for d in alternative.actions)
        estimate=sum(World(job,seed).value(tuple(d for d in alternative.actions if by_house[d.customer]==h))
                     for h in groups)
        if estimate<certificate.lower*F(97,100):
            return seed,job.policy.limits
    raise ArithmeticError("bounded Pack K slack search exhausted")
