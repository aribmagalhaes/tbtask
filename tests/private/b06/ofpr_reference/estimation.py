"""Propensity-weighted household estimates and refitted uncertainty draws."""

from dataclasses import dataclass
from math import factorial
from typing import NamedTuple
from collections import defaultdict

import numpy as np


class Blocks(NamedTuple):
    control_sum: object
    control_weight: object
    treated_sum: object
    treated_weight: object


@dataclass(frozen=True, slots=True)
class Fit:
    point: float
    draws: np.ndarray
    influence: np.ndarray | None = None


def weighted_contrast(blocks, multipliers, anchor=0.0, prior=0.0):
    csum, cn, tsum, tn = (np.asarray(array, dtype=float) for array in blocks)
    control = csum.sum() / cn.sum()
    active = tsum.sum() / tn.sum()
    effective = min(cn.sum(), tn.sum())
    fraction = effective / (effective + prior)
    point = fraction * (active - control) + (1 - fraction) * anchor
    cden = multipliers @ cn
    tden = multipliers @ tn
    b_control = np.divide(multipliers @ csum, cden, out=np.full(len(cden), control), where=cden>0)
    b_active = np.divide(multipliers @ tsum, tden, out=np.full(len(tden), active), where=tden>0)
    draws = fraction * (b_active - b_control) + (1 - fraction) * anchor
    return Fit(float(point), draws)


def fit_modes(tables, observations, bootstrap_seed=2701, draws=192):
    rng = np.random.default_rng(bootstrap_seed)
    result = []
    for options, data in zip(tables, observations, strict=True):
        by_size = defaultdict(list)
        for option, block in zip(options, data, strict=True):
            if block is not None:
                csum, cn, tsum, tn = block
                by_size[len(option.actions)].append(float(tsum.sum()/tn.sum()-csum.sum()/cn.sum()))
        models = []
        for option, block in zip(options, data, strict=True):
            if block is None:
                models.append(Fit(0.0,np.zeros(draws)))
                continue
            grp = len(block[0])
            weights = rng.multinomial(grp, np.full(grp,1/grp), size=draws)
            broad = float(np.mean(by_size[len(option.actions)]))
            models.append(weighted_contrast(block,weights,broad,prior=12.0))
        result.append(tuple(models))
    return tuple(result)


def attribute(options, model, index):
    """Apply the same subset attribution to fitted points and refitted draws."""
    selected=options[index].actions
    if not selected:
        return {}
    lookup={frozenset(o.actions):fit for o,fit in zip(options,model,strict=True)}
    n=len(selected)
    keys=defaultdict(lambda:[0.,np.zeros_like(model[0].draws)])
    for contact in selected:
        others=tuple(d for d in selected if d!=contact)
        target=keys[contact.region,contact.offer]
        for mode in range(1<<len(others)):
            subset=frozenset(others[j] for j in range(len(others)) if mode>>j&1)
            weight=factorial(len(subset))*factorial(n-1-len(subset))/factorial(n)
            a,b=lookup[subset|{contact}],lookup[subset]
            target[0]+=weight*(a.point-b.point)
            target[1]+=weight*(a.draws-b.draws)
    return keys


def attribute_sampled(selected, joint_fn, n_samples=256, seed=1):
    """Approximate per-contact Shapley attribution by permutation sampling.

    attribute() needs every subset of a household's selected actions (2**n
    calls through joint_fn), which only stays tractable for small n. This
    instead samples n_samples random insertion orders and averages each
    contact's marginal contribution (joint_fn(prefix+contact)-joint_fn(prefix))
    over those orders: the standard unbiased Monte Carlo estimator of the
    same Shapley value attribute() computes exactly, in O(n_samples*n) calls
    to joint_fn rather than O(2**n). The fixed seed keeps repeated
    invocations on the same inputs byte-identical. joint_fn is order-
    independent for a given subset (bundles.fit() sorts internally, and the
    multi-action fallback in Retailer.joint() sums symmetrically over the
    actions it is given), so subsets may be grouped by index set and cached
    by frozenset without tracking insertion order.
    """
    n=len(selected)
    full_fit=joint_fn(tuple(selected))
    if n==0:
        return full_fit,{}
    rng=np.random.default_rng(seed)
    sums=defaultdict(lambda:[0.,np.zeros_like(full_fit.draws)])
    cache={frozenset():Fit(0.0,np.zeros_like(full_fit.draws))}
    order=list(range(n))
    for _ in range(n_samples):
        rng.shuffle(order)
        prefix_idx=set()
        prev=cache[frozenset()]
        for idx in order:
            prefix_idx.add(idx)
            fkey=frozenset(prefix_idx)
            cur=cache.get(fkey)
            if cur is None:
                cur=joint_fn(tuple(selected[j] for j in sorted(prefix_idx)))
                cache[fkey]=cur
            contact=selected[idx]
            target=sums[contact.region,contact.offer]
            target[0]+=(cur.point-prev.point)/n_samples
            target[1]+=(cur.draws-prev.draws)/n_samples
            prev=cur
    return full_fit,sums


def forecast(entries, multiplier, *, minimum_se=0.0):
    """entries: one (full_fit, household_cells, n_actions) tuple per household,
    from either attribute() (exact, small households) or attribute_sampled()
    (approximate, large households) -- both yield the same
    {(region,offer): [value, draws]} shape, so forecast() sums them identically
    regardless of which path produced them."""
    entries=list(entries)
    total_draws=np.zeros_like(entries[0][0].draws) if entries else np.zeros(192)
    cells=defaultdict(lambda:[0.,np.zeros_like(total_draws)])
    count=0
    for full_fit,household_cells,n_actions in entries:
        total_draws+=full_fit.draws
        count+=n_actions
        for key,(value,draws) in household_cells.items():
            cells[key][0]+=value
            cells[key][1]+=draws

    def interval(point,draw,bins):
        scale=max(float(np.std(draw,ddof=1)),minimum_se*bins**0.5)
        middle=round(point*100)
        return middle,round(middle-multiplier*scale*100),round(middle+multiplier*scale*100),scale

    rows={key:interval(point,draw,1) for key,(point,draw) in sorted(cells.items())}
    total_point=sum(a[0] for a in rows.values())
    return interval(total_point/100,total_draws,count),rows
