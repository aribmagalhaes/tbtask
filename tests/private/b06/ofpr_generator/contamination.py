"""Build observed contact confounding and nonexperimental ledger events."""

from datetime import timedelta

from .campaigns import WAVES
from .domain import DAY, Dispatch


def historical_contacts(policy, past, campaigns, seed):
    roster = {p.customer: p for p in past}
    contacts = {}
    # Known prior dispatches vary exposure counts even among the same profiles.
    for index, p in enumerate(past[:-1]):
        if (index + seed) % 3:
            offer = tuple(policy.offers)[index % len(policy.offers)]
            for repeat in range(1 + (index + seed) % 3):
                d = Dispatch(f"m{index + 1:08}-{repeat}", p.customer, offer, "email",
                             WAVES[0] - (6 + 5 * repeat) * DAY, p.mailing)
                contacts[d.key] = d
    # Only some holdouts receive a genuinely separate logged dispatch.
    for campaign in campaigns:
        for index, row in enumerate(campaign.assigns):
            if row.arm != campaign.control or (index + campaign.wave + seed) % 3:
                continue
            p = roster[row.recipient]
            d = Dispatch(f"u{campaign.key}-{index + 1:08}", p.customer,
                         tuple(policy.offers)[(index + campaign.wave) % len(policy.offers)],
                         "push", row.anchor + timedelta(hours=5), p.mailing)
            contacts[d.key] = d
    return tuple(contacts.values())


def launch_bookings(policy, current, seed):
    bookings = []
    for index, p in enumerate(current):
        if (index + seed) % 3 == 0:
            for n in range(1 + int(index % 8 == 0)):
                d = Dispatch(f"b{index + 1:08}-{n}", p.customer,
                             tuple(policy.offers)[(index + n) % len(policy.offers)],
                             "push", policy.launch + (n + 2) * DAY, p.mailing)
                bookings.append(d)
    return tuple(bookings)


def aliases(past):
    first = past[0].customer
    return (("x000001", "y000001"), ("y000001", first))


def historical_id(customer, aliases, wave):
    old, intermediate = aliases[0][0], aliases[1][0]
    terminal = aliases[1][1]
    if customer != terminal:
        return customer
    return old if wave == 0 else intermediate if wave < 3 else terminal
