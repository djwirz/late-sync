# ADR-0013: Each sensor's Device carries the time of its last sync

- Status: accepted
- Date: 2026-12-07

## Context
Respiratory view wants to show "last synced N days ago" for each sensor. Its spec (§5.3) and ADR 0012 read a `last-sync` extension on the sensor's `Device`, proposed to late-sync, and say "Last sync not reported" until it exists. The shape is late-sync's to settle (ADR 0011 leaves the Device otherwise as it is).

## Options considered
1. **The latest sync's phone time**, on the `Device`, from every sync stored.
2. **The latest *complete* sync** (every puff up to it stored, ADR 0004): closer to "how current is this", but it hides a sync that did arrive.
3. **The sensor's own time at its last sync:** drifts, which slice 4 models.
4. **Nothing on the Device; readers infer it from the Observations:** a stand-in presented as a sync.

## Decision
Option 1. Each `Device` gets one extension: URL `http://example.org/late-sync/StructureDefinition/last-sync`, a `valueDateTime` holding the latest stored sync's `phone_time`. A sensor that has never synced gets no extension.

## Why
The phone's clock is the one the pipeline trusts. A missing extension is honest where a made-up date wouldn't be (invariant 4). Completeness is already said by the day statuses and "last confirmed day", so the extension need not carry it.

## Consequences
- A sync does not mean every puff arrived; the extension says nothing about completeness, and readers must show it beside the confirmed days.
- The URL is under the reserved `example.org` domain like the other local codes; it is not a registered StructureDefinition. A new ADR can supersede that if one is published.
- Re-exporting updates the same Device, so the value follows new syncs.
