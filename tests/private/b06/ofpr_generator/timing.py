"""Contract time projection and half-open window operations."""

from datetime import UTC, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from .domain import DAY, WEEK, Dispatch, Policy


def delivery(policy: Policy, send: Dispatch) -> datetime:
    if send.channel != "post":
        return send.instant
    region = policy.regions[send.region]
    zone = ZoneInfo(region.zone)
    nominal = send.instant.astimezone(zone).replace(tzinfo=None) + region.postal_days * DAY
    candidates = [nominal.replace(tzinfo=zone, fold=fold) for fold in (0, 1)]
    valid = [
        t.astimezone(UTC) for t in candidates
        if t.astimezone(UTC).astimezone(zone).replace(tzinfo=None) == nominal
    ]
    if valid:
        return min(valid)
    shift = candidates[1].utcoffset() - candidates[0].utcoffset()
    return (nominal + shift).replace(tzinfo=zone).astimezone(UTC)


def windows(policy: Policy, sends: tuple[Dispatch, ...]):
    starts = sorted(delivery(policy, send) for send in sends)
    merged = []
    for start in starts:
        end = start + policy.window_weeks * WEEK
        if merged and start <= merged[-1][1]:
            merged[-1] = merged[-1][0], max(merged[-1][1], end)
        else:
            merged.append((start, end))
    return tuple(merged)


def active(instant: datetime, intervals) -> bool:
    return any(start <= instant < end for start, end in intervals)


def render_local(instant: datetime, zone: str, day_first: bool):
    local = instant.astimezone(ZoneInfo(zone))
    layout = "%d/%m/%YT%H:%M:%S" if day_first else "%Y-%m-%dT%H:%M:%S"
    return local.strftime(layout), int(local.utcoffset().total_seconds() // 60)


def parse_local(source: str, offset: int, zone_name: str, day_first: bool) -> datetime:
    layout = "%d/%m/%YT%H:%M:%S" if day_first else "%Y-%m-%dT%H:%M:%S"
    nominal = datetime.strptime(source, layout)
    utc = nominal.replace(tzinfo=timezone(timedelta(minutes=offset))).astimezone(UTC)
    local = utc.astimezone(ZoneInfo(zone_name))
    if local.replace(tzinfo=None) != nominal or int(local.utcoffset().total_seconds() // 60) != offset:
        raise ValueError("invalid store clock offset")
    return utc
