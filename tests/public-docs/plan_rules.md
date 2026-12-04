# OFPR-1 Plan Rules

## PL-01 Plan actions and identity

A plan has one decision for every original newlist.csv customer_id. Send that customer one catalog offer through one channel, or send nothing. The channel set is email, push and post. Resolve every customer identity through the entire merge chain before checking feasibility. Historical records that resolve to that identity belong to the same customer. Use current mailing region, household, flags, profile and opt-ins from the launch-date snapshot for plan decisions. Use the original new-list identifier for publication.

## PL-02 Eligibility and suppression

The customer must be opted in to the selected channel, have known tenure at least the offer's min_tenure_days, and have no positive category share in any of the offer's excluded_categories. An unknown category-share map cannot establish eligibility if the offer has an excluded category. A marketing redemption of the same offer type in the exclusion interval in TM-04 makes the offer ineligible. Both legitimate and leaked marketing redemptions count for this historical eligibility test, regardless of trial assignment. Staff redemptions do not count. Any suppress.csv record for the canonical customer dated on or before the UTC launch date suppresses all sends. The abuse flag removes a household member from historical experiment outcomes as specified in EX-03. It is distinct from suppression.

## PL-03 Budget, capacity and bookings

Use integer cents. For a send, add reserve_cents from offers.csv to the mailing region's channel cost converted to home currency at dispatch and rounded once to home cents under PR-04. Post uses one unit of postal capacity per planned postal send, with at most one planned postal send per canonical household. Push uses one unit of total push capacity per planned push send. Total push capacity is push_daily_capacity times push_days. Email has no channel count ceiling beyond the other constraints. Count every distinct booked contact_id in scheduled.csv for that canonical customer within the contact period. A selected customer must be able to add one send without exceeding contact_cap. An existing booking count above the cap bars a new send to that customer. Scheduled sends are not counted toward the new plan's budget, capacities, shares or offer exclusions. They remain part of the campaign background for profit.

## PL-04 Quotas, protection and exclusions

For each mailing region let n be its count of planned sends and N the total across the plan. For a published regional minimum p/q require q times n to be at least p times N. Let D be the total planned coupon and points-boost sends, and A the subset of those sends to customers with at_risk equal to 1. For the published vulnerability maximum p/q require q times A to be at most p times D. A zero denominator satisfies the respective inequality with zero numerator. Within one household, two sends cannot select a pair of conflicting offer IDs. Exclusion is symmetric even if only one catalog record lists the other. A catalog offer cannot list itself. The cost ceiling is inclusive. The empty plan is feasible and can leave all budget and capacity unused.
