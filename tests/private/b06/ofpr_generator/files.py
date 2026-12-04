"""Materialize a deterministic retailer with the frozen public file schemas."""

import csv
import json
from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from fractions import Fraction as F
from pathlib import Path
from random import Random
from zoneinfo import ZoneInfo

import numpy as np

from .accounts import amount, purchase_rows, supplemental_redemption
from .campaigns import WAVES, build_campaigns, populations
from .contamination import aliases, historical_contacts, historical_id, launch_bookings
from .domain import CHANNELS, DAY, Dispatch, make_policy, opportunity, utc_text
from .simulator import Purchase, draw_history

COLUMNS = {
    "people": "customer_id household_id snapshot_date tenure_days recency_days frequency spend category_shares mailing_region_id billing_region_id email_opt_in push_opt_in post_opt_in at_risk abuse",
    "offers": "offer_id offer_type face_value rate cap points liability_per_point breakage reserve_cents min_tenure_days excluded_categories excluded_offers",
    "calendar": "kind date key value",
    "merges": "old_id new_id",
    "suppress": "customer_id date",
    "scheduled": "contact_id customer_id offer_id channel dispatch_at_utc",
    "contacts": "send_id customer_id campaign_id offer_id channel dispatch_at_utc mailing_region_id",
    "assign": "unit_id recipient_customer_id arm_id stratum_id assigned_at_utc anchor_at_utc",
    "opens": "open_id send_id opened_at_utc",
    "redemptions": "redemption_id campaign_id customer_id store_id order_id offer_id code code_kind redeemed_at_utc",
    "orders": "store_id order_id line_id revision batch_id action customer_id local_time utc_offset_minutes changed_at_utc category_id amount",
    "returns": "store_id order_id line_id returned_at_utc",
}


@dataclass(slots=True)
class Generated:
    path: Path
    policy: object
    past: tuple
    current: tuple
    controls: tuple
    bookings: tuple
    suppression: frozenset
    campaigns: list
    observed: dict


def fraction_text(n: F) -> str:
    return format(Decimal(n.numerator) / Decimal(n.denominator), "f")


def write_csv(path, schema, rows, variant):
    columns = COLUMNS[schema].split()
    positions = list(range(len(columns)))
    if variant % 3 == 1:
        positions = positions[-1:] + positions[:-1]
    elif variant % 3 == 2:
        positions.reverse()
    with path.open("w", encoding="utf-8-sig" if variant % 5 == 0 else "utf-8", newline="") as f:
        writer = csv.writer(f, lineterminator="\r\n" if variant % 2 else "\n")
        writer.writerow(columns[index] for index in positions)
        for row in rows:
            if len(row) != len(positions):
                raise ValueError(f"{path.name}: record width {len(row)} does not match schema")
            writer.writerow(row[index] for index in positions)


def write_json(path, data, bom=False):
    path.write_text(json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n",
                    encoding="utf-8-sig" if bom else "utf-8")


def person_row(p, key, date):
    share = p.category_a
    return (
        key, p.household, date.isoformat(), p.tenure, p.recency, p.frequency,
        None if p.spend is None else amount(p.spend),
        None if share is None else f'{{"a":{fraction_text(share)},"b":{fraction_text(1 - share)}}}',
        p.mailing, p.billing, *map(int, p.optins), int(p.vulnerable), int(p.abuse),
    )


def send_row(d, who):
    return d.key, who, d.campaign, d.offer, d.channel, utc_text(d.instant), d.region


def offer_rows(policy):
    for o in policy.offers.values():
        yield (
            o.key, o.kind, None if o.face is None else amount(o.face),
            None if o.rate is None else fraction_text(o.rate), None if o.cap is None else amount(o.cap),
            o.points or None, amount(o.liability) if o.kind == "points_boost" else None,
            fraction_text(o.breakage) if o.kind == "points_boost" else None, o.reserve,
            o.minimum_tenure, "|".join(o.excluded_categories), "|".join(o.exclusions),
        )


