"""The ingester: store each record once, then commit the offset (ADR 0003).

Slice 1 has no dead letters yet (slice 2): a record that fails validation or names an unknown
sensor stops the ingester with an error and its offset is not committed.
"""

import psycopg
from confluent_kafka import KafkaError

from late_sync.kafka import consumer
from late_sync.records import Actuation

BATCH = 500
IDLE_POLLS_TO_STOP = 5


def store(conn: psycopg.Connection, records: list[Actuation]) -> int:
    """Insert records; a repeat of (sensor_id, seq) changes nothing. Returns new rows."""
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO actuations (sensor_id, seq, sensor_time, schema_version)"
            " VALUES (%s, %s, %s, %s) ON CONFLICT (sensor_id, seq) DO NOTHING",
            [(r.sensor_id, r.seq, r.sensor_time, r.schema_version) for r in records],
        )
        return cur.rowcount


def run(conn: psycopg.Connection, until_idle: bool = False) -> tuple[int, int]:
    """Returns (records read, new rows stored)."""
    c = consumer()
    read = stored = idle = 0
    try:
        while True:
            msgs = c.consume(BATCH, timeout=1.0)
            if not msgs:
                idle += 1
                if until_idle and idle >= IDLE_POLLS_TO_STOP:
                    return read, stored
                continue
            idle = 0
            records: list[Actuation] = []
            for m in msgs:
                err = m.error()
                if err is not None:
                    if err.code() == KafkaError._PARTITION_EOF:
                        continue
                    raise RuntimeError(str(err))
                value = m.value()
                if value is None:
                    raise RuntimeError("record with no value")
                records.append(Actuation.from_json(value))
            stored += store(conn, records)
            conn.commit()
            c.commit(asynchronous=False)  # only after the data is safe
            read += len(records)
    finally:
        c.close()
