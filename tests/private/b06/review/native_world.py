"""Generate native randomized household ledgers and an independent exact profit law."""
from collections import defaultdict
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from fractions import Fraction as F
from itertools import product
from random import Random
from zoneinfo import ZoneInfo

from ofpr_b03.cases import PACKS, compact
from ofpr_b03.certifier import Mode, action_usage, capacities
from ofpr_b03.exhaustive import direct
from ofpr_generator.domain import CHANNELS, DAY, Dispatch, sunday, utc_text
from ofpr_generator.files import export_policy, person_row, write_csv, write_json, send_row
from ofpr_generator.rules import is_eligible
from ofpr_generator.timing import delivery
from ofpr_generator.simulator import arrival

SHIFT = 350 * DAY
REPLICAS = 288
PAIRED_REPLICAS = 1152

def money(cents):
    value = F(cents, 100) if isinstance(cents, int) else cents / 100
    return str(value.numerator) if value.denominator == 1 else f"{float(value):.6f}".rstrip("0").rstrip(".")


def prepare(pack, ticket, config, limits=None):
    job = compact(pack, config, 48000 + ticket*127)
    p = job.policy
    people = tuple(replace(q, category_a=F(int(i % 3 != 1))) for i,q in enumerate(job.population))
    if pack=="H":
        people=(*people[:2], replace(people[2],optins=(False,True,True)), *people[3:])
    offers = {k: replace(v, excluded_categories=("a" if i in (1,2) else "b",))
              for i,(k,v) in enumerate(p.offers.items())}
    # Constant dated rates across the matched experimental and launch weeks
    # allow direct local-price transfer. They remain distinct by retailer.
    currencies = {r.currency for r in p.regions.values()}
    fixed_fx = {cur:F(1) if cur=="USD" else F(125+5*(ticket%3),100) for cur in currencies}
    # Rate ratios for the foreign store are exactly terminating.
    rate_table = {key:fixed_fx.get(key[0],rate) for key,rate in p.rates.items()}
    margins = {cat:((rows[0][0],F(1,2)),) for cat,rows in p.margins.items()}
    seasons = dict(p.seasons)
    for day,tag in p.seasons.items():
        if p.launch.date()-10*DAY <= day <= p.launch.date()+100*DAY:
            seasons[day-SHIFT] = tag
    sale = frozenset({sunday((p.launch-SHIFT+29*DAY).date())}) if pack=="C" else frozenset()
    if sale:
        for event in sale:
            seasons[event] = "s2"
    policy = replace(p, offers=offers, rates=rate_table, margins=margins, seasons=seasons,
                     sale_weeks=sale, limits=limits if limits is not None else p.limits)
    return replace(job, name=f"r{ticket:07x}", policy=policy, population=people, targets=people[:6], recent=frozenset())


