"""Seeded simulator (spec 8): true puffs, a sensor clock that drifts, and how records arrive.

Every parameter below is INVENTED, except the regimens (puffs per dose, doses per day), which
come from synthetic-cohort. A public source backs that clock resets happen (the reset rate is
still invented). See docs/simulator-parameters.md for each parameter's basis and the sources.
The phone's clock is taken as true; only the sensor's clock is wrong.
"""

import random
from bisect import bisect_right
from collections.abc import Iterator
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from importlib.metadata import version
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from late_sync import truth
from late_sync.completeness import day_window
from late_sync.config import PERIOD_END, PERIOD_START, SETTLE_DAYS, TIMEZONE
from late_sync.enrol import Sensor
from late_sync.records import Actuation, Sync
from late_sync.truth import TruthPuff

# invented: controller doses are scheduled at 08:00 and 20:00 local; a dose that is taken is taken
# on time (whether it is taken at all is `Settings.controller_*`)
CONTROLLER_DOSE_TIMES = (time(8, 0), time(20, 0))
# invented: seconds between puffs inside one dose
PUFF_GAP_SECONDS = 30
# invented: chance a patient uses rescue on a given day, and the 16 hours after 07:00 it falls in
RESCUE_DAY_CHANCE = 0.12
RESCUE_WINDOW_START_HOURS = 7
RESCUE_WINDOW_HOURS = 16
WEEK = 7 * 86400


@dataclass(frozen=True)
class Settings:
    """Delivery and clock behaviour. All values invented."""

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
    # Missed controller doses (all invented; no sourced figures). Each patient keeps to the schedule
    # at their own rate, and a few have bad spells when most doses are missed.
    controller_steady_share: float = 0.7  # share of patients who take nearly every dose
    controller_steady_rate: tuple[float, float] = (0.93, 1.0)  # their chance of taking a dose
    controller_lapsing_rate: tuple[float, float] = (0.5, 0.85)  # everyone else's
    spell_chance_per_day: float = 0.02  # chance a bad spell starts on a day
    spell_days: tuple[int, int] = (3, 10)
    spell_take_chance: float = 0.15  # chance a dose is taken during a bad spell
    # The sensor's clock, loosely like a cheap quartz clock (no sourced figures):
    clock_offset_s: float = 120.0  # starts wrong by up to this many seconds, either way
    drift_ppm: float = 100.0  # runs fast or slow by up to this much
    wobble_ppm: float = 30.0  # and the rate changes by up to this much each week
    # chance a sensor's clock jumps once (1 hour to 40 days). Resets with unknown timing are
    # reported in a public trial plan (docs/simulator-parameters.md); the rate and size invented.
    reset_chance: float = 0.10
    # Stress uses of rescue, on purpose: one near a local midnight, and two in the repeated hour
    # when daylight saving ends (2026-11-01 is 25 hours long).
    edge_uses: bool = True
    settle_days: int = SETTLE_DAYS  # syncs go on this long after the period

    @classmethod
    def clean(cls) -> "Settings":
        """Every puff arrives once, in order, the day it happened, on a perfect clock."""
        return cls(
            near_chance=(1.0, 1.0),
            sync_hours=(23, 23),
            gap_chance_per_day=0.0,
            controller_steady_share=1.0,
            controller_steady_rate=(1.0, 1.0),
            spell_chance_per_day=0.0,
            lost_sensor_chance=0.0,
            withhold_chance=0.0,
            resend_chance=0.0,
            shuffle=False,
            malformed=0,
            unknown_sensor=0,
            conflicting=0,
            clock_offset_s=0.0,
            drift_ppm=0.0,
            wobble_ppm=0.0,
            reset_chance=0.0,
            edge_uses=False,
            settle_days=0,
        )


def _days(start: date, end: date) -> Iterator[date]:
    d = start
    while d <= end:
        yield d
        d += timedelta(days=1)


def _cluster(first: datetime, n: int) -> list[datetime]:
    return [first + timedelta(seconds=i * PUFF_GAP_SECONDS) for i in range(n)]


