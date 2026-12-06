"""The days of one patient and role, from the records stored so far. Pure: no database, no clock.

The adherence worker (`work.py`) and the late-data study (`study.py`) both call this, so the
study can't drift from what the pipeline does. It places each puff on the phone's clock, finds
where a sensor clock jumped, and asks `completeness.day_result` for every day from the start of
the period to the last day anything says something about.
"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta

from late_sync.clocks import SyncPoint, place, suspect_windows
from late_sync.completeness import (
    DayResult,
    Regimen,
    complete_through,
    day_result,
    day_window,
    local_day,
    role_complete_through,
)
from late_sync.config import PERIOD_END, PERIOD_START, SETTLE_DAYS


@dataclass(frozen=True)
class SensorRecords:
    """What is stored for one sensor."""

    actuations: list[tuple[int, datetime]]  # (seq, sensor_time)
    syncs: list[tuple[datetime, datetime, int]]  # (phone_time, sensor_time_at_sync, last_seq)


def role_days(regimen: Regimen, sensors: list[SensorRecords]) -> list[tuple[date, DayResult]]:
    """Every day from the start of the period to the last day with anything to say, unknown days
    included. The caller decides what to do with a day that is unknown."""
    origin = day_window(PERIOD_START)[0]  # sensors are enrolled at the start of the period
    placed: list[
        datetime
    ] = []  # puffs on the phone's clock; puffs in a suspect interval are left out
    sync_times: list[datetime] = []
    windows = []
    per_sensor = []
    for rec in sensors:
        points = [SyncPoint(s[0], s[1], s[2]) for s in rec.syncs]
        for seq, sensor_time in rec.actuations:
            at = place(seq, sensor_time, points, origin)
            if at is not None:
                placed.append(at)
        sync_times += [p.phone for p in points]
        windows += suspect_windows(points, origin)
        per_sensor.append(
            complete_through(
                [a[0] for a in rec.actuations], [(p.phone, p.last_seq) for p in points]
            )
        )
    role_ct = role_complete_through(per_sensor)

    last = max([local_day(t) for t in [*placed, *sync_times]] + [PERIOD_START])
    if role_ct is not None:
        last = max(last, local_day(role_ct))
    last = min(last, PERIOD_END + timedelta(days=SETTLE_DAYS + 1))
    out = []
    day = PERIOD_START
    while day <= last:
        out.append((day, day_result(day, role_ct, placed, sync_times, regimen, windows)))
        day += timedelta(days=1)
    return out
