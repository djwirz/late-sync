# Artifact spec: late-sync

v1 built, 2026-12-07 (first drafted 2026-11-29).

## One line
Turns inhaler sensor data that arrives late, out of order or twice into controller and rescue adherence a clinician could trust, because it says what it doesn't know yet.

## Market skills it proves
Kafka (streaming), data pipelines, Python, PostgreSQL, testing (property-based), observability, FHIR. Chosen from the lineup gap found on 2026-11-29 (strong on correctness under failure, light on streaming and data pipelines). Not yet checked against `resume-score.json`, which doesn't exist yet.

## Problem and users
- **Who has the problem:** anyone reading adherence data from a connected inhaler: a patient, a care team, a study.
- **What they do today:** see a number or a calendar. A blank day can mean "took nothing" or "hasn't synced".
- **Why it matters:** the two call for opposite responses. A missed controller dose and an unsynced phone look the same unless the pipeline tells them apart.

## Scope
- **Must have:** a seeded simulator with late, out-of-order and duplicate delivery; Kafka ingestion that is safe to replay; day statuses that separate confirmed from provisional and unknown; adherence recomputed when late data lands; a checker against the simulator's truth; a Parquet archive queried with DuckDB, including when data arrived; FHIR Observations loaded into HAPI; CI; metrics and a dashboard; one command to run it.
- **Nice to have:** load tests, broker kills and rebalance drills with published results; a hosted demo.
- **Non-goals (on purpose):** real devices or Bluetooth code, a phone app, a user interface (Respiratory view's job), clinical alerts or advice, nebulizers, a multi-broker cluster, a stream-processing framework (spec §2).

## Success metric
Across seeded runs with every fault turned on, the checker finds no lost, doubled or invented puffs and no `confirmed` day with wrong counts, and a replay reproduces the same tables.

## Constraints
- **Time:** an honest guess of two to four days of part-day sessions; Kafka is newer ground.
- **Budget:** nothing.
- **Data:** synthetic only: `synthetic-cohort` patients and simulated sensors.
- **Privacy:** public patterns only. No employer code, data or names beyond what's public.
- **Hosting:** none. Docker Compose on one machine.

## Quality plan
- **Tests:** unit; property-based tests over delivery orders and duplicates; integration against real Kafka and Postgres in containers; an end-to-end seeded run checked in CI.
- **Evals (AI features):** none. There is no AI feature here.
- **Observability:** structured logs, metrics (consumer lag, arrival delay, duplicates, rejects, days by status), one dashboard.
- **Accessibility and performance targets:** no UI. The seeded demo run should finish in a few minutes on a laptop.
- **Security basics:** input validation on every record, dead-letter topic, no secrets in the repo, gitleaks. The local services are not exposed beyond the machine.
- **CI/CD:** ruff, mypy, pytest, gitleaks and the checked end-to-end run on every PR. No deploy.

## Depth target
Current rung: 3 (engineered), with v1.0.0 released on 2026-12-07. The usual "deployed" part of the rung is deliberately replaced by a one-command local run (ADR 0009).

## Build stack (in order)
1. `inhalers.json` in synthetic-cohort (released as v0.3.0 on 2026-12-03).
2. Simulator, Kafka, ingester, Postgres.
3. Completeness and adherence; archive and replay; FHIR output; observability.
