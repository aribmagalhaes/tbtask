"""Direct event simulation without the expectation oracle or its moment code."""

from dataclasses import dataclass
from datetime import timedelta
from fractions import Fraction
from itertools import combinations
from zoneinfo import ZoneInfo

import numpy as np

from .domain import CHANNELS, Dispatch, opportunity, shopping_times, sunday


@dataclass(frozen=True, slots=True)
class Contact:
    source: Dispatch
    when: object
    recipient: object
    offer: object
    index: int
    previous: int
    probability: int


@dataclass(frozen=True, slots=True)
class Purchase:
    event: object
    basket: int
    adjustments: tuple[int, int]
    redeemed: tuple[Dispatch, ...]


def arrival(policy, send):
    """Resolve a postal wall time by explicit candidate round trips."""
    if send.channel != "post":
        return send.instant
    region = policy.regions[send.region]
    local = send.instant.astimezone(ZoneInfo(region.zone))
    target = local.replace(tzinfo=None) + timedelta(days=region.postal_days)
    zone = local.tzinfo
    for fold in range(2):
        aware = target.replace(tzinfo=zone, fold=fold)
        stamp = aware.timestamp()
        if aware.fromtimestamp(stamp, zone).replace(tzinfo=None) == target:
            return aware.fromtimestamp(stamp, send.instant.tzinfo)
    offset_before = target.replace(tzinfo=zone, fold=0).utcoffset()
    offset_after = target.replace(tzinfo=zone, fold=1).utcoffset()
    return (target + offset_after - offset_before).replace(tzinfo=zone).astimezone(send.instant.tzinfo)


def audience(p):
    frequency, tenure = p.frequency or 0, p.tenure or 0
    if frequency >= 8 and p.recency is not None and p.recency <= 14:
        return "steady"
    if p.recency is not None and p.recency >= 42 and tenure >= 100:
        return "lapsed"
    return "waiting" if frequency <= 3 and tenure >= 360 else "mixed"


def contacts(policy, population, sends):
    known = {p.customer: p for p in population}
    pairs = sorted(((arrival(policy, d), d.key, d) for d in sends), key=lambda x: x[:2])
    result = []
    for index, (when, _, send) in enumerate(pairs):
        p = known[send.customer]
        offer = policy.offers.get(send.offer)
        form = offer.kind if offer else None
        earlier = sum(c.recipient.customer == p.customer and (
            (c.offer.kind if c.offer else None) == form
        ) for c in result)
        channel = CHANNELS.index(send.channel)
        base = {"email": 571, "push": 449, "post": 314}[send.channel]
        add = {"steady": 115, "lapsed": -40, "waiting": -57, "mixed": 23}[audience(p)]
        probability = base + add + 22 * int(p.optins[channel]) + policy.flavour
        if offer is not None:
            probability += 2 * (offer.appeal - 100)
        result.append(Contact(send, when, p, offer, index, earlier, probability))
    return result


def score_shift(base, signed, size):
    """Build conditional score sums directly on sampled activation arrays."""
    magnitude = sum(abs(value) for _, value in signed)
    room = min(base - 15, 985 - base)
    outcome = np.full(size, base, dtype=np.int32)
    for indicator, value in signed:
        if magnitude > room:
            value = abs(value) * room // magnitude * (-1 if value < 0 else 1)
        if value:
            outcome += value * indicator
    return outcome


