"""Read observed histories and reconstruct contractual, unrounded cash flows."""

import csv
import json
import re
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from fractions import Fraction as F
from pathlib import Path
from zoneinfo import ZoneInfo

DAY = timedelta(days=1)
CHANNELS = ("email", "push", "post")

RETAILER_FILES = frozenset({
    "retailer.json", "limits.json", "calendar.csv", "customers.csv", "newlist.csv",
    "offers.csv", "merges.csv", "suppress.csv", "scheduled.csv", "contacts.csv", "campaigns",
})
CAMPAIGN_FILES = frozenset({
    "design.json", "assign.csv", "sends.csv", "orders.csv", "returns.csv", "opens.csv",
    "redemptions.csv",
})


def timestamp(s):
    if len(s)!=20 or s[4]!="-" or s[7]!="-" or s[10]!="T" or s[13]!=":" or s[16]!=":" or s[19]!="Z":
        raise ValueError("invalid UTC timestamp")
    return datetime.fromisoformat(s)


def object_file(path):
    def pairs(items):
        out = dict(items)
        if len(out) != len(items):
            raise ParseError("duplicate JSON member")
        return out
    return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=pairs, parse_float=F)


class LayoutError(ValueError):
    pass


class ParseError(ValueError):
    pass


class KeyConflict(ValueError):
    pass


IDENTIFIER=re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")
PEOPLE="customer_id household_id snapshot_date tenure_days recency_days frequency spend category_shares mailing_region_id billing_region_id email_opt_in push_opt_in post_opt_in at_risk abuse"
CSV_FIELDS={
    "customers.csv":PEOPLE,
    "newlist.csv":PEOPLE,
    "offers.csv":"offer_id offer_type face_value rate cap points liability_per_point breakage reserve_cents min_tenure_days excluded_categories excluded_offers",
    "calendar.csv":"kind date key value",
    "merges.csv":"old_id new_id",
    "suppress.csv":"customer_id date",
    "scheduled.csv":"contact_id customer_id offer_id channel dispatch_at_utc",
    "contacts.csv":"send_id customer_id campaign_id offer_id channel dispatch_at_utc mailing_region_id",
    "sends.csv":"send_id customer_id campaign_id offer_id channel dispatch_at_utc mailing_region_id",
    "assign.csv":"unit_id recipient_customer_id arm_id stratum_id assigned_at_utc anchor_at_utc",
    "opens.csv":"open_id send_id opened_at_utc",
    "redemptions.csv":"redemption_id campaign_id customer_id store_id order_id offer_id code code_kind redeemed_at_utc",
    "orders.csv":"store_id order_id line_id revision batch_id action customer_id local_time utc_offset_minutes changed_at_utc category_id amount",
    "returns.csv":"store_id order_id line_id returned_at_utc",
}


def _require_layout(path, names, directory=None):
    if not path.is_dir() or path.is_symlink() or {p.name for p in path.iterdir()} != names:
        raise LayoutError(path)
    for item in path.iterdir():
        if item.is_symlink() or not (item.is_dir() if item.name == directory else item.is_file()):
            raise LayoutError(item)


