"""Seeded simulator (spec 8): true puffs, then how they reach the pipeline.

Every parameter below is INVENTED, not sourced from public material, except the regimens
(puffs per dose, doses per day), which come from synthetic-cohort. No clock drift yet (slice 4):
sensor time equals phone time.
"""

import random
from bisect import bisect_right
from collections.abc import Iterator
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime, time, timedelta
from importlib.metadata import version
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from late_sync import truth
from late_sync.config import PERIOD_END, PERIOD_START, TIMEZONE
from late_sync.enrol import Sensor
from late_sync.records import Actuation, Sync
from late_sync.truth import TruthPuff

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


@dataclass(frozen=True)
class Settings:
    """Delivery behaviour. All values invented."""

    near_chance: tuple[float, float] = (0.5, 0.95)  # per patient: chance the phone is near on a day
    sync_hours: tuple[int, int] = (6, 23)  # local hour a sync happens
    gap_chance_per_day: float = 0.02  # chance a patient's long gap without syncs starts
    gap_days: tuple[int, int] = (3, 21)
    lost_sensor_chance: float = 0.10  # a sensor that stops syncing for good on a random day
    withhold_chance: float = 0.02  # a puff a sync covers is held back to a later batch
    resend_chance: float = 0.10  # a lost acknowledgement: the whole batch is sent again
    shuffle: bool = True  # records of a batch arrive in any order, the sync anywhere in it
    malformed: int = 3  # bad records injected (counts, not chances)
    unknown_sensor: int = 3
    conflicting: int = 3  # same (sensor_id, seq) as a real puff, a different time

    @classmethod
    def clean(cls) -> "Settings":
        """Every puff arrives once, in order, the day it happened."""
        return cls(
            near_chance=(1.0, 1.0),
            sync_hours=(23, 23),
            gap_chance_per_day=0.0,
            lost_sensor_chance=0.0,
            withhold_chance=0.0,
            resend_chance=0.0,
            shuffle=False,
            malformed=0,
            unknown_sensor=0,
            conflicting=0,
        )


@dataclass(frozen=True)
class Delivery:
    arrival: datetime  # simulated time the pipeline receives it; Kafka order is arrival order
    key: str
    value: bytes


@dataclass(frozen=True)
class Run:
    seed: int
    settings: Settings
    deliveries: list[Delivery]
    truth: list[TruthPuff]
    injected: dict[str, int]


def _sensor_delivery(
    sensor: Sensor,
    seed: int,
    settings: Settings,
    near: float,
    gap_days: set[date],
) -> tuple[list[Delivery], list[TruthPuff]]:
    rng = random.Random(f"{seed}|{sensor.sensor_id}|delivery")  # noqa: S311
    tz = ZoneInfo(TIMEZONE)
    puffs = true_puff_times(sensor, seed)
    sent = [0] * (len(puffs) + 1)  # times each seq was sent, 1-based
    days = list(_days(PERIOD_START, PERIOD_END))
    stop_day = rng.choice(days) if rng.random() < settings.lost_sensor_chance else None
    out: list[Delivery] = []
    cursor = 0  # last_seq of the previous sync
    carried: list[int] = []  # covered by a sync but held back
    n_syncs = 0
    for day in days:
        if day in gap_days or (stop_day is not None and day >= stop_day):
            continue
        if rng.random() >= near:
            continue
        hour = rng.randint(*settings.sync_hours)
        phone_time = datetime.combine(day, time(hour, rng.randint(0, 59)), tzinfo=tz).astimezone(
            UTC
        )
        last_seq = bisect_right(puffs, phone_time)
        candidates = carried + list(range(cursor + 1, last_seq + 1))
        carried = [q for q in candidates if rng.random() < settings.withhold_chance]
        delivered = [q for q in candidates if q not in carried]
        cursor = last_seq
        n_syncs += 1
        batch: list[Actuation | Sync] = [
            Actuation(sensor_id=sensor.sensor_id, seq=q, sensor_time=puffs[q - 1])
            for q in delivered
        ]
        batch.append(
            Sync(
                sensor_id=sensor.sensor_id,
                sync_id=f"{sensor.sensor_id}-{n_syncs}",
                last_seq=last_seq,
                sensor_time_at_sync=phone_time,
                phone_time=phone_time,
            )
        )
        sends = [phone_time]
        if rng.random() < settings.resend_chance:
            sends.append(phone_time + timedelta(minutes=rng.randint(1, 30)))
        for at in sends:
            if settings.shuffle:
                rng.shuffle(batch)
            for i, rec in enumerate(batch):
                out.append(
                    Delivery(at + timedelta(milliseconds=i), sensor.sensor_id, rec.to_json())
                )
                if isinstance(rec, Actuation):
                    sent[rec.seq] += 1
    rows = [TruthPuff(sensor.sensor_id, q, puffs[q - 1], sent[q]) for q in range(1, len(puffs) + 1)]
    return out, rows


