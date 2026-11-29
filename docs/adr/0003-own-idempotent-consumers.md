# ADR-0003: Our own consumers: idempotent writes, recompute from stored records

- Status: accepted
- Date: 2026-11-29

## Context
Data can be weeks late, which stretches windowed stream processing badly: either windows stay open for weeks or late data is dropped. Delivery is at least once.

## Options considered
1. **Plain `confluent-kafka` consumers** writing to Postgres: every guarantee is ours to write and test.
2. **Quix Streams:** windows and state in Python; less code, awkward for days-late data, and the guarantees are the library's.
3. **PyFlink:** event-time watermarks and checkpoints; a JVM cluster and much more to run and learn.
4. **Kafka transactions for exactly-once:** covers Kafka to Kafka, not the write to Postgres.

## Decision
Option 1. The ingester stores each record under a unique key, marks affected patient-days dirty in the same database transaction, and commits its offset only afterwards. A worker recomputes dirty days from all stored records; nothing is incremented.

## Why
At least once delivery plus idempotent writes gives the right result and is easy to explain. Recomputing makes late, duplicate and reordered data the same ordinary case.

## Consequences
No framework keyword for stream processing. Recompute cost grows with records per day, which is tiny here. Rebalancing and offset handling must be tested by us.
