"""Observed joint treatments in aligned household experiments."""

from collections import defaultdict
from datetime import date, timedelta
from fractions import Fraction
from hashlib import blake2s
import json
from zoneinfo import ZoneInfo

import numpy as np

from .estimation import Blocks, Fit, weighted_contrast
from .ledger import end_delivery, timestamp


def profile_key(row):
    scalar = ("tenure_days", "recency_days", "frequency", "spend", "mailing_region_id",
              "billing_region_id", "email_opt_in", "push_opt_in", "post_opt_in", "at_risk")
    share = row["category_shares"]
    categories = tuple(sorted(json.loads(share, parse_float=Fraction).items())) if share else ()
    return tuple(row[name] for name in scalar), categories


class Bundles:
    """Fit each observed assignment bundle against its matched holdout ensemble."""

    def __init__(self, ledger, series, memberships, blocks=32, draws=192):
        self.ledger = ledger
        self.series = series
        self.blocks = blocks
        self.draw_count = draws
        self.samples = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))
        self.cache = {}
        self.future_keys = {}
        self.historical = defaultdict(list)
        self.booked = defaultdict(list)
        self.weights = np.random.default_rng(39087).multinomial(
            blocks, np.full(blocks, 1 / blocks), size=draws,
        )
        self.future = memberships
        for record in ledger.sends.values():
            self.historical[record["customer_id"]].append(
                (record["instant"], record["offer_id"], record["channel"], record["campaign_id"])
            )
        for record in ledger.bookings:
            self.booked[ledger.canonical(record["customer_id"])].append(
                (timestamp(record["dispatch_at_utc"]), record["offer_id"], record["channel"], "")
            )
        episodes = defaultdict(dict)
        for campaign, (design, assignments) in ledger.designs.items():
            day = date.fromisoformat(design["snapshot_date"])
            for record in assignments:
                who = ledger.canonical(record["recipient_customer_id"])
                person = ledger.snapshots[who, day]
                if person["abuse"] == "1":
                    continue
                anchor = timestamp(record["anchor_at_utc"])
                when = timestamp(record["assigned_at_utc"]).date().isoformat()
                arm = record["arm_id"]
                options = design["strata"][record["stratum_id"]]
                probability = next(x for x in reversed(options) if x["effective_from"] <= when)["probabilities"][arm]
                spec = design["arms"][arm]
                events = episodes[day, person["household_id"], anchor]
                channel_offer = (spec["offer_id"], spec["channel"]) if spec["offer_id"] else ()
                # A duplicate nominated recipient needs a different causal design.
                events[who] = (campaign, channel_offer, float(Fraction(*probability)), record["stratum_id"]) if who not in events else None
        for (day, household, anchor), events in episodes.items():
            if not all(events.values()):
                continue
            members = ledger.households[day, household]
            records = {who: ledger.snapshots[who, day] for who in members}
            roles = self.roles(records)
            if roles is None or not events.keys() <= records.keys():
                continue
            campaigns = {value[0] for value in events.values()}
            context = self.key(roles, records, anchor, campaigns, False)
            active = tuple((i, *events[who][1]) for i, who in enumerate(roles) if who in events and events[who][1])
            p = 1.
            for _campaign, _arm, probability, _stratum in events.values():
                p *= probability
            observed_roles = tuple(i for i, who in enumerate(roles) if who in events)
            bucket = int.from_bytes(blake2s(household.encode(), digest_size=4).digest(), "big") % blocks
            stratum = tuple(events[who][3] for who in roles if who in events)
            self.samples[context][observed_roles][active].append((roles, anchor, 1 / p, bucket, stratum))

    @staticmethod
    def roles(records):
        keys = [profile_key(row) for row in records.values()]
        if len(set(keys)) != len(keys):
            return None
        return tuple(sorted(records, key=lambda who: profile_key(records[who])))

    def key(self, roles, records, anchor, excluded, include_bookings):
        relative_contacts = []
        regions = self.ledger.regions
        seasons = []
        for who in roles:
            day = anchor.astimezone(ZoneInfo(regions[records[who]["mailing_region_id"]]["timezone"])).date()
            sunday = day - timedelta(days=(day.weekday()+1)%7)
            seasons.append(self.ledger.calendar.get(("season", sunday, "local"), ""))
            actual = self.historical[who]
            booked = self.booked[who] if include_bookings else ()
            relative_contacts.append(tuple(sorted((int((instant-anchor).total_seconds()), offer, channel)
                for instant, offer, channel, origin in (*actual, *booked)
                if origin not in excluded and (include_bookings or instant <= anchor + timedelta(weeks=12)))))
        return tuple(profile_key(records[who]) for who in roles), tuple(seasons), tuple(relative_contacts)

    def fit(self, house, actions):
        records = self.future[house]
        if house not in self.future_keys:
            roles = self.roles(records)
            context = self.key(roles, records, self.ledger.launch, set(), True) if roles is not None else None
            self.future_keys[house] = roles, context
        roles, context = self.future_keys[house]
        if roles is None:
            return None
        canonical = self.ledger.canonical
        active = tuple(sorted((roles.index(canonical(d.who)), d.offer, d.channel) for d in actions))
        cache_key = context, active
        if cache_key in self.cache:
            return self.cache[cache_key]
        needed = {i for i, _, _ in active}
        arms = []
        for nominees, data in self.samples.get(context, {}).items():
            if not needed <= set(nominees) or len(data.get(active, ())) < 8 or len(data.get((), ())) < 8:
                continue
            arms.append(data)
        if not arms:
            self.cache[cache_key] = None
            return None
        stats = np.zeros((4, self.blocks))
        width = timedelta(weeks=self.ledger.config["profit"]["window_weeks"])
        for data in arms:
            regions = [records[roles[i]]["mailing_region_id"] for i, _, _ in active]
            windows = tuple((channel,region) for (_,_,channel),region in zip(active,regions,strict=True))
            observations = []
            totals = defaultdict(lambda: [0.0,0.0])
            for arm, offset in (((), 0), (active, 2)):
                for members, anchor, weight, bucket, stratum in data[arm]:
                    starts = [end_delivery({"instant": anchor, "channel": channel,
                        "mailing_region_id": region}, self.ledger.regions) for channel,region in windows]
                    amount = sum(self.series.value(who,min(starts),max(starts)+width) for who in members)
                    if offset == 0:
                        totals[stratum][0] += amount*weight
                        totals[stratum][1] += weight
                    observations.append((offset,bucket,stratum,weight,amount))
            if all(stratum in totals for _,_,stratum,_,_ in observations):
                center = {k:total/weight for k,(total,weight) in totals.items()}
            else:
                center = dict.fromkeys(totals,0.0)
            for offset,bucket,stratum,weight,amount in observations:
                stats[offset,bucket] += weight*(amount-center.get(stratum,0.0))
                stats[offset+1,bucket] += weight
        result = weighted_contrast(Blocks(*stats), self.weights)
        sums = stats.sum(axis=1)
        cp, ap = sums[0]/sums[1], sums[2]/sums[3]
        influence = (stats[2]-ap*stats[3])/sums[3] - (stats[0]-cp*stats[1])/sums[1]
        result = Fit(result.point,result.draws,influence)
        self.cache[cache_key] = result
        return result
