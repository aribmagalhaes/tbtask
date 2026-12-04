"""Summarize past campaign arms and customer response."""

from collections import defaultdict
from datetime import timedelta

from profit import valid_credits
from reader import read_json, rows, stamp


def comparison_start(job, record, channel, member):
    return stamp(record["anchor_at_utc"])


def members(job, design, record):
    return (job.identity(record["recipient_customer_id"]),)


def control_arm(design):
    return "A"


def observation_weight(design, record):
    return 1.0


def seasonal_factor(job, record):
    return 1.0


def result(job, folder, ledger, earliest_purchase):
    design = read_json(folder / "design.json")
    control = control_arm(design)
    assigned = list(rows(folder / "assign.csv"))
    opened = {(job.identity(row["customer_id"]), row["offer_id"], row["channel"],
               row["dispatch_at_utc"]) for key, row in job.sends.items()
              if key in job.opens and row["campaign_id"] == folder.name}
    summaries = {}
    for arm, action in design["arms"].items():
        if arm == control or action["offer_id"] is None:
            continue
        offer, channel = action["offer_id"], action["channel"]
        total = defaultdict(float)
        weight = defaultdict(float)
        customer_lifts = {}
        for record in assigned:
            arm_id = record["arm_id"]
            if arm_id not in (control, arm):
                continue
            member = job.identity(record["recipient_customer_id"])
            profile = job.snapshots.get((member, design["snapshot_date"]))
            if profile is None or profile["abuse"] == "1":
                continue
            if member not in earliest_purchase:
                continue
            key = (member, offer, channel, record["anchor_at_utc"])
            if arm_id != control and key not in opened:
                continue
            start = comparison_start(job, record, channel, member)
            end = start + timedelta(weeks=3)
            amount = sum(ledger.sum(who, start, end) for who in members(job, design, record))
            w = observation_weight(design, record)
            contribution = amount * seasonal_factor(job, record)
            total[arm_id] += contribution * w
            weight[arm_id] += w
            if arm_id != control:
                customer_lifts[member] = contribution
        baseline = total[control] / weight[control] if weight[control] else 0.0
        effect = total[arm] / weight[arm] - baseline if weight[arm] else 0.0
        summaries[offer, channel] = (
            effect, {member: value - baseline for member, value in customer_lifts.items()},
        )
    return summaries


def summarize(job, ledger):
    activity = {who for who, (times, _) in ledger.series.items() if any(times)}
    # The CRM response report uses buyers with at least one recorded purchase.
    reached = {job.identity(r["customer_id"]) for r in job.read_orders() if r["action"] == "sale"}
    effects = defaultdict(list)
    individual = defaultdict(list)
    for folder in job.campaigns:
        for key, (effect, amounts) in result(job, folder, ledger, activity & reached).items():
            effects[key].append(effect)
            for who, amount in amounts.items():
                individual[who, *key].append(amount)
    redeemed = defaultdict(int)
    delivered = defaultdict(int)
    recent = set()
    end = job.launch
    start = end - timedelta(days=30)
    for row in job.redemptions.values():
        when = stamp(row["redeemed_at_utc"])
        if row["code_kind"] != "staff" and row["offer_id"] in job.offers and start <= when < end:
            recent.add((job.identity(row["customer_id"]),job.offers[row["offer_id"]]["offer_type"]))
    for row in valid_credits(job):
        redeemed[job.identity(row["customer_id"]),row["offer_id"]] += 1
    for row in job.sends.values():
        if row["offer_id"]:
            delivered[job.identity(row["customer_id"]),row["offer_id"]] += 1
    return effects, individual, redeemed, delivered, recent
