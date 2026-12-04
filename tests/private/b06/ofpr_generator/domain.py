"""Typed private retailer, contact, and opportunity data."""

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from fractions import Fraction as F
from pathlib import Path
from zoneinfo import ZoneInfo


CHANNELS = ("email", "push", "post")
DAY = timedelta(days=1)
WEEK = 7 * DAY
UTC_ORIGIN = datetime(2024, 1, 3, 12, tzinfo=UTC)


@dataclass(frozen=True, slots=True)
class Region:
    key: str
    zone: str
    currency: str
    postal_days: int
    send_cents: tuple[int, int, int]


@dataclass(frozen=True, slots=True)
class Store:
    key: str
    region: str
    zone: str
    day_first: bool
    grouped: bool
    shipping_threshold: int
    shipping_charge: int


@dataclass(frozen=True, slots=True)
class Offer:
    key: str
    kind: str
    reserve: int
    minimum_tenure: int
    excluded_categories: tuple[str, ...] = ()
    exclusions: tuple[str, ...] = ()
    face: int | None = None
    rate: F | None = None
    cap: int | None = None
    points: int = 0
    liability: int = 0
    breakage: F = F(0)
    appeal: int = 100
    wear: int = 20


@dataclass(frozen=True, slots=True)
class Profile:
    customer: str
    household: str
    mailing: str
    billing: str
    tenure: int | None
    recency: int | None
    frequency: int | None
    spend: int | None
    category_a: F | None
    optins: tuple[bool, bool, bool]
    vulnerable: bool
    abuse: bool
    dormant: bool = False


@dataclass(frozen=True, slots=True)
class Dispatch:
    key: str
    customer: str
    offer: str | None
    channel: str
    instant: datetime
    region: str
    campaign: str = ""


@dataclass(frozen=True, slots=True)
class Opportunity:
    key: str
    customer: str
    instant: datetime
    store: Store
    category: str
    baseline: int
    premium: int
    low_basket: int
    high_basket: int
    margin_rates: tuple[F, F]
    fx: F


@dataclass(frozen=True, slots=True)
class Limits:
    budget: int
    post: int
    push_daily: int
    push_days: int
    contact_days: int
    contact_cap: int
    minima: dict[str, F]
    risk: F


@dataclass(frozen=True, slots=True)
class Policy:
    key: str
    launch: datetime
    observed: datetime
    regions: dict[str, Region]
    stores: dict[str, Store]
    offers: dict[str, Offer]
    seasons: dict[date, str]
    margins: dict[str, tuple[tuple[date, F], ...]]
    rates: dict[tuple[str, date], F]
    sale_weeks: frozenset[date]
    limits: Limits
    flavour: int
    window_weeks: int
    return_lag: int
    contract_version: int
    maximum_customers: int
    maximum_campaigns: int

    def fx(self, currency: str, day: date) -> F:
        return F(1) if currency == "USD" else self.rates[currency, day.replace(day=1)]

    def margin_rate(self, category: str, day: date) -> F:
        return next(rate for effective, rate in reversed(self.margins[category]) if effective <= day)

    def season(self, day: date) -> str:
        return self.seasons[sunday(day)]


def sunday(day: date) -> date:
    return day - timedelta(days=(day.weekday() + 1) % 7)


def utc_text(instant: datetime) -> str:
    return instant.strftime("%Y-%m-%dT%H:%M:%SZ")