def plan_run(seed: int, sensors: list[Sensor], settings: Settings | None = None) -> Run:
    """Everything that will be sent and everything that is true. Same inputs, same output."""
    settings = settings or Settings()
    patient_rng: dict[str, tuple[float, set[date]]] = {}
    for patient_id in sorted({s.patient_id for s in sensors}):
        rng = random.Random(f"{seed}|{patient_id}|phone")  # noqa: S311
        near = rng.uniform(*settings.near_chance)
        gaps: set[date] = set()
        days = list(_days(PERIOD_START, PERIOD_END))
        i = 0
        while i < len(days):
            if rng.random() < settings.gap_chance_per_day:
                length = rng.randint(*settings.gap_days)
                gaps.update(days[i : i + length])
                i += length
            i += 1
        patient_rng[patient_id] = (near, gaps)

    deliveries: list[Delivery] = []
    truth_rows: list[TruthPuff] = []
    for sensor in sensors:
        near, gaps = patient_rng[sensor.patient_id]
        d, t = _sensor_delivery(sensor, seed, settings, near, gaps)
        deliveries += d
        truth_rows += t

    bad, injected = _bad_records(seed, sensors, settings, deliveries, truth_rows)
    deliveries = sorted(deliveries + bad, key=lambda d: d.arrival)
    return Run(seed, settings, deliveries, truth_rows, injected)


def _bad_records(
    seed: int,
    sensors: list[Sensor],
    settings: Settings,
    deliveries: list[Delivery],
    truth_rows: list[TruthPuff],
) -> tuple[list[Delivery], dict[str, int]]:
    rng = random.Random(f"{seed}|bad")  # noqa: S311
    start = datetime.combine(PERIOD_START, time(0), tzinfo=ZoneInfo(TIMEZONE)).astimezone(UTC)
    span = int(
        (
            datetime.combine(PERIOD_END, time(23), tzinfo=ZoneInfo(TIMEZONE)).astimezone(UTC)
            - start
        ).total_seconds()
    )
    bad: list[Delivery] = []
    for _ in range(settings.malformed):
        sid = rng.choice(sensors).sensor_id
        at = start + timedelta(seconds=rng.randrange(span))
        bad.append(Delivery(at, sid, b'{"type": "actuation", "sensor_id": "' + sid.encode()))
    for n in range(settings.unknown_sensor):
        sid = f"sen-unknown-{n}"
        at = start + timedelta(seconds=rng.randrange(span))
        rec = Actuation(sensor_id=sid, seq=1, sensor_time=at)
        bad.append(Delivery(at, sid, rec.to_json()))
    # A conflicting puff must arrive after the real one, or it would be the one stored.
    first_arrival: dict[tuple[str, int], datetime] = {}
    for d in deliveries:
        if b'"type":"actuation"' in d.value:
            rec = Actuation.from_json(d.value)
            key = (rec.sensor_id, rec.seq)
            if key not in first_arrival or d.arrival < first_arrival[key]:
                first_arrival[key] = d.arrival
    real = {(t.sensor_id, t.seq): t for t in truth_rows if t.delivered}
    conflicting = 0
    for key in rng.sample(sorted(real), min(settings.conflicting, len(real))):
        t = real[key]
        at = first_arrival[key] + timedelta(hours=1)
        rec = Actuation(sensor_id=key[0], seq=key[1], sensor_time=t.time + timedelta(minutes=5))
        bad.append(Delivery(at, key[0], rec.to_json()))
        conflicting += 1
    injected = {
        "malformed": settings.malformed,
        "unknown_sensor": settings.unknown_sensor,
        "conflicting_seq": conflicting,
    }
    return bad, injected


def save_truth(run: Run, out_dir: Path) -> None:
    """The simulator's only write of the truth file (read back only by the checker)."""
    meta: dict[str, Any] = {
        "seed": run.seed,
        "cohort": version("synthetic-cohort"),
        "period": [PERIOD_START.isoformat(), PERIOD_END.isoformat()],
        "settings": asdict(run.settings),
        "injected": run.injected,
        "puffs": len(run.truth),
        "puffs_delivered": sum(t.delivered for t in run.truth),
        "records_sent": len(run.deliveries),
    }
    truth.write(out_dir, run.truth, meta)


__all__ = ["Delivery", "Run", "Settings", "plan_run", "save_truth", "true_puff_times"]
