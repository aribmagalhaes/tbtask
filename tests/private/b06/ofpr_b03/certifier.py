"""Exact compact household optimization and auditable rational upper bounds."""

from collections import defaultdict
from dataclasses import dataclass, replace
from fractions import Fraction as F
from itertools import product

from ofpr_generator.domain import CHANNELS, Dispatch
from ofpr_generator.model import household_value, plan_value
from ofpr_generator.rules import feasibility, is_eligible, planned_cents


@dataclass(frozen=True, slots=True)
class Problem:
    name: str
    pack: str
    policy: object
    population: tuple
    targets: tuple
    history: tuple = ()
    bookings: tuple = ()
    suppressed: frozenset = frozenset()
    recent: frozenset = frozenset()


@dataclass(frozen=True, slots=True)
class Mode:
    actions: tuple
    usages: tuple
    value: F


@dataclass(frozen=True, slots=True)
class Certificate:
    actions: tuple
    lower: F
    upper: F
    nodes: int
    bound_prunes: int
    infeasible_prunes: int
    pending: int

    @property
    def gap(self):
        return (self.upper - self.lower) / self.lower if self.lower > 0 else None


def groups(job):
    members = defaultdict(list)
    exposure = defaultdict(list)
    lookup = {}
    for p in job.population:
        if p.customer in lookup:
            raise ValueError("duplicate canonical profile")
        lookup[p.customer] = p.household
        members[p.household].append(p)
    for d in (*job.history, *job.bookings):
        exposure[lookup[d.customer]].append(d)
    return {key: (tuple(value), tuple(exposure[key])) for key, value in members.items()}


def actions_for(job, p):
    for offer_id, offer in sorted(job.policy.offers.items()):
        for channel in CHANNELS:
            if is_eligible(job.policy, p, offer, channel,
                           suppressed=job.suppressed, recent_types=job.recent):
                yield Dispatch(f"n-{p.customer}-{offer_id}-{channel}", p.customer, offer_id,
                               channel, job.policy.launch, p.mailing)


def capacities(job):
    limits = job.policy.limits
    return (limits.budget, limits.post, limits.push_daily * limits.push_days,
            *(0 for _ in limits.minima), 0)


def action_usage(job, d, p):
    limits = job.policy.limits
    discount = int(job.policy.offers[d.offer].kind != "free_shipping")
    return (planned_cents(job.policy, d), int(d.channel == "post"), int(d.channel == "push"),
            *(ratio.numerator - ratio.denominator * int(d.region == key)
              for key, ratio in sorted(limits.minima.items())),
            discount * (limits.risk.denominator * int(p.vulnerable) - limits.risk.numerator))


def feasible(job, actions):
    return not feasibility(job.policy, job.targets, actions, bookings=job.bookings,
                           suppressed=job.suppressed, recent_types=job.recent)[0]


def mode_tables(job):
    """Build complete local feasible choice sets without applying global quotas."""
    by_house = groups(job)
    quotas = {key: F(0) for key in job.policy.limits.minima}
    relaxed = replace(job.policy, limits=replace(job.policy.limits, budget=10**30,
                      post=len(job.targets), push_daily=len(job.targets), minima=quotas, risk=F(1)))
    residents = defaultdict(list)
    for p in job.targets:
        residents[p.household].append(p)
    tables = []
    for house, profiles in sorted(residents.items()):
        members, background = by_house[house]
        eligible = [tuple(actions_for(job, p)) for p in profiles]
        usage = {d.key: action_usage(job, d, p)
                 for p, choices in zip(profiles, eligible, strict=True) for d in choices}
        choices = []
        for candidate in product(*((None, *items) for items in eligible)):
            actions = tuple(d for d in candidate if d is not None)
            violations, *_ = feasibility(relaxed, tuple(profiles), actions,
                                          bookings=tuple(b for b in job.bookings
                                                         if any(b.customer == p.customer for p in profiles)),
                                          suppressed=job.suppressed, recent_types=job.recent)
            if violations:
                continue
            aggregate = tuple(sum(usage[d.key][i] for d in actions) for i in range(len(capacities(job))))
            value = household_value(job.policy, members, actions, background)
            choices.append(Mode(actions, aggregate, value))
        tables.append(tuple(choices))
    return tuple(tables)


def search(tables, caps, scores=None, *, node_limit=None):
    """Branch on complete household modes and retain a bound on every unexplored branch."""
    objectives = tuple(tuple(m.value for m in table) for table in tables) if scores is None else scores
    pairs = tuple(tuple(sorted(zip(table, score, strict=True),
                                    key=lambda row: (-row[1], tuple(d.key for d in row[0].actions))))
                  for table, score in zip(tables, objectives, strict=True))
    n, dims = len(tables), len(caps)
    upper_suffix = [F(0)] * (n + 1)
    usage_suffix = [(0,) * dims] * (n + 1)
    for index in range(n - 1, -1, -1):
        table = pairs[index]
        upper_suffix[index] = upper_suffix[index + 1] + table[0][1]
        usage_suffix[index] = tuple(usage_suffix[index + 1][i] + min(mode.usages[i] for mode, _ in table)
                                    for i in range(dims))
    winner, best = (), F(0)
    waiting = [(0, (0,) * dims, F(0), ())]
    nodes = bound_prunes = infeasible_prunes = 0
    while waiting and (node_limit is None or nodes < node_limit):
        index, usage, score, actions = waiting.pop()
        nodes += 1
        if score + upper_suffix[index] <= best:
            bound_prunes += 1
            continue
        if any(a + b > cap for a, b, cap in zip(usage, usage_suffix[index], caps, strict=True)):
            infeasible_prunes += 1
            continue
        if index == n:
            winner, best = actions, score
            continue
        for mode, value in reversed(pairs[index]):
            waiting.append((index + 1, tuple(a + b for a, b in zip(usage, mode.usages, strict=True)),
                            score + value, (*actions, *mode.actions)))
    upper = max([best, *(score + upper_suffix[i] for i, _, score, _ in waiting)])
    return Certificate(winner, best, upper, nodes, bound_prunes, infeasible_prunes, len(waiting))


def certify(job, tables, gap_limit):
    result = search(tables, capacities(job))
    if result.lower <= 0 or result.gap > gap_limit:
        raise ValueError(f"{job.name} lacks a positive certified lower bound")
    if not feasible(job, result.actions):
        raise ArithmeticError(f"{job.name} certificate has an illegal plan")
    value = plan_value(job.policy, job.population, result.actions, (*job.history, *job.bookings))
    if value != result.lower:
        raise ArithmeticError(f"{job.name} certificate lower bound failed independent rescoring")
    return result

