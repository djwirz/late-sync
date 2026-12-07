# ADR-0014: An "as of" FHIR export, from the replay history and simulated arrival time

- Status: accepted
- Date: 2026-12-06

## Context
Respiratory view wants to show a day moving from unknown to provisional to confirmed as data arrives, which takes two exports of one run at different simulated times (its request note, section 2). It proposed `late-sync fhir export --as-of <time>`, reading `adherence_history.as_of` and `syncs.phone_time <= as_of`. Two things in the tables make that not quite work:

- `as_of` is only written by the replay (ADR 0010), into the scratch `replay` schema. The live worker writes NULL, because the pipeline has no simulated clock.
- `phone_time` is the phone's clock. A sync made before the as-of time can reach the pipeline long after it, so filtering on `phone_time` would show a last sync the pipeline had not yet heard of.

## Options considered
1. **As proposed:** `as_of` from history, syncs filtered on `phone_time`. Shows syncs the pipeline did not yet have.
2. **History for days, simulated arrival time for syncs** (chosen).
3. **Give the live worker a simulated clock** so the live tables carry `as_of`. A large change to the pipeline for a demo need, and replay already does this.
4. **Run a fresh pipeline to each time and export.** Slow, and not the same records in the same order.

## Decision
Option 2.
- `late-sync fhir export --as-of <date or time with offset>` reads the replay schema. It stops with a message if no replay has run.
- A day's state is its latest replay history row stamped at or before the time; with no such row it is `unknown`. `issued` is that row's stamp. Status, count, doses and reason come from the row, so the usual rules (invariant 4: a zero only on a confirmed day) hold unchanged.
- A Device's `last-sync` is the latest `phone_time` among syncs that had **arrived** by then. A replay now stores each sync's simulated arrival time (the archived `received_at`) in `syncs.received_at`; the live ingester still leaves it to the clock. Syncs with no arrival time are never counted.
- **Resolution is one day.** The replay applies records a simulated arrival day at a time and stamps changes with that day's end, so the time is floored to the last local day end at or before it. A date means the end of that day. The export says its effective time in the Bundle's `timestamp`.
- The files go to `fhir/as-of-<day>/` (or `--out`), so the current export is kept; ids are unchanged, so loading one over another updates it.
- A confirmed day stays confirmed in later as-of exports with the same count (invariant 3); a test holds this across several times and against the live export after the last arrival.

## Why
It uses what already exists and is already checked (replay, invariant 5), asks nothing of the pipeline, and answers what a reader needs: what the pipeline knew at that time. Using arrival rather than phone time keeps "last sync" honest (invariant 4's spirit: never show more than was known).

## Consequences
- An as-of export needs `late-sync replay` first (about two and a half minutes on seed 1).
- Day-level only: no mid-day states, even though syncs have exact arrival times.
- The history only records changes; a day never touched before the time is `unknown`, which is right.
- The replay's `syncs.received_at` is now simulated arrival; the comparison with the live tables does not use it, so invariant 5 is unaffected.
- Real clocks are never involved: this is for the synthetic run only.
