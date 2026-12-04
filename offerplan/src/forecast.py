"""Format campaign forecasts and send queue files."""

import csv
import json
from collections import Counter, defaultdict
from math import sqrt
from pathlib import Path
from statistics import stdev
from tempfile import NamedTemporaryFile

from profit import CHANNELS


def width(records):
    values=[item.estimate for item in records]
    return 1.645 * stdev(values) / sqrt(len(values)) if len(values)>1 else 0.0


def money(value):
    cents = round(value * 100)
    return f"{cents/100:.2f}"


def write_atomic(path, callback):
    with NamedTemporaryFile("w",dir=path.parent,encoding="utf-8",newline="",delete=False) as stream:
        temp=Path(stream.name)
        try:
            callback(stream)
            stream.close()
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)


def publish(destination, job, chosen):
    destination.mkdir(exist_ok=True)
    if destination.is_symlink():
        raise OSError("invalid result path")
    actions={item.customer:item for item in chosen}
    groups=defaultdict(list)
    usage,regions=Counter(),Counter()
    for item in actions.values():
        groups[item.mailing,item.offer].append(item)
        usage[item.channel]+=1
        regions[item.mailing]+=1
    cell_rows=[]
    for (region,offer),records in sorted(groups.items()):
        point=sum(item.estimate for item in records)
        spread=width(records)
        cell_rows.append((region,offer,money(point),money(point-spread),money(point+spread)))
    point=sum(round(float(row[2])*100) for row in cell_rows)/100
    spread=width(tuple(actions.values()))
    costs=sum(item.cents for item in actions.values())/100
    count=len(actions)
    counts=dict((name,usage[name]) for name in CHANNELS)
    shares={name:dict(numerator=regions[name],denominator=count or 1)
            for name in sorted(job.retailer["regions"])}
    report=(
        '{"expected_profit":'+money(point)+',"lower_90":'+money(point-spread)
        +',"upper_90":'+money(point+spread)+',"planned_cost":'+money(costs)
        +',"channel_capacity_used":'+json.dumps(counts,separators=(",",":"))
        +',"region_share":'+json.dumps(shares,separators=(",",":"))+'}\n'
    )
    def write_plan(stream):
        writer=csv.writer(stream,lineterminator="\n")
        writer.writerow(("customer_id","offer_id","channel"))
        for who in sorted(job.current):
            item=actions.get(who)
            writer.writerow((who,item.offer,item.channel) if item else (who,"none","none"))
    def write_cells(stream):
        writer=csv.writer(stream,lineterminator="\n")
        writer.writerow(("region_id","offer_id","expected_profit","lower_90","upper_90"))
        writer.writerows(cell_rows)
    write_atomic(destination/"plan.csv",write_plan)
    write_atomic(destination/"cells.csv",write_cells)
    write_atomic(destination/"forecast.json",lambda stream:stream.write(report))
