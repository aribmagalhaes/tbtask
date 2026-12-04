"""Exact and observed checks for tightly coupled commercial mechanisms."""

from collections import defaultdict
from dataclasses import replace
from fractions import Fraction as F
from itertools import product

from ofpr_generator.model import outcomes, plan_value
from ofpr_generator.rules import planned_cents
from ofpr_generator.timing import windows

from .cases import compact, with_budget
from .certifier import capacities, certify, groups, mode_tables, search
from .evidence import agreement, estimate, experiment
from .exhaustive import direct, optimum
from .shortcuts import limited_intervals, short


def proof(job, table, ceiling):
    result=certify(job,table,ceiling)
    assert optimum(job)[0]==result.lower==result.upper
    return result


def constraint_exhibits(config, ceiling):
    job=compact("K",config)
    table=mode_tables(job)
    limits=job.policy.limits
    old=with_budget(job,162,"-below")
    new=with_budget(job,163,"-above")
    before=proof(old,table,ceiling)
    after=proof(new,table,ceiling)
    assert sum(planned_cents(new.policy,d) for d in after.actions)==163
    assert sum(planned_cents(old.policy,d) for d in before.actions)<=162
    assert after.lower>before.lower and not direct(old,after.actions)
    changed={a.customer for a in set(before.actions)^set(after.actions)}
    assert len(changed)>=2
    cases={
        "cheaper_limit_profit":str(before.lower),"higher_limit_profit":str(after.lower),
        "higher_limit_binds_at_cents":163,"affected_customers":sorted(changed),
    }

    # Project two legal postal choices onto fractional dispatch variables.
    choices={}
    for modes in product(*table):
        plan=tuple(d for m in modes for d in m.actions)
        post=[d for d in plan if d.channel=="post"]
        if len(post)==1 and direct(job,plan):
            choices.setdefault(post[0].key, (plan,tuple(sum(m.usages[i] for m in modes)
                                                for i in range(len(capacities(job))))))
        if len(choices)>=2:
            break
    (first,a),(second,b)=tuple(choices.values())[:2]
    relaxation=[F(x+y,2) for x,y in zip(a,b,strict=True)]
    assert all(used<=cap for used,cap in zip(relaxation,capacities(job),strict=True))
    rounded=tuple(sorted(set(first)|set(second),key=lambda d:d.key))
    assert sum(d.channel=="post" for d in rounded)>limits.post
    assert not direct(job,rounded)
    cases["fractional_rounding"]={"fractional_global_usage":list(map(str,relaxation)),
         "rounded_post_count":sum(d.channel=="post" for d in rounded),"postal_cap":limits.post}

    offer={k:replace(v,reserve=5 if k=="o001" else 112) for k,v in job.policy.offers.items()}
    offer["o002"]=replace(offer["o002"],rate=F(2,100))
    cheap=replace(job,name="k-offer-order",policy=replace(job.policy,offers=offer,
                                                limits=replace(limits,budget=42)))
    small=mode_tables(cheap)
    fixed=proof(cheap,small,ceiling)
    values=defaultdict(list)
    for modes in small:
        for mode in modes:
            if len(mode.actions)==1:
                values[mode.actions[0].offer].append(mode.value)
    means={key:sum(samples,F(0))/len(samples) for key,samples in values.items()}
    assert len(means)==len(offer)
    assert all(means["o001"]<v for k,v in means.items() if k!="o001"),means
    assert fixed.actions and all(d.offer=="o001" for d in fixed.actions)
    assert all(o.reserve>cheap.policy.limits.budget for k,o in offer.items() if k!="o001")
    cases["lowest_mean_affordable_offer"]={"offer":"o001","means":{k:str(v) for k,v in means.items()},
       "optimum":str(fixed.lower),"budget":cheap.policy.limits.budget}

    rare=replace(with_budget(job,77,"-quota"),
                 targets=tuple(job.targets[i] for i in (0,1,2,4)))
    free=replace(rare,policy=replace(rare.policy,limits=replace(rare.policy.limits,
                                        minima=dict.fromkeys(rare.policy.regions,F(0)))))
    rare_mode=mode_tables(rare)
    kept=proof(rare,rare_mode,ceiling)
    denied=proof(free,mode_tables(free),ceiling)
    thin="r02"
    assert sum(p.mailing==thin for p in rare.targets)==1
    assert any(d.region==thin for d in kept.actions) and all(d.region!=thin for d in denied.actions)
    assert not direct(rare,denied.actions)
    measured={}
    house=groups(rare)
    by_customer={person.customer:person for person in rare.targets}
    for d in kept.actions:
        people,known=house[by_customer[d.customer].household]
        spans=windows(rare.policy,(d,))
        odds=F(1,50) if d.region==thin else F(1,2)
        arms,design=experiment(rare.policy,people,(known,(*known,d)),spans,units=131072,
                               probabilities=(odds,1-odds),label=f"quota-information-{d.region}")
        mean,se=estimate(arms,(-1,1))
        truth=outcomes(rare.policy,people,(*known,d),spans)-outcomes(rare.policy,people,known,spans)
        assert abs((mean-float(truth))/se)<=5.5
        measured[d.region]={"standard_error":se,"estimate":mean,"exact":str(truth),"experiment":design}
    assert measured[thin]["standard_error"]>measured["r01"]["standard_error"]
    cases["thin_region"]={"region":thin,"eligible_roster_rows":1,"with_quota":str(kept.lower),
        "without_quota":str(denied.lower),"shortage_plan_fails_original_constraints":True,
        "matched_outcome_precision":measured}
    blocked=job.targets[3].customer
    assert not any(d.customer==blocked for modes in table for m in modes for d in m.actions)
    pause=next(d for d in reversed(job.bookings) if d.customer==blocked)
    unblocked=replace(job,bookings=tuple(d for d in job.bookings if d!=pause))
    assert any(d.customer==blocked for modes in mode_tables(unblocked) for m in modes for d in m.actions)
    cases["contact_cap_boundary"]={"customer":blocked,"eligibility_appears_after_removing_one_booking":True}
    return cases


