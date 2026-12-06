import importlib.resources
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime

import psycopg

from late_sync.config import db_dsn
from late_sync.enrol import Sensor


@dataclass(frozen=True)
class Rebuild:
    """What a replay of the archive found (invariant 5): rows that differ, per table."""

    days: int
    differences: dict[str, int]
    replaced_confirmed: int  # confirmed days the replay had to change later; should stay zero

    @property
    def ok(self) -> bool:
        return not any(self.differences.values()) and not self.replaced_confirmed


def connect() -> psycopg.Connection:
    return psycopg.connect(db_dsn())


def apply_schema(conn: psycopg.Connection) -> None:
    sql = importlib.resources.files("late_sync").joinpath("schema.sql").read_text()
    conn.execute(sql)
    conn.commit()


def load_sensors(conn: psycopg.Connection, sensors: list[Sensor]) -> None:
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO sensors"
            " (sensor_id, patient_id, role, rxnorm, puffs_per_dose, doses_per_day)"
            " VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (sensor_id) DO UPDATE SET"
            " puffs_per_dose = EXCLUDED.puffs_per_dose,"
            " doses_per_day = EXCLUDED.doses_per_day",
            [
                (s.sensor_id, s.patient_id, s.role, s.rxnorm, s.puffs_per_dose, s.doses_per_day)
                for s in sensors
            ],
        )
    conn.commit()


def count_actuations(conn: psycopg.Connection) -> int:
    row = conn.execute("SELECT count(*) FROM actuations").fetchone()
    if row is None:
        raise RuntimeError("count returned no row")
    return int(row[0])


def reset(conn: psycopg.Connection) -> None:
    """Empty everything the pipeline wrote; keeps the sensors."""
    conn.execute(
        "TRUNCATE actuations, syncs, rejections, dirty_days, adherence_days, adherence_history"
    )
    conn.commit()


def stored_actuations(conn: psycopg.Connection) -> list[tuple[str, int, datetime]]:
    rows = conn.execute("SELECT sensor_id, seq, sensor_time FROM actuations").fetchall()
    return [(r[0], r[1], r[2]) for r in rows]


def rejection_counts(conn: psycopg.Connection) -> Counter[str]:
    rows = conn.execute("SELECT reason, count(*) FROM rejections GROUP BY reason").fetchall()
    return Counter({r[0]: int(r[1]) for r in rows})


def sensor_roles(conn: psycopg.Connection) -> dict[str, tuple[str, str]]:
    rows = conn.execute("SELECT sensor_id, patient_id, role FROM sensors").fetchall()
    return {r[0]: (r[1], r[2]) for r in rows}


def stored_days(
    conn: psycopg.Connection,
) -> list[tuple[str, str, date, str, int | None, int | None, str | None, int | None]]:
    rows = conn.execute(
        "SELECT patient_id, role, day, status, puffs, doses_taken, reason, doses_scheduled"
        " FROM adherence_days"
    ).fetchall()
    return [(r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7]) for r in rows]


def replaced_confirmed_count(conn: psycopg.Connection) -> int:
    row = conn.execute("SELECT count(*) FROM adherence_history WHERE replaced_confirmed").fetchone()
    return int(row[0]) if row else 0