class World:
    def __init__(self, job, ticket):
        self.job = job
        self.policy = job.policy
        self.ticket = ticket
        self.people = {p.customer:p for p in job.population}
        self.members = defaultdict(list)
        self.background = defaultdict(list)
        for p in job.population:
            self.members[p.household].append(p)
        for d in (*job.history,*job.bookings):
            self.background[d.customer].append(d)
        rng = Random(9371963+ticket*613)
        self.signal = {}
        for p in job.targets:
            for offer,channel in product(self.policy.offers,CHANNELS):
                positive = (42 <= (p.recency or 0) <= 80 or
                            (job.pack in ("H","K","N") and p.vulnerable and (ticket+int(p.customer[1:]))%3==0))
                raw = rng.randrange(1100,3201) if positive else rng.randrange(-1800,-330)
                self.signal[p.customer,offer,channel] = raw
        self.interactions = {key:rng.randrange(460,1550) for key in sorted(self.members)}

    def actions(self, p):
        return tuple(Dispatch(f"m-{p.customer}-{o}-{ch}",p.customer,o,ch,self.policy.launch,p.mailing)
            for o,item in sorted(self.policy.offers.items()) for ch in CHANNELS if
            is_eligible(self.policy,p,item,ch,suppressed=self.job.suppressed,recent_types=self.job.recent))

    def cost(self, d):
        region = self.policy.regions[d.region]
        day = d.instant.astimezone(ZoneInfo(region.zone)).date()
        return F(region.send_cents[CHANNELS.index(d.channel)],100)/self.policy.fx(region.currency,day)

    def redemption(self, identity):
        return F(3,4) if (self.people[identity].frequency or 0)>=8 else F(3,10)

    def charge(self, d):
        offer = self.policy.offers[d.offer]
        store = next(s for s in self.policy.stores.values() if s.region==d.region)
        if offer.face is not None:
            cents = offer.face
        elif offer.rate is not None:
            cents = min(offer.cap,2000*offer.rate)
        elif offer.kind == "points_boost":
            cents = offer.points*offer.liability*(1-offer.breakage)
        else:
            cents = store.shipping_charge if 2000 < store.shipping_threshold else 0
        local = delivery(self.policy,d).astimezone(ZoneInfo(store.zone)).date()+35*DAY
        return F(cents,100)/self.policy.fx(self.policy.regions[d.region].currency,local)

    def lifts(self, actions):
        result = defaultdict(int)
        for d in actions:
            profile = self.people[d.customer]
            kind = self.policy.offers[d.offer].kind
            prior = sum(q.offer and self.policy.offers[q.offer].kind==kind and q.instant<self.policy.launch
                        for q in self.background[d.customer])
            crowded = sum(abs((q.instant-self.policy.launch).days)<=10 for q in self.background[d.customer])
            amount = self.signal[d.customer,d.offer,d.channel]
            result[d.customer] += amount - 105*prior - 160*crowded
            other = [p.customer for p in self.members[profile.household] if p.customer!=d.customer]
            if other:
                result[other[0]] += amount//6 - 20*prior
        if len(actions)>1:
            house = self.people[actions[0].customer].household
            result[actions[0].customer] -= self.interactions[house] * (len(actions)-1)
        return result

    def value(self, actions):
        return F(sum(self.lifts(actions).values()),100) - sum(
            self.cost(d)+self.redemption(d.customer)*self.charge(d) for d in actions)

    def table(self):
        grouped=defaultdict(list)
        for p in self.job.targets:
            grouped[p.household].append(p)
        out=[]
        for house,people in sorted(grouped.items()):
            local=[]
            for choices in product(*[(None,*self.actions(p)) for p in people]):
                plan=tuple(d for d in choices if d is not None)
                if sum(d.channel=="post" for d in plan)>1:
                    continue
                options=self.policy.offers
                if any(a.offer in options[b.offer].exclusions or b.offer in options[a.offer].exclusions
                           for i,a in enumerate(plan) for b in plan[:i]):
                    continue
                booked=defaultdict(int)
                for d in self.job.bookings:
                    if d.customer in self.people and self.policy.launch<=d.instant<self.policy.launch+self.policy.limits.contact_days*DAY:
                        booked[d.customer]+=1
                if any(booked[d.customer]>=self.policy.limits.contact_cap for d in plan):
                    continue
                us=tuple(action_usage(self.job,d,self.people[d.customer]) for d in plan)
                vector=tuple(sum(row[i] for row in us) for i in range(len(capacities(self.job))))
                local.append(Mode(plan,vector,self.value(plan)))
            out.append(tuple(local))
        return out


