# ADR-0010: The archive's layout, the arrival stamp, and replay into a scratch schema

- Status: accepted
- Date: 2026-12-05

## Context
ADR 0005 chose a Parquet archive beside Postgres. Slice 5 has to build it, and show that replaying it rebuilds the adherence tables (invariant 5) and say when data arrived. Four things are costly to change once an archive exists: what a file holds, how repeats are told apart, where "when it arrived" comes from, and where a replay writes.

Arrival is the awkward one. The simulator replays months of delivery in minutes, so Kafka's own timestamps are wall-clock and say nothing about the simulated arrival. Setting them to the simulated time would put 2026-08 timestamps on a broker running in December, where retention could delete them.

## Options considered
1. **Arrival from the Kafka timestamp**, set to the simulated time: no new field, but at the mercy of retention and of broker timestamp rules.
2. **Arrival as a field inside the record:** changes the record schema (§5.2) and mixes transport into the payload.
3. **Arrival as a Kafka header `received-at`**, stamped by the simulator as a gateway would: transport metadata, outside the payload, safe from retention.
4. **Replay into the live tables** after truncating them: simple, but a failed replay destroys the result being checked.
5. **Replay into a scratch Postgres schema** with the same schema file, ingest code and worker.

## Decision
- Archive: `archive/records/p{partition}-o{first}-{last}.parquet`, one file per partition per batch, written to a temporary name and renamed. Columns are `partition`, `offset`, `key`, `value` (the raw bytes, malformed records too), `kafka_timestamp` and `received_at`. Nothing is parsed or dropped.
- Repeats: `(partition, offset)` identifies a record. A crash between writing a file and committing offsets writes a batch again, so files may overlap; readers keep one row per `(partition, offset)`.
- Arrival: option 3. The header is read by the archiver and the report only; the ingester and worker ignore it. It is a gateway-style stamp, not the truth file: it says when a record arrived, not what really happened, so it does not touch invariant 6.
- Replay: option 5, into schema `replay`, through `ingest.store_record` (the code the ingester runs per record) and the same worker. Normally one step per simulated arrival day with a worker pass after each, which also gives each day's status over time (`adherence_history.as_of`). It compares `adherence_days`, actuations, syncs and rejections with the live tables, and fails if any differ or if the replay had to change a confirmed day.

## Why
The archive stays a faithful copy that nothing in ingestion can spoil. Using the ingest code means a replay tests the real pipeline, not a copy of it. A scratch schema leaves the live result intact when the comparison fails.

## Consequences
- Replay checks the pipeline against itself and the archive against Kafka's content. It does not compare with the truth; the checker does that for invariants 1 to 4.
- Order does not matter for puffs and syncs, but two different puffs claiming one `(sensor_id, seq)` are first come, first kept, so a replay in a random order can keep the other one. Replay in arrival order reproduces the live result. The tests shuffle only runs without conflicting puffs.
- Confirmation delays are only as fine as the replay step, one simulated day.
- Files are small, one per batch and partition. Compaction is left until it matters.
- The archive and the replay schema are local files and tables, git-ignored; `reset` removes them.
