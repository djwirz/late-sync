"""The adherence worker: recompute each dirty patient-day from the stored records (ADR 0003).

Nothing is incremented. A pass claims the dirty rows, reloads each role's stored puffs and syncs,
and recomputes the claimed days plus every day between the role's previous and new
complete-through time (a new sync can confirm days it never mentions). A day is written, and its
change appended to the history, only when it differs from what is stored.
"""

from dataclasses import dataclass
from datetime import date, timedelta

import psycopg

from late_sync.completeness import (
    Regimen,
    complete_through,
    day_result,
    local_day,
    role_complete_through,
)
from late_sync.config import PERIOD_START


@dataclass
class WorkStats:
    claimed: int = 0
    days_written: int = 0
    replaced_confirmed: int = 0  # should stay zero (spec 5.3)


def _days_between(first: date, last: date) -> list[date]:
    return [first + timedelta(days=n) for n in range((last - first).days + 1)]


def _recompute_role(
    conn: psycopg.Connection, patient_id: str, role: str, claimed: set[date], stats: WorkStats
) -> None:
    sensors = conn.execute(
        "SELECT sensor_id, puffs_per_dose, doses_per_day FROM sensors"
        " WHERE patient_id = %s AND role = %s ORDER BY sensor_id",
        (patient_id, role),
    ).fetchall()
    if not sensors:
        return
    regimen = Regimen(role, sensors[0][1] or 1, sensors[0][2])
    puff_times = []
    sync_times = []
    per_sensor = []
    for sensor_id, _, _ in sensors:
        acts = conn.execute(
            "SELECT seq, sensor_time FROM actuations WHERE sensor_id = %s", (sensor_id,)
        ).fetchall()
        syncs = conn.execute(
            "SELECT sensor_time_at_sync, last_seq FROM syncs WHERE sensor_id = %s", (sensor_id,)
        ).fetchall()
        puff_times += [a[1] for a in acts]
        sync_times += [s[0] for s in syncs]
        per_sensor.append(complete_through([a[0] for a in acts], [(s[0], s[1]) for s in syncs]))
    role_ct = role_complete_through(per_sensor)

    state = conn.execute(
        "SELECT complete_through FROM role_state WHERE patient_id = %s AND role = %s",
        (patient_id, role),
    ).fetchone()
    old_ct = state[0] if state else None
    days = set(claimed)
    if role_ct is not None and role_ct != old_ct:
        first = local_day(old_ct) if old_ct is not None else min(PERIOD_START, *claimed)
        days.update(_days_between(first, local_day(role_ct)))

    for day in sorted(days):
        res = day_result(day, role_ct, puff_times, sync_times, regimen)
        row = conn.execute(
            "SELECT status, puffs, doses_taken, doses_scheduled FROM adherence_days"
            " WHERE patient_id = %s AND role = %s AND day = %s",
            (patient_id, role, day),
        ).fetchone()
        new = (res.status, res.puffs, res.doses_taken, res.doses_scheduled)
        if row is None and res.status == "unknown":
            continue  # a missing row already means unknown
        if row is not None and tuple(row) == new:
            continue
        previous = row[0] if row else None
        replaced = previous == "confirmed"
        conn.execute(
            "INSERT INTO adherence_days (patient_id, role, day, status, puffs, doses_taken,"
            " doses_scheduled) VALUES (%s, %s, %s, %s, %s, %s, %s)"
            " ON CONFLICT (patient_id, role, day) DO UPDATE SET status = EXCLUDED.status,"
            " puffs = EXCLUDED.puffs, doses_taken = EXCLUDED.doses_taken,"
            " doses_scheduled = EXCLUDED.doses_scheduled, updated_at = now()",
            (patient_id, role, day, *new),
        )
        conn.execute(
            "INSERT INTO adherence_history (patient_id, role, day, status, puffs, doses_taken,"
            " doses_scheduled, previous_status, replaced_confirmed)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (patient_id, role, day, *new, previous, replaced),
        )
        stats.days_written += 1
        stats.replaced_confirmed += replaced

    conn.execute(
        "INSERT INTO role_state (patient_id, role, complete_through) VALUES (%s, %s, %s)"
        " ON CONFLICT (patient_id, role) DO UPDATE SET"
        " complete_through = EXCLUDED.complete_through",
        (patient_id, role, role_ct),
    )


def run(conn: psycopg.Connection) -> WorkStats:
    """One pass over everything dirty, in one transaction. Dirty rows added meanwhile wait."""
    stats = WorkStats()
    try:
        rows = conn.execute("DELETE FROM dirty_days RETURNING patient_id, role, day").fetchall()
        stats.claimed = len(rows)
        by_role: dict[tuple[str, str], set[date]] = {}
        for patient_id, role, day in rows:
            by_role.setdefault((patient_id, role), set()).add(day)
        for (patient_id, role), days in sorted(by_role.items()):
            _recompute_role(conn, patient_id, role, days, stats)
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return stats