def causal_exhibits(config):
    job=compact("N",config)
    table=mode_tables(job)
    background=groups(job)
    target=job.targets[-1]
    mode=next(m for choices in table for m in choices if len(m.actions)==1
              and m.actions[0].customer==target.customer and m.actions[0].offer=="o001")
    profiles,prior=background[target.household]
    signature={}
    for label,spans,expect in (("early",limited_intervals(job.policy,mode.actions),1),
                                ("full",windows(job.policy,mode.actions),-1)):
        truth=outcomes(job.policy,profiles,(*prior,*mode.actions),spans)-outcomes(job.policy,profiles,prior,spans)
        assert expect*truth>0
        arms,record=experiment(job.policy,profiles,(prior,(*prior,*mode.actions)),spans,units=131072,
                               label=f"window-sign-{label}")
        e=agreement(*estimate(arms,(-1,1)),truth,direction=expect)
        signature[label]={"evidence":e,"experiment":record}
    h=compact("H",config)
    h_table=mode_tables(h)
    max_difference=F(0)
    for choices in h_table:
        solo={m.actions[0].key:m.value for m in choices if len(m.actions)==1}
        for m in choices:
            if len(m.actions)>1:
                gap=abs(m.value-sum(solo[d.key] for d in m.actions))
                max_difference=max(max_difference,gap)
    assert max_difference>F(3,100)*search(h_table,capacities(h)).lower
    x=compact("X",config)
    p=x.policy
    before=p.rates["EUR",p.launch.date().replace(month=11,day=1)]
    after=p.rates["EUR",p.launch.date().replace(day=1)]
    assert after/before>F(3,2)
    changed_market=replace(p,rates={key:before if key[0]=="EUR" and key[1]>=p.launch.date().replace(day=1)
                                      else value for key,value in p.rates.items()})
    x_choice=search(mode_tables(x),capacities(x)).actions
    v=plan_value(p,x.population,x_choice,(*x.history,*x.bookings))
    stale=plan_value(changed_market,x.population,x_choice,(*x.history,*x.bookings))
    assert v!=stale
    return {"window_sign_reversal":signature,"household_nonadditivity_gap":str(max_difference),
      "fx":{"earlier":str(before),"launch":str(after),"correct_profit":str(v),"stale_price_profit":str(stale)}}
