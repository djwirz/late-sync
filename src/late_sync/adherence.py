"""The figure over a range of days: confirmed days only, saying how many (spec 5.5)."""

from dataclasses import dataclass
from datetime import date

import psycopg


@dataclass(frozen=True)
class DayRow:
    day: date
    status: str
    puffs: int | None
    doses_taken: int | None
    doses_scheduled: int | None


@dataclass(frozen=True)
class RangeFigure:
    role: str
    days_in_range: int
    confirmed_days: int
    left_out_days: int  # provisional, unknown or missing: not counted either way
    puffs: int
    doses_taken: int
    doses_scheduled: int
    days_rescue_used: int


def summarise(role: str, first: date, last: date, rows: list[DayRow]) -> RangeFigure:
    total = (last - first).days + 1
    confirmed = [r for r in rows if r.status == "confirmed" and first <= r.day <= last]
    return RangeFigure(
        role=role,
        days_in_range=total,
        confirmed_days=len(confirmed),
        left_out_days=total - len(confirmed),
        puffs=sum(r.puffs or 0 for r in confirmed),
        doses_taken=sum(r.doses_taken or 0 for r in confirmed),
        doses_scheduled=sum(r.doses_scheduled or 0 for r in confirmed),
        days_rescue_used=sum(1 for r in confirmed if (r.puffs or 0) > 0),
    )


def load(
    conn: psycopg.Connection, patient_id: str, role: str, first: date, last: date
) -> list[DayRow]:
    rows = conn.execute(
        "SELECT day, status, puffs, doses_taken, doses_scheduled FROM adherence_days"
        " WHERE patient_id = %s AND role = %s AND day BETWEEN %s AND %s ORDER BY day",
        (patient_id, role, first, last),
    ).fetchall()
    return [DayRow(*r) for r in rows]


def describe(f: RangeFigure) -> str:
    head = (
        f"{f.confirmed_days} of {f.days_in_range} days confirmed; "
        f"{f.left_out_days} left out (not yet proven complete)"
    )
    if f.confirmed_days == 0:
        return f"{head}. Nothing to report."
    if f.role == "controller":
        return f"{head}. Doses taken {f.doses_taken} of {f.doses_scheduled} scheduled."
    return f"{head}. {f.puffs} rescue puffs; used on {f.days_rescue_used} of those days."


__all__ = ["DayRow", "RangeFigure", "describe", "load", "summarise"]