def export_policy(root, policy, seed):
    write_json(root / "retailer.json", {
        "format_version": policy.contract_version, "home_currency": "USD",
        "category_ids": ["a", "b"], "observed_through_utc": utc_text(policy.observed),
        "regions": {r.key: {"timezone": r.zone, "currency": r.currency,
                           "postal_days": r.postal_days, "send_cost": {
                               c: v / 100 for c, v in zip(CHANNELS, r.send_cents, strict=True)
                           }} for r in policy.regions.values()},
        "stores": {s.key: {"region_id": s.region, "timezone": s.zone,
                          "date_format": "day_first" if s.day_first else "iso",
                          "grouped_amounts": s.grouped, "shipping_threshold": s.shipping_threshold / 100,
                          "shipping_charge": s.shipping_charge / 100} for s in policy.stores.values()},
    }, bom=seed % 2 == 0)
    limits = policy.limits
    write_json(root / "limits.json", {
        "budget_cents": limits.budget, "postal_capacity": limits.post,
        "push_daily_capacity": limits.push_daily, "push_days": limits.push_days,
        "contact_period_days": limits.contact_days, "contact_cap": limits.contact_cap,
        "region_min": {key: [r.numerator, r.denominator] for key, r in limits.minima.items()},
        "at_risk_max": [limits.risk.numerator, limits.risk.denominator],
    })
    calendar = [("launch", policy.launch.date().isoformat(), "campaign", policy.season(policy.launch.date()))]
    calendar.extend(("season", day.isoformat(), "local", season) for day, season in policy.seasons.items())
    calendar.extend(("margin", day.isoformat(), cat, fraction_text(rate))
                    for cat, regimes in policy.margins.items() for day, rate in regimes)
    currencies = {r.currency for r in policy.regions.values()} - {"USD"}
    calendar.extend(("fx", day.isoformat(), currency, fraction_text(rate))
                    for (currency, day), rate in policy.rates.items() if currency in currencies)
    write_csv(root / "calendar.csv", "calendar", calendar, seed + 1)
    write_csv(root / "offers.csv", "offers", offer_rows(policy), seed + 2)


def odd_lots(policy, profile):
    """Independent one-off cash transactions for clock and representation coverage."""
    store_keys = tuple(policy.stores)
    cases = (
        (datetime(2024, 11, 3, 5, 30, tzinfo=UTC), store_keys[0], 3900, (0, 4)),
        (datetime(2024, 11, 3, 6, 30, tzinfo=UTC), store_keys[0], 5190, (3, 0)),
        (datetime(2024, 11, 20, 15, tzinfo=UTC), store_keys[1], 188800, (1, 5)),
    )
    for index, (when, store_id, basket, modes) in enumerate(cases):
        event = opportunity(policy, profile, when)
        store = policy.stores[store_id]
        local_date = when.astimezone(ZoneInfo(store.zone)).date()
        alternate = "b" if event.category == "a" else "a"
        event = replace(event, key=f"{event.key}-p{index}", store=store,
                        margin_rates=(policy.margin_rate(event.category, local_date),
                                      policy.margin_rate(alternate, local_date)),
                        fx=policy.fx(policy.regions[store.region].currency, local_date))
        yield Purchase(event, basket, modes, ())


