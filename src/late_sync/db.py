import importlib.resources
from collections import Counter
from datetime import datetime

import psycopg

from late_sync.config import db_dsn
from late_sync.enrol import Sensor


def connect() -> psycopg.Connection:
    return psycopg.connect(db_dsn())


def apply_schema(conn: psycopg.Connection) -> None:
    sql = importlib.resources.files("late_sync").joinpath("schema.sql").read_text()
    conn.execute(sql)
    conn.commit()


def load_sensors(conn: psycopg.Connection, sensors: list[Sensor]) -> None:
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO sensors (sensor_id, patient_id, role, rxnorm) VALUES (%s, %s, %s, %s)"
            " ON CONFLICT (sensor_id) DO NOTHING",
            [(s.sensor_id, s.patient_id, s.role, s.rxnorm) for s in sensors],
        )
    conn.commit()


def count_actuations(conn: psycopg.Connection) -> int:
    row = conn.execute("SELECT count(*) FROM actuations").fetchone()
    if row is None:
        raise RuntimeError("count returned no row")
    return int(row[0])


def reset(conn: psycopg.Connection) -> None:
    """Empty everything the pipeline wrote; keeps the sensors."""
    conn.execute("TRUNCATE actuations, syncs, rejections")
    conn.commit()


def stored_actuations(conn: psycopg.Connection) -> list[tuple[str, int, datetime]]:
    rows = conn.execute("SELECT sensor_id, seq, sensor_time FROM actuations").fetchall()
    return [(r[0], r[1], r[2]) for r in rows]


def rejection_counts(conn: psycopg.Connection) -> Counter[str]:
    rows = conn.execute("SELECT reason, count(*) FROM rejections GROUP BY reason").fetchall()
    return Counter({r[0]: int(r[1]) for r in rows})
