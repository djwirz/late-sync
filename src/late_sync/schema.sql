-- Slice 1. Plain SQL, applied by `late-sync init`; safe to run again.
CREATE TABLE IF NOT EXISTS sensors (
    sensor_id  text PRIMARY KEY,
    patient_id text NOT NULL,
    role       text NOT NULL CHECK (role IN ('controller', 'rescue')),
    rxnorm     text NOT NULL,
    UNIQUE (patient_id, role)
);

-- Raw sensor time is stored as sent and never overwritten (spec 5.4).
-- (sensor_id, seq) identifies a puff forever, so a repeat changes nothing (invariant 1).
CREATE TABLE IF NOT EXISTS actuations (
    sensor_id      text        NOT NULL REFERENCES sensors (sensor_id),
    seq            bigint      NOT NULL CHECK (seq >= 1),
    sensor_time    timestamptz NOT NULL,
    schema_version integer     NOT NULL,
    received_at    timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (sensor_id, seq)
);

-- Syncs are stored as sent; nothing reads them until slice 3 (completeness).
CREATE TABLE IF NOT EXISTS syncs (
    sensor_id           text        NOT NULL REFERENCES sensors (sensor_id),
    sync_id             text        NOT NULL,
    last_seq            bigint      NOT NULL CHECK (last_seq >= 0),
    sensor_time_at_sync timestamptz NOT NULL,
    phone_time          timestamptz NOT NULL,
    schema_version      integer     NOT NULL,
    received_at         timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (sensor_id, sync_id)
);

-- One row per dead-lettered record, keyed by where it was in Kafka, so redelivery counts once.
CREATE TABLE IF NOT EXISTS rejections (
    source_partition integer     NOT NULL,
    source_offset    bigint      NOT NULL,
    reason           text        NOT NULL,
    received_at      timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (source_partition, source_offset)
);

-- Slice 3. The regimen comes from the cohort's inhalers; rescue has no doses per day.
ALTER TABLE sensors ADD COLUMN IF NOT EXISTS puffs_per_dose integer;
ALTER TABLE sensors ADD COLUMN IF NOT EXISTS doses_per_day integer;

-- Patient-days whose stored records changed; the ingester adds them in the same transaction as
-- the record, the worker claims them (ADR 0003).
CREATE TABLE IF NOT EXISTS dirty_days (
    patient_id text NOT NULL,
    role       text NOT NULL,
    day        date NOT NULL,
    PRIMARY KEY (patient_id, role, day)
);

-- Replaced in slice 4: a clock correction can move puffs between any days, so the worker
-- recomputes a whole role and keeps no per-role state.
DROP TABLE IF EXISTS role_state;

-- A missing row means the day is unknown. `puffs` is NULL when no number may be reported: zero
-- is only stored on a confirmed day (invariant 4). On a provisional day it is "at least".
CREATE TABLE IF NOT EXISTS adherence_days (
    patient_id      text NOT NULL,
    role            text NOT NULL,
    day             date NOT NULL,
    status          text NOT NULL CHECK (status IN ('confirmed', 'provisional', 'unknown')),
    puffs           integer CHECK (puffs >= 0),
    doses_taken     integer,
    doses_scheduled integer,
    updated_at      timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (patient_id, role, day)
);

-- Every change to a day (spec 5.6). `replaced_confirmed` should stay zero: a confirmed day that
-- changes is a bug until explained.
CREATE TABLE IF NOT EXISTS adherence_history (
    id                 bigserial PRIMARY KEY,
    patient_id         text NOT NULL,
    role               text NOT NULL,
    day                date NOT NULL,
    status             text NOT NULL,
    puffs              integer,
    doses_taken        integer,
    doses_scheduled    integer,
    previous_status    text,
    replaced_confirmed boolean NOT NULL,
    recorded_at        timestamptz NOT NULL DEFAULT now()
);

-- Slice 4: why a day that is otherwise complete is not confirmed (NULL, or 'clock_anomaly').
ALTER TABLE adherence_days ADD COLUMN IF NOT EXISTS reason text;
ALTER TABLE adherence_history ADD COLUMN IF NOT EXISTS reason text;

-- Slice 5: the simulated time a replay step applied the change (NULL for the live worker).
ALTER TABLE adherence_history ADD COLUMN IF NOT EXISTS as_of timestamptz;