def generate(root, config, seed, *, size=18, campaign_count=8, offer_count=5,
             region_count=2, units_per_campaign=None):
    """Write one private retailer tree and retain the independent realized trace."""
    policy = make_policy(seed, offers=offer_count, region_count=region_count, config=config)
    if not 4 <= size <= policy.maximum_customers:
        raise ValueError("customer count outside supported generator design")
    path = Path(root) / policy.key
    path.mkdir(parents=True, exist_ok=False)
    export_policy(path, policy, seed)
    past, current = populations(policy, seed, size)
    campaigns = build_campaigns(policy, past, seed, campaign_count, units_per_campaign)
    name_map = aliases(past)
    calendar_wave = {c.snapshot: c.wave for c in campaigns}
    born = WAVES[0] + 2 * DAY
    snaps = [
        person_row(p, historical_id(p.customer, name_map, wave), day)
        for day, wave in sorted(calendar_wave.items())
        for p in (past if wave else past[:-1])
    ]
    snaps.append(person_row(past[-1], past[-1].customer, born.date()))
    target = current if size < 9 else current[:-1]
    for p in current[len(target):]:
        snaps.append(person_row(p, p.customer, policy.launch.date()))
    write_csv(path / "customers.csv", "people", snaps, seed)
    write_csv(path / "newlist.csv", "people",
              (person_row(p, p.customer, policy.launch.date()) for p in target), seed + 3)
    write_csv(path / "merges.csv", "merges", name_map, seed + 4)
    suppression = frozenset(p.customer for index, p in enumerate(current) if index % 19 == 4)
    write_csv(path / "suppress.csv", "suppress",
              ((historical_id(who, name_map, 0), policy.launch.date().isoformat())
               for who in sorted(suppression)), seed + 5)
    bookings = launch_bookings(policy, current, seed)
    write_csv(path / "scheduled.csv", "scheduled",
              ((d.key, d.customer, d.offer, d.channel, utc_text(d.instant)) for d in bookings), seed + 6)
    traffic = list(historical_contacts(policy, past, campaigns, seed))
    for i, p in enumerate(past[:-1]):
        if (i + seed) % 4 == 0:
            traffic.append(Dispatch(f"t{i + 1:08}", p.customer,
                                    tuple(policy.offers)[i % len(policy.offers)], "email",
                                    policy.launch - 24 * DAY, p.mailing))
    write_csv(path / "contacts.csv", "contacts",
              (send_row(d, historical_id(d.customer, name_map, 0)) for d in traffic), seed + 7)
    by_house = defaultdict(list)
    for p in past:
        by_house[p.household].append(p)
    combined = (*traffic, *(send for c in campaigns for send in c.sends))
    households = {p.customer: p.household for p in past}
    house_sends = defaultdict(list)
    for d in combined:
        house_sends[households[d.customer]].append(d)
    start = WAVES[0] - 27 * DAY
    end = policy.observed + timedelta(seconds=1)
    rng = np.random.default_rng(seed ^ 0x5C7FC1)
    starts = {past[-1].customer: born}
    order_facts, open_facts = [], {}
    for hh, people in by_house.items():
        facts, opened = draw_history(policy, people, house_sends[hh], start, end, rng, starts)
        order_facts.extend(facts)
        open_facts.update(opened)
    # The first experiment sees post-allocation activity by the new account.
    order_facts.extend(odd_lots(policy, past[-1]))
    dispatches = {d.key: d for d in combined}
    by_campaign = {c.key: c for c in campaigns}
    selected_leak = selected_staff = False
    excluded_charges = []
    row_rng = Random(seed ^ 0x33D91)
    for purchase in order_facts:
        who = purchase.event.customer
        first = row_rng.randrange(len(campaigns))
        copies = [first]
        if row_rng.randrange(11) == 0:
            copies.append((first + 1) % len(campaigns))
        extra = []
        if not selected_leak and who == past[-1].customer and purchase.event.instant >= born:
            extra.append((campaigns[0].key, "leaked"))
            selected_leak = True
        if not selected_staff and who == past[0].customer:
            extra.append(("", "staff"))
            selected_staff = True
        excluded_charges.extend((who, purchase.event.instant, next(iter(policy.offers)), kind)
                                for _, kind in extra)
        for export_index in copies:
            campaign = campaigns[export_index]
            raw = historical_id(who, name_map, campaign.wave)
            orders, returns, redemptions = purchase_rows(policy, purchase, raw, seed, export_index)
            campaign.orders.extend(orders)
            campaign.returns.extend(returns)
            campaign.redemptions.extend(redemptions)
            campaign.redemptions.extend(
                supplemental_redemption(policy, purchase, raw, seed, origin, kind) for origin, kind in extra
            )
    opens_hidden = 0
    for key, seen in open_facts.items():
        d = dispatches[key]
        target_campaign = by_campaign[d.campaign] if d.campaign else campaigns[0]
        when = seen + timedelta(hours=1)
        if any(a <= when < b for a, b in target_campaign.gaps):
            opens_hidden += 1
            continue
        target_campaign.opens.append((f"n{key}", key, utc_text(when)))
    campaign_dir = path / "campaigns"
    campaign_dir.mkdir()
    for index, campaign in enumerate(campaigns):
        out = campaign_dir / campaign.key
        out.mkdir()
        write_json(out / "design.json", campaign.design(), bom=index % 5 == 3)
        variant = seed + index
        write_csv(out / "assign.csv", "assign", (
            (historical_id(a.unit, name_map, campaign.wave) if campaign.unit == "customer" else a.unit,
             historical_id(a.recipient, name_map, campaign.wave), a.arm, a.stratum,
             utc_text(a.assigned), utc_text(a.anchor)) for a in campaign.assigns
        ), variant)
        write_csv(out / "sends.csv", "contacts",
                  (send_row(d, historical_id(d.customer, name_map, campaign.wave)) for d in campaign.sends),
                  variant + 1)
        for filename in ("opens", "orders", "returns", "redemptions"):
            rows = getattr(campaign, filename)
            row_rng.shuffle(rows)
            write_csv(out / f"{filename}.csv", filename, rows, variant + 2)
    trace = {
        "purchases": order_facts, "dispatches": combined, "name_map": name_map,
        "seed": seed, "opens_hidden": opens_hidden, "staff_inserted": selected_staff,
        "leak_inserted": selected_leak, "launch_target": target,
        "excluded_charges": excluded_charges,
    }
    return Generated(path, policy, past, current, tuple(traffic), bookings,
                     suppression, campaigns, trace)
