"""Independent reader and accounting interpreter for generated retailer exports."""

import csv
import json
import re
from collections import Counter, defaultdict
from datetime import UTC, date, datetime, timedelta
from fractions import Fraction as F
from pathlib import Path
from zoneinfo import ZoneInfo

from .domain import CHANNELS, DAY

RETAILER_FILES = frozenset({
    "retailer.json", "limits.json", "calendar.csv", "customers.csv", "newlist.csv",
    "offers.csv", "merges.csv", "suppress.csv", "scheduled.csv", "contacts.csv", "campaigns",
})
CAMPAIGN_FILES = frozenset({
    "design.json", "assign.csv", "sends.csv", "orders.csv", "returns.csv", "opens.csv",
    "redemptions.csv",
})


def timestamp(s):
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)


def object_file(path):
    def pairs(items):
        out = dict(items)
        assert len(out) == len(items)
        return out
    return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=pairs, parse_float=F)


def table(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f, strict=True)
        assert reader.fieldnames and len(set(reader.fieldnames)) == len(reader.fieldnames), path
        rows = list(reader)
    assert all(None not in row and None not in row.values() for row in rows), path
    return rows


def freeze(value):
    return tuple(sorted(value.items()))


def add_unique(target, key, value):
    if key in target:
        assert target[key] == value, (key, "conflicting canonical repeats")
        return False
    target[key] = value
    return True


def merge_map(rows):
    direct = {row["old_id"]: row["new_id"] for row in rows}
    assert len(rows) == len(direct)
    terminal = {}
    for start in direct:
        seen = set()
        link = start
        while link in direct:
            assert link not in seen, "merge loop"
            seen.add(link)
            link = direct[link]
        terminal[start] = link
    return terminal


def wall_time(row, store):
    layout = "%d/%m/%YT%H:%M:%S" if store["date_format"] == "day_first" else "%Y-%m-%dT%H:%M:%S"
    wall = datetime.strptime(row["local_time"], layout)
    offset = timedelta(minutes=int(row["utc_offset_minutes"]))
    utc = (wall - offset).replace(tzinfo=UTC)
    converted = utc.astimezone(ZoneInfo(store["timezone"]))
    assert converted.replace(tzinfo=None) == wall and converted.utcoffset() == offset
    return utc, wall.date()


def end_delivery(send, regions):
    if send["channel"] != "post":
        return send["instant"]
    region = regions[send["mailing_region_id"]]
    zone = ZoneInfo(region["timezone"])
    shift = timedelta(days=region["postal_days"])
    wall = send["instant"].astimezone(zone).replace(tzinfo=None) + shift
    a, b = [wall.replace(tzinfo=zone, fold=fold).astimezone(UTC) for fold in (0, 1)]
    matches = [utc for utc in (a, b) if utc.astimezone(zone).replace(tzinfo=None) == wall]
    if matches:
        return min(matches)
    # During a positive jump the pre-transition offset yields the later UTC candidate.
    return max(a, b)


