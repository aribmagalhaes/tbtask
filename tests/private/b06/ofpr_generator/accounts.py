"""Convert realized purchases and excluded charges into contract ledger rows."""

from hashlib import blake2s
from datetime import timedelta

from .domain import DAY, utc_text
from .model import basket_lines
from .timing import render_local


def token(*values):
    return blake2s("|".join(map(str, values)).encode(), digest_size=9).hexdigest()


def amount(cents, grouped=False):
    prefix = f"{cents // 100:,}" if grouped else str(cents // 100)
    return f"{prefix}.{cents % 100:02}"


def purchase_rows(policy, purchase, raw_id, seed, export_index):
    event = purchase.event
    local, offset = render_local(event.instant, event.store.zone, event.store.day_first)
    order = f"j{token(seed, event.key)}"
    alternate = "b" if event.category == "a" else "a"
    lines = basket_lines(purchase.basket)
    rows = []
    returns = []
    for i, (cat, cents, mode) in enumerate(zip(
            (event.category, alternate), lines, purchase.adjustments, strict=True)):
        line = f"l{i + 1}"
        original = (event.store.key, order, line)
        tail = raw_id, local, offset
        raw = (*original, 0, f"b{export_index + 1:04}", "sale", *tail,
               utc_text(event.instant), cat, amount(cents, event.store.grouped))
        rows.append(raw)
        if (int(order[-4:], 16) + i + seed) % 19 == 0:
            rows.append((*raw[:4], f"z{export_index + 1:04}", *raw[5:]))
        if mode in (1, 3, 4):
            changed = event.instant + (63 * DAY if mode == 3 else timedelta(hours=3))
            if changed <= policy.observed:
                rows.append((*original, 1, raw[4], "void" if mode == 3 else "edit",
                             *tail, utc_text(changed), cat, "" if mode == 3 else
                             amount(cents * 9 // 10, event.store.grouped)))
        if mode in (2, 4, 5):
            returned = event.instant + (61 if mode == 5 else 59) * DAY
            if returned <= policy.observed:
                returns.append((*original, utc_text(returned)))
    redemptions = []
    for d in purchase.redeemed:
        key = f"v{token(seed, order, d.key)}"
        redemptions.append((key, d.campaign, raw_id, event.store.key, order, d.offer,
                            f"x{d.offer}", "marketing", utc_text(event.instant)))
    return rows, returns, redemptions


def supplemental_redemption(policy, purchase, raw_id, seed, campaign, kind):
    event = purchase.event
    offer = next(iter(policy.offers))
    order = f"j{token(seed, event.key)}"
    key = f"v{token(seed, event.key, kind)}"
    code = f"x{offer}" if kind == "leaked" else f"x{offer}-s"
    return key, campaign, raw_id, event.store.key, order, offer, code, kind, utc_text(event.instant)
