# ADR-0002: Apache Kafka, one node, records keyed by sensor

- Status: accepted
- Date: 2026-11-29

## Context
The pipeline needs a durable log that redelivers, replays and decouples arrival from processing. It runs on one machine and in CI. Kafka is a skill the other projects don't show.

## Options considered
1. **Apache Kafka in KRaft mode:** the real thing and the name employers ask for; a JVM, slower to start.
2. **Redpanda:** same protocol, lighter and quicker in CI; says "compatible", not Kafka.
3. **A queue (SQS, Redis streams, Postgres):** simpler, but no partitioned, replayable log, and no new skill.

## Decision
Option 1: a single Apache Kafka node in Docker, one input topic `sensor.records` keyed by sensor id, and one dead-letter topic `sensor.rejected`.

## Why
It proves the skill meant to be proved, and keying by sensor keeps a sensor's records in one partition. Redpanda stays possible because only the protocol is used.

## Consequences
One node means replication and broker failover aren't shown. Partition order is arrival order, so nothing may assume records are in puff order. Few topics and partitions keeps a small managed free tier possible later.
