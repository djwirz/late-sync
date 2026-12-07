# late-sync: spec

Status: v1 built · Date: 2026-11-29, updated 2026-12-07 · Owner: Dan

## 1. Problem

A sensor clipped to an inhaler records each puff. It has no network of its own: it holds what it recorded until a phone comes near over Bluetooth, and the phone passes it on. So the data arrives hours, days or weeks after the puff, in batches, sometimes out of order, and sometimes twice because an acknowledgement was lost. Some sensors stop syncing altogether.

Anyone reading the result wants two things: how many scheduled **controller** doses were taken, and how often the **rescue** inhaler was needed. Both go wrong quietly if the pipeline treats "nothing received" as "nothing happened".

late-sync is the pipeline from the device's end to that answer. Every day it reports carries a status saying how much is known, and the answer changes honestly when late data lands.

### Why this is worth building (portfolio framing)
It shows Kafka consumers that are safe under redelivery, event time against arrival time, a data pipeline with an archive and replay, correctness proved against a known truth, and FHIR output. It tells the connected-inhaler story using public patterns only.

## 2. Non-goals (v1)

- **Devices, Bluetooth and phone apps.** The simulator stands in for all three and produces to Kafka directly. A real product would have an HTTP gateway in between.
- **A user interface.** Respiratory view is the app.
- **Clinical judgment.** No alerts, risk scores or advice.
- **Nebulizers, spacers, technique, priming puffs.**
- **A stream-processing framework** (ADR 0003).
- **Scale.** A few dozen patients. Load tests, rebalance drills and broker kills are later work, if at all.
- **A hosted deployment** (ADR 0009).

## 3. Appetite

- **Time:** two to four days of part-day sessions, most of the doubt being in slices 3 and 4.
- **Money:** nothing.
- **If time runs short, cut in this order:** the dashboard (metrics stay), the DuckDB arrival report, FHIR loading into HAPI (files stay), clock drift (time zones stay). Never cut: the faults, idempotent ingest, day statuses, the checker and replay.

## 4. Architecture

```
                        sensor.records                    ┌─ adherence worker ─┐
 simulator ──produce──▶  (Kafka, keyed   ──▶ ingester ──▶ │      Postgres      │ ──▶ FHIR export ──▶ HAPI
     │                    by sensor)            │         └────────────────────┘
     │                        │                 └──▶ sensor.rejected
     │                        └──▶ archiver ──▶ Parquet ──▶ DuckDB
     └──▶ truth file ──────────────▶ checker ◀── Postgres
```

| Part | Does |
|---|---|
| `simulate` | From a seed and the cohort: true puffs, sensor memory, sync times, faults. Produces records and writes the truth file. |
| ingester | Validates, stores each record once, marks affected patient-days dirty, then commits its offset. Bad records go to `sensor.rejected`. |
| adherence worker | Recomputes each patient role that has a dirty day, over its whole span, from the stored records, and sets each day's status. A clock correction can move a puff to another day, so one dirty day is not enough to know what changed. |
| archiver | Its own consumer group. Writes every record, duplicates and bad records included, as received to Parquet, with the simulated arrival time from the `received-at` header (ADR 0010). Never parses. |
| replay | Rebuilds the tables from the archive into a scratch schema with the ingest code and the worker, then compares them with the live ones (invariant 5). |
| metrics | A read-only exporter (`late-sync metrics`): at each scrape it reads Postgres and Kafka and reports puffs and syncs stored, days by status, dirty-day backlog, dead letters by reason, consumer lag, repeats absorbed and confirmed days changed later. Stages are short commands, so counters inside them would vanish when they exit. Prometheus and Grafana (Compose profile `observe`) show it. |
| report | DuckDB over the archive and the replay: delay from puff to arrival, and from a day's end to `confirmed`. |
| FHIR export | Turns adherence days into FHIR R4 resources, one transaction bundle per patient, and loads them into HAPI beside the cohort (ADR 0011). `fhir check` asks HAPI for counts by status and for any zero that is not `final`. |
| checker | Compares stored results with the truth file and reports each invariant. |

## 5. Data

### 5.1 From synthetic-cohort

The cohort's bundles hold prescriptions, not use. Of the 20 patients in its respiratory run (the cohort has 9 with asthma and 11 with COPD), only four have both a controller and a rescue inhaler that a sensor could attach to; most rescue prescriptions are nebulizer solution. Many controller prescriptions also say "take as needed" and one has no dosage at all, so neither role nor schedule can be read from `dosageInstruction`.

