"""Replay: rebuild the tables from the archive and compare them with the live ones (invariant 5).

The rebuild goes into a scratch Postgres schema, `replay`, with the same schema file, the same
ingest code (`ingest.store_record`) and the same worker as the live pipeline. The live tables are
never touched. Normally the records are applied a simulated arrival day at a time, with a worker
pass after each, so the rebuild also shows how each day changed as data arrived. With a shuffle
seed they are applied in a random order in one pass. Order does not matter for puffs and
syncs, but two different puffs claiming one (sensor_id, seq) are first come, first kept (spec
7), so a shuffle can keep the other one; replay in arrival order reproduces what the live
pipeline kept.
"""

import random
from dataclasses import dataclass
from datetime import date, datetime

import psycopg

from late_sync import archive, db, ingest, work
from late_sync.completeness import day_window, local_day
from late_sync.config import REPLAY_SCHEMA, db_dsn
from late_sync.db import Rebuild

# What is compared, per table: the columns that are the data. `received_at` and `updated_at`
# are when the pipeline noticed, and the history depends on order, so none of them count.
COMPARED = {
    "adherence_days": "patient_id, role, day, status, puffs, doses_taken, doses_scheduled, reason",
    "actuations": "sensor_id, seq, sensor_time",
    "syncs": "sensor_id, sync_id, last_seq, sensor_time_at_sync, phone_time",
    "rejections": "source_partition, source_offset, reason",
}


@dataclass(frozen=True)
class Step:
    as_of: datetime | None
    records: list[archive.ArchivedRecord]


def plan_steps(
    records: list[archive.ArchivedRecord],
    shuffle_seed: int | None = None,
    stepped: bool = True,
) -> list[Step]:
    """One step per simulated arrival day (in archive order inside it), or a single step in
    archive order, or a single shuffled step. Records with no arrival time go in a last step of
    their own when stepped."""
    if not stepped and shuffle_seed is None:
        return [Step(None, list(records))]
    if shuffle_seed is not None:
        shuffled = list(records)
        random.Random(shuffle_seed).shuffle(shuffled)  # noqa: S311
        return [Step(None, shuffled)]
    by_day: dict[date, list[archive.ArchivedRecord]] = {}
    undated: list[archive.ArchivedRecord] = []
    for r in records:
        if r.received_at is None:
            undated.append(r)
        else:
            by_day.setdefault(local_day(r.received_at), []).append(r)
    steps = [Step(day_window(day)[1], rows) for day, rows in sorted(by_day.items())]
    if undated:
        steps.append(Step(None, undated))
    return steps


def connect_replay() -> psycopg.Connection:
    return psycopg.connect(db_dsn(), options=f"-c search_path={REPLAY_SCHEMA}")


def rebuild(shuffle_seed: int | None = None, stepped: bool = True) -> tuple[int, int]:
    """Drop and rebuild the replay schema. Returns (records applied, steps)."""
    records = archive.read_unique()
    with db.connect() as live:
        live.execute(f"DROP SCHEMA IF EXISTS {REPLAY_SCHEMA} CASCADE")
        live.execute(f"CREATE SCHEMA {REPLAY_SCHEMA}")
        live.commit()
    with connect_replay() as conn:
        db.apply_schema(conn)
        conn.execute(
            "INSERT INTO sensors (sensor_id, patient_id, role, rxnorm, puffs_per_dose,"
            " doses_per_day) SELECT sensor_id, patient_id, role, rxnorm, puffs_per_dose,"
            " doses_per_day FROM public.sensors"
        )
        conn.commit()
        known = {
            r[0]: (r[1], r[2])
            for r in conn.execute("SELECT sensor_id, patient_id, role FROM sensors").fetchall()
        }
        steps = plan_steps(records, shuffle_seed, stepped)
        for step in steps:
            with conn.cursor() as cur:
                for r in step.records:
                    ingest.store_record(cur, known, r.value, r.partition, r.offset, r.received_at)
            conn.commit()
            work.run(conn, step.as_of)
    return len(records), len(steps)


def exists(conn: psycopg.Connection) -> bool:
    row = conn.execute(
        "SELECT 1 FROM information_schema.tables WHERE table_schema = %s"
        " AND table_name = 'adherence_days'",
        (REPLAY_SCHEMA,),
    ).fetchone()
    return row is not None


def compare(conn: psycopg.Connection) -> Rebuild:
    """Rows in only one of the live and rebuilt tables, per table, now."""
    differences: dict[str, int] = {}
    for table, cols in COMPARED.items():
        live = f"SELECT {cols} FROM public.{table}"  # noqa: S608
        rebuilt = f"SELECT {cols} FROM {REPLAY_SCHEMA}.{table}"  # noqa: S608
        row = conn.execute(
            f"SELECT (SELECT count(*) FROM ({live} EXCEPT ALL {rebuilt}) a)"  # noqa: S608
            f" + (SELECT count(*) FROM ({rebuilt} EXCEPT ALL {live}) b)"
        ).fetchone()
        differences[table] = int(row[0]) if row else 0
    replaced = conn.execute(
        f"SELECT count(*) FROM {REPLAY_SCHEMA}.adherence_history WHERE replaced_confirmed"  # noqa: S608
    ).fetchone()
    rows = conn.execute(f"SELECT count(*) FROM {REPLAY_SCHEMA}.adherence_days").fetchone()  # noqa: S608
    return Rebuild(
        days=int(rows[0]) if rows else 0,
        differences=differences,
        replaced_confirmed=int(replaced[0]) if replaced else 0,
    )
