"""Closed-form expected profit under the private household response law."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from fractions import Fraction as F
from itertools import combinations
from math import comb
from zoneinfo import ZoneInfo

from .domain import CHANNELS, DAY, Dispatch, Policy, Profile, opportunity, shopping_times, sunday
from .timing import delivery, windows

# Income and costs inside this module are in cents until the public API returns.
LIFECYCLE = (("keep", 750), ("edit", 75), ("return", 92),
             ("void", 34), ("edit_return", 26), ("late_return", 23))
RETENTION = sum(F(weight, 1000) * retain for (_, weight), retain in zip(
    LIFECYCLE, (F(1), F(9, 10), F(0), F(0), F(0), F(1)), strict=True,
))


@dataclass(frozen=True, slots=True)
class Exposure:
    dispatch: Dispatch
    arrival: datetime
    target: Profile
    repeats: int
    open_probability: int


def segment(p: Profile) -> int:
    if (p.frequency or 0) >= 8 and (p.recency if p.recency is not None else 99) <= 14:
        return 0
    if (p.recency or 0) >= 42 and (p.tenure or 0) >= 100:
        return 1
    if (p.frequency or 0) <= 3 and (p.tenure or 0) >= 360:
        return 2
    return 3


def prepare(policy: Policy, profiles: tuple[Profile, ...], sends: tuple[Dispatch, ...]):
    by_id = {profile.customer: profile for profile in profiles}
    if len({d.key for d in sends}) != len(sends):
        raise ValueError("duplicate dispatch identity in truth inputs")
    ordered = sorted(((delivery(policy, d), d.key, d) for d in sends), key=lambda part: part[:2])
    counts = defaultdict(int)
    effects = []
    for when, _, send in ordered:
        offer = policy.offers.get(send.offer)
        kind = offer.kind if offer else ""
        target = by_id[send.customer]
        channel = CHANNELS.index(send.channel)
        chance = (571, 449, 314)[channel] + (115, -40, -57, 23)[segment(target)]
        chance += 22 * target.optins[channel] + policy.flavour
        if offer:
            chance += (offer.appeal - 100) * 2
        count_key = target.customer, kind
        effects.append(Exposure(send, when, target, counts[count_key], chance))
        counts[count_key] += 1
    return tuple(effects)


def basket_lines(basket: int) -> tuple[int, int]:
    """Use amounts divisible by ten so edits retain exact cents."""
    lead = 10 * ((basket * 7) // 100)
    return lead, basket - lead


def redemption_cost(policy, effect, event, basket):
    offer = policy.offers[effect.dispatch.offer]
    if offer.kind == "coupon":
        return F(offer.face) if offer.face is not None else min(basket * offer.rate, offer.cap)
    if offer.kind == "points_boost":
        return offer.points * offer.liability * (1 - offer.breakage)
    return F(event.store.shipping_charge if basket < event.store.shipping_threshold else 0)


def bounded(base, coefficients):
    """Bound conditional score variation for arbitrary realized open patterns."""
    room = min(base - 15, 985 - base)
    norm = sum(map(abs, coefficients.values()))
    if norm <= room:
        return coefficients
    return {term: (1 if value >= 0 else -1) * (abs(value) * room // norm)
            for term, value in coefficients.items()}


def response(policy, profile, event, effects):
    p_terms, q_terms, redemption = {}, {}, []
    active_terms = []
    group = segment(profile)
    for i, effect in enumerate(effects):
        age = (event.instant - effect.arrival).days
        if not 0 <= age < policy.window_weeks * 7:
            continue
        if age < 35:
            active_terms.append((i, effect))
        same = effect.target.customer == profile.customer
        offer = policy.offers.get(effect.dispatch.offer)
        swing = ((35, 3, -21), (132, 43, 26),
                 (105, -24, -92), (89, 15, -8))[group][0 if age < 21 else 1 if age < 42 else 2]
        channel = CHANNELS.index(effect.dispatch.channel)
        fit = (118, 92, 78)[channel] if (profile.recency or 0) <= 18 else (71, 107, 132)[channel]
        warmth = 118 if policy.season(event.instant.astimezone(
            ZoneInfo(policy.regions[profile.mailing].zone)).date()) == "s1" else 87
        novelty = 1000 // (1 + effect.repeats)
        spill = 1000 if same else 270 + 55 * int(profile.billing != effect.target.billing)
        scale = (offer.appeal if offer else 63) * fit * warmth * novelty * spill
        scale += int(group == 1 and channel == 2 and (profile.tenure or 0) > 120) * 37_000_000_000
        term = 1 << i
        p_terms[term] = swing * scale // 10**12
        q_terms[term] = (swing // 2 + (12 if age < 21 else -4)) * scale // 10**12
        if offer and age < 28:
            odds = (749, 153, 353, 297)[group] + (offer.appeal - 100)
            odds = odds if same else odds * (43 if group == 0 else 31) // 100
            redemption.append((i, odds))
    for (i, a), (j, b) in combinations(active_terms, 2):
        if abs(a.arrival - b.arrival) > 10 * DAY:
            continue
        left = policy.offers.get(a.dispatch.offer)
        right = policy.offers.get(b.dispatch.offer)
        fatigue = (left.wear if left else 18) + (right.wear if right else 18)
        fatigue += 13 * int(bool(left and right and left.kind == right.kind))
        fatigue //= 1 if a.target.customer == b.target.customer == profile.customer else 3
        term = (1 << i) | (1 << j)
        p_terms[term] = -fatigue
        q_terms[term] = -(fatigue // 2)
    return bounded(event.baseline, p_terms), bounded(event.premium, q_terms), tuple(redemption)


def dispatch_cost(policy: Policy, send: Dispatch) -> F:
    region = policy.regions[send.region]
    day = send.instant.astimezone(ZoneInfo(region.zone)).date()
    return F(region.send_cents[CHANNELS.index(send.channel)], 100) / policy.fx(region.currency, day)


def outcomes(policy, profiles, sends, intervals):
    """Exact net outcome in the given windows, including all applicable sends."""
    effects = prepare(policy, profiles, sends)
    moments = {0: F(1)}

    def moment(term):
        if term not in moments:
            low = term & -term
            moments[term] = moment(term ^ low) * F(effects[low.bit_length() - 1].open_probability, 1000)
        return moments[term]

    total = F(0)
    for profile in profiles:
        if profile.dormant:
            continue
        for start, end in intervals:
            for time in shopping_times(start, end):
                event = opportunity(policy, profile, time)
                p, q, redemptions = response(policy, profile, event, effects)
                p[0], q[0] = event.baseline, event.premium
                buy = sum(F(v, 1000) * moment(mask) for mask, v in p.items())
                pq = defaultdict(int)
                for a, pa in p.items():
                    for b, qb in q.items():
                        pq[a | b] += pa * qb
                high = sum(F(v, 10**6) * moment(mask) for mask, v in pq.items())
                low_basket, high_basket = event.low_basket, event.high_basket
                low_margin, high_margin = (
                    sum(amount * rate for amount, rate in zip(basket_lines(basket), event.margin_rates))
                    for basket in (low_basket, high_basket)
                )
                net = (buy * low_margin + high * (high_margin - low_margin)) * RETENTION
                for index, odds in redemptions:
                    bit = 1 << index
                    retained_buy = sum(F(v, 1000) * moment(mask | bit) for mask, v in p.items())
                    retained_high = sum(F(v, 10**6) * moment(mask | bit) for mask, v in pq.items())
                    lo = redemption_cost(policy, effects[index], event, low_basket)
                    hi = redemption_cost(policy, effects[index], event, high_basket)
                    net -= F(odds, 1000) * (retained_buy * lo + retained_high * (hi - lo))
                total += net / (100 * event.fx)
    # Ambient sitewide sale purchases are independent of treatment and always cancel
    # from the household contrast, since both worlds use identical windows.
    for profile in profiles:
        if profile.dormant:
            continue
        lag = timedelta(hours=3)
        for start, end in intervals:
            for time in shopping_times(start - lag, end - lag):
                day = time.astimezone(ZoneInfo(policy.regions[profile.mailing].zone)).date()
                if sunday(day) in policy.sale_weeks:
                    event = opportunity(policy, profile, time + lag)
                    gross = sum(x * r for x, r in zip(basket_lines(event.low_basket), event.margin_rates))
                    total += F(1, 4) * gross * RETENTION / (100 * event.fx)
    for effect in effects:
        if any(start <= effect.arrival < end for start, end in intervals):
            total -= dispatch_cost(policy, effect.dispatch)
    return total


def household_value(policy, profiles, selected, background=()):
    """Return exact expected incremental home currency for one household."""
    if not selected:
        return F(0)
    intervals = windows(policy, tuple(selected))
    members = {p.customer for p in profiles}
    if any(send.customer not in members for send in (*selected, *background)):
        raise ValueError("selected contacts must belong to the scored household")
    return outcomes(policy, profiles, (*background, *selected), intervals) - outcomes(
        policy, profiles, tuple(background), intervals,
    )


def cell_values(policy, profiles, selected, background=()):
    """Attribute one household contrast to its mailing-region and offer cells."""
    n = len(selected)
    scores = {}
    for count in range(n + 1):
        for subset in combinations(range(n), count):
            mask = sum(1 << i for i in subset)
            scores[mask] = household_value(policy, profiles, tuple(selected[i] for i in subset), background)
    cells = defaultdict(F)
    for i, send in enumerate(selected):
        bit = 1 << i
        cells[send.region, send.offer] += sum(
            (scores[mask | bit] - v) / (n * comb(n - 1, mask.bit_count()))
            for mask, v in scores.items() if not mask & bit
        )
    return scores[(1 << n) - 1], dict(cells)


def plan_value(policy, profiles, selected, background=(), *, attribute=False):
    """Score a whole plan without copying household contacts between populations."""
    members, assignments, histories = defaultdict(list), defaultdict(list), defaultdict(list)
    customer_household = {}
    for p in profiles:
        if p.customer in customer_household:
            raise ValueError("repeated customer in scoring population")
        members[p.household].append(p)
        customer_household[p.customer] = p.household
    for d in selected:
        assignments[customer_household[d.customer]].append(d)
    for d in background:
        histories[customer_household[d.customer]].append(d)
    total, cells = F(0), defaultdict(F)
    for household, choices in assignments.items():
        inputs = (policy, tuple(members[household]), tuple(choices), tuple(histories[household]))
        if attribute:
            value, row = cell_values(*inputs)
            total += value
            for key, part in row.items():
                cells[key] += part
        else:
            total += household_value(*inputs)
    return (total, dict(cells)) if attribute else total
