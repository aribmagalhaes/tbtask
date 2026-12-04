"""Read the retailer's CRM exports."""

import csv
import json
from collections import defaultdict
from datetime import UTC, datetime
from decimal import Decimal


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"), parse_float=Decimal)


def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        yield from csv.DictReader(stream)


def stamp(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def local_order(row, store):
    value = row["local_time"]
    if store["date_format"] == "day_first":
        try:
            clock = datetime.strptime(value, "%m/%d/%YT%H:%M:%S")
        except ValueError:
            clock = datetime.strptime(value, "%d/%m/%YT%H:%M:%S")
    else:
        clock = datetime.fromisoformat(value)
    return clock.replace(tzinfo=UTC), clock.date()


def order_amount(value):
    return float(value.split(",")[0]) if value else 0.0


class Retailer:
    """One collection of CRM lists and campaign exports."""

    def __init__(self, path):
        self.path = path
        self.retailer = read_json(path / "retailer.json")
        self.limits = read_json(path / "limits.json")
        self.offers = {row["offer_id"]: row for row in rows(path / "offers.csv")}
        self.calendar = {(r["kind"], r["date"], r["key"]): r["value"]
                         for r in rows(path / "calendar.csv")}
        self.launch = next(stamp(day + "T00:00:00Z") for kind, day, key in self.calendar
                           if kind == "launch" and key == "campaign")
        self.merges = {}
        self.current = {r["customer_id"]: r for r in rows(path / "newlist.csv")}
        self.snapshots = {}
        self.latest = {}
        self.households = defaultdict(list)
        for row in rows(path / "customers.csv"):
            who = self.identity(row["customer_id"])
            day = row["snapshot_date"]
            self.snapshots[who, day] = row
            self.households[row["household_id"], day].append(who)
            if who not in self.latest or day > self.latest[who]["snapshot_date"]:
                self.latest[who] = row
        self.suppressed = {self.identity(list(r.values())[1])
                           for r in rows(path / "suppress.csv")}
        self.bookings = list(rows(path / "scheduled.csv"))
        self.campaigns = tuple(sorted((path / "campaigns").iterdir()))
        self.sends = {}
        self.opens = set()
        self.redemptions = {}
        self.returns = {}
        for folder in self.campaigns:
            for row in rows(folder / "sends.csv"):
                self.sends[row["send_id"]] = row
            for row in rows(folder / "opens.csv"):
                self.opens.add(row["send_id"])
            for row in rows(folder / "redemptions.csv"):
                self.redemptions[row["redemption_id"]] = row
            for row in rows(folder / "returns.csv"):
                key = tuple(row[k] for k in ("store_id", "order_id", "line_id"))
                self.returns[key] = row["returned_at_utc"]

    def identity(self, value):
        while value in self.merges:
            value = self.merges[value]
        return value

    def permitted(self, who, channel):
        row = self.latest.get(who, self.current[who])
        return row[f"{channel}_opt_in"] == "1"

    def read_orders(self):
        exports = {index: row for index, row in enumerate(self.order_rows())}
        return exports.values()

    def order_rows(self):
        for campaign in self.campaigns:
            yield from rows(campaign / "orders.csv")
