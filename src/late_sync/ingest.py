"""The ingester: store each record once, dead-letter the bad ones, then commit the offset.

Order per batch (ADR 0003): database commit, dead letters produced, offsets committed. A crash
anywhere redelivers the batch; the unique keys absorb the repeats. Dead letters are therefore
at least once: a redelivered bad record is sent to `sensor.rejected` again, while the
`rejections` table (keyed by partition and offset) still counts it once.
"""

import json
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime

import psycopg
from confluent_kafka import KafkaError, Message, Producer
from pydantic import ValidationError

from late_sync import kafka
from late_sync.completeness import local_day
from late_sync.config import REJECTED_TOPIC, batch_size
from late_sync.records import Actuation, Sync, parse_record

IDLE_POLLS_TO_STOP = 5


@dataclass
class Stats:
    read: int = 0
    actuations: int = 0  # new rows stored
    syncs: int = 0
    rejected: Counter[str] = field(default_factory=Counter)


def _store_actuation(cur: psycopg.Cursor, rec: Actuation) -> tuple[bool, str | None]:
    """Returns (stored as new, reject reason)."""
    cur.execute(
        "INSERT INTO actuations (sensor_id, seq, sensor_time, schema_version)"
        " VALUES (%s, %s, %s, %s) ON CONFLICT (sensor_id, seq) DO NOTHING",
        (rec.sensor_id, rec.seq, rec.sensor_time, rec.schema_version),
    )
    if cur.rowcount == 1:
        return True, None
    row = cur.execute(
        "SELECT sensor_time FROM actuations WHERE sensor_id = %s AND seq = %s",
        (rec.sensor_id, rec.seq),
    ).fetchone()
    if row is None or row[0] != rec.sensor_time:
        return False, "conflicting_seq"  # a different puff claims this (sensor_id, seq)
    return False, None  # the same puff again


def _store_sync(
    cur: psycopg.Cursor, rec: Sync, received_at: datetime | None = None
) -> tuple[bool, str | None]:
    cur.execute(
        "INSERT INTO syncs (sensor_id, sync_id, last_seq, sensor_time_at_sync, phone_time,"
        " schema_version, received_at) VALUES (%s, %s, %s, %s, %s, %s, coalesce(%s, now()))"
        " ON CONFLICT (sensor_id, sync_id) DO NOTHING",
        (
            rec.sensor_id,
            rec.sync_id,
            rec.last_seq,
            rec.sensor_time_at_sync,
            rec.phone_time,
            rec.schema_version,
            received_at,
        ),
    )
    if cur.rowcount == 1:
        return True, None
    row = cur.execute(
        "SELECT last_seq, sensor_time_at_sync, phone_time FROM syncs"
        " WHERE sensor_id = %s AND sync_id = %s",
        (rec.sensor_id, rec.sync_id),
    ).fetchone()
    if row != (rec.last_seq, rec.sensor_time_at_sync, rec.phone_time):
        return False, "conflicting_sync"
    return False, None


def _mark_dirty(cur: psycopg.Cursor, who: tuple[str, str], rec: Actuation | Sync) -> None:
    """The record's own local day may now read differently (ADR 0003: same transaction)."""
    at = rec.sensor_time if isinstance(rec, Actuation) else rec.sensor_time_at_sync
    cur.execute(
        "INSERT INTO dirty_days (patient_id, role, day) VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
        (who[0], who[1], local_day(at)),
    )


def _handle(
    cur: psycopg.Cursor,
    known: dict[str, tuple[str, str]],
    raw: bytes,
    received_at: datetime | None = None,
) -> tuple[str, bool, str | None]:
    """Returns (kind, stored as new, reject reason). A new record marks its day dirty."""
    try:
        rec = parse_record(raw)
    except ValidationError:
        return "malformed", False, "malformed"
    if rec.sensor_id not in known:
        return rec.type, False, "unknown_sensor"
    if isinstance(rec, Actuation):
        new, reason = _store_actuation(cur, rec)
    else:
        new, reason = _store_sync(cur, rec, received_at)
    if new:
        _mark_dirty(cur, known[rec.sensor_id], rec)
    return rec.type, new, reason


def store_record(
    cur: psycopg.Cursor,
    known: dict[str, tuple[str, str]],
    raw: bytes,
    partition: int,
    offset: int,
    received_at: datetime | None = None,
) -> tuple[str, bool, str | None]:
    """Store one record and note a rejection, as the ingester does. Replay uses it too, so the
    rebuilt tables come from the same code (ADR 0010). `received_at` is the simulated arrival a
    replay passes for a sync (the live ingester leaves it to the clock). Returns (kind, new,
    reject reason)."""
    kind, new, reason = _handle(cur, known, raw, received_at)
    if reason is not None:
        cur.execute(
            "INSERT INTO rejections (source_partition, source_offset, reason)"
            " VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
            (partition, offset, reason),
        )
    return kind, new, reason


def _dead_letter(p: Producer, m: Message, reason: str) -> None:
    value = m.value() or b""
    body = {
        "reason": reason,
        "topic": m.topic(),
        "partition": m.partition(),
        "offset": m.offset(),
        "payload": value.decode("utf-8", "replace"),
    }
    key = (m.key() or b"").decode("utf-8", "replace")
    kafka.send(p, REJECTED_TOPIC, key, json.dumps(body).encode())


def run(conn: psycopg.Connection, until_idle: bool = False) -> Stats:
    known = {
        r[0]: (r[1], r[2])
        for r in conn.execute("SELECT sensor_id, patient_id, role FROM sensors").fetchall()
    }
    consumer = kafka.consumer()
    dead = kafka.producer()
    stats = Stats()
    idle = 0
    try:
        while True:
            msgs = consumer.consume(batch_size(), timeout=1.0)
            if not msgs:
                if not consumer.assignment():
                    continue  # still joining the group (a killed member's seat times out)
                idle += 1
                if until_idle and idle >= IDLE_POLLS_TO_STOP:
                    return stats
                continue
            idle = 0
            rejected: list[tuple[Message, str]] = []
            with conn.cursor() as cur:
                for m in msgs:
                    err = m.error()
                    if err is not None:
                        if err.code() == KafkaError._PARTITION_EOF:
                            continue
                        raise RuntimeError(str(err))
                    partition, offset = m.partition(), m.offset()
                    if partition is None or offset is None:
                        raise RuntimeError("a message without a position")
                    kind, new, reason = store_record(
                        cur, known, m.value() or b"", partition, offset
                    )
                    stats.read += 1
                    if reason is not None:
                        rejected.append((m, reason))
                        stats.rejected[reason] += 1
                    elif new and kind == "actuation":
                        stats.actuations += 1
                    elif new:
                        stats.syncs += 1
            conn.commit()
            for m, reason in rejected:
                _dead_letter(dead, m, reason)
            kafka.flush(dead)
            consumer.commit(asynchronous=False)  # only after the data is safe
    finally:
        consumer.close()
