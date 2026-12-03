"""Seeded simulator, slice 1: clean puffs only (spec 8).

Every parameter below is INVENTED, not sourced from public material, except the regimens
(puffs per dose, doses per day), which come from synthetic-cohort. No faults, drift or syncs yet.
"""

import random
from collections.abc import Iterator
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from late_sync.config import PERIOD_END, PERIOD_START, TIMEZONE
from late_sync.enrol import Sensor
from late_sync.records import Actuation

# invented: controller doses at 08:00 and 20:00 local, every one taken on time
CONTROLLER_DOSE_TIMES = (time(8, 0), time(20, 0))
# invented: seconds between puffs inside one dose
PUFF_GAP_SECONDS = 30
# invented: chance a patient uses rescue on a given day, and the hours it happens in
RESCUE_DAY_CHANCE = 0.12
RESCUE_HOURS = (7, 22)


def _days(start: date, end: date) -> Iterator[date]:
    d = start
    while d <= end:
        yield d
        d += timedelta(days=1)


def true_puff_times(
    sensor: Sensor, seed: int, start: date = PERIOD_START, end: date = PERIOD_END
) -> list[datetime]:
    """Every true puff time (UTC) for one sensor, sorted. Same inputs, same output."""
    rng = random.Random(f"{seed}|{sensor.sensor_id}")  # noqa: S311 (a simulation, not security)
    tz = ZoneInfo(TIMEZONE)
    times: list[datetime] = []
    for day in _days(start, end):
        if sensor.role == "controller":
            for t in CONTROLLER_DOSE_TIMES[: sensor.doses_per_day or 0]:
                dose_start = datetime.combine(day, t, tzinfo=tz)
                for n in range(sensor.puffs_per_dose):
                    times.append(dose_start + timedelta(seconds=n * PUFF_GAP_SECONDS))
        elif rng.random() < RESCUE_DAY_CHANCE:
            hour = rng.randint(*RESCUE_HOURS)
            use_start = datetime.combine(day, time(hour, rng.randint(0, 59)), tzinfo=tz)
            for n in range(sensor.puffs_per_dose):
                times.append(use_start + timedelta(seconds=n * PUFF_GAP_SECONDS))
    return sorted(t.astimezone(UTC) for t in times)


def records_for(sensor: Sensor, seed: int) -> list[Actuation]:
    """`seq` counts the sensor's puffs in time order from 1, so gaps would be visible."""
    return [
        Actuation(sensor_id=sensor.sensor_id, seq=i, sensor_time=t)
        for i, t in enumerate(true_puff_times(sensor, seed), start=1)
    ]