def make_policy(seed: int, *, offers: int = 5, region_count: int = 2, config: Path) -> Policy:
    """Create public commercial terms and private retailer effects reproducibly."""
    import json
    from random import Random

    settings = json.loads(config.read_text())
    if not 4 <= offers <= settings["retailers"]["maximum_offers"]:
        raise ValueError("offer count outside supported generator design")
    if not 2 <= region_count <= settings["retailers"]["maximum_regions"]:
        raise ValueError("region count outside supported generator design")
    rng = Random(seed ^ 0x635AB)
    launch = datetime(2025, 12, 10, tzinfo=UTC)
    observed = launch - DAY
    region_specs = [
        ("America/New_York", "USD"), ("Europe/Paris", "EUR"),
        ("America/Los_Angeles", "USD"), ("Asia/Tokyo", "JPY"),
        ("America/Toronto", "CAD"), ("Europe/London", "GBP"),
    ]
    regions = {}
    stores = {}
    for index, (zone, currency) in enumerate(region_specs[:region_count]):
        key = f"r{index + 1:02}"
        regions[key] = Region(key, zone, currency, 3 + index % 3, (
            11 + index * 7, 19 + index * 7, 167 + index * 31,
        ))
        store = f"s{index + 1:02}"
        stores[store] = Store(store, key, zone, bool(index % 2), bool(index % 2),
                              4900 + 100 * index, 510 + 40 * index)
    catalog = {}
    kinds = ("coupon", "coupon", "points_boost", "free_shipping")
    for index in range(offers):
        key = f"o{index + 1:03}"
        form = index % len(kinds)
        other = (f"o{index + 2:03}",) if index % 7 == 0 and index + 1 < offers else ()
        kwargs = (
            {"face": 395 + 13 * index} if form == 0 else
            {"rate": F(12 + index % 9, 100), "cap": 775 + 20 * index} if form == 1 else
            {"points": 420 + 3 * index, "liability": 2, "breakage": F(31 + index % 16, 100)} if form == 2 else {}
        )
        catalog[key] = Offer(
            key, kinds[form], 47 + 13 * (index % 11), 20 + 10 * (index % 5),
            ("b",) if index % 11 == 10 else (), other, appeal=rng.randrange(81, 127),
            wear=rng.randrange(14, 30), **kwargs,
        )
    seasons = {}
    day = date(2023, 12, 24)
    while day <= date(2027, 1, 1):
        seasons[day] = "s1" if day.month in (2, 3, 7, 8, 12) else "s2"
        day += timedelta(days=7)
    rates = {}
    for year in range(2023, 2028):
        for month in range(1, 13):
            for name in ("EUR", "JPY", "CAD", "GBP"):
                scale = 10_000 if name == "JPY" else 100
                rates[name, date(year, month, 1)] = F(
                    scale + rng.randrange(-scale // 5, scale // 5 + 1), 100,
                )
    margins = {
        cat: ((date(2023, 12, 1), F(base, 100)),
              (date(2025, 2, 13), F(base - 7, 100)),
              (date(2025, 5, 17), F(base + 5, 100)))
        for cat, base in (("a", 43 + seed % 3), ("b", 32 + seed % 5))
    }
    limits = Limits(670 + seed % 211, 2, 1, 3, 10, 2,
                    {key: F(1, 6 * region_count) for key in regions}, F(2, 5))
    return Policy(f"r{seed:08x}", launch, observed, regions, stores, catalog, seasons,
                  margins, rates, frozenset({date(2025, 3, 9), date(2025, 6, 29)}),
                  limits, rng.randrange(0, 13), settings["profit"]["window_weeks"],
                  settings["profit"]["maximum_return_lag_days"], settings["contract_version"],
                  settings["retailers"]["maximum_customers"], settings["retailers"]["maximum_campaigns"])


def opportunity(policy: Policy, p: Profile, instant: datetime) -> Opportunity:
    """Define deterministic shopping-occasion covariates before exposure."""
    stores = tuple(policy.stores.values())
    choice = (int(p.customer[1:]) + (instant - UTC_ORIGIN).days // 7) % 5
    preferred = next(store for store in stores if store.region == p.mailing)
    store = stores[(stores.index(preferred) + int(choice == 2)) % len(stores)]
    local = instant.astimezone(ZoneInfo(store.zone)).date()
    mix = int(100 * (p.category_a if p.category_a is not None else F(1, 2)))
    frequency = p.frequency or 0
    recency = p.recency if p.recency is not None else 34
    tenure = p.tenure or 0
    spend = (p.spend or 0) // 100
    warmth = 18 if policy.season(local) == "s1" else -9
    baseline = 108 + min(13, frequency) * 13 + max(0, 50 - recency) // 2
    baseline += min(600, tenure) // 40 + warmth + 4 * sum(p.optins)
    baseline += min(5, spend // 200) * (7 if mix >= 55 else 3)
    premium = 190 + min(535, spend) // 3 + mix // 4 + policy.flavour
    size = 1880 + 90 * min(frequency, 12) + 10 * (spend % 45) + 30 * choice
    category = "a" if (choice * 21 + (7 if policy.season(local) == "s1" else 0)) < mix else "b"
    r = policy.regions[store.region]
    alt = "b" if category == "a" else "a"
    return Opportunity(f"{p.customer}-{(instant - UTC_ORIGIN).days}", p.customer, instant,
                       store, category, baseline, premium, size, size + 2120 + 40 * choice,
                       (policy.margin_rate(category, local), policy.margin_rate(alt, local)),
                       policy.fx(r.currency, local))


def shopping_times(start: datetime, end: datetime):
    """Yield the invariant weekly opportunity grid over a half-open interval."""
    ticks, remainder = divmod(start - UTC_ORIGIN, WEEK)
    event = UTC_ORIGIN + (ticks + bool(remainder)) * WEEK
    while event < end:
        yield event
        event += WEEK
