# late-sync

A Kafka pipeline for synthetic inhaler sensor data. A sensor on an inhaler records each puff and sends it only when a phone is nearby, so data arrives hours or weeks late, out of order, or twice. late-sync turns that into controller and rescue adherence data that says how sure it is: **a blank day is not a zero.** A day counts as zero only once a later sync proves the sensor was quiet.

**Status:** v1.0.0 is released (2026-12-07), and small additions have followed: the as-of FHIR export and each sensor's last sync on its `Device` (both asked for by [Respiratory view](https://github.com/djwirz/respiratory-view), which reads a pinned snapshot of the export) and the late-data study below. Local only: there is no hosted demo ([ADR 0009](docs/adr/0009-local-only-no-hosted-demo.md)).

Synthetic data only. Sensor and sync behaviour is invented or drawn from public sources. **Not a medical device and gives no clinical advice.**

## Run it

Needs Docker, [uv](https://docs.astral.sh/uv/) and Python 3.12. One command starts the local stack, runs a seeded simulation with every fault turned on through the whole pipeline, and prints the checker's report. It took about four minutes on a laptop, most of it the day-by-day replay.

```bash
./demo.sh
```

The exit code is the checker's: 1 if any invariant fails. CI runs this same command. Add `--fhir` to also load the results into a HAPI server beside the cohort, and `--dashboard` to start Prometheus and Grafana (open <http://127.0.0.1:3000>); both take a minute or two longer to start.

## What a run shows

These are real outputs of the demo on seed 1. The two pictures are drawn from that run's tables and archive by `uv run late-sync figures` (plain SVG, no plotting library). Numbers from one run, not a benchmark: another seed gives other numbers.

**The checker** compares what the pipeline stored with what the simulator knows really happened. In this run, 4,356 puffs were stored once each, though 490 repeat sends of puffs were absorbed; none invented; 3,444 days were confirmed and none had a wrong count (1,619 of them true zeros); 63 days were still provisional at the end, 4 held back because a sensor's clock jumped; and a replay of the archive rebuilt the same tables.

**How late the data was.** Half of the puffs arrived within about a day of happening, nine in ten within about a week, 99 in 100 within about 17 days, and the longest took about 32 days. About half arrived more than a day late. After a day ended, 1,936 of 3,444 confirmed days were proven the next day, and 360 took more than a week. (Counted in whole simulated days.)

![How late the puffs arrived: half within about a day, 99 in 100 within about 17 days](docs/arrival-delay.svg)

**Controller adherence.** Patients miss doses, some a few and some many, with a few bad spells (every rate invented, spec §8). The simulator really took 3,043 of 3,640 scheduled controller doses (about 84%). `late-sync adherence` reads confirmed days only: one steady patient shows `91 of 91 days confirmed; 0 left out. Doses taken 179 of 182 scheduled.`, a lapsing one `Doses taken 89 of 182 scheduled.` Of the confirmed controller days, 463 were below the schedule and 181 had no dose at all, which are true zeros: the day was proven complete and nothing was taken. The checker holds those days to the same exact counts as any other.

![Controller doses taken, 20 patients by day: bad spells show as orange runs, and days not yet proven complete are hatched, never orange](docs/controller-days.svg)

**One day changing as syncs arrived.** A rescue-inhaler day from the run, chosen by a rule (the day with the most changes that went from unknown to provisional to confirmed), not by hand:

```
Rescue inhaler, patient 6fb2a51e, Saturday 2026-08-08 (America/New_York).

arrived     status       count               what changed
before any  unknown      none                nothing proves anything about the day
2026-08-08  provisional  no count yet        a sync arrived, but no puffs seen for the day yet
2026-08-09  provisional  at least 1 puff     more puffs arrived
2026-08-13  confirmed    2 puffs             a later sync proved the sensor had sent everything through the day's end
```

Until 2026-08-13 nobody could say the answer was two. The pipeline said "at least one" and, before that, nothing, never zero.

**What waiting costs.** A study over invented phone and sync settings (`late-sync study`, in memory) compares a naive reading, where a day with no data counts as zero doses, with the completeness-aware one. In this simulation the naive figure reads about 6 to 15 points low and does not close by waiting; the aware one matches the truth on every day it reports and says how many days it left out. A method demonstration on synthetic data, not a finding: [the study](docs/late-data-study.md).

![Naive against completeness-aware controller adherence, by how late you look: the naive figure falls short of the truth, the aware one reports fewer days but exact ones](docs/late-data-study.svg)

![The dashboard after a run: patient-days by status, records stored, consumer lag, dead letters, and a count of confirmed days that changed later, which stays at 0](docs/dashboard.jpg)

## How it is checked

Six invariants hold, and a checker tests them against the simulator's truth file (spec §7):

1. **Counted once:** each puff received is stored exactly once, however often it was sent.
2. **Nothing invented:** every stored puff exists in the truth.
3. **Never confidently wrong:** a `confirmed` day has the true counts (within a 15 minute margin at midnight).
4. **Silence isn't zero:** a day with no proof of completeness is never reported as zero, in the tables or in the FHIR output.
5. **Rebuildable:** replaying the archive gives the same adherence tables.
6. **The pipeline never reads the truth file.** Only the checker does; a scan of the package shows it.

The checks are shown able to fail: the tests change a confirmed day, an unproven zero, an archive and a FHIR Observation on purpose and expect the checker to object. Property tests cover any order and repetition of records, and drift and daylight saving (including the 25-hour day on 2026-11-01).

## Shape

```
simulator ──▶ Kafka ──▶ ingester ──▶ Postgres ──▶ adherence worker ──▶ FHIR Observations ──▶ HAPI
    │             └───▶ archiver ──▶ Parquet ──▶ DuckDB (arrival delays, replay)
    └──▶ truth file ──▶ checker ◀── Postgres          Postgres + Kafka ──▶ metrics ──▶ Prometheus ──▶ Grafana
```

- Python 3.12, Apache Kafka (single node), Postgres, Parquet and DuckDB, HAPI FHIR, Prometheus and Grafana, all in Docker Compose on one machine. Local only, no hosted demo ([ADR 0009](docs/adr/0009-local-only-no-hosted-demo.md)).
- Patients come from [synthetic-cohort](https://github.com/djwirz/synthetic-cohort), pinned to a tag.
- Our own idempotent consumers, not a stream framework ([ADR 0003](docs/adr/0003-own-idempotent-consumers.md)): records are stored under a unique key, affected days are marked dirty in the same transaction, and a worker recomputes them from the stored records.
- Design: [docs/spec.md](docs/spec.md) and the decisions in [docs/adr/](docs/adr/).

## Limits

Honest about what this is not:

- Missed controller doses are invented, not sourced: a rate per patient and a few bad spells. Real adherence patterns differ, and the figures here say nothing about real patients.
- A sensor's counter is assumed never to reset (ADR 0004); only its clock can.
- One sensor per patient and role; no replacement.
- The phone's clock is trusted.
- A sensor that never records a puff leaves no gap in its counter, so a `confirmed` day could still be missing it; the completeness proof can't see that, and the simulator doesn't model it ([simulator-parameters.md](docs/simulator-parameters.md)).
- Every simulator rate is invented, and each says so in `Settings`. Nothing here is how any real product behaves.
- No SMART launch in front of HAPI, and only the 20 cohort patients that have inhalers are loaded.
- Pipeline stages are run by hand (the demo does this for you); there is no scheduler.

## The steps, one by one

```bash
docker compose up -d --wait               # Kafka and Postgres
uv sync
uv run late-sync init                     # topics, tables, the cohort's sensors
uv run late-sync reset
uv run late-sync simulate --seed 1
uv run late-sync ingest --until-idle
uv run late-sync archive --until-idle
uv run late-sync work
uv run late-sync replay
uv run late-sync check runs/seed-1
uv run late-sync report
uv run late-sync story
docker compose --profile fhir up -d hapi   # a minute or two to start
uv run late-sync fhir export
uv run late-sync fhir export --as-of 2026-09-15   # the state at the end of that day (needs replay)
uv run late-sync fhir load
uv run late-sync fhir check
docker compose --profile observe up -d     # Prometheus and Grafana
uv run late-sync metrics                   # serves http://127.0.0.1:9108/metrics
uv run late-sync adherence <patient-id> --role controller
```

`simulate` sends about 7,100 records for about 4,500 true puffs (13 weeks to 2026-11-01, 40 sensors), writes the truth to `runs/seed-1/` and delivers the records with every fault on; `--no-faults` sends each puff once, in order. `ingest` stores each record once and marks the affected days dirty; records it cannot accept go to the `sensor.rejected` topic with a reason. `work` recomputes the dirty days from the stored records and keeps a history of each change. `archive` writes every record to `archive/` as Parquet. `replay` rebuilds the tables from the archive into a scratch schema, a simulated day at a time (about two and a half minutes for seed 1; `--one-pass` is faster), and compares them with the live ones. `check` prints each invariant as holds, fails or not checked yet (5 until a `replay` has run). `report` and `story` read the archive and the replay. `fhir export` writes one transaction bundle per patient to `fhir/`; `fhir load` puts the cohort patients (as PUTs, so their ids survive) and then those bundles into HAPI at `http://127.0.0.1:8080/fhir`; `fhir check` compares HAPI's Observation counts by status with the tables. `fhir export --as-of <day>` writes the same bundles as the pipeline knew them at the end of that simulated day (from the replay's history, day resolution, to `fhir/as-of-<day>/`; ADR 0014). A day nobody has proven is exported as `registered` with no number, and a provisional count is "at least". `metrics` reports what is stored, what is waiting and how far each consumer is behind; the Prometheus and Grafana images are pinned and bind to loopback only. `adherence` sums confirmed days only and says how many days that was and how many were left out. About 3% of puffs never arrive in the run (sensors that stopped, puffs after a last sync); that is the simulator's doing and the checker knows it. `reset` empties the topics, tables and archive; a Kafka restart also loses the topic, so run `init` again after one.

Checks: `uv run ruff check && uv run ruff format --check && uv run mypy && uv run pytest`, and `uv run pytest -m integration` with the stack running (`docker compose --profile fhir up -d --wait`, which also starts HAPI).

Synthetic data. Not a medical device; gives no clinical advice.
