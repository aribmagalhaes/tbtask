"""Aggregate transactions and contact costs for campaign summaries."""

from bisect import bisect_left
from collections import defaultdict
from datetime import timedelta
from zoneinfo import ZoneInfo

from reader import local_order, order_amount, stamp

CHANNELS = ("email", "push", "post")


def fx(job, region, date):
    currency = job.retailer["regions"][region]["currency"]
    if currency == job.retailer["home_currency"]:
        return 1.0
    return float(job.calendar["fx", date.replace(day=1).isoformat(), currency])


def send_cost(job, region, channel, instant):
    context = job.retailer["regions"][region]
    day = instant.astimezone(ZoneInfo(context["timezone"])).date()
    return float(context["send_cost"][channel]) / fx(job, region, day)


def nominal_charge(offer, store, basket):
    kind = offer["offer_type"]
    if kind == "free_shipping":
        return float(store["shipping_charge"]) if basket < float(store["shipping_threshold"]) else 0.0
    if kind == "points_boost":
        return int(offer["points"]) * float(offer["liability_per_point"]) * (1 - float(offer["breakage"]))
    if offer["face_value"]:
        return float(offer["face_value"])
    return min(float(offer["rate"]) * basket, float(offer["cap"]))


def order_key(row):
    return tuple(row[k] for k in ("store_id", "order_id", "line_id"))


def order_facts(job):
    history = {}
    for row in job.read_orders():
        key = order_key(row)
        batch = row["batch_id"]
        revisions = history.setdefault((*key, batch), {})
        revisions[int(row["revision"])] = row
    return history


def line_value(job, row, purchase, day):
    if row["action"] == "void":
        return 0.0
    amount = order_amount(row["amount"])
    region = job.retailer["stores"][row["store_id"]]["region_id"]
    return amount * fx(job, region, day)


def entries(job):
    atoms = defaultdict(lambda: defaultdict(float))
    orders = {}
    for (*key, _), versions in order_facts(job).items():
        row = versions[max(versions)]
        site = job.retailer["stores"][row["store_id"]]
        instant, day = local_order(row, site)
        who = job.identity(row["customer_id"])
        atoms[who][instant] += line_value(job, row, instant, day)
        purchase = orders.setdefault(tuple(key[:2]), [instant, day, defaultdict(dict)])
        purchase[2][key[2]].update(versions)

    for row in job.sends.values():
        instant = stamp(row["dispatch_at_utc"])
        who = job.identity(row["customer_id"])
        offer = job.offers.get(row["offer_id"])
        amount = 0.0
        if offer:
            context = job.retailer["regions"][row["mailing_region_id"]]
            store = next(s for s in job.retailer["stores"].values() if s["region_id"] in job.retailer["regions"])
            amount += nominal_charge(offer, store, 40.0) / fx(
                job, row["mailing_region_id"], instant.astimezone(ZoneInfo(context["timezone"])).date(),
            )
        atoms[who][instant] -= amount
    return Ledger(atoms)


def valid_credits(job):
    return (row for row in job.redemptions.values() if row["offer_id"] in job.offers)


class Ledger:
    """Prefix totals to support repeated campaign intervals."""

    def __init__(self, atoms):
        self.series = {}
        for customer, entries_by_time in atoms.items():
            entries = sorted(entries_by_time.items())
            running = [0.0]
            for _, amount in entries:
                running.append(running[-1] + amount)
            self.series[customer] = tuple(t for t, _ in entries), running

    def sum(self, customer, first, last):
        times, running = self.series.get(customer, ((), (0.0,)))
        return running[bisect_left(times, last)] - running[bisect_left(times, first)]
