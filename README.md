# late-sync

A Kafka pipeline for synthetic inhaler sensor data. A sensor on an inhaler records each puff and sends it only when a phone is nearby, so data arrives hours or weeks late, out of order, or twice. late-sync turns that into controller and rescue adherence data that says how sure it is: a day with no puffs counts as zero only once a later sync proves the sensor was quiet.

**Status:** planned, no code yet. Design: [docs/spec.md](docs/spec.md) and [docs/adr/](docs/adr/).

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
