# OFPR-1 Output Format and Publication

## OU-01 Invocation and roots

The designated invocation uses executable, inputs and results in grading_config.json in that order. The executable takes exactly two absolute directory path arguments after its name. Both root paths start with a single slash. Except for the root slash itself, their components are nonempty and contain neither a component equal to . or .. nor a trailing slash. No existing component can be a symlink. Neither root can contain the other, and they cannot be the same. The input root must exist and be readable. An existing result root must be a real writable directory. An absent result root must have an existing real writable immediate parent. Reject invalid or overlapping roots with E_ROOT before making changes. Inputs must remain byte-identical. Each retailer's result directory is the immediate child of the result root named by that input retailer's directory ID.

## OU-02 Plan and published constraint values

Write UTF-8 without BOM, use LF, and terminate each output with LF. Plan and cell CSVs have one header with the exact columns in the listed order. CSV row order uses the ID ordering in IN-01. CSV fields have no surrounding whitespace. IDs are published exactly as given in the required source.

| File | Fields and rows |
|---|---|
| plan.csv | customer_id,offer_id,channel. Exactly one row per new-list customer, sorted by original customer_id. An unselected row has none in both action fields. For a send use the catalog offer ID and the channel token. |
| cells.csv | region_id,offer_id,expected_profit,lower_90,upper_90. One row per used mailing-region and offer pair, sorted by region_id then offer_id. A used cell has at least one send. With no sends write the header only. |
| forecast.json | One JSON object with exactly expected_profit, lower_90, upper_90, planned_cost, channel_capacity_used and region_share. channel_capacity_used maps email, push and post to their integer planned send counts. region_share maps every defined region ID to an object with integer numerator and denominator. |

For region_share use the mailing-region send count as numerator and the total plan send count as denominator, without reduction. When there are no sends use numerator 0 and denominator 1 for every region. Planned cost is the exact cents value from PL-03. JSON key order and insignificant JSON whitespace are immaterial to validation. Each submission must produce byte-identical output on repeated identical invocations.

## OU-03 Forecast precision and reconciliation

Serialize monetary fields as base-ten numbers with a decimal point and exactly two digits after it, without thousands separators, explicit plus sign, exponent forms or negative zero. The integer part is either 0 or begins with a nonzero digit after any minus sign. CSV monetary values are unquoted tokens. JSON monetary values are numeric tokens, including the two fractional digits. Interval endpoints are inclusive. Each reported expected_profit must lie between its lower_90 and upper_90. All total and cell endpoints are on the home-currency scale.

Use half-even cent rounding for each cell point and each endpoint. Publish the total expected_profit as the exact sum of the published cell point estimates in cents. Endpoints of different cells are not additive. An all-none plan has zero planned cost, zero send counts, no cells, and all three total forecast values equal to zero.

## OU-04 Publication, failures and recovery

A successful run exits zero and publishes the complete set of three files per current input retailer. Replace designated file names safely within their retailer directories. A pre-existing symlink at a designated file name is replaced as a link entry without following it. Preserve unrelated names, including files in results for retailer IDs outside the current input roster. Do not require a fourth file or leave a partially staged result in the result root.

The managed cleanup roster comprises all syntactically valid directory IDs of immediate, real retailer directories found under the current input root. On validation failure other than E_ROOT, clear the three designated names for every member of this roster with an existing real result directory. Remove a designated symlink by unlinking the entry. Cleanup does not create directories for invalid input. If the result layout is unsafe or publication cannot complete, do not follow or remove a symlink at a retailer result directory and do not recursively remove a directory occupying a designated file name. Clear other safely removable designated entries for the roster. Return E_PUBLISH for such an obstruction or an operating-system publication failure. Continue to preserve unrelated entries. E_ROOT has priority and makes no output changes. For a safe, unobstructed result tree, a rejected run leaves none of the designated files for its roster. A subsequent valid run to an unobstructed tree publishes normally.

On failure exit with status 1 and write exactly OFPR, a single ASCII space, the applicable error code and LF to standard error. On success standard error is empty. Standard output is empty in both cases.
