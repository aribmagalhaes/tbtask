# OFPR-1 Input Format and Validation

## IN-01 Files and scalar types

The input root contains one or more retailer directories. Each retailer contains retailer.json, customers.csv, newlist.csv, offers.csv, limits.json, calendar.csv, merges.csv, suppress.csv, scheduled.csv, contacts.csv and campaigns/. The campaigns directory contains one or more campaign directories. Each campaign contains design.json, assign.csv, sends.csv, opens.csv, redemptions.csv, orders.csv and returns.csv. IDs of retailers and campaigns are their directory names. All these entries are required, including CSV files with no records. No other entries are part of this input format. Input directories and files are real directories and regular files. Symbolic links within the input root are invalid.

Text is UTF-8 and may begin with one UTF-8 BOM. CSV uses comma-separated fields, double quotes and doubled quotes inside quoted fields. Reject unclosed quotes, quotes in an unquoted field, embedded line breaks, repeated headers, blank records, unknown or missing columns, and rows with the wrong field count. Headers may be in any order. LF and CRLF record endings are accepted, and the final line ending is optional. JSON files have one object, exact key names as specified, no duplicate member names, and no nonfinite numbers or trailing content. JSON stored inside a CSV field follows the same JSON syntax rules, including rejection of duplicate member names and extra content.

An ID is a case-sensitive ASCII word of 1 to 64 characters. It begins with an ASCII digit or letter and may also contain period, underscore and hyphen thereafter. The token none is reserved for plan output. All ID comparisons use ascending ASCII byte order. Values are not trimmed. A currency code is three uppercase ASCII letters. Dates and local and UTC instants follow TM-01. An integer contains base-ten digits with an optional minus sign where negative values are allowed. A CSV Boolean is 0 or 1. JSON Booleans are true or false only where required. A decimal is a finite base-ten number with digits before the optional decimal point and at least one after it. A minus sign is permitted only if the field accepts negative values. Grouped thousands are accepted only in the quoted amount field of orders.csv from a store marked grouped_amounts. The first group has one to three digits, and every subsequent group has three. No ordinary CSV numeric field uses exponents. JSON numeric fields use finite JSON number syntax and their exact decimal values. Empty CSV fields represent missing data and are allowed only where declared. An ID list is a pipe-separated list of distinct IDs. An empty list field denotes an empty set. A fraction is a JSON pair of integers [p,q] with 0 <= p <= q and q > 0. Monetary inputs in currency units and shares use these exact parsed values.

## IN-02 Retailer policy files

retailer.json has the following exact keys.

