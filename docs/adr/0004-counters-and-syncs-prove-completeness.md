# ADR-0004: Sensor counters and sync reports prove completeness

- Status: accepted
- Date: 2026-11-29

## Context
A day with no puffs may be a real zero or a sensor that hasn't synced. Arrival time can't tell them apart.

## Options considered
1. **A time-based watermark** ("after a few days, the day is final"): simple, and wrong whenever someone syncs later.
2. **Syncs alone** ("a later sync covers the day"): wrong if some of that sync's puffs were lost on the way.
3. **A per-sensor puff counter plus a sync report of the last counter value:** the pipeline can prove it holds everything up to a time.

## Decision
Option 3. A sensor is complete through a sync's time once every counter value up to that sync's `last_seq` is stored. A day is `confirmed` only when every sensor in its role is complete through the day's end; otherwise it is `provisional` or `unknown`.

## Why
It is evidence, not a guess.

## Consequences
The simulated sensor must keep a counter and report it at each sync; that is a design choice here, not a claim about any real device. A lost sensor leaves days unconfirmed forever, which is the honest answer. Clock error limits how sharp day boundaries are (spec §5.4). The design depends on the counter never restarting; a reset needs handling (spec §12).
