"""Flat raw-choice oracle with independent feasibility calculations."""

from collections import Counter, defaultdict
from fractions import Fraction as F
from itertools import combinations, product
from zoneinfo import ZoneInfo

from ofpr_generator.domain import CHANNELS, DAY, Dispatch
from ofpr_generator.model import household_value


def direct(job, actions):
    p = job.policy
    target = {row.customer: row for row in job.targets}
    if len({d.customer for d in actions}) != len(actions):
        return False
    cap = p.limits
    for d in actions:
        customer = target[d.customer]
        offer = p.offers[d.offer]
        if (d.region != customer.mailing or d.instant != p.launch
                or not customer.optins[CHANNELS.index(d.channel)]
                or customer.customer in job.suppressed or customer.tenure is None
                or customer.tenure < offer.minimum_tenure
                or (customer.customer, offer.kind) in job.recent):
            return False
        if offer.excluded_categories:
            cat = customer.category_a
            if cat is None or any({"a": cat, "b": 1 - cat}[k] > 0
                                  for k in offer.excluded_categories):
                return False
        contacts = {book.key for book in job.bookings if book.customer == d.customer
                    and p.launch <= book.instant < p.launch + cap.contact_days * DAY}
        if len(contacts) >= cap.contact_cap:
            return False
    volume = Counter(d.channel for d in actions)
    if volume["post"] > cap.post or volume["push"] > cap.push_daily * cap.push_days:
        return False
    costs = []
    for d in actions:
        region = p.regions[d.region]
        day = p.launch.astimezone(ZoneInfo(region.zone)).date()
        charge = F(region.send_cents[CHANNELS.index(d.channel)]) / p.fx(region.currency, day)
        integer, residual = divmod(charge.numerator, charge.denominator)
        rounded = integer + int(residual * 2 > charge.denominator or
                                (residual * 2 == charge.denominator and integer % 2))
        costs.append(rounded + p.offers[d.offer].reserve)
    if sum(costs) > cap.budget:
        return False
    for a, b in combinations(actions, 2):
        if target[a.customer].household != target[b.customer].household:
            continue
        if a.channel == b.channel == "post":
            return False
        if a.offer in p.offers[b.offer].exclusions or b.offer in p.offers[a.offer].exclusions:
            return False
    if not actions:
        return True
    by_region = Counter(d.region for d in actions)
    for k, floor in cap.minima.items():
        if F(by_region[k], len(actions)) < floor:
            return False
    discount = tuple(d for d in actions if p.offers[d.offer].kind != "free_shipping")
    if discount and F(sum(target[d.customer].vulnerable for d in discount), len(discount)) > cap.risk:
        return False
    return True


def optimum(job):
    """Visit every combination from the raw catalog and opted-in channels."""
    p = job.policy
    raw = []
    for customer in job.targets:
        contacts = [
            Dispatch(f"n-{customer.customer}-{o}-{ch}", customer.customer, o, ch, p.launch, customer.mailing)
            for o in sorted(p.offers) for i, ch in enumerate(CHANNELS) if customer.optins[i]
        ]
        raw.append((None, *contacts))
    roster = {q.customer: q.household for q in job.population}
    groups = defaultdict(list)
    for q in job.population:
        groups[q.household].append(q)
    history = defaultdict(list)
    for d in (*job.history, *job.bookings):
        history[roster[d.customer]].append(d)
    best, top, legal, visited = F(0), (), 0, 0
    cache = {}
    for joint in product(*raw):
        visited += 1
        actions = tuple(d for d in joint if d is not None)
        if not direct(job, actions):
            continue
        legal += 1
        chosen = defaultdict(list)
        for d in actions:
            chosen[roster[d.customer]].append(d)
        score = F(0)
        for house, group in chosen.items():
            key = house, tuple(group)
            if key not in cache:
                cache[key] = household_value(p, tuple(groups[house]), key[1], tuple(history[house]))
            score += cache[key]
        if score > best:
            top, best = actions, score
    return best, top, legal, visited