def _controller_doses_taken(
    sensor: Sensor, seed: int, settings: Settings, days: list[date]
) -> set[tuple[date, int]]:
    """The (day, dose number) pairs a patient really took. A patient's own random stream, so
    it does not move any other draw."""
    rng = random.Random(f"{seed}|{sensor.patient_id}|adherence")  # noqa: S311
    steady = rng.random() < settings.controller_steady_share
    rate = rng.uniform(
        *(settings.controller_steady_rate if steady else settings.controller_lapsing_rate)
    )
    spell: set[date] = set()
    i = 0
    while i < len(days):
        if rng.random() < settings.spell_chance_per_day:
            length = rng.randint(*settings.spell_days)
            spell.update(days[i : i + length])
            i += length
        i += 1
    return {
        (day, n)
        for day in days
        for n in range(sensor.doses_per_day or 0)
        if rng.random() < (settings.spell_take_chance if day in spell else rate)
    }


def controller_doses(sensor: Sensor, seed: int, settings: Settings) -> tuple[int, int]:
    """(scheduled, taken) over the period, for run.json."""
    days = list(_days(PERIOD_START, PERIOD_END))
    taken = _controller_doses_taken(sensor, seed, settings, days)
    return len(days) * (sensor.doses_per_day or 0), len(taken)


def true_puff_times(
    sensor: Sensor,
    seed: int,
    settings: Settings | None = None,
    start: date = PERIOD_START,
    end: date = PERIOD_END,
) -> list[datetime]:
    """Every true puff time (UTC) for one sensor, sorted. Same inputs, same output."""
    settings = settings or Settings()
    rng = random.Random(f"{seed}|{sensor.sensor_id}")  # noqa: S311 (a simulation, not security)
    tz = ZoneInfo(TIMEZONE)
    times: list[datetime] = []
    days = list(_days(start, end))
    taken = (
        _controller_doses_taken(sensor, seed, settings, days) if sensor.role == "controller" else ()
    )
    for day in days:
        if sensor.role == "controller":
            for n, t in enumerate(CONTROLLER_DOSE_TIMES[: sensor.doses_per_day or 0]):
                if (day, n) in taken:
                    times += _cluster(datetime.combine(day, t, tzinfo=tz), sensor.puffs_per_dose)
        elif rng.random() < RESCUE_DAY_CHANCE:
            # drawn as a UTC instant inside the local day, so the repeated hour is unambiguous
            first = day_window(day)[0] + timedelta(
                hours=RESCUE_WINDOW_START_HOURS, seconds=rng.uniform(0, RESCUE_WINDOW_HOURS * 3600)
            )
            times += _cluster(first, sensor.puffs_per_dose)
    if sensor.role == "rescue" and settings.edge_uses:
        edge = random.Random(f"{seed}|{sensor.sensor_id}|edge")  # noqa: S311
        midnight = day_window(edge.choice(days[1:]))[0]
        times += _cluster(
            midnight + timedelta(seconds=edge.uniform(-300, 300)), sensor.puffs_per_dose
        )
        for day in days:
            first_moment, last_moment = day_window(day)
            if last_moment - first_moment > timedelta(hours=24):  # the day the clocks go back
                for hours in (1.5, 2.5):
                    jitter = timedelta(seconds=edge.uniform(-600, 600))
                    times += _cluster(
                        first_moment + timedelta(hours=hours) + jitter, sensor.puffs_per_dose
                    )
    return sorted(t.astimezone(UTC) for t in times)


