# late-sync

A Kafka pipeline for synthetic inhaler sensor data. A sensor on an inhaler records each puff and sends it only when a phone is nearby, so data arrives hours or weeks late, out of order, or twice. late-sync turns that into controller and rescue adherence data that says how sure it is: a day with no puffs counts as zero only once a later sync proves the sensor was quiet.

**Status:** slice 1 of 7, a walking skeleton: the simulator sends clean puffs for the cohort and the ingester stores each one once. No delivery faults, completeness or adherence yet. Design: [docs/spec.md](docs/spec.md) and [docs/adr/](docs/adr/).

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

## Run slice 1

Needs Docker, [uv](https://docs.astral.sh/uv/) and Python 3.12.

```bash
docker compose up -d --wait
uv sync
uv run late-sync init
uv run late-sync simulate --seed 1
uv run late-sync ingest --until-idle
uv run late-sync count
```

`simulate` sends 5186 puffs (13 weeks to 2026-11-01, 40 sensors) with a controller taken on time, so the count should match. Send them again and the count stays the same: a puff is stored once however often it was sent. A record that fails validation stops the ingester for now; dead letters come in slice 2.

Checks: `uv run ruff check && uv run ruff format --check && uv run mypy && uv run pytest`, and `uv run pytest -m integration` with the stack running.

Synthetic data. Not a medical device; gives no clinical advice.
