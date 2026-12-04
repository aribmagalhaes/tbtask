"""Exact prospective plan feasibility for the private certifier and grader."""

from collections import Counter, defaultdict

from .domain import CHANNELS, DAY
from .model import dispatch_cost


def is_eligible(policy, profile, offer, channel, *, suppressed, recent_types):
    if (profile.customer in suppressed or (profile.customer, offer.kind) in recent_types
            or not profile.optins[CHANNELS.index(channel)]
            or profile.tenure is None or profile.tenure < offer.minimum_tenure):
        return False
    if not offer.excluded_categories:
        return True
    if profile.category_a is None:
        return False
    shares = {"a": profile.category_a, "b": 1 - profile.category_a}
    return all(shares[category] == 0 for category in offer.excluded_categories)


def planned_cents(policy, action):
    return round(dispatch_cost(policy, action) * 100) + policy.offers[action.offer].reserve


def feasibility(policy, profiles, actions, *, bookings=(), suppressed=frozenset(), recent_types=frozenset()):
    """Return exact budget and usage with all violated rule names."""
    population = {p.customer: p for p in profiles}
    caps = policy.limits
    end = policy.launch + caps.contact_days * DAY
    booked = Counter()
    seen = set()
    for contact in bookings:
        if policy.launch <= contact.instant < end and contact.key not in seen:
            booked[contact.customer] += 1
            seen.add(contact.key)

    problems = set()
    channels, regions = Counter(), Counter()
    selected, postal = set(), set()
    household_offers = defaultdict(set)
    cost = risk = discounts = 0
    for d in actions:
        p = population.get(d.customer)
        offer = policy.offers.get(d.offer)
        if p is None or offer is None or d.channel not in ("email", "push", "post"):
            problems.add("destination")
            continue
        if d.customer in selected:
            problems.add("duplicate")
        selected.add(d.customer)
        if d.region != p.mailing or d.instant != policy.launch:
            problems.add("destination")
        if not is_eligible(policy, p, offer, d.channel, suppressed=suppressed, recent_types=recent_types):
            problems.add("eligibility")
        if booked[d.customer] + 1 > caps.contact_cap:
            problems.add("contacts")
        if d.channel == "post":
            if p.household in postal:
                problems.add("household_post")
            postal.add(p.household)
        others = household_offers[p.household]
        if any(other in offer.exclusions or offer.key in policy.offers[other].exclusions for other in others):
            problems.add("exclusions")
        others.add(offer.key)
        cost += planned_cents(policy, d)
        channels[d.channel] += 1
        regions[p.mailing] += 1
        if offer.kind in ("coupon", "points_boost"):
            discounts += 1
            risk += p.vulnerable
    if cost > caps.budget:
        problems.add("budget")
    if channels["post"] > caps.post:
        problems.add("postal")
    if channels["push"] > caps.push_daily * caps.push_days:
        problems.add("push")
    n = sum(channels.values())
    if any(regions[key] * ratio.denominator < n * ratio.numerator for key, ratio in caps.minima.items()):
        problems.add("regional")
    if risk * caps.risk.denominator > discounts * caps.risk.numerator:
        problems.add("at_risk")
    return tuple(sorted(problems)), cost, dict(channels), dict(regions)
