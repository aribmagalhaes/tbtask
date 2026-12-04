"""Independent randomized campaign assignments, cohorts, and dispatch logs."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from fractions import Fraction as F
from itertools import product
from random import Random

from .domain import CHANNELS, DAY, Dispatch, Profile, utc_text

WAVES = (
    datetime(2024, 10, 30, 7, 30, tzinfo=UTC),
    datetime(2025, 1, 15, 7, 30, tzinfo=UTC),
    datetime(2025, 3, 6, 7, 30, tzinfo=UTC),
    datetime(2025, 6, 25, 7, 30, tzinfo=UTC),
)


@dataclass(frozen=True, slots=True)
class Assignment:
    unit: str
    recipient: str
    arm: str
    stratum: str
    assigned: datetime
    anchor: datetime


@dataclass(slots=True)
class Campaign:
    key: str
    wave: int
    snapshot: object
    unit: str
    control: str
    arms: dict
    strata: dict
    gaps: tuple
    assigns: list
    sends: list
    opens: list
    orders: list
    returns: list
    redemptions: list

    def design(self):
        return {
            "unit": self.unit, "snapshot_date": self.snapshot.isoformat(),
            "control_arm_id": self.control, "arms": self.arms, "strata": self.strata,
            "open_tracking_gaps": [[utc_text(start), utc_text(end)] for start, end in self.gaps],
        }


def probabilities(arms, control, holdout, motif):
    candidates = [arm for arm in arms if arm != control]
    ranks = [7 + (index * 3 + motif) % 8 for index in range(len(candidates))]
    total = sum(ranks)
    p = {control: holdout}
    p.update({key: (1 - holdout) * F(weight, total)
              for key, weight in zip(candidates, ranks, strict=True)})
    return {key: [ratio.numerator, ratio.denominator] for key, ratio in p.items()}


def draw_arm(rng, probabilities):
    from math import lcm

    denominator = lcm(*(den for _, den in probabilities.values()))
    ticket = rng.randrange(denominator)
    for arm, (num, den) in probabilities.items():
        ticket -= num * (denominator // den)
        if ticket < 0:
            return arm
    raise AssertionError("inconsistent arm weights")


def populations(policy, seed, count):
    rng = Random(seed ^ 0x6F024)
    homes = tuple(policy.regions.keys())
    prior, current = [], []
    for index in range(count):
        household = f"h{index // 3 + 1:07}"
        customer = f"c{index + 1:07}"
        mailing = homes[(index // 2 + seed) % len(homes)]
        billing = homes[(index * 3 + seed + (index % 3 == 0)) % len(homes)]
        band = (index + seed) % 4
        frequency = (10, 4, 2, 6)[band]
        tenure = (415, 315, 510, 205)[band] + 10 * rng.randrange(4)
        recency = (7, 62, 26, 31)[band] + rng.randrange(5)
        dormant = index % 17 == 8
        if dormant:
            recency, frequency = 101, 0
        spend = (68000, 33000, 14500, 38000)[band] + rng.randrange(3400)
        if dormant:
            spend = 0
        category = F(1) if index % 23 == 15 else F(25 + (index * 11 + seed) % 66, 100)
        optins = (True, index % 5 != 1, index % 6 != 3)
        known = (index == 0 or index % 11 != 7)
        row = Profile(customer, household, mailing, billing, tenure if known else None,
                      recency, frequency, spend, category if known else None,
                      optins, index % 5 == 1, index % 13 == 4, dormant)
        prior.append(row)
        active_optins = (index % 19 != 12, not optins[1] if index % 7 == 1 else optins[1], optins[2])
        current.append(Profile(
            customer, household, mailing, billing, row.tenure, recency, frequency, spend,
            row.category_a, active_optins, row.vulnerable, row.abuse, dormant,
        ))
    return tuple(prior), tuple(current)


def build_campaigns(policy, past, seed, campaign_count, units_per_campaign=None):
    if not 4 <= campaign_count <= policy.maximum_campaigns:
        raise ValueError("campaign count outside supported generator design")
    households = {}
    # The final customer joins after the first allocation and is outside those rosters.
    for p in past:
        households.setdefault(p.household, []).append(p)
    answer = []
    for ordinal in range(campaign_count):
        wave = ordinal % len(WAVES)
        replication = ordinal // len(WAVES)
        anchor = WAVES[wave] + replication % 3 * 3 * DAY
        key = f"k{ordinal + 1:04}"
        unit = "customer" if replication % 2 == 0 and wave % 3 != 1 else "household"
        control = "B" if ordinal == 2 else "A"
        names = ("A" if control == "B" else "B",)
        products = tuple(product(policy.offers, CHANNELS))
        arm_names = (*names, *(f"x{i + 1:03}" for i in range(len(products) - 1)))
        arms = {control: {"offer_id": None, "channel": None}}
        arms.update({arm: {"offer_id": offer, "channel": channel}
                     for arm, (offer, channel) in zip(arm_names, products, strict=True)})
        snapshot = WAVES[wave].date()
        stratum_values = (("g1", F(2, 100), F(19, 100)), ("g2", F(1, 2), F(31, 100)))
        strata = {}
        for s, initial, changed in stratum_values:
            start = [{"effective_from": snapshot.isoformat(),
                      "probabilities": probabilities(arms, control, initial, wave)}]
            if ordinal % 2 == 0:
                start.append({"effective_from": (anchor + 2 * DAY).date().isoformat(),
                              "probabilities": probabilities(arms, control, changed, wave + 1)})
            strata[s] = start
        gaps = ((anchor, anchor + 2 * DAY),) if ordinal == 0 else ()
        case = Campaign(key, wave, snapshot, unit, control, arms, strata, gaps, [], [], [], [], [], [])
        rng = Random((seed << 16) ^ (ordinal + 1) * 0x17F935)
        eligible = past if wave > 0 else past[:-1]
        if unit == "customer":
            units = [(p.customer, p) for p in eligible]
        else:
            available = {p.customer for p in eligible}
            units = []
            for home, members in households.items():
                nominated = [p for p in members if p.customer in available]
                if nominated:
                    units.append((home, nominated[(ordinal + int(home[1:])) % len(nominated)]))
        if units_per_campaign is not None and len(units) > units_per_campaign:
            units = [units[i] for i in sorted(rng.sample(range(len(units)), units_per_campaign))]
        for index, (unit_id, p) in enumerate(units):
            stratum = "g1" if (p.frequency or 0) >= 6 else "g2"
            when = anchor + (3 * DAY if index % 2 else timedelta())
            blocks = strata[stratum]
            block = blocks[-1] if len(blocks) > 1 and index % 2 else blocks[0]
            arm = draw_arm(rng, block["probabilities"])
            case.assigns.append(Assignment(unit_id, p.customer, arm, stratum, when - timedelta(minutes=12), when))
            if arm != control:
                specification = arms[arm]
                case.sends.append(Dispatch(f"d{ordinal + 1:04}-{index + 1:08}", p.customer,
                                           specification["offer_id"], specification["channel"],
                                           when, p.mailing, key))
        answer.append(case)
    return answer
