"""Rank campaign audiences using the CRM response report."""

from dataclasses import dataclass
from statistics import fmean

from profit import CHANNELS, send_cost


@dataclass(frozen=True, slots=True)
class Candidate:
    customer: str
    offer: str
    channel: str
    mailing: str
    household: str
    discount: bool
    risk: bool
    cents: int
    score: float
    estimate: float


def priority(rate, forecast):
    return rate + 0.001 * forecast


def candidates(job, summary):
    effects, personal, redeemed, delivered, recent = summary
    for who in set(job.current):
        row = job.current[who]
        if who in job.suppressed or not row["tenure_days"]:
            continue
        for offer_id, offer in job.offers.items():
            if int(row["tenure_days"]) < int(offer["min_tenure_days"]):
                continue
            discount = offer["offer_type"] in ("coupon", "points_boost")
            if (who, offer["offer_type"]) in recent:
                continue
            if offer["excluded_categories"]:
                import json
                if not row["category_shares"]:
                    continue
                shares = json.loads(row["category_shares"])
                if any(shares[k] > 0 for k in offer["excluded_categories"].split("|")):
                    continue
            for channel in CHANNELS:
                if not job.permitted(who, channel):
                    continue
                region = row["mailing_region_id"]
                estimate = fmean(personal.get((who,offer_id,channel))
                                 or effects.get((offer_id,channel)) or (0.0,))
                numerator = redeemed.get((who,offer_id),0)
                denominator = delivered.get((who,offer_id),0) + 1
                rate = numerator / denominator
                cents = int(offer["reserve_cents"]) + round(send_cost(job,region,channel,job.launch)*100)
                yield Candidate(who,offer_id,channel,region,row["household_id"],discount,
                                row["at_risk"]=="1",cents,priority(rate,estimate),estimate)
