# late-sync

A Kafka pipeline for synthetic inhaler sensor data. A sensor on an inhaler records each puff and sends it only when a phone is nearby, so data arrives hours or weeks late, out of order, or twice. late-sync turns that into controller and rescue adherence data that says how sure it is: a day with no puffs counts as zero only once a later sync proves the sensor was quiet.

**Status:** slice 6 of 7. Late, shuffled, doubled and missing records go in; each patient-day comes out as `confirmed`, `provisional` or `unknown`, and only a proven-complete day may say zero. A checker compares everything with what really happened (invariants 1 to 4 and 6, and 5 from the replay). Sensor clocks drift and sometimes jump; puffs are placed on local days (including the 25-hour day) by correcting with the surrounding syncs, and a day touched by a jump is never confirmed. Every record is also archived to Parquet, and a replay of the archive rebuilds the same tables (invariant 5); a DuckDB report says how long data took to arrive. The adherence days are exported as FHIR R4 Observations (`final`, `preliminary`, or `registered` when nothing proves the day) and loaded into HAPI beside the cohort, with the cohort's own patient ids. No dashboard yet. Not a medical device; the numbers give no clinical advice. Design: [docs/spec.md](docs/spec.md) and [docs/adr/](docs/adr/).

## Planned shape

```
simulator ──▶ Kafka ──▶ ingester ──▶ Postgres ──▶ adherence worker ──▶ FHIR Observations ──▶ HAPI
    │             └───▶ archiver ──▶ Parquet ──▶ DuckDB (arrival delays, replay)
    └──▶ truth file ──▶ checker ◀── Postgres
```

- Python, Apache Kafka (single node), Postgres, Parquet and DuckDB, all in Docker Compose on one machine.
- Patients come from [synthetic-cohort](https://github.com/djwirz/synthetic-cohort), pinned to a tag.
- A checker compares the results with what the simulator knows really happened.

Synthetic data only. Sensor and sync behaviour is invented or drawn from public sources. Not a medical device.

## Run it

Needs Docker, [uv](https://docs.astral.sh/uv/) and Python 3.12.

```bash
docker compose up -d --wait
uv sync
uv run late-sync init
uv run late-sync reset
uv run late-sync simulate --seed 1
uv run late-sync ingest --until-idle
uv run late-sync archive --until-idle
uv run late-sync work
uv run late-sync replay
uv run late-sync check runs/seed-1
uv run late-sync report
docker compose --profile fhir up -d hapi   # a minute or two to start
uv run late-sync fhir export
uv run late-sync fhir load
uv run late-sync fhir check
uv run late-sync adherence <patient-id> --role controller
```

`simulate` sends about 7,500 records for 5,186 true puffs (13 weeks to 2026-11-01, 40 sensors), writes the truth to `runs/seed-1/` and delivers the records with every fault on; `--no-faults` sends each puff once, in order. `work` recomputes every day the ingester marked dirty, from the stored records, and keeps a history of each change. `check` compares what was stored and what the worker said with the truth and prints each invariant as holds, fails or not checked yet (5 until a `replay` has run). `archive` writes every record to `archive/` as Parquet; `replay` rebuilds the tables from it into a scratch schema, a simulated day at a time (about two and a half minutes for seed 1; `--one-pass` is faster), and compares them with the live ones; `report` says how long data took to arrive. `fhir export` writes one transaction bundle per patient to `fhir/`; `fhir load` puts the 20 respiratory cohort patients (as PUTs, so their ids survive) and then those bundles into HAPI at `http://127.0.0.1:8080/fhir`; `fhir check` compares HAPI's Observation counts by status with the tables and looks for any zero that is not `final`. A day nobody has proven is exported as `registered` with no number, and a provisional count is "at least". `adherence` sums confirmed days only and says how many days that was and how many were left out; patient ids come from `synthetic_cohort.inhalers()`. About 6% of puffs never arrive in the run (sensors that stopped, puffs after a last sync); that is the simulator's doing and the checker knows it. Records the ingester cannot accept go to the `sensor.rejected` topic with a reason. `reset` empties the topics and tables; a Kafka restart also loses the topic, so run `init` again after one.

Checks: `uv run ruff check && uv run ruff format --check && uv run mypy && uv run pytest`, and `uv run pytest -m integration` with the stack running (`docker compose --profile fhir up -d --wait`, which also starts HAPI).

Synthetic data. Not a medical device; gives no clinical advice.
