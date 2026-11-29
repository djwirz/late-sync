# ADR-0005: Postgres for current results, a Parquet archive read with DuckDB

- Status: accepted
- Date: 2026-11-29

## Context
Adherence needs upserts and transactions. Questions about arrival ("how late is the data?") need the raw stream, duplicates included. Replay needs records kept longer than a topic's retention should be trusted for.

## Options considered
1. **Postgres only:** one store; deduplication throws away what actually arrived.
2. **Postgres plus Parquet files, queried with DuckDB:** keeps the raw stream cheaply and shows an analytical path; one more consumer.
3. **Parquet and DuckDB only:** poor fit for concurrent upserts.
4. **A table format or warehouse (Iceberg, a cloud warehouse):** much more machinery than this volume needs.

## Decision
Option 2. A separate consumer group writes every record, as received, to Parquet.

## Why
Each store does what it's good at, and the archive can't be affected by mistakes in ingestion.

## Consequences
The archive can itself hold a batch twice after a crash, so queries deduplicate. Replay must be shown to give the same tables (invariant 5).
