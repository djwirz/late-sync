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
