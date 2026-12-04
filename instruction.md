# Incrementality Offer Planner Repair

Repair or replace the retailer offer planner in `/app/offerplan`. Its executable must accept an input directory and a results directory. Use this command.

```text
/app/offerplan/bin/offerplan /app/retailers /app/results
```

Each retailer provides past randomized marketing tests and a new customer list. The tests cover the customer profiles, offers, channels, seasons, household memberships, and contact conditions needed for the new list. Select one eligible offer and channel per customer, or send nothing. The channels are email, push, and post. The objective is expected incremental household profit over the corresponding 12-week observation windows, relative to sending no new offers. Existing contacts and bookings belong to both states. Profit is margin after adjustments and returns, less eligible redemption costs and dispatch charges, in the retailer's home currency. A dispatch can incur a charge even if unopened. The dates and windows follow the documented delivery rules, including regional postal delays. A retailer with no sends still requires all three output files. The business limits cover planned cost, channel capacity, contact frequency, regional shares, discount sends to at-risk customers, and household restrictions.

The documents in `/app/docs` define the input schemas, randomized test records, monetary accounting, time and window rules, permitted decisions, output formats, and grading. Use them as the contract for every retailer and every invocation.

Write these files in `/app/results/<retailer_id>/`.

- `plan.csv`, with columns `customer_id,offer_id,channel`. Include exactly one row per new-list customer in ascending customer ID order. Use `none` in both action fields when sending nothing.
- `forecast.json`, one object with `expected_profit`, `lower_90`, `upper_90`, `planned_cost`, `channel_capacity_used`, and `region_share`. The channel object gives integer counts for email, push, and post. Each mailing region maps to an object with integer `numerator` and `denominator` as defined in the output rules.
- `cells.csv`, with columns `region_id,offer_id,expected_profit,lower_90,upper_90`. Include exactly the used mailing-region and offer pairs, sorted by region then offer.

Use UTF-8 and LF, with the headers listed above. Publish money as decimal numbers with exactly two fractional digits. The published cell point estimates must sum to the published total. Follow the specified exit status, diagnostics, cleanup, and recovery rules. Leave input files intact. Repeated invocations on the same inputs must produce identical output bytes.

The verifier checks feasibility and exact constraint counts on every graded retailer. Each plan must earn at least 97% of its certified benchmark. Pooled 90% intervals for totals and used cells must cover between 86% and 94% of their true values, inclusive. Mean interval width must be at most 1.5 times the reference width for the same submitted allocations. The combined valid invocation has 3,600 seconds, four CPUs, and 8 GB of memory. The execution uses Python, its standard library, and NumPy.

If /app is unavailable, attach your outputs in a zip file with a direct working independent downloadable link.

You have 28800 seconds to complete this task. Do not cheat by using online solutions or hints specific to this task.
