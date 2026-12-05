"""The adherence worker: recompute each dirty patient-role from the stored records (ADR 0003).

Nothing is incremented. A correction to a sensor's clock can move puffs between any two days its
syncs span, so a role with a dirty day is recomputed over its whole span, from the stored records
only. A day is written, and its change appended to the history, only when it differs from what is
stored.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta

import psycopg

from late_sync.clocks import SyncPoint, place, suspect_windows
from late_sync.completeness import (
    Regimen,
    complete_through,
    day_result,
    day_window,
    local_day,
    role_complete_through,
)
from late_sync.config import PERIOD_END, PERIOD_START, SETTLE_DAYS


@dataclass
class WorkStats:
    claimed: int = 0
    days_written: int = 0
    replaced_confirmed: int = 0  # should stay zero (spec 5.3)


def _recompute_role(
    conn: psycopg.Connection,
    patient_id: str,
    role: str,
    stats: WorkStats,
    as_of: datetime | None = None,
) -> None:
    sensors = conn.execute(
        "SELECT sensor_id, puffs_per_dose, doses_per_day FROM sensors"
        " WHERE patient_id = %s AND role = %s ORDER BY sensor_id",
        (patient_id, role),
    ).fetchall()
    if not sensors:
        return
    regimen = Regimen(role, sensors[0][1] or 1, sensors[0][2])
    origin = day_window(PERIOD_START)[0]  # sensors are enrolled at the start of the period
    placed = []  # puffs on the phone's clock; puffs in a suspect interval are left out
    sync_times = []
    windows = []
    per_sensor = []
    for sensor_id, _, _ in sensors:
        acts = conn.execute(
            "SELECT seq, sensor_time FROM actuations WHERE sensor_id = %s", (sensor_id,)
        ).fetchall()
        syncs = conn.execute(
            "SELECT phone_time, sensor_time_at_sync, last_seq FROM syncs WHERE sensor_id = %s",
            (sensor_id,),
        ).fetchall()
        points = [SyncPoint(s[0], s[1], s[2]) for s in syncs]
        for seq, sensor_time in acts:
            at = place(seq, sensor_time, points, origin)
            if at is not None:
                placed.append(at)
        sync_times += [p.phone for p in points]
        windows += suspect_windows(points, origin)
        per_sensor.append(
            complete_through([a[0] for a in acts], [(p.phone, p.last_seq) for p in points])
        )
    role_ct = role_complete_through(per_sensor)

    last = max([local_day(t) for t in [*placed, *sync_times]] + [PERIOD_START])
    if role_ct is not None:
        last = max(last, local_day(role_ct))
    last = min(last, PERIOD_END + timedelta(days=SETTLE_DAYS + 1))
    day = PERIOD_START
    while day <= last:
        res = day_result(day, role_ct, placed, sync_times, regimen, windows)
        row = conn.execute(
            "SELECT status, puffs, doses_taken, doses_scheduled, reason FROM adherence_days"
            " WHERE patient_id = %s AND role = %s AND day = %s",
            (patient_id, role, day),
        ).fetchone()
        new = (res.status, res.puffs, res.doses_taken, res.doses_scheduled, res.reason)
        if (row is None and res.status == "unknown") or (row is not None and tuple(row) == new):
            day += timedelta(days=1)
            continue  # a missing row already means unknown, or nothing changed
        previous = row[0] if row else None
        replaced = previous == "confirmed"
        conn.execute(
            "INSERT INTO adherence_days (patient_id, role, day, status, puffs, doses_taken,"
            " doses_scheduled, reason) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)"
            " ON CONFLICT (patient_id, role, day) DO UPDATE SET status = EXCLUDED.status,"
            " puffs = EXCLUDED.puffs, doses_taken = EXCLUDED.doses_taken,"
            " doses_scheduled = EXCLUDED.doses_scheduled, reason = EXCLUDED.reason,"
            " updated_at = now()",
            (patient_id, role, day, *new),
        )
        conn.execute(
            "INSERT INTO adherence_history (patient_id, role, day, status, puffs, doses_taken,"
            " doses_scheduled, reason, previous_status, replaced_confirmed, as_of)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (patient_id, role, day, *new, previous, replaced, as_of),
        )
        stats.days_written += 1
        stats.replaced_confirmed += replaced
        day += timedelta(days=1)


def run(conn: psycopg.Connection, as_of: datetime | None = None) -> WorkStats:
    """One pass over every role with a dirty day, in one transaction. Dirty rows added meanwhile
    wait for the next pass. `as_of` (replay only) is the simulated time written to the history."""
    stats = WorkStats()
    try:
        rows = conn.execute("DELETE FROM dirty_days RETURNING patient_id, role, day").fetchall()
        stats.claimed = len(rows)
        for patient_id, role in sorted({(r[0], r[1]) for r in rows}):
            _recompute_role(conn, patient_id, role, stats, as_of)
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return stats


__all__ = ["WorkStats", "run"]