So **a new synthetic-cohort release was needed first**, and it is **v0.3.0** (released 2026-12-03; late-sync pins `--tag v0.3.0`). It is not v0.2.0: that tag was already taken by one hand-written, instruction-like dosage text for a prompt-injection eval (that repo's ADR 0004) and adds no inhaler data. v0.3.0 adds a new file, `inhalers.json`, giving each respiratory patient a controller and a rescue inhaler (RxNorm code, form, puffs per dose, doses per day), each product marked as from Synthea or assigned; the regimen is always assigned. Bundles and `members.json` stay byte-identical to v0.2.0. The shape is that repo's decision, in its own ADR 0005. See ADR 0007.

Interface: `synthetic_cohort.inhalers()` returns 40 entries (one controller and one rescue for each of the 20 patients) with `patient_id`, `role`, `rxnorm`, `display`, `form`, `puffs_per_dose`, `doses_per_day` (null for rescue, which is as needed) and `source`. `patients()` lists the cohort. Every controller is twice daily; how often rescue is used is this project's to invent (§8).

### 5.2 Records on `sensor.records`

One topic, keyed by sensor id, so one sensor's records share a partition. Kafka's order is arrival order, not puff order.

| Record | Fields |
|---|---|
| `actuation` | `sensor_id`, `seq`, `sensor_time` |
| `sync` | `sensor_id`, `sync_id`, `last_seq`, `sensor_time_at_sync`, `phone_time` |

- `seq` is a counter the sensor increments for every puff, so `(sensor_id, seq)` identifies a puff forever and gaps are visible.
- A `sync` says: at `phone_time`, the sensor had recorded exactly the puffs up to `last_seq`.
- Which patient and inhaler a sensor belongs to is enrolment data, loaded into Postgres, not carried on each record.
- Every record has a `type` (`actuation` or `sync`) and a schema version. JSON, validated at the edge.
- A record that can't be accepted goes to `sensor.rejected` with a reason and where it was in Kafka, and is counted once in the `rejections` table. Reasons: `malformed`, `unknown_sensor`, `conflicting_seq` (a different puff claims a stored `(sensor_id, seq)`) and `conflicting_sync`. The dead-letter send is at least once.

### 5.3 Completeness (ADR 0004)

A sensor is **complete through time T** when there is a sync at T and every `seq` up to its `last_seq` is stored. A patient-day, per role, is then:

| Status | Meaning |
|---|---|
| `confirmed` | every sensor in that role is complete through the end of the day. Zero means zero. |
| `provisional` | some data for the day is here (a puff is stored in it, or a sync's time falls inside it) but completeness is not proven; the count can still rise |
| `unknown` | nothing says anything about the day yet. Not stored as a row: a missing row means unknown |

Completeness is judged per sensor on the phone's time axis (a sync says that at phone time P the sensor had recorded exactly seqs 1 to L; the phone clock is trusted, an invented simplification), and a sensor counts as enrolled from the start of the simulated period. A role is complete through the earliest of its sensors. A number is only reported as zero on a `confirmed` day: on an `unknown` day, or a `provisional` day with no puffs seen, it is empty, and a provisional count above zero means "at least". Day boundaries are local to the patient (all America/New_York for this cohort), so 2026-11-01 is 25 hours long. A day that overlaps an interval where the sensor clock jumped or ran backwards (§5.4) is never `confirmed`: it is `provisional` with reason `clock_anomaly`. A `confirmed` day shouldn't change. If it does (a sensor clock reset, say), the change is kept in history and counted in a metric, and it's treated as a bug until explained.

### 5.4 Time

The sensor's clock drifts. Each sync gives the sensor's time and the phone's time together, which gives an offset to correct by. Raw sensor time is stored and never overwritten; corrected time is derived. Completeness does not use the sensor's clock at all (§5.3); the clock only decides which day a puff falls on.

Method (slice 4). The two delivered syncs around a puff, found by their `last_seq`, bracket it in phone time without trusting any clock. Its corrected time is the sensor time plus the offset (phone minus sensor), interpolated linearly between those two syncs and clamped into the bracket. Before the first sync its offset is held, after a check that it is plausible at enrolment (10 minutes plus drift). A puff newer than every delivered sync is not placed on any day.

Resets. If the offset changes between two syncs by more than 500 ppm of the elapsed time plus 60 seconds, or sensor time runs backwards, that interval is suspect. Puffs in it are not placed, and a day overlapping it cannot be confirmed. The 500 ppm, 60 s and 10 minute figures are this pipeline's assumptions, well above the simulator's drift (invented, §8).

Margin. A puff within 15 minutes of local midnight may belong to either day, so the checker accepts a confirmed count between the puffs clearly inside the day and those within the margin outside it. The margin applies to day assignment, not to completeness. A unit test measures the worst placement error in simulated runs (about 35 seconds) and requires it below the margin, so the margin is generous on purpose. Settled in slice 4 (§12).

### 5.5 Adherence

- **Controller:** doses taken against doses scheduled for the day. Extra puffs are recorded but not credited, so a day never exceeds all of its doses. A patient can take fewer doses than scheduled, down to none: a day proven complete with no doses is a confirmed day of 0 of 2, a true zero. A day nobody has proven is never 0 of 2 (invariant 4); it is `provisional` or `unknown`, and a provisional count is "at least".
- **Rescue:** number of puffs, and whether it was used at all.
- Over a range of days, the figure is computed from `confirmed` days only and says how many days that was and how many were left out (`late-sync adherence`).

### 5.6 History

Each change to a day's counts or status is appended to a history table. That answers "what did we know on a given date?" and "how long after a day did we know it?"

## 6. Output for Respiratory view (ADR 0008)

FHIR R4 `Observation` resources per patient, day and role, with a `Device` per sensor:

| Day status | Observation |
|---|---|
| `provisional` | `status: preliminary` |
| `confirmed` | `status: final` |
| changed after `final` | `status: amended` |
| `unknown` | `registered`, with `dataAbsentReason: temp-unknown` and no value (ADR 0011) |

A number is exported only where one may be given (invariant 4): exact on `final`, zero included; "at least" (`comparator >=`) on a `preliminary` day that saw puffs; none otherwise. Ids are derived from patient, role and day, so re-exporting updates rather than duplicates. Codes for puff counts are a local code system (a LOINC search on 2026-12-06 found no daily puff-count code). Each Observation says it is synthetic and not a medical device. The cohort is loaded for the 20 patients with inhalers as PUTs that keep its own ids (ADR 0011). The assigned inhaler regimen is exported too, labelled as assigned, because the bundles don't hold it. `late-sync fhir export --as-of <day>` gives the same output as the pipeline knew it at the end of that simulated day, from the replay's history, written to its own folder (ADR 0014).

Respiratory view can't get this from the SMART Health IT launcher's hosted patients, which are a different population. It would launch against a server holding the cohort plus these resources. How a SMART launch is put in front of HAPI is Respiratory view's problem, and should be checked when it is planned.

## 7. Invariants and failure modes

1. **Counted once:** each puff the pipeline received is stored exactly once, however often it was sent.
2. **Nothing invented:** every stored puff exists in the truth file.
3. **Never confidently wrong:** a `confirmed` day has exactly the true counts (subject to the midnight margin, §5.4).
4. **Silence isn't zero:** a day without proof of completeness is never reported as zero.
5. **Rebuildable:** replaying the records gives the same adherence tables.
6. **The pipeline never reads the truth file.**

| Failure | What happens |
|---|---|
| A batch is re-sent after a lost acknowledgement | Unique key on `(sensor_id, seq)`; nothing changes. |
| Records arrive out of order or weeks late | Their days are marked dirty and recomputed. |
| The sync arrives before some of its puffs | The sensor isn't complete until the gap fills. |
| A sensor is lost and never syncs again | Its days stay `unknown` or `provisional` for good. |
| The archiver dies between writing a file and committing offsets | The batch is written again; readers keep one row per `(partition, offset)` (ADR 0010). |
| The ingester dies mid-batch | Uncommitted offsets are redelivered; the unique key absorbs the repeats. |
| A malformed or unknown-sensor record | Dead-lettered with a reason; the consumer carries on. |
| Two different puffs claim one `(sensor_id, seq)` | The first one stays; the other is rejected and counted. Not silently overwritten. Which one is first depends on arrival order (ADR 0010). |
| Sensor clock reset or far wrong | The interval is suspect; its puffs are not placed and its days stay `provisional` with reason `clock_anomaly` (§5.4). |
| Postgres is down | The ingester stops committing and retries; Kafka holds the backlog. |

## 8. Simulator

Seeded and reproducible: the same seed, cohort version and settings give the same records and truth. It models, per patient: how well they keep to the controller schedule (below), rescue use with a few bad spells, how often the phone is near, long gaps, sensors that stop, clock drift, lost acknowledgements. Each parameter is written down as invented or sourced from public material. The list, with the sources read, is [simulator-parameters.md](simulator-parameters.md). Delivery is replayed on a compressed clock, so months of data run in minutes.

Missed controller doses (added after slice 7): each patient keeps to the schedule at their own rate. About 70% are steady and take each dose with a chance of 93% to 100%; the rest take each dose with a chance of 50% to 85%; and on any day there is a 2% chance a bad spell starts, lasting 3 to 10 days, in which a dose is taken with a chance of 15%. A missed dose is a dose whose puffs never happen, so they are not in the truth file, which records only what was really taken. Every one of these figures is invented (`Settings` in `simulate.py`), none comes from a study or a product, and `Settings.clean()` turns them off. They use a random stream per patient, so rescue use and delivery are unchanged for a given seed. `run.json` records how many controller doses were scheduled and taken.

Since slice 2 it models phone syncs (a patient's phone is near with some chance each day, with occasional long gaps), sensors that stop syncing for good, batches that arrive shuffled with the sync anywhere in them, puffs a sync covers that arrive only in a later batch, batches sent twice, and a few bad records (malformed, unknown sensor, conflicting puff). Every rate is invented and sits in `Settings` in `simulate.py`. Since slice 4 each sensor has a clock that is wrong by up to 2 minutes at the start, drifts up to about 100 ppm, and wobbles by about 30 ppm from week to week; 10% of sensors also have one clock jump of 1 hour to 40 days either way (counter unaffected). All invented, none from a real product. Rescue uses are drawn as UTC instants inside the local day, and each rescue sensor gets a use within 5 minutes of a local midnight and, on 2026-11-01 (25 hours), two uses in the repeated 01:00 hour. Syncs continue 3 days after the period so the last days can settle. It writes a truth file, `runs/seed-N/truth.jsonl` (each true puff with its true time, its raw sensor time and how often it was sent) and `run.json` (seed, cohort version, settings, how many bad records and clock resets were injected). Since slice 5 each record is also sent with a `received-at` header, the simulated time it arrives (what a gateway would stamp), because delivery is replayed on a compressed clock (ADR 0010). Only the checker reads the truth file (invariant 6): the checker scans the package to show no pipeline module imports or names it, which is evidence from structure, not a proof.

## 9. Stack

Python 3.12, uv, ruff, mypy (strict), pytest and Hypothesis. `confluent-kafka`, `psycopg`, pydantic, PyArrow, DuckDB, `prometheus-client`. Apache Kafka (KRaft), Postgres, HAPI FHIR, Prometheus and Grafana in Docker Compose. Versions checked on 2026-12-03 against PyPI and Docker Hub (slice 1): confluent-kafka 2.16.2, psycopg 3.3.9, pydantic 2.14.4, pytest 9.2.0, Hypothesis 6.170.27 (checked again when slice 3 first used it), ruff 0.17.6, mypy 2.4.1, uv 0.13.9, `apache/kafka:4.4.0`, `postgres:18.7`. PyArrow 26.0.1 and DuckDB 2.0.1 were checked on 2026-12-05 (slice 5). httpx 0.29.0 and HAPI `hapiproject/hapi:v9.0.0-1` were checked on 2026-12-06 (slice 6). `prometheus-client` 0.26.0, `prom/prometheus:v3.16.0` and `grafana/grafana:13.0.14` were checked on 2026-12-06 (slice 7). Python is `==3.12.*` because synthetic-cohort requires it.

## 10. Testing and CI

- **Unit:** completeness, day assignment, adherence rules, record validation.
- **Property:** any permutation and duplication of a sensor's records gives the same tables.
- **Integration:** real Kafka and Postgres containers, including killing the ingester mid-batch.
- **End to end:** a seeded run with all faults on, then the checker; then a replay from the archive and a comparison (invariant 5). The tests also show the comparison can fail: an archive missing a record, or a live day changed by hand.
- **Demo:** CI runs `./demo.sh` (the seeded run, the replay and the checker), so the one-command claim (§13) is tested, not just written. Its exit code is the checker's.
- **CI on every PR:** all of the above plus gitleaks.

## 11. Slice plan

0. **In synthetic-cohort (done):** inhalers and schedules, released as v0.3.0 on 2026-12-03 (§5.1).
1. **Walking skeleton (done):** Compose (Kafka, Postgres), the uv project, CI. The simulator sends clean puffs for the cohort; the ingester stores them.
2. **Delivery faults (done):** sensor counters and syncs, duplicates, reordering, lateness, lost sensors; idempotent ingest; dead letters; truth file; checker for invariants 1, 2 and 6.
3. **Completeness and adherence (done):** day statuses, dirty-day recompute, history, property tests; checker for 3 and 4.
4. **Clocks and days (done):** drift, correction, daylight saving.
5. **Archive and replay (done):** Parquet, rebuild and compare (invariant 5), a DuckDB report of when data arrived: delay from puff to arrival, and from day's end to `confirmed`.
6. **FHIR output (done):** export, load into HAPI beside the cohort.
7. **Observability and README (done):** metrics, dashboard, one-command demo (`./demo.sh`), the story of one patient-day changing as syncs arrive (`late-sync story`).

After v1 (all done):
- **As-of export:** `late-sync fhir export --as-of <day>`, the output as the pipeline knew it at the end of a simulated day (ADR 0014).
- **Last sync on the Device:** each sensor's latest sync time as an extension, written in the local zone (ADRs 0013 and 0015).
- **Patent awareness:** what is built and what is left out, claims not read (ADR 0012).
- **Sourced parameters:** each simulator parameter marked invented or sourced ([simulator-parameters.md](simulator-parameters.md)).
- **8. The late-data study:** naive against completeness-aware adherence over how often sensors sync and how late you look, in memory, with the day logic shared with the worker (ADR 0016, [late-data-study.md](late-data-study.md)). A method demonstration, not a finding.

## 12. Open questions

| # | Question | Leaning | By |
|---|---|---|---|
| 1 | ~~How are partial days and `unknown` days exported to FHIR?~~ **Settled in slice 6 (ADR 0011):** explicitly, as `registered` Observations with `dataAbsentReason`; provisional counts are "at least" | | slice 6 |
| 2 | ~~Clock correction: margin size, interpolation between syncs, and what a clock reset does~~ **Settled in slice 4 (§5.4):** linear between syncs, 15 minute margin on day assignment, a reset makes the affected days unconfirmable. A counter reset is still not handled (ADR 0004) | | slice 4 |
| 3 | Can a patient have two sensors for one role over time (replacement)? | **Settled in slice 3 for v1:** no, one sensor per patient and role. The completeness code takes a list of sensors per role, so replacement with enrolment date ranges can be added without changing it | later |
| 4 | ~~Which period does the simulator cover?~~ **Settled in slice 1:** 13 weeks of local days, 2026-08-03 to 2026-11-01 inclusive (91 days), ending on the cohort's reference date, which is also a daylight saving change. A default setting in `config.py`, not a rule | | slice 1 |
| 5 | ~~Does HAPI keep the cohort's patient ids?~~ **Settled in slice 6:** not when the bundles are loaded as they are (they are POSTs), but yes when they are converted to PUTs with rewritten references (ADR 0011) | | slice 6 |
| 6 | Is an HTTP gateway between phone and Kafka worth adding? | Not in v1 | after v1 |
| 7 | ~~Does a puff-count Observation have a suitable standard code?~~ **Settled in slice 6:** none found; local code system (ADR 0011) | | slice 6 |

## 13. Acceptance criteria (v1)

1. (met in slice 7: `./demo.sh`) One command on a fresh clone with Docker runs a seeded simulation through the whole pipeline and prints the checker's report with every invariant holding.
2. (met in slice 5) The same run replayed gives identical adherence tables.
3. (met in slice 6) The loaded HAPI server returns a patient's adherence Observations, with statuses.
4. (met in slice 7: README) The README shows one day that went from `unknown` to `provisional` to `confirmed`, and how long data took to arrive across the run.
5. (met in slice 7: `./demo.sh --dashboard`) CI is green and a dashboard shows the run.