def row_stream(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader=csv.DictReader(stream,strict=True)
        if not reader.fieldnames or len(set(reader.fieldnames)) != len(reader.fieldnames):
            raise ParseError(path)
        if set(reader.fieldnames)!=set(CSV_FIELDS[path.name].split()):
            raise ParseError(path)
        for row in reader:
            if None in row or None in row.values() or any(
                    "\r" in item or "\n" in item for item in row.values()):
                raise ParseError(path)
            yield row


def table(path):
    return list(row_stream(path))


def add_unique(target, key, value):
    if key in target:
        if target[key] != value:
            raise KeyConflict((key,"conflicting canonical repeats"))
        return False
    target[key] = value
    return True


def merge_map(rows):
    direct = {row["old_id"]: row["new_id"] for row in rows}
    if len(rows) != len(direct):
        raise KeyConflict("duplicate merge source")
    terminal = {}
    for start in direct:
        seen = set()
        link = start
        while link in direct:
            if link in seen:
                raise KeyConflict("merge loop")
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
    if converted.replace(tzinfo=None) != wall or converted.utcoffset() != offset:
        raise ValueError("nonexistent store timestamp or inconsistent offset")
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
    def __init__(self, path, config, target_rows=None):
        files = Path(path)
        self.config = config
        _require_layout(files, RETAILER_FILES, directory="campaigns")
        self.policy = object_file(files / "retailer.json")
        self.limits = object_file(files / "limits.json")
        self.regions, self.stores = self.policy["regions"], self.policy["stores"]
        self.observed = timestamp(self.policy["observed_through_utc"])
        self.alias = merge_map(table(files / "merges.csv"))
        self.snapshots = self.people(table(files / "customers.csv"))
        self.targets = self.people(row_stream(files / "newlist.csv") if target_rows is None else target_rows)
        self.known_people = {who for who, _ in self.snapshots.keys() | self.targets.keys()}
        assert set(self.alias.values()) <= self.known_people
        self.households = defaultdict(list)
        for (who, day), row in self.snapshots.items():
            if row["abuse"] == "0":
                self.households[day, row["household_id"]].append(who)
        self.offers = {row["offer_id"]: row for row in table(files / "offers.csv")}
        self.suppression = table(files / "suppress.csv")
        self.bookings = table(files / "scheduled.csv")
        calendar = table(files / "calendar.csv")
        self.calendar = {(r["kind"], date.fromisoformat(r["date"]), r["key"]): r["value"] for r in calendar}
        assert len(self.calendar) == len(calendar)
        self.margins=defaultdict(list)
        for (kind,day,key),value in sorted(self.calendar.items()):
            if kind == "margin":
                self.margins[key].append((day,F(value)))
        launch_records = [(source, value) for (kind, source, key), value in self.calendar.items()
                          if kind == "launch" and key == "campaign"]
        assert len(launch_records) == 1
        self.launch = timestamp(str(launch_records[0][0]) + "T00:00:00Z")
        assert all(day == self.launch.date() for _, day in self.targets)
        for r in self.regions.values():
            local_day = self.launch.astimezone(ZoneInfo(r["timezone"])).date()
            sunday = local_day - ((local_day.weekday() + 1) % 7) * DAY
            assert self.calendar["season", sunday, "local"] == launch_records[0][1]
        assert self.observed < self.launch
        self.sends, self.opens, self.purchases, self.credits, self.returns = {}, {}, {}, {}, {}
        self.assigns, self.designs, self.origin_roster = {}, {}, {}
        for row in row_stream(files / "contacts.csv"):
            self.read_send(row)
        campaigns=tuple(sorted((files / "campaigns").iterdir()))
        if not campaigns:
            raise LayoutError(files / "campaigns")
        for entry in campaigns:
            if not IDENTIFIER.fullmatch(entry.name) or entry.name=="none":
                raise LayoutError(entry)
            _require_layout(entry, CAMPAIGN_FILES)
            campaign = entry.name
            self.read_design(entry, campaign)
            for row in row_stream(entry / "sends.csv"):
                self.read_send(row)
            for row in row_stream(entry / "opens.csv"):
                add_unique(self.opens, row["open_id"], row)
            for row in row_stream(entry / "orders.csv"):
                self.read_purchase(row)
            for row in row_stream(entry / "redemptions.csv"):
                who = self.canonical(row["customer_id"])
                assert who in self.known_people
                add_unique(self.credits, row["redemption_id"], dict(row, customer_id=who))
            for row in row_stream(entry / "returns.csv"):
                self.read_return(row)
        self.validate_events()
        self.purchases.clear()

    def canonical(self, person):
        return self.alias.get(person, person)

    def people(self, rows):
        out = {}
        for row in rows:
            who = self.canonical(row["customer_id"])
            key = (who, date.fromisoformat(row["snapshot_date"]))
            if key in out:
                raise KeyConflict(key)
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
            if not eligible:
                raise KeyError("missing effective probability block")
            block = eligible[-1]
            probabilities = {k: F(*pair) for k, pair in block["probabilities"].items()}
            assert set(probabilities) == set(design["arms"]) and sum(probabilities.values()) == 1
            assert min(probabilities.values()) > 0
            control = design["control_arm_id"]
            assert F(1, 50) <= probabilities[control] <= F(1, 2)
            if selected["offer_id"]:
                assert selected["offer_id"] in self.offers and selected["channel"] in CHANNELS
                recipients[who] = (selected["offer_id"], selected["channel"], anchor)
            if p["abuse"] == "0":
                if design["unit"] == "customer":
                    included.add(who)
                else:
                    included.update(self.households[snapshot, unit])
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
        amount = F(raw.replace(",", "")) if raw else None
        changed = timestamp(row["changed_at_utc"])
        assert changed <= self.observed and (amount is None) == (row["action"] == "void")
        value = (who, instant, day, changed, row["category_id"], row["action"], amount)
        add_unique(self.purchases, key, value)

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
        for row in self.credits.values():
            order = self.orders[row["store_id"], row["order_id"]]
            stamp = timestamp(row["redeemed_at_utc"])
            assert stamp <= self.observed
            assert next(iter(order.values()))[0][0] == row["customer_id"]
            assert any(rows[0][3] <= stamp and next(r for r in reversed(rows) if r[3] <= stamp)[6] is not None
                       for rows in order.values())
            assert not row["offer_id"] or row["offer_id"] in self.offers
            assert not row["campaign_id"] or row["campaign_id"] in self.origin_roster
    def margin(self, category, day):
        return next(value for effective,value in reversed(self.margins[category]) if effective<=day)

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