class Ledger:
    def __init__(self, path, config):
        files = Path(path)
        self.config = config
        assert {x.name for x in files.iterdir()} == RETAILER_FILES
        self.policy = object_file(files / "retailer.json")
        self.limits = object_file(files / "limits.json")
        self.regions, self.stores = self.policy["regions"], self.policy["stores"]
        self.observed = timestamp(self.policy["observed_through_utc"])
        self.traps = Counter()
        all_bytes = [p.read_bytes() for p in files.rglob("*") if p.is_file()]
        self.traps["bom"] = sum(blob.startswith(b"\xef\xbb\xbf") for blob in all_bytes)
        self.traps["crlf"] = sum(b"\r\n" in blob for blob in all_bytes)
        self.traps["reordered_header"] = int(
            next(iter(table(files / "newlist.csv")[0])) != "customer_id"
        )
        merge_rows = table(files / "merges.csv")
        self.alias = merge_map(merge_rows)
        self.traps["chained_alias"] = sum(row["new_id"] in self.alias for row in merge_rows)
        self.snapshots = self.people(table(files / "customers.csv"))
        self.targets = self.people(table(files / "newlist.csv"))
        assert set(self.alias.values()) <= {key[0] for key in (*self.snapshots, *self.targets)}
        self.traps["missing_feature"] = sum(
            not x["tenure_days"] or not x["category_shares"] for x in self.snapshots.values()
        )
        self.offers = {row["offer_id"]: row for row in table(files / "offers.csv")}
        self.suppression = table(files / "suppress.csv")
        self.bookings = table(files / "scheduled.csv")
        calendar = table(files / "calendar.csv")
        self.calendar = {(r["kind"], date.fromisoformat(r["date"]), r["key"]): r["value"] for r in calendar}
        assert len(self.calendar) == len(calendar)
        launch_records = [(source, value) for (kind, source, key), value in self.calendar.items()
                          if kind == "launch" and key == "campaign"]
        assert len(launch_records) == 1
        self.launch = timestamp(str(launch_records[0][0]) + "T00:00:00Z")
        assert set(day for _, day in self.targets) == {self.launch.date()}
        for r in self.regions.values():
            local_day = self.launch.astimezone(ZoneInfo(r["timezone"])).date()
            sunday = local_day - ((local_day.weekday() + 1) % 7) * DAY
            assert self.calendar["season", sunday, "local"] == launch_records[0][1]
        assert self.observed < self.launch
        self.sends, self.opens, self.purchases, self.credits, self.returns = {}, {}, {}, {}, {}
        self.assigns, self.designs, self.origin_roster = {}, {}, {}
        self.control_expectations = []
        for row in table(files / "contacts.csv"):
            assert not row["campaign_id"]
            self.read_send(row)
        for entry in sorted((files / "campaigns").iterdir()):
            assert {x.name for x in entry.iterdir()} == CAMPAIGN_FILES
            campaign = entry.name
            self.read_design(entry, campaign)
            for row in table(entry / "sends.csv"):
                assert row["campaign_id"] == campaign
                self.read_send(row)
            for row in table(entry / "opens.csv"):
                add_unique(self.opens, row["open_id"], row)
            for row in table(entry / "orders.csv"):
                self.read_purchase(row)
            for row in table(entry / "redemptions.csv"):
                who = self.canonical(row["customer_id"])
                assert who in self.known_people
                add_unique(self.credits, row["redemption_id"], dict(row, customer_id=who))
            for row in table(entry / "returns.csv"):
                self.read_return(row)
        self.validate_events()

    def canonical(self, person):
        return self.alias.get(person, person)

    @property
    def known_people(self):
        return {customer for customer, _ in self.snapshots.keys() | self.targets.keys()}

    def people(self, rows):
        out = {}
        for row in rows:
            who = self.canonical(row["customer_id"])
            key = (who, date.fromisoformat(row["snapshot_date"]))
            assert key not in out, key
            out[key] = row
        return out

    def check_season(self, instant, zone):
        day = instant.astimezone(ZoneInfo(zone)).date()
        sunday = day - timedelta(days=(day.weekday() + 1) % 7)
        assert ("season", sunday, "local") in self.calendar

    def fx(self, region, day):
        currency = self.regions[region]["currency"]
        if currency == self.policy["home_currency"]:
            return F(1)
        return F(self.calendar["fx", day.replace(day=1), currency])

    def read_design(self, entry, campaign):
        design = object_file(entry / "design.json")
        snapshot = date.fromisoformat(design["snapshot_date"])
        rows = table(entry / "assign.csv")
        units = set()
        included = set()
        recipients = {}
        self.traps["switch_design"] += any(len(blocks) > 1 for blocks in design["strata"].values())
        self.traps["reversed_labels"] += design["control_arm_id"] == "B"
        self.traps["holdout_two_percent"] += any(
            F(*block["probabilities"][design["control_arm_id"]]) == F(1, 50)
            for blocks in design["strata"].values() for block in blocks
        )
        self.traps["holdout_half"] += any(
            F(*block["probabilities"][design["control_arm_id"]]) == F(1, 2)
            for blocks in design["strata"].values() for block in blocks
        )
        self.traps["household_randomization"] += design["unit"] == "household"
        self.traps["customer_randomization"] += design["unit"] == "customer"
        self.traps["multiarm"] += len(design["arms"]) > 2
        self.traps["tracking_gap"] += len(design["open_tracking_gaps"])
        for row in rows:
            who = self.canonical(row["recipient_customer_id"])
            p = self.snapshots[(who, snapshot)]
            unit = (self.canonical(row["unit_id"]) if design["unit"] == "customer"
                    else row["unit_id"])
            assert unit not in units
            units.add(unit)
            assert unit == (who if design["unit"] == "customer" else p["household_id"])
            assigned, anchor = timestamp(row["assigned_at_utc"]), timestamp(row["anchor_at_utc"])
            assert snapshot <= assigned.date() and assigned <= anchor
            selected = design["arms"][row["arm_id"]]
            blocks = design["strata"][row["stratum_id"]]
            eligible = [b for b in blocks if date.fromisoformat(b["effective_from"]) <= assigned.date()]
            block = eligible[-1]
            probabilities = {k: F(*pair) for k, pair in block["probabilities"].items()}
            assert set(probabilities) == set(design["arms"]) and sum(probabilities.values()) == 1
            assert min(probabilities.values()) > 0
            control = design["control_arm_id"]
            assert F(1, 50) <= probabilities[control] <= F(1, 2)
            self.control_expectations.append((row["arm_id"] == control, probabilities[control],
                                              row["stratum_id"], len(eligible)))
            self.traps["changed_tranche_used"] += len(eligible) > 1
            if selected["offer_id"]:
                assert selected["offer_id"] in self.offers and selected["channel"] in CHANNELS
                recipients[who] = (selected["offer_id"], selected["channel"], anchor)
            if p["abuse"] == "0":
                if design["unit"] == "customer":
                    included.add(who)
                else:
                    included.update(c for (c, day), q in self.snapshots.items() if day == snapshot
                                    and q["household_id"] == unit and q["abuse"] == "0")
            else:
                self.traps["abuse_excluded"] += 1
            observer = {"channel": "post", "instant": anchor, "mailing_region_id": p["mailing_region_id"]}
            lead = end_delivery(observer, self.regions)
            self.check_season(anchor, self.regions[p["mailing_region_id"]]["timezone"])
            assert lead + timedelta(weeks=self.config["profit"]["window_weeks"],
                                    days=self.config["profit"]["maximum_return_lag_days"]) <= self.observed
        assert units
        self.assigns[campaign] = recipients
        self.designs[campaign] = (design, rows)
        self.origin_roster[campaign] = included

    def read_send(self, row):
        who = self.canonical(row["customer_id"])
        instant = timestamp(row["dispatch_at_utc"])
        assert who in self.known_people and instant <= self.observed
        assert row["channel"] in CHANNELS and row["mailing_region_id"] in self.regions
        assert not row["offer_id"] or row["offer_id"] in self.offers
        region = self.regions[row["mailing_region_id"]]
        self.check_season(instant, region["timezone"])
        add_unique(self.sends, row["send_id"], dict(row, customer_id=who, instant=instant))

    def read_purchase(self, row):
        key = (row["store_id"], row["order_id"], row["line_id"], int(row["revision"]))
        store = self.stores[key[0]]
        instant, day = wall_time(row, store)
        self.check_season(instant, store["timezone"])
        self.fx(store["region_id"], day)
        who = self.canonical(row["customer_id"])
        assert who in self.known_people
        raw = row["amount"]
        if "," in raw:
            assert store["grouped_amounts"] and re.fullmatch(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?", raw)
            self.traps["grouped_money"] += 1
        if store["date_format"] == "day_first":
            self.traps["day_first"] += 1
        amount = F(raw.replace(",", "")) if raw else None
        changed = timestamp(row["changed_at_utc"])
        assert changed <= self.observed and (amount is None) == (row["action"] == "void")
        value = (who, instant, day, changed, row["category_id"], row["action"], amount)
        if not add_unique(self.purchases, key, value):
            self.traps["repeat_revision"] += 1
        zone = ZoneInfo(store["timezone"])
        local = instant.astimezone(zone)
        self.traps["dst_fold"] += (local.replace(fold=0).utcoffset() != local.replace(fold=1).utcoffset())

    def read_return(self, row):
        key = (row["store_id"], row["order_id"], row["line_id"])
        stamp = timestamp(row["returned_at_utc"])
        assert stamp <= self.observed
        add_unique(self.returns, key, stamp)

    def validate_events(self):
        matches = defaultdict(dict)
        for d in self.sends.values():
            origin = d["campaign_id"]
            if origin:
                assert d["customer_id"] not in matches[origin]
                matches[origin][d["customer_id"]] = (d["offer_id"], d["channel"], d["instant"])
        assert all(matches[campaign] == rows for campaign, rows in self.assigns.items())
        for row in self.opens.values():
            send = self.sends[row["send_id"]]
            assert end_delivery(send, self.regions) <= timestamp(row["opened_at_utc"]) <= self.observed
        opened_ids = {o["send_id"] for o in self.opens.values()}
        self.traps["unopened_assigned"] = sum(
            bool(row["campaign_id"]) and sid not in opened_ids
            for sid, row in self.sends.items()
        )
        self.traps["overlap_exposure"] = sum(
            bool(a["campaign_id"] and b["campaign_id"] and a["campaign_id"] != b["campaign_id"])
            and a["customer_id"] == b["customer_id"] and
            timedelta() <= b["instant"] - a["instant"] <= 10 * DAY
            for a in self.sends.values() for b in self.sends.values()
        )
        for campaign, (design, rows) in self.designs.items():
            holds = [r for r in rows if r["arm_id"] == design["control_arm_id"]]
            self.traps["logged_holdout_contact"] += sum(
                not d["campaign_id"] and any(
                    d["customer_id"] == self.canonical(r["recipient_customer_id"])
                    and timestamp(r["anchor_at_utc"]) <= d["instant"] <=
                    timestamp(r["anchor_at_utc"]) + DAY for r in holds
                ) for d in self.sends.values()
            )
        lines = defaultdict(dict)
        for (store, order, line, version), value in self.purchases.items():
            lines[store, order, line][version] = value
        self.orders = defaultdict(dict)
        for (store, order, line), revisions in lines.items():
            assert sorted(revisions) == list(range(len(revisions)))
            revisions = [revisions[v] for v in sorted(revisions)]
            first = revisions[0]
            assert first[5] == "sale" and first[1] == first[3]
            for previous, row in zip(revisions, revisions[1:]):
                assert previous[5] != "void" and previous[3] < row[3] and row[5] in ("edit", "void")
                assert (previous[:3], previous[4]) == (row[:3], row[4])
            self.orders[store, order][line] = revisions
        for key, groups in self.orders.items():
            assert len({rows[0][:3] for rows in groups.values()}) == 1
        for key, moment in self.returns.items():
            assert key in lines and moment >= lines[key][0][1]
            lag = self.config["profit"]["maximum_return_lag_days"]
            self.traps["out_of_lag_return"] += moment > lines[key][0][1] + lag * DAY
        first_campaign = next(iter(self.designs))
        prior_roster = self.origin_roster[first_campaign]
        prior_start = min(timestamp(r["assigned_at_utc"]) for r in self.designs[first_campaign][1])
        self.traps["post_assignment_join"] = sum(
            c not in prior_roster and self.snapshots[min(key for key in self.snapshots if key[0] == c)]["snapshot_date"] > prior_start.date().isoformat()
            for c in {row[0] for groups in self.orders.values() for rows in groups.values() for row in rows}
        )
        for row in self.credits.values():
            order = self.orders[row["store_id"], row["order_id"]]
            stamp = timestamp(row["redeemed_at_utc"])
            assert stamp <= self.observed
            assert next(iter(order.values()))[0][0] == row["customer_id"]
            assert any(rows[0][3] <= stamp and next(r for r in reversed(rows) if r[3] <= stamp)[6] is not None
                       for rows in order.values())
            assert not row["offer_id"] or row["offer_id"] in self.offers
            assert not row["campaign_id"] or row["campaign_id"] in self.origin_roster
            kind = row["code_kind"]
            if kind == "marketing":
                offer = self.offers[row["offer_id"]]
                form = offer["offer_type"]
                if form == "coupon":
                    form = "fixed_coupon" if offer["face_value"] else "percent_coupon"
                self.traps[f"redeemed_{form}"] += 1
            self.traps["staff_code"] += kind == "staff"
            self.traps["leaked_outside"] += kind == "leaked" and row["customer_id"] not in self.origin_roster[row["campaign_id"]]
        purchased = {line[0][0] for order in self.orders.values() for line in order.values()}
        self.traps["assigned_without_orders"] = sum(
            self.canonical(a["recipient_customer_id"]) not in purchased
            for _, rows in self.designs.values() for a in rows
        )

    def margin(self, category, day):
        eligible = [when for kind, when, key in self.calendar if kind == "margin" and key == category and when <= day]
        return F(self.calendar["margin", max(eligible), category])

    def profit_atoms(self):
        atoms = defaultdict(F)
        for (store_id, order_id), order in self.orders.items():
            store = self.stores[store_id]
            for line, revisions in order.items():
                who, when, day, _, cat, _, final_amount = revisions[-1]
                returned = self.returns.get((store_id, order_id, line))
                lag = self.config["profit"]["maximum_return_lag_days"]
                if final_amount is not None and (returned is None or returned > when + lag * DAY):
                    atoms[who, when] += final_amount * self.margin(cat, day) / self.fx(store["region_id"], day)
        for credit in self.credits.values():
            who = credit["customer_id"]
            origin = credit["campaign_id"]
            if credit["code_kind"] == "staff" or (origin and who not in self.origin_roster[origin]):
                continue
            store_id = credit["store_id"]
            order = self.orders[store_id, credit["order_id"]]
            redeemed = timestamp(credit["redeemed_at_utc"])
            basket = sum(
                next((r[6] for r in reversed(revisions) if r[3] <= redeemed), None) or F(0)
                for revisions in order.values()
            )
            _, when, local_day, *_ = next(iter(order.values()))[0]
            offer = self.offers[credit["offer_id"]]
            store = self.stores[store_id]
            kind = offer["offer_type"]
            if kind == "points_boost":
                charge = int(offer["points"]) * F(offer["liability_per_point"]) * (1 - F(offer["breakage"]))
            elif kind == "free_shipping":
                charge = store["shipping_charge"] if basket < store["shipping_threshold"] else 0
            elif offer["face_value"]:
                charge = F(offer["face_value"])
            else:
                charge = min(basket * F(offer["rate"]), F(offer["cap"]))
            atoms[who, when] -= charge / self.fx(store["region_id"], local_day)
        for send in self.sends.values():
            region = send["mailing_region_id"]
            r = self.regions[region]
            day = send["instant"].astimezone(ZoneInfo(r["timezone"])).date()
            charge = r["send_cost"][send["channel"]] / self.fx(region, day)
            atoms[send["customer_id"], end_delivery(send, self.regions)] -= charge
        return {key: value for key, value in atoms.items() if value}

    def recent(self):
        return frozenset(
            (d["customer_id"], self.offers[d["offer_id"]]["offer_type"])
            for d in self.credits.values()
            if d["code_kind"] != "staff" and
            self.launch - 30 * DAY <= timestamp(d["redeemed_at_utc"]) < self.launch
        )

    def plan(self, actions):
        """Evaluate the exported job independently using grouped exact comparisons."""
        people = {customer: r for (customer, _), r in self.targets.items()}
        limits = self.limits
        selected, cost = [], 0
        reasons = set()
        blocked = {self.canonical(r["customer_id"]) for r in self.suppression
                   if date.fromisoformat(r["date"]) <= self.launch.date()}
        recent = self.recent()
        for action in actions:
            if action.customer not in people or action.offer not in self.offers or action.channel not in CHANNELS:
                reasons.add("destination")
                continue
            p, offer = people[action.customer], self.offers[action.offer]
            if action.region != p["mailing_region_id"] or action.instant != self.launch:
                reasons.add("destination")
            required = offer["excluded_categories"].split("|") if offer["excluded_categories"] else []
            shares = json.loads(p["category_shares"], parse_float=F) if p["category_shares"] else {}
            if (p[f"{action.channel}_opt_in"] != "1" or action.customer in blocked
                    or not p["tenure_days"] or int(p["tenure_days"]) < int(offer["min_tenure_days"])
                    or (action.customer, offer["offer_type"]) in recent
                    or any(shares.get(cat, 1) > 0 for cat in required)):
                reasons.add("eligibility")
            prior = len({r["contact_id"] for r in self.bookings
                         if self.canonical(r["customer_id"]) == action.customer and
                         self.launch <= timestamp(r["dispatch_at_utc"]) <
                         self.launch + limits["contact_period_days"] * DAY})
            if prior >= limits["contact_cap"]:
                reasons.add("contacts")
            r = self.regions[action.region]
            cents = r["send_cost"][action.channel] * 100 / self.fx(
                action.region, self.launch.astimezone(ZoneInfo(r["timezone"])).date(),
            )
            whole, remainder = divmod(cents.numerator, cents.denominator)
            twice = 2 * remainder
            cost += whole + int(twice > cents.denominator or (twice == cents.denominator and whole % 2))
            cost += int(offer["reserve_cents"])
            selected.append((action, p, offer))
        if len({d.customer for d, _, _ in selected}) != len(selected):
            reasons.add("duplicate")
        shipments = [p["household_id"] for d, p, _ in selected if d.channel == "post"]
        if len(set(shipments)) != len(shipments):
            reasons.add("household_post")
        for i, (_, a, x) in enumerate(selected):
            for _, b, y in selected[i + 1:]:
                if a["household_id"] == b["household_id"] and (
                        x["offer_id"] in y["excluded_offers"].split("|") or
                        y["offer_id"] in x["excluded_offers"].split("|")):
                    reasons.add("exclusions")
        channels = Counter(d.channel for d, _, _ in selected)
        region = Counter(p["mailing_region_id"] for _, p, _ in selected)
        discounts = [p for _, p, offer in selected if offer["offer_type"] != "free_shipping"]
        bad = ((cost > limits["budget_cents"], "budget"),
               (len(shipments) > limits["postal_capacity"], "postal"),
               (channels["push"] > limits["push_daily_capacity"] * limits["push_days"], "push"),
               (selected and any(F(region[r], len(selected)) < F(*f) for r, f in limits["region_min"].items()), "regional"),
               (discounts and F(sum(p["at_risk"] == "1" for p in discounts), len(discounts)) > F(*limits["at_risk_max"]), "at_risk"))
        reasons.update(reason for violated, reason in bad if violated)
        return tuple(sorted(reasons)), cost, dict(channels), dict(region)
