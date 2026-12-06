"""The story of one patient-day: how it changed as syncs arrived (spec 5.6, 11).

It reads the replay's history, which carries the simulated arrival day of each change (slice 5).
With no day given it picks one that went from nothing to `provisional` to `confirmed`, so the
example is chosen by a rule and not by hand.
"""

from dataclasses import dataclass
from datetime import date, timedelta

import psycopg

from late_sync.completeness import local_day
from late_sync.config import NOT_MEDICAL, PERIOD_END, REPLAY_SCHEMA, TIMEZONE

ROLES = {"controller": "Controller", "rescue": "Rescue"}


@dataclass(frozen=True)
class Change:
    arrived: date  # the simulated day the change was applied
    status: str
    puffs: int | None
    previous_status: str | None
    previous_puffs: int | None
    reason: str | None


def _puffs(n: int) -> str:
    return f"{n} puff" + ("" if n == 1 else "s")


def _what(c: Change) -> str:
    """The count as the status allows it: exact when confirmed, "at least" while provisional."""
    if c.puffs is None:
        return "no count yet"
    return _puffs(c.puffs) if c.status == "confirmed" else f"at least {_puffs(c.puffs)}"


def _why(c: Change) -> str:
    if c.status == "confirmed" and c.previous_status == "confirmed":
        return "a confirmed day changed (a bug until explained)"
    if c.status == "confirmed":
        return "a later sync proved the sensor had sent everything through the day's end"
    if c.previous_status is None:
        return (
            "first records for the day arrived"
            if c.puffs
            else "a sync arrived, but no puffs seen for the day yet"
        )
    if (c.puffs or 0) > (c.previous_puffs or 0):
        return "more puffs arrived"
    if c.reason == "clock_anomaly":
        return "held back: the sensor's clock jumped, so the day cannot be proven complete"
    return "something else about the day changed"


def describe(patient_id: str, role: str, day: date, changes: list[Change]) -> str:
    lines = [
        f"{ROLES[role]} inhaler, patient {patient_id[:8]}, {day:%A} {day.isoformat()} "
        f"({TIMEZONE}). {NOT_MEDICAL}",
        "",
        f"{'arrived':<12}{'status':<13}{'count':<20}what changed",
        f"{'before any':<12}{'unknown':<13}{'none':<20}nothing proves anything about the day",
    ]
    lines += [f"{c.arrived.isoformat():<12}{c.status:<13}{_what(c):<20}{_why(c)}" for c in changes]
    return "\n".join(lines)


def pick(conn: psycopg.Connection, role: str = "rescue") -> tuple[str, str, date] | None:
    """The day with the most changes that went unknown, then provisional, then confirmed with
    puffs. Ties go to the earliest day, then the patient id."""
    row = conn.execute(
        f"SELECT patient_id, role, day FROM {REPLAY_SCHEMA}.adherence_history"  # noqa: S608
        " WHERE role = %s AND day <= %s AND as_of IS NOT NULL GROUP BY patient_id, role, day"
        " HAVING bool_or(status = 'provisional' AND previous_status IS NULL)"
        " AND bool_or(status = 'confirmed' AND puffs > 0)"
        " ORDER BY count(*) DESC, day, patient_id LIMIT 1",
        (role, PERIOD_END),
    ).fetchone()
    return (row[0], row[1], row[2]) if row else None


def load(conn: psycopg.Connection, patient_id: str, role: str, day: date) -> list[Change]:
    rows = conn.execute(
        "SELECT as_of, status, puffs, previous_status, reason,"  # noqa: S608
        " lag(puffs) OVER (ORDER BY id) AS previous_puffs"
        f" FROM {REPLAY_SCHEMA}.adherence_history"
        " WHERE patient_id = %s AND role = %s AND day = %s AND as_of IS NOT NULL ORDER BY id",
        (patient_id, role, day),
    ).fetchall()
    out: list[Change] = []
    for as_of, status, puffs, previous_status, reason, previous_puffs in rows:
        arrived = local_day(as_of - timedelta(seconds=1))  # as_of is the end of the arrival day
        out.append(Change(arrived, status, puffs, previous_status, previous_puffs, reason))
    return out


def tell(
    conn: psycopg.Connection,
    patient_id: str | None = None,
    role: str = "rescue",
    day: date | None = None,
) -> str:
    if patient_id is None or day is None:
        found = pick(conn, role)
        if found is None:
            return "No day in the replay history went from unknown to provisional to confirmed."
        patient_id, role, day = found
    changes = load(conn, patient_id, role, day)
    if not changes:
        return f"No history for that day. Run `late-sync replay` first. {NOT_MEDICAL}"
    return describe(patient_id, role, day, changes)


__all__ = ["Change", "describe", "pick", "tell"]
