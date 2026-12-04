"""Deterministic compact policy cases used before the hidden retailer freeze."""

from dataclasses import replace
from fractions import Fraction as F

from ofpr_generator.domain import CHANNELS, DAY, Dispatch, Profile, make_policy
from .certifier import Problem

PACKS = ("V", "A", "H", "W", "C", "N", "K", "X")


def profiles(region_keys, style, nonce):
    # Every family has a rare quota region and some tempting low-incrementality targets.
    result = []
    groups = (
        (4, 63, 320, 48000), (2, 26, 510, 76000), (4, 56, 360, 46000),
        (11, 7, 470, 82000), (5, 59, 380, 53000), (2, 27, 410, 91000),
    )
    region_at = (0, 0, 1, 1, 0, 1)
    household_at = (0, 0, 1, 1, 2, 3)
    channels = {
        "V": ("email", "email", "push", "email", "email", "push"),
        "A": ("email", "push", "email", "email", "push", "email"),
        "H": ("email", "email", "push", "email", "post", "push"),
        "W": ("post", "email", "email", "push", "push", "email"),
        "C": ("push", "push", "email", "email", "email", "push"),
        "N": ("email", "email", "push", "push", "email", "email"),
        "K": ("email", "email", "push", "email", "post", "push"),
        "X": ("post", "email", "push", "email", "email", "push"),
    }[style]
    for i, (frequency, recency, tenure, spend) in enumerate(groups):
        r = region_keys[region_at[i]]
        billing = region_keys[(region_at[i]+int(i in (0, 3, 5))) % 2]
        h = household_at[i]
        if style == "H" and i == 4:
            h = 1
        rate = F(55 + (i * 11 + nonce) % 31, 100)
        result.append(Profile(f"c{i+1:07}",f"h{h+1:04}",r,billing,tenure,recency,frequency,
                              spend+nonce % 300,rate,tuple(c==channels[i] for c in CHANNELS),
                              i in (1, 3), False))
    if style in ("H", "C", "X"):
        # A member outside the target list still affects the household contrast.
        result.append(Profile("c0000007","h0001",region_keys[1],region_keys[0],
                              395,58,5,50000,F(3,4),(True,True,True),False,False))
    return tuple(result)


def compact(style, config, nonce=0):
    seed = 82100 + PACKS.index(style) * 100 + nonce
    p = make_policy(seed, offers=4, region_count=2, config=config)
    region = tuple(p.regions)
    regions = {r:replace(spec,send_cents=(11,19,105 if style == "W" else 38 if style == "X" else 132))
               for r,spec in p.regions.items()}
    people = profiles(region,style,nonce)
    if style == "W":
        people = (replace(people[0], optins=(True, False, True)), *people[1:])
    offers = dict(p.offers)
    # Costs vary independently of modeled appeal and redemption size.
    for idx, (key, offer) in enumerate(p.offers.items()):
        reserve = (29,96,48,83)[idx]
        if style == "K":
            reserve = (5,107,66,73)[idx]
        offers[key] = replace(offer,reserve=reserve)
    caps = replace(p.limits,budget=395 if style not in ("K","N") else 363,post=1,push_daily=2,
                   push_days=1,contact_cap=2,minima={region[0]:F(1,4),region[1]:F(1,3)},risk=F(2,5))
    season = dict(p.seasons)
    rates = dict(p.rates)
    if style == "X":
        # Local-currency behavior remains continuous under a sharp valuation change.
        rates.update({key: F(19,10) for key in rates if key[0]=="EUR" and key[1]>=p.launch.date().replace(day=1)})
    p = replace(p,regions=regions,offers=offers,limits=caps,seasons=season,rates=rates)
    history = []
    bookings = []
    if style in ("N","H","C","X"):
        specs = ((0,"o001","email",-112), (0,"o002","email",-53), (2,"o003","push",-65),
                 (1,"o004","email",-8), (3,"o001","push",-10))
        for i, (who, offer, channel, days) in enumerate(specs):
            member=people[who]
            history.append(Dispatch(f"p{i}",member.customer,offer,channel,p.launch+days*DAY,member.mailing))
    if style in ("K","N","H","X"):
        for i, (who, key, days) in enumerate(((0,"o002",2),(3,"o004",3),(3,"o003",6))):
            member=people[who]
            bookings.append(Dispatch(f"b{i}",member.customer,key,"push",p.launch+days*DAY,member.mailing))
    recent = frozenset({(people[5].customer,"coupon")}) if style in ("C","X") else frozenset()
    return Problem(f"{style.lower()}{nonce:03}",style,p,people,people[:6],tuple(history),tuple(bookings),
                   frozenset(),recent)


def with_budget(job, budget, label):
    return replace(job,name=job.name+label,policy=replace(job.policy,limits=replace(job.policy.limits,budget=budget)))
