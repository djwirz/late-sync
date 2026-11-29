# ADR-0009: Version one runs locally; no hosted demo

- Status: accepted
- Date: 2026-11-29

## Context
The usual target for a portfolio project here is deployed, tested and observable. Always-on managed Kafka is mostly paid. As of 2026-11-29, search results showed a small Aiven free Kafka tier that powers off when idle, and Redpanda Serverless as a time-limited trial; check both before relying on either.

## Options considered
1. **Local with Docker Compose, one command:** free and reproducible; nothing to click.
2. **A hosted demo on free tiers:** something to click; limits and idle shutdowns to nurse.
3. **A small paid server:** reliable, and a monthly cost and upkeep.

## Decision
Option 1 for version one.

## Why
The claim is that the results are right under bad delivery, and a checked run proves that better than a status page.

## Consequences
The README and CI have to carry the demonstration. A hosted demo can be added later with a new ADR.