def create(root, world, replicas=None):
    job=world.job
    p=job.policy
    home=root/job.name
    home.mkdir(parents=True)
    export_policy(home,p,world.ticket)
    path=home/"campaigns"
    path.mkdir()
    history = p.launch - SHIFT
    day = history.date() - 2*DAY
    old_epoch=history.date()-DAY
    rng = Random(world.ticket*793+441703)
    people = []
    aliases = []
    background = []
    offers = world.policy.offers
    running = 0
    ordered = sorted(world.members.items())
    for hi,(house,members) in enumerate(ordered):
        targets=[q for q in job.targets if q.household==house]
        if not targets:
            continue
        matrices=[]
        for i,q in enumerate(targets):
            code=f"k{hi:02}{i}"
            control = "B" if job.pack in ("A","C") and i==0 else "A"
            modeled = world.actions(q)
            if not modeled:
                continue
            arm_by = {control:None, **{f"x{j+1}":d for j,d in enumerate(modeled)}}
            rates = {}
            for stratum,cr in (("g1",F(3,10)),("g2",F(1,2))):
                if job.pack=="A" and stratum=="g1" and i==0:
                    cr = F(1,50)
                late = (F(1,20) if stratum=="g1" else F(9,20)) if job.pack=="A" and i==0 else cr
                rates[stratum] = ((cr,(1-cr)/len(modeled)),(late,(1-late)/len(modeled)))
            matrices.append((q,code,control,arm_by,rates,[],[],[],[],[],[]))
        if not matrices:
            continue
        # The rarest observed joint arm needs a larger historical cohort.
        # Cohort size is determined by the number of assignments, before draws.
        cohort_size = replicas if replicas is not None else (PAIRED_REPLICAS if len(matrices)>1 else REPLICAS)
        if job.pack=="A" and replicas is None:
            cohort_size *= 8 if len(matrices)==1 else 3
        if job.pack=="H" and len(matrices)>2 and replicas is None:
            cohort_size *= 2
        for replicate in range(cohort_size):
            running+=1
            hh=f"hh{running:06d}"
            mapping={q.customer:f"c{running:06d}{i}" for i,q in enumerate(members)}
            for q in members:
                abuse = job.pack=="C" and replicate%97==0 and q in targets
                people.append(person_row(replace(q,household=hh,abuse=abuse),mapping[q.customer],day))
                for d in world.background[q.customer]:
                    historical=replace(d,key=f"b-{running}-{d.key}",customer=mapping[q.customer],instant=d.instant-SHIFT)
                    background.append(send_row(historical,historical.customer))
            new=[]
            timing = 0 if replicate%4 < 2 else 1
            randomize_at = history-DAY*int(timing==0)-timedelta(minutes=1)
            for qi,(q,code,control,arms,rates,assigns,sends,opens,orders,returns,credits) in enumerate(matrices):
                stratum="g1" if replicate%2==0 else "g2"
                prefer=rates[stratum][timing][0]
                draw=rng.randrange(10000)
                selected=control if draw<prefer*10000 else rng.choice(tuple(k for k in arms if k!=control))
                dispatch=arms[selected]
                assigns.append((hh,mapping[q.customer],selected,stratum,utc_text(randomize_at),utc_text(history)))
                if dispatch is not None:
                    realized=replace(dispatch,key=f"d-{code}-{running}",customer=mapping[q.customer],
                                     campaign=code,instant=history)
                    sends.append(send_row(realized,realized.customer))
                    chance = 70 if dispatch.channel=="email" else 50
                    opened = rng.randrange(100)<chance
                    if opened:
                        opens.append((f"o-{realized.key}",realized.key,utc_text(arrival(p,realized)+timedelta(hours=1))))
                    new.append((dispatch,credits,code,opened,chance))
            selected=tuple(d for d,_,_,_,_ in new)
            contaminated = set()
            if job.pack=="C" and replicate%41==1:
                for q in targets:
                    if any(d.customer==q.customer for d in selected):
                        continue
                    who = mapping[q.customer]
                    background.append(send_row(Dispatch(f"cross-{who}",who,"o001","post",
                                               history+DAY,q.mailing),who))
                    contaminated.add(q.customer)
            profits=world.lifts(selected)
            for d,_credits,_code,opened,chance in new:
                profits[d.customer] += 3*(100-chance) if opened else -3*chance
            target_orders=matrices[0][8]
            target_returns=matrices[0][9]
            for mi,q in enumerate(members):
                who=mapping[q.customer]
                store=next(s for s in p.stores.values() if s.region==q.mailing)
                currency=p.regions[q.mailing].currency
                fx=p.fx(currency,history.date())
                lead=history+8*DAY+timedelta(hours=3)
                baseline=rng.randrange(-140,141)
                if job.pack=="A" and replicate%2:
                    baseline += 19000
                if job.pack=="C" and sunday((lead+21*DAY).date()) in p.sale_weeks:
                    baseline += 750
                if q.customer in contaminated:
                    baseline += 2800
                # A positive opening-period purchase can coexist with a
                # long-window loss because the later order adjusts in value.
                early = 600 if any(d.customer==q.customer for d in selected) else 0
                order_code=f"j{running:07d}-{mi}"
                effects=((lead,28000+2*early*fx),
                         (lead+21*DAY,28000+2*(baseline+profits[q.customer]-early)*fx),
                         (history+35*DAY+timedelta(hours=3),2000))
                for j,(instant,gross) in enumerate(effects):
                    local=instant.astimezone(ZoneInfo(store.zone))
                    stamp=local.strftime("%d/%m/%YT%H:%M:%S" if store.day_first else "%Y-%m-%dT%H:%M:%S")
                    target_orders.append((store.key,f"{order_code}-{j}","l1",0,f"b{hi:02}","sale",who,stamp,
                        int(local.utcoffset().total_seconds()//60),utc_text(instant),
                        ("a","b")[j%2],money(gross)))
                if job.pack=="W" and replicate%8==0:
                    instant=history+56*DAY
                    local=instant.astimezone(ZoneInfo(store.zone))
                    stamp=local.strftime("%d/%m/%YT%H:%M:%S" if store.day_first else "%Y-%m-%dT%H:%M:%S")
                    target_orders.append((store.key,f"{order_code}-R","l1",0,f"b{hi:02}","sale",who,stamp,
                        int(local.utcoffset().total_seconds()//60),utc_text(instant),"a",
                        "1,170.24" if store.grouped else "1170.24"))
                    target_returns.append((store.key,f"{order_code}-R","l1",utc_text(instant+59*DAY)))
                if job.pack=="H" and replicate%5==0:
                    old=f"u1-{who}"
                    intermediary=f"u2-{who}"
                    aliases.extend(((old,intermediary),(intermediary,who)))
                    # Rewrite the three settled sales rows to the earlier identifier.
                    for j in range(1,4):
                        row=target_orders[-j]
                        target_orders[-j]=(*row[:6],old,*row[7:])
                if job.pack=="C" and replicate%5==0:
                    matrices[0][10].append((f"staff-{running}-{mi}","",who,store.key,f"{order_code}-2",
                         "o001","staff","staff",utc_text(effects[-1][0])))
                if q.customer in contaminated:
                    matrices[0][10].append((f"leak-{who}",matrices[0][1],who,store.key,f"{order_code}-2",
                                             "o001","shared","leaked",utc_text(effects[-1][0])))
                if job.pack=="W" and running%37==0 and mi==0:
                    folded_store = next(s for s in p.stores.values() if s.zone=="America/New_York")
                    for fold,hour in enumerate((5,6)):
                        instant = datetime(2024,11,3,hour,30,tzinfo=UTC)
                        local = instant.astimezone(ZoneInfo(folded_store.zone))
                        stamp = local.strftime("%Y-%m-%dT%H:%M:%S")
                        target_orders.append((folded_store.key,f"{order_code}-F{fold}","l1",0,f"b{hi:02}",
                                              "sale",who,stamp,int(local.utcoffset().total_seconds()//60),
                                              utc_text(instant),"a","92.50"))
                for d,credit,origin,opened,chance in new:
                    if d.customer==q.customer and rng.randrange(20)<20*world.redemption(q.customer):
                        credit.append((f"v-{running}-{mi}",origin,who,store.key,f"{order_code}-2",
                                       d.offer,f"x{d.offer}","marketing",utc_text(effects[-1][0])))
        for q,code,control,arms,rates,assigns,sends,opens,orders,returns,credits in matrices:
            dest=path/code; dest.mkdir()
            def probs(cr,other):
                return {k:[f.numerator,f.denominator] for k in arms for f in [cr if k==control else other]}
            write_json(dest/"design.json",{"unit":"household","snapshot_date":day.isoformat(),
                "control_arm_id":control,"arms":{k:{"offer_id":d.offer,"channel":d.channel} if d else
                    {"offer_id":None,"channel":None} for k,d in arms.items()},
                "strata":{k:[{"effective_from":day.isoformat(),"probabilities":probs(*v[0])},
                    {"effective_from":old_epoch.isoformat(),"probabilities":probs(*v[1])}] for k,v in rates.items()},
                "open_tracking_gaps":[]})
            for name,schema,rows in (("assign","assign",assigns),("sends","contacts",sends),
                ("opens","opens",opens),("orders","orders",orders),("returns","returns",returns),("redemptions","redemptions",credits)):
                write_csv(dest/f"{name}.csv",schema,rows,world.ticket+hi)
    launch=p.launch.date()
    target={q.customer for q in job.targets}
    people.extend(person_row(q,q.customer,launch) for q in job.population if q.customer not in target)
    write_csv(home/"customers.csv","people",people,world.ticket)
    write_csv(home/"newlist.csv","people",(person_row(q,q.customer,launch) for q in job.targets),world.ticket)
    background.extend(send_row(d,d.customer) for d in job.history)
    write_csv(home/"contacts.csv","contacts",background,world.ticket)
    write_csv(home/"scheduled.csv","scheduled",((d.key,d.customer,d.offer,d.channel,utc_text(d.instant)) for d in job.bookings),world.ticket)
    write_csv(home/"merges.csv","merges",aliases,world.ticket)
    write_csv(home/"suppress.csv","suppress",(),world.ticket)
    return home
