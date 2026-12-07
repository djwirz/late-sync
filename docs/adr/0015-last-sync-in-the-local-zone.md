# ADR-0015: The last-sync time is exported in the patient's local zone

- Status: accepted
- Date: 2026-12-07

## Context
ADR 0013 puts the latest sync's phone time on each `Device`, and left the zone open. It was exported in UTC. Days in late-sync are local to America/New_York (spec §5.3), and Respiratory view prints the first ten characters of the value as the sync's date. An evening sync is the next date in UTC, so a reader would show the wrong day: 13 of the 40 sensors in the seed-1 run (checked on 2026-12-06 against HAPI). The Observations' `effectivePeriod` already carries local offsets.

## Options considered
1. **Leave it in UTC** and have each reader convert: every reader repeats the same conversion and can get it wrong.
2. **Export the same instant with the local offset** (`2026-11-04T21:34:00-05:00`): still a valid `dateTime` of the same moment, and the first ten characters are the local day.
3. **Export only a date:** loses the time of day, which a reader may want.

## Decision
Option 2, using the project's `TIMEZONE`. The instant doesn't change; only how it is written.

## Why
It matches how the days are drawn and how `effectivePeriod` is already written, and it costs readers nothing.

## Consequences
- This refines ADR 0013 and doesn't reverse it: the same extension, the same instant, a different offset. ADR 0013 stays as merged.
- Anything that compares two values should parse them as instants, not compare strings.
- The offset follows daylight saving: -04:00 before 2026-11-01 and -05:00 after.