def conditional_draw(policy, p, event, exposure, opened, purchase_u, tier_u, redeem_u):
    group = audience(p)
    local_day = event.instant.astimezone(ZoneInfo(policy.regions[p.mailing].zone)).date()
    season = 118 if policy.season(local_day) == "s1" else 87
    fit_table = (
        {"email": 118, "push": 92, "post": 78} if (p.recency or 0) <= 18
        else {"email": 71, "push": 107, "post": 132}
    )
    variations = {"steady": (35, 3, -21), "lapsed": (132, 43, 26),
                  "waiting": (105, -24, -92), "mixed": (89, 15, -8)}
    early = []
    buy_deltas, tier_deltas, offers = [], [], []
    for c in exposure:
        elapsed = (event.instant - c.when).days
        if elapsed < 0 or elapsed >= 7 * policy.window_weeks:
            continue
        enabled = opened[c.source.key]
        own = p.customer == c.recipient.customer
        if elapsed < 35:
            early.append(c)
        early_swing, middle_swing, later_swing = variations[group]
        swing = early_swing if elapsed < 21 else middle_swing if elapsed < 42 else later_swing
        spill = 1000 if own else (270 if p.billing == c.recipient.billing else 325)
        quantity = (c.offer.appeal if c.offer is not None else 63) * fit_table[c.source.channel]
        quantity *= season * (1000 // (c.previous + 1)) * spill
        if group == "lapsed" and c.source.channel == "post" and (p.tenure or 0) > 120:
            quantity += 37_000_000_000
        buy_deltas.append((enabled, (swing * quantity) // 1_000_000_000_000))
        boost = (swing // 2) + (12 if elapsed < 21 else -4)
        tier_deltas.append((enabled, (boost * quantity) // 1_000_000_000_000))
        if c.offer is not None and elapsed < 28:
            odds = {"steady": 749, "lapsed": 153, "waiting": 353, "mixed": 297}[group]
            odds += c.offer.appeal - 100
            if not own:
                odds = odds * (43 if group == "steady" else 31) // 100
            offers.append((c, enabled & (redeem_u[c.source.key] < odds)))
    for a, b in combinations(early, 2):
        if b.when - a.when > timedelta(days=10):
            continue
        cut = (a.offer.wear if a.offer else 18) + (b.offer.wear if b.offer else 18)
        if a.offer and b.offer and a.offer.kind == b.offer.kind:
            cut += 13
        if a.recipient.customer != p.customer or b.recipient.customer != p.customer:
            cut //= 3
        both = opened[a.source.key] & opened[b.source.key]
        buy_deltas.append((both, -cut))
        tier_deltas.append((both, -(cut // 2)))
    hit = purchase_u < score_shift(event.baseline, buy_deltas, purchase_u.size)
    large = tier_u < score_shift(event.premium, tier_deltas, tier_u.size)
    return hit, large, offers


def integer_uniform(rng, size):
    return rng.integers(0, 1000, size, dtype=np.int16)


def lifecycle(draw):
    return np.searchsorted((750, 825, 917, 951, 977), draw, side="right")


def net_order(event, hit, large, offers, adjust):
    basket = np.where(large, event.high_basket, event.low_basket)
    first = (basket * 7 // 100) * 10
    second = basket - first
    retained = (1.0, 0.9, 0.0, 0.0, 0.0, 1.0)
    r1, r2 = np.asarray(retained)[adjust[0]], np.asarray(retained)[adjust[1]]
    gross = first * float(event.margin_rates[0]) * r1 + second * float(event.margin_rates[1]) * r2
    for c, redeemed in offers:
        offer = c.offer
        if offer.kind == "free_shipping":
            charge = np.where(basket < event.store.shipping_threshold, event.store.shipping_charge, 0)
        elif offer.kind == "points_boost":
            charge = float(offer.liability * offer.points * (1 - offer.breakage))
        elif offer.face is None:
            charge = np.minimum(float(offer.rate) * basket, offer.cap)
        else:
            charge = offer.face
        gross -= redeemed * charge
    return gross * hit / (100.0 * float(event.fx))


def draw_history(policy, population, sends, start, end, rng, available_from=None):
    exposure = contacts(policy, population, sends)
    open_flags = {c.source.key: integer_uniform(rng, 1) < c.probability for c in exposure}
    orders = []
    available_from = {} if available_from is None else available_from
    for p in population:
        if p.dormant:
            continue
        for time in shopping_times(max(start, available_from.get(p.customer, start)), end):
            event = opportunity(policy, p, time)
            hit, large, offers = conditional_draw(
                policy, p, event, exposure, open_flags,
                integer_uniform(rng, 1), integer_uniform(rng, 1),
                {c.source.key: integer_uniform(rng, 1) for c in exposure},
            )
            if hit[0]:
                adjustments = tuple(lifecycle(integer_uniform(rng, 1))[0] for _ in range(2))
                orders.append(Purchase(event, event.high_basket if large[0] else event.low_basket,
                                       adjustments, tuple(c.source for c, flag in offers if flag[0])))
            sale_date = time.astimezone(ZoneInfo(policy.regions[p.mailing].zone)).date()
            impulse = time + timedelta(hours=3)
            if (sunday(sale_date) in policy.sale_weeks and impulse < end
                    and integer_uniform(rng, 1)[0] < 250):
                from dataclasses import replace

                bonus = opportunity(policy, p, impulse)
                bonus = replace(bonus, key=f"{bonus.key}-s")
                modes = tuple(lifecycle(integer_uniform(rng, 1))[0] for _ in range(2))
                orders.append(Purchase(bonus, bonus.low_basket, modes, ()))
    return orders, {c.source.key: c.when for c in exposure if open_flags[c.source.key][0]}


def paired_draws(policy, population, selected, background, rng, replicates):
    """Return paired direct profit differences over shared random opportunities."""
    if not selected:
        return np.zeros(replicates)
    plan_sends = (*background, *selected)
    worlds = [contacts(policy, population, sends) for sends in (background, plan_sends)]
    thresholds = {}
    seeds = {}
    for exposure in worlds:
        for c in exposure:
            thresholds[c.source.key] = c.probability
            seeds[c.source.key] = c.source
    opened = {key: integer_uniform(rng, replicates) < prob for key, prob in thresholds.items()}
    starts = tuple(arrival(policy, send) for send in selected)
    span = timedelta(weeks=policy.window_weeks)
    eligible = set(time for start in starts for time in shopping_times(start, start + span))
    result = np.zeros(replicates)
    for p in population:
        if p.dormant:
            continue
        for time in sorted(eligible):
            event = opportunity(policy, p, time)
            purchase = integer_uniform(rng, replicates)
            tier = integer_uniform(rng, replicates)
            redeem = {key: integer_uniform(rng, replicates) for key in seeds}
            modes = tuple(lifecycle(integer_uniform(rng, replicates)) for _ in range(2))
            for sign, exposure in zip((-1, 1), worlds, strict=True):
                hit, large, offers = conditional_draw(
                    policy, p, event, exposure, opened, purchase, tier, redeem,
                )
                result += sign * net_order(event, hit, large, offers, modes)
    for sign, exposure in zip((-1, 1), worlds, strict=True):
        for c in exposure:
            if any(start <= c.when < start + span for start in starts):
                d = c.source
                r = policy.regions[d.region]
                day = d.instant.astimezone(ZoneInfo(r.zone)).date()
                local = Fraction(r.send_cents[CHANNELS.index(d.channel)], 100)
                result -= sign * float(local / policy.fx(r.currency, day))
    return result
