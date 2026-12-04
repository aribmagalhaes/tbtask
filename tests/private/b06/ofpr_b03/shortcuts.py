"""Private misleading objectives scored under the unchanged exact profit oracle."""

from collections import defaultdict
from dataclasses import replace
from fractions import Fraction as F

from ofpr_generator.domain import DAY, opportunity, shopping_times
from ofpr_generator.model import outcomes, prepare, response
from ofpr_generator.timing import delivery, windows

from .certifier import groups, search, capacities

HABITS = ("redemption", "responders", "openers", "campaign_window", "revenue", "fill_budget", "pooled",
          "ignore_household", "ignore_bookings")


def limited_intervals(policy, actions):
    merged=[]
    for start in sorted(delivery(policy,d) for d in actions):
        end=start+21*DAY
        if merged and start<=merged[-1][1]:
            merged[-1]=(merged[-1][0],max(end,merged[-1][1]))
        else:
            merged.append((start,end))
    return tuple(merged)


def short(policy, population, actions, background):
    periods=limited_intervals(policy,actions)
    return outcomes(policy,population,(*background,*actions),periods)-outcomes(policy,population,background,periods)


def redemptions(policy,population,actions,background,*,responders=False):
    """Rank on expected in-window redeemed events or redeemed responder concentration."""
    effects=prepare(policy,population,(*background,*actions))
    selected={d.key for d in actions}
    totals=defaultdict(F)
    period=windows(policy,actions)
    for p in population:
        if p.dormant:
            continue
        for begin,end in period:
            for time in shopping_times(begin,end):
                event=opportunity(policy,p,time)
                base,_,codes=response(policy,p,event,effects)
                base[0]=event.baseline
                for index,odds in codes:
                    d=effects[index].dispatch
                    if d.key not in selected or d.customer != p.customer:
                        continue
                    joint=F(0)
                    for term, change in base.items():
                        bits=term | (1<<index)
                        weight=F(change,1000)
                        while bits:
                            low=bits & -bits
                            weight*=F(effects[low.bit_length()-1].open_probability,1000)
                            bits^=low
                        joint+=weight
                    totals[d.key]+=joint*F(odds,1000)
    # A responder submission further scores concentration among frequent buyers.
    person={p.customer:p for p in population}
    return sum((totals[d.key]* (1+(person[d.customer].frequency or 0)//3 if responders else 1)
                for d in actions),F(0))


def price_revenue(policy):
    return replace(policy,margins={k:tuple((when,F(1)) for when,_ in rows)
                   for k,rows in policy.margins.items()},
                   regions={k:replace(v,send_cents=(0,0,0)) for k,v in policy.regions.items()},
                   stores={k:replace(v,shipping_charge=0) for k,v in policy.stores.items()},
                   offers={k:replace(o,liability=0,face=0 if o.face is not None else None,
                                     cap=0 if o.cap is not None else None)
                           for k,o in policy.offers.items()})


def open_only(policy,population,actions,background, singleton):
    """Treat the conditional action estimate as if it applied to every dispatch."""
    probabilities={e.dispatch.key:e.open_probability for e in prepare(policy,population,(*background,*actions))}
    return sum((singleton[d.key]*F(1000,probabilities[d.key]) for d in actions),F(0))


def score_tables(job,tables):
    p=job.policy
    market=price_revenue(p)
    by_house=groups(job)
    households={q.customer:q.household for q in job.targets}
    values={}
    for table in tables:
        for mode in table:
            if len(mode.actions)==1:
                values[mode.actions[0].key]=mode.value
    baseline=defaultdict(list)
    for table in tables:
        for mode in table:
            if len(mode.actions)==1:
                d=mode.actions[0]
                baseline[d.offer,d.channel].append(mode.value)
    pooled={k:sum(v,F(0))/len(v) for k,v in baseline.items()}
    multiplier=1+2*sum(max(abs(m.value) for m in table) for table in tables)
    all_scores={k:[] for k in HABITS}
    for table in tables:
        house=next(households[m.actions[0].customer] for m in table if m.actions) if len(table)>1 else None
        if house is None:
            for vals in all_scores.values():
                vals.append((F(0),))
            continue
        people,background=by_house[house]
        row=defaultdict(list)
        for m in table:
            opts=m.actions
            if not opts:
                for k in HABITS:
                    row[k].append(F(0))
                continue
            periods=windows(p,opts)
            row["redemption"].append(redemptions(p,people,opts,background))
            row["responders"].append(redemptions(p,people,opts,background,responders=True))
            row["openers"].append(open_only(p,people,opts,background,values))
            row["campaign_window"].append(short(p,people,opts,background))
            row["revenue"].append(outcomes(market,people,(*background,*opts),periods)
                                  -outcomes(market,people,background,periods))
            row["fill_budget"].append(multiplier*m.usages[0]+m.value)
            row["pooled"].append(sum((pooled[d.offer,d.channel] for d in opts),F(0)))
            row["ignore_household"].append(sum((values[d.key] for d in opts),F(0)))
            known=tuple(d for d in background if d not in job.bookings)
            row["ignore_bookings"].append(outcomes(p,people,(*known,*opts),periods)
                                          -outcomes(p,people,known,periods))
        for key in HABITS:
            all_scores[key].append(tuple(row[key]))
    return {k:tuple(v) for k,v in all_scores.items()}


def plans(job,tables):
    return {k:search(tables,capacities(job),scores).actions for k,scores in score_tables(job,tables).items()}
