"""Completeness and day results (spec 5.3, 5.5; ADR 0004). Pure: no database, no clock.

A sensor is complete through a sync's phone time when every seq up to the sync's `last_seq` is
stored (the phone's clock is the trusted one; sensor clock error only moves puffs between days).
A day is `confirmed` when every sensor in the role is complete through its end, `provisional`
when some data for it is here, and `unknown` otherwise. Silence is never zero: a number is only
reported as zero on a confirmed day.
"""

from collections.abc import Collection, Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from late_sync.config import TIMEZONE

Status = Literal["confirmed", "provisional", "unknown"]
TZ = ZoneInfo(TIMEZONE)


@dataclass(frozen=True)
class Regimen:
    role: str
    puffs_per_dose: int
    doses_per_day: int | None  # None for rescue (as needed)


@dataclass(frozen=True)
class DayResult:
    status: Status
    puffs: (
        int | None
    )  # None = no number may be reported; above zero on a provisional day = at least
    doses_taken: int | None  # controller only
    doses_scheduled: int | None  # controller only
    reason: str | None = None  # why a day that looks complete is not confirmed: "clock_anomaly"


def local_day(t: datetime) -> date:
    return t.astimezone(TZ).date()


def day_window(day: date) -> tuple[datetime, datetime]:
    """[start, end) of a local day in UTC. 23 or 25 hours long on daylight saving changes."""
    start = datetime.combine(day, time(0), tzinfo=TZ)
    end = datetime.combine(day + timedelta(days=1), time(0), tzinfo=TZ)
    return start.astimezone(UTC), end.astimezone(UTC)


def complete_through(
    seqs: Collection[int], syncs: Iterable[tuple[datetime, int]]
) -> datetime | None:
    """The latest sync time whose every seq 1..last_seq is stored, or None."""
    held = set(seqs)
    prefix = 0
    while prefix + 1 in held:
        prefix += 1
    times = [at for at, last_seq in syncs if last_seq <= prefix]
    return max(times) if times else None


def role_complete_through(per_sensor: list[datetime | None]) -> datetime | None:
    """Every sensor in the role must be complete: the earliest of them, none if any has none."""
    if not per_sensor or any(c is None for c in per_sensor):
        return None
    return min(c for c in per_sensor if c is not None)


def day_result(
    day: date,
    role_complete: datetime | None,
    puff_times: Iterable[datetime],
    sync_times: Iterable[datetime],
    regimen: Regimen,
    suspect: Iterable[tuple[datetime, datetime]] = (),
) -> DayResult:
    """`puff_times` are puffs placed on the phone's clock; `sync_times` are phone times;
    `suspect` are windows where a sensor clock jumped (puffs in them are not in `puff_times`)."""
    start, end = day_window(day)
    seen = sum(1 for t in puff_times if start <= t < end)
    sync_inside = any(start <= t < end for t in sync_times)
    reason = None
    held = any(a < end and b > start for a, b in suspect)
    if role_complete is not None and role_complete >= end and not held:
        status: Status = "confirmed"
        puffs: int | None = seen
    elif seen > 0 or sync_inside:
        if role_complete is not None and role_complete >= end:
            reason = "clock_anomaly"
        status = "provisional"
        puffs = seen if seen > 0 else None  # silence isn't zero
    else:
        return DayResult("unknown", None, None, None)
    if regimen.role == "controller" and regimen.doses_per_day is not None:
        taken = (
            None if puffs is None else min(puffs // regimen.puffs_per_dose, regimen.doses_per_day)
        )
        return DayResult(status, puffs, taken, regimen.doses_per_day, reason)
    return DayResult(status, puffs, None, None, reason)