| Key | Value |
|---|---|
| format_version | Integer equal to contract_version in grading_config.json. |
| home_currency | Currency code. |
| category_ids | Nonempty array of distinct category IDs. |
| observed_through_utc | Last fully observed UTC instant for campaign outcome ledgers. It precedes launch. |
| regions | Nonempty object keyed by mailing or billing region ID. Each value has timezone (an installed IANA zone ID), currency (currency code), postal_days (integer from 3 through 5), and send_cost (object with email, push and post mapped to nonnegative decimal amounts in that region's currency). |
| stores | Nonempty object keyed by store ID. Each value has region_id, timezone, date_format (iso or day_first), grouped_amounts (JSON Boolean), shipping_threshold and shipping_charge (nonnegative decimal amounts in the currency of its region). |

limits.json has the following exact keys.

| Key | Value |
|---|---|
| budget_cents | Nonnegative integer in home cents. |
| postal_capacity | Nonnegative integer in pieces. |
| push_daily_capacity | Nonnegative integer in sends. |
| push_days | Positive integer number of days. |
| contact_period_days | Positive integer number of 24-hour days. |
| contact_cap | Nonnegative integer per canonical customer. |
| region_min | Object with every region ID mapped to its minimum send-share fraction. |
| at_risk_max | Fraction for discount sends to at-risk customers. |

calendar.csv has columns kind,date,key,value. Its primary key is (kind,date,key). The following kinds exhaust its rows.

| kind | date | key | value |
|---|---|---|---|
| launch | Launch date | campaign | Season ID. Exactly one launch row. |
| season | Sunday | local | Season ID for that week in each region and store. |
| margin | First effective store-local date | Category ID | Decimal in [0,1]. |
| fx | First day of a month | Non-home currency code used in regions | Strictly positive decimal in local units per home unit. |

The calendar includes the season entry needed for launch and for every historical dispatch anchor, send, and order in its relevant local zone. The launch season agrees with each applicable Sunday lookup at the launch instant in the mailing regions. It includes a margin entry effective on or before every order's local date for its category, and an FX entry for each non-home currency month needed for any order, actual send, or prospective launch dispatch. Calendar rows may extend beyond these required dates. Apply the date and adjustment rules in TM-02 and TM-04.

## IN-03 Customers, offers and contact history

customers.csv and newlist.csv use the same columns in the following canonical listing.

customer_id,household_id,snapshot_date,tenure_days,recency_days,frequency,spend,category_shares,mailing_region_id,billing_region_id,email_opt_in,push_opt_in,post_opt_in,at_risk,abuse

The four fields tenure_days, recency_days, frequency and spend may be empty. The first three are otherwise nonnegative integers, and spend is otherwise a nonnegative decimal in home currency. category_shares may be empty. When present it is a JSON object with every category ID, nonnegative decimal shares and a total of either zero or one. All IDs and flags are required. Each historical snapshot row is unique after merging by (canonical customer ID, snapshot_date). Its household_id names the household membership for that exact date. Each new-list row is an exact launch-date snapshot. It has a unique raw customer ID and a unique canonical customer ID in newlist.csv. For current membership, start with customers.csv rows at the launch date and overlay the new list by canonical customer ID. Earlier customer snapshots do not establish launch-date household membership. A household ID is shared only by members in that retailer. Members on a snapshot date form the household for that date.

offers.csv has columns offer_id,offer_type,face_value,rate,cap,points,liability_per_point,breakage,reserve_cents,min_tenure_days,excluded_categories,excluded_offers. offer_id is unique in the retailer. offer_type is coupon, points_boost or free_shipping. A coupon supplies either a nonnegative face_value, or both rate (in [0,1]) and nonnegative cap. A points boost supplies positive integer points, nonnegative liability_per_point and breakage in [0,1]. A free-shipping offer supplies none of those six pricing fields. Leave every pricing field outside the selected form empty. Face value, cap and liability are nominal amounts in the redemption order currency. reserve_cents and min_tenure_days are nonnegative integers. excluded_categories and excluded_offers are ID lists with references to the same retailer. Apply PL-04 for conflict symmetry.

merges.csv has columns old_id,new_id. Each old_id has one outgoing record. Follow the edges to the terminal ID. Self edges and cycles are invalid. Each terminal must occur in customers.csv or newlist.csv. An unlisted customer ID resolves to itself. An ID used by a supporting event record must resolve to a customer in the snapshot population or new list. Historical rows keep their own dates and household associations after identity resolution.

suppress.csv has columns customer_id,date. Its unique key after merging is (canonical customer ID,date). scheduled.csv has columns contact_id,customer_id,offer_id,channel,dispatch_at_utc. contact_id is unique within scheduled.csv. offer_id may be empty for a booked contact without a catalog offer. These are bookings for the launch background. contacts.csv uses the actual-dispatch schema in IN-05. A contact_id in the booking ledger and a send_id in the historical ledger are separate identities.

## IN-04 Past experiment designs and assignments

Each design.json has exactly the following keys.

| Key | Value |
|---|---|
| unit | customer or household. |
| snapshot_date | Historical profile date. |
| control_arm_id | ID of the designated holdout arm. |
| arms | Object keyed by arm ID. Each value has offer_id and channel. Both are null for the designated control. Both are present and form a valid offer-channel pair for each other arm. There is at least one treatment arm. |
| strata | Object keyed by stratum ID. Each value is a nonempty array of probability blocks in strictly increasing effective_from date order. Each block has effective_from and probabilities, an object with exactly the arm IDs mapped to fractions. Probabilities are strictly positive and sum to one. Control probability lies in [2/100,1/2]. |
| open_tracking_gaps | Array of [start,end] UTC pairs. Each start precedes its end. Listed intervals do not overlap. The gap set can be empty. |

assign.csv has columns unit_id,recipient_customer_id,arm_id,stratum_id,assigned_at_utc,anchor_at_utc. There is at least one record. Each unit_id is unique within its campaign after canonicalisation if it denotes a customer. A household unit_id is a household ID and is not passed through merges. The nominated recipient is a known member of that unit on the design snapshot date. Arm and stratum must be defined and there must be a probability block effective on the UTC assignment date. The snapshot date is on or before the UTC date of assigned_at_utc. The instant assigned_at_utc is on or before anchor_at_utc. The historical outcome ledger must be observed through the last allowed return instant for every applicable window, using every treatment channel for that campaign when checking possible windows. All historical windows end before launch.

## IN-05 Campaign event files

The event tables use retailer-wide identities as specified below. The same event may be exported by more than one campaign or ledger. A repeat is accepted only where permitted below and only with identical canonical values, including the event ownership and time. A repeat is consumed once. The row order in an event file does not change event identity or processing. A reference can resolve to an event in another export of the same retailer.

| File | Columns and keys |
|---|---|
| sends.csv and contacts.csv | send_id,customer_id,campaign_id,offer_id,channel,dispatch_at_utc,mailing_region_id. send_id identifies an actual dispatch. A matching repeat is allowed across distinct files, with a unique send_id inside any one file. campaign_id may be empty for an other-channel contact independent of a named experiment. offer_id may be empty only when campaign_id is empty. |
| opens.csv | open_id,send_id,opened_at_utc. open_id identifies a recorded opening. Matching repeats are allowed across distinct files. The referenced send must exist, and opening cannot precede effective delivery. A missing open does not require an explicit row. |
| redemptions.csv | redemption_id,campaign_id,customer_id,store_id,order_id,offer_id,code,code_kind,redeemed_at_utc. redemption_id identifies the charge event. Matching repeats are allowed across distinct files. code is an ID and is not a unique record key. code_kind is marketing, leaked or staff. campaign_id may be empty for independent or staff redemptions. offer_id may be empty for staff and is required otherwise. All redemptions link to a currently live purchase basket at their redemption instant. |
| orders.csv | store_id,order_id,line_id,revision,batch_id,action,customer_id,local_time,utc_offset_minutes,changed_at_utc,category_id,amount. The event key is (store_id,order_id,line_id,revision). The export key in one file is that event key plus batch_id. revision is a nonnegative integer. action is sale, edit or void. amount is nonnegative on sale and edit and empty on void. Apply PR-01 to repeated events and the revision chain. |
| returns.csv | store_id,order_id,line_id,returned_at_utc. The event key is (store_id,order_id,line_id). Matching repeats are allowed across distinct files. Only one return event is allowed per line. A timestamp after the qualifying lag is recorded history with no margin deduction. A return cannot precede the purchase. |

The order line amount is in the currency of the order store's region. The customer's mailing or billing currency does not change it. All IDs referring to a region, store, category, campaign, offer, order, line or customer must resolve. An order and a redemption linked to it must resolve to the same canonical customer. Redemptions cannot precede the referenced order's purchase. A leaked redemption names its origin campaign. A named campaign dispatch must match the recipient and the treatment offer and channel of an assignment in that campaign. Its dispatch instant equals that assignment's anchor. There must be exactly one such dispatch per treatment assignment, including an abuse-flagged or churned recipient. The holdout has no corresponding campaign dispatch. This requirement does not prevent a separately logged contact of a holdout customer. Other actual contacts keep their own dispatch anchors. Each recorded historical dispatch, opening, redemption, changed order record and return occurs at or before observed_through_utc.

## IN-06 Validation precedence and diagnostics

Validate the entire input before accepting a result, including unused catalog entries, designs, exports and calendar definitions. Determine the first applicable error class in the following precedence order across all retailers. In particular, a later retailer can trigger a higher-priority class than an earlier one. Within a class the error code is the entire scored diagnostic, so no row-based tie rule is required.

| Priority | Code | Covered failure |
|---|---|---|
| 1 | E_ROOT | Incorrect invocation, invalid root paths, or unavailable safe input or result root under OU-01. |
| 2 | E_LAYOUT | Missing, unexpected, unreadable, symlinked or wrong-type input entry, invalid directory ID, or absence of required retailer or campaign directories. |
| 3 | E_PARSE | Invalid encoding, CSV syntax or table shape, JSON syntax, duplicate JSON keys, or missing or extra JSON object fields in a fixed schema. This class includes invalid JSON syntax and duplicate member names inside a CSV field. |
| 4 | E_VALUE | Invalid scalar, date, local time or time-zone offset, bad enumeration, disallowed empty field or array, numeric range violation, or violation of a published input size maximum. Identifier and key syntax fall here once file layout is valid. |
| 5 | E_KEY | Repeated declared unique key, disagreeing repeated event values, or invalid merge graph including a self edge or cycle. |
| 6 | E_REFERENCE | Missing or wrong-scope referenced record, missing canonical terminal or snapshot, or missing required calendar or probability entry. |
| 7 | E_CONSISTENCY | Violation of a rule relating validated records, including order revision sequence, timestamp or observation ordering, same-order invariants, calendar agreement, array ordering, membership restrictions, or probability and share totals. |

With valid referenced IDs and distinct send IDs, having zero or more than one matching dispatch for a treatment assignment is E_CONSISTENCY. A duplicate send_id is checked under the E_KEY rules for event repeats. A malformed prerequisite is not also a missing reference or a consistency violation. Judge a higher-priority fault in any record whose prerequisites are available even when a lower-priority independent fault is present elsewhere. Check duplicate canonical keys only when the alias graph needed for that check resolves. Preserve exact error-class priority across files. OU-04 specifies cleanup and the diagnostic bytes. The maximum customer count in grading_config.json counts the distinct canonical customers in customers.csv and newlist.csv combined per retailer. The offer, region, and campaign maximums are per retailer.