@dataclass(frozen=True)
class Clock:
    """A sensor's clock: sensor time = true time + `offset(t)`."""

    origin: datetime
    offset0: float  # seconds
    rates: tuple[float, ...]  # drift in ppm, one per week
    resets: tuple[tuple[datetime, float], ...] = ()  # (true time, jump in seconds)

    def offset(self, t: datetime) -> float:
        elapsed = max((t - self.origin).total_seconds(), 0.0)
        whole = int(elapsed // WEEK)
        total = self.offset0
        for k in range(min(whole, len(self.rates))):
            total += self.rates[k] * 1e-6 * WEEK
        rate = self.rates[min(whole, len(self.rates) - 1)]
        total += rate * 1e-6 * (elapsed - min(whole, len(self.rates)) * WEEK)
        return total + sum(jump for at, jump in self.resets if at <= t)

    def sensor_time(self, t: datetime) -> datetime:
        return t + timedelta(seconds=self.offset(t))


def make_clock(seed: int, sensor_id: str, settings: Settings) -> Clock:
    rng = random.Random(f"{seed}|{sensor_id}|clock")  # noqa: S311
    origin = day_window(PERIOD_START)[0]
    base = rng.uniform(-settings.drift_ppm, settings.drift_ppm)
    weeks = (PERIOD_END - PERIOD_START).days // 7 + 2 + settings.settle_days // 7
    rates = tuple(
        base + rng.uniform(-settings.wobble_ppm, settings.wobble_ppm) for _ in range(weeks)
    )
    resets: tuple[tuple[datetime, float], ...] = ()
    if rng.random() < settings.reset_chance:
        at = origin + timedelta(seconds=rng.uniform(0, (PERIOD_END - PERIOD_START).days * 86400))
        jump = rng.choice((-1, 1)) * rng.uniform(3600, 40 * 86400)
        resets = ((at, jump),)
    return Clock(
        origin, rng.uniform(-settings.clock_offset_s, settings.clock_offset_s), rates, resets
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
    clock_resets: list[dict[str, Any]] = field(default_factory=list)
    controller_doses: dict[str, int] = field(default_factory=dict)  # scheduled and taken


def _sensor_delivery(
    sensor: Sensor,
    seed: int,
    settings: Settings,
    near: float,
    gap_days: set[date],
) -> tuple[list[Delivery], list[TruthPuff], Clock]:
    rng = random.Random(f"{seed}|{sensor.sensor_id}|delivery")  # noqa: S311
    tz = ZoneInfo(TIMEZONE)
    clock = make_clock(seed, sensor.sensor_id, settings)
    puffs = true_puff_times(sensor, seed, settings)
    sensor_times = [clock.sensor_time(t) for t in puffs]
    sent = [0] * (len(puffs) + 1)  # times each seq was sent, 1-based
    days = list(_days(PERIOD_START, PERIOD_END))
    sync_days = days + [PERIOD_END + timedelta(days=k) for k in range(1, settings.settle_days + 1)]
    stop_day = rng.choice(days) if rng.random() < settings.lost_sensor_chance else None
    out: list[Delivery] = []
    cursor = 0  # last_seq of the previous sync
    carried: list[int] = []  # covered by a sync but held back
    n_syncs = 0
    for day in sync_days:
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
            Actuation(sensor_id=sensor.sensor_id, seq=q, sensor_time=sensor_times[q - 1])
            for q in delivered
        ]
        batch.append(
            Sync(
                sensor_id=sensor.sensor_id,
                sync_id=f"{sensor.sensor_id}-{n_syncs}",
                last_seq=last_seq,
                sensor_time_at_sync=clock.sensor_time(phone_time),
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
    rows = [
        TruthPuff(sensor.sensor_id, q, puffs[q - 1], sensor_times[q - 1], sent[q])
        for q in range(1, len(puffs) + 1)
    ]
    return out, rows, clock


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
    resets: list[dict[str, Any]] = []
    for sensor in sensors:
        near, gaps = patient_rng[sensor.patient_id]
        d, t, clock = _sensor_delivery(sensor, seed, settings, near, gaps)
        deliveries += d
        truth_rows += t
        resets += [
            {"sensor_id": sensor.sensor_id, "at": at.isoformat(), "jump_seconds": round(jump)}
            for at, jump in clock.resets
        ]

    bad, injected = _bad_records(seed, sensors, settings, deliveries, truth_rows)
    deliveries = sorted(deliveries + bad, key=lambda d: d.arrival)
    scheduled = taken = 0
    for sensor in sensors:
        if sensor.role == "controller":
            a, b = controller_doses(sensor, seed, settings)
            scheduled, taken = scheduled + a, taken + b
    doses = {"scheduled": scheduled, "taken": taken}
    return Run(seed, settings, deliveries, truth_rows, injected, resets, doses)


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
        rec = Actuation(
            sensor_id=key[0], seq=key[1], sensor_time=t.sensor_time + timedelta(minutes=5)
        )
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
        "clock_resets": run.clock_resets,
        "controller_doses": run.controller_doses,
    }
    truth.write(out_dir, run.truth, meta)


__all__ = ["Delivery", "Run", "Settings", "plan_run", "save_truth", "true_puff_times"]
