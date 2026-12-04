# OFPR-1 Time Rules

## TM-01 Dates and instants

A calendar date is a valid Gregorian date in YYYY-MM-DD. A UTC timestamp is YYYY-MM-DDTHH:MM:SSZ at whole-second precision. Hours run from 00 through 23 and seconds from 00 through 59. A local order timestamp has the same time component without Z. Its date is YYYY-MM-DD for a store declared iso, and DD/MM/YYYY for a store declared day_first. The order carries an integer UTC offset in minutes. Convert the local timestamp to UTC using that offset and require the UTC instant to map back through the store's IANA time zone to the same local timestamp and offset. A nonexistent local timestamp or an offset inconsistent with the zone is invalid. A repeated local time is valid with either of the zone's matching offsets, which identify distinct instants. Use the IANA time-zone data installed in the task environment.

## TM-02 Calendar, campaign and week boundaries

For an observed instant, obtain a store's local date in the store zone and a mailing region's local date in that region's zone. Use the store's order date for margin and order-related exchange rates. Use a dispatch's mailing-region date for send cost exchange rates. Graded intervals include their start and exclude their end.

The season of a local date is given by the calendar row for the preceding or same Sunday. The new campaign's stated season is in the launch row. The launch date begins at 00:00:00 UTC and sets the campaign as-of instant. An ordinary reporting week starts on Monday in the reporting region. The reporting week convention never changes the season lookup. A contact-cap reporting period starts at launch and lasts the stated number of consecutive 24-hour days. All planned dispatches are costed at launch. Push capacity is an aggregate over its stated number of days.

## TM-03 Observation and arrival

Each historical assignment records a UTC dispatch anchor for its nominated recipient. In the comparison for an offer and channel, the treated and control observations both use that assignment's anchor and that comparison's channel. Under household randomization use the nominated recipient's historical mailing region to determine delivery and one common observation window for all members. Under customer randomization the nominated recipient is the assigned customer. Actual open, redemption and purchase times never change the anchor.

Email and push start on the anchor instant. To obtain a postal start, convert the anchor to the recipient's mailing-region local time, add that region's integer postal_days to the local calendar date, and retain the local clock time. If the resulting time is repeated, take the earlier UTC instant. If it does not exist, advance by the positive offset jump across the gap and interpret the resulting local time. The end is the start plus the number of weeks in grading_config.json, each week consisting of seven 24-hour days. The new campaign uses the launch instant as the dispatch anchor.

## TM-04 Histories and late events

Prior-contact histories use the 28 days before an anchor. The same-type redemption exclusion uses the 30 days before launch. These durations use 24-hour days and exclude their right endpoints. Events at the same instant are distinguished by their declared record keys. A revision is effective at its changed_at_utc, including that instant. A returned line qualifies from the order instant through the maximum return lag, including both endpoints. Observation of a return can occur after a profit window closes. Historical ledgers extend at least through the last permitted return for each historical profit window. They contain the complete sale, edit and void histories for the included orders through observed_through_utc. Edits and voids use that observation cutoff independently of the return lag.
