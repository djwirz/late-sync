"""The late-data study: what a naive adherence figure gets wrong, and what the completeness-aware
one says instead, as sensors sync less often and as you look sooner after the period ends.

A method demonstration on synthetic data, not a finding: every setting swept is invented (see
docs/simulator-parameters.md). Runs in memory: no Kafka and no Postgres. The day logic is the
pipeline's own (`days.role_days`), so the aware figure is what the worker would store. Like the
checker, this reads the simulator's truth; the pipeline never does (invariant 6).

Controller adherence is doses taken over doses scheduled. Two readings of the records that had
arrived by a given moment:
- **naive:** every received puff counted on the day of its raw sensor time, and every day in
  the period counted, so silence is zero.
- **aware:** `confirmed` days only; the days left out are counted, not guessed.
"""

from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta

from pydantic import ValidationError

from late_sync import enrol
from late_sync.completeness import Regimen, day_window, local_day
from late_sync.config import NOT_MEDICAL, PERIOD_END, PERIOD_START
from late_sync.days import SensorRecords, role_days
from late_sync.records import Actuation, Sync, parse_record
from late_sync.simulate import Run, Settings, plan_run

# invented: how often a patient's phone is near the sensor on a day, "almost always" to "rarely"
SCENARIOS: tuple[tuple[str, tuple[float, float]], ...] = (
    ("phone almost always near", (0.9, 1.0)),
    ("near most days", (0.5, 0.95)),
    ("often away", (0.2, 0.6)),
    ("rarely near", (0.05, 0.3)),
)
LAGS = (0, 3, 7, 14, 28)  # days after the period ends that the figure is read
SEEDS = 3


@dataclass(frozen=True)
class Tally:
    """Doses and days summed over every patient and seed in one scenario at one lag."""

    patient_days: int = 0
    confirmed_days: int = 0
    scheduled: int = 0  # over every day
    true_taken: int = 0  # over every day
    naive_taken: int = 0  # over every day
    confirmed_scheduled: int = 0
    aware_taken: int = 0  # over confirmed days
    true_taken_confirmed: int = 0  # the truth on those same days

    def __add__(self, o: "Tally") -> "Tally":
        return Tally(
            *(a + b for a, b in zip(self.__dict__.values(), o.__dict__.values(), strict=True))
        )

    @property
    def true_rate(self) -> float:
        return self.true_taken / self.scheduled

    @property
    def naive_rate(self) -> float:
        return self.naive_taken / self.scheduled

    @property
    def aware_rate(self) -> float | None:
        return self.aware_taken / self.confirmed_scheduled if self.confirmed_scheduled else None

    @property
    def coverage(self) -> float:
        return self.confirmed_days / self.patient_days

    @property
    def aware_error_on_confirmed(self) -> int:
        """Doses the aware figure is off by on its own days. Invariant 3 says zero."""
        return self.aware_taken - self.true_taken_confirmed


@dataclass(frozen=True)
class Row:
    scenario: str
    lag_days: int
    tally: Tally


def _doses(puffs: int, regimen: Regimen) -> int:
    return min(puffs // regimen.puffs_per_dose, regimen.doses_per_day or 0)


def as_of_for(lag_days: int) -> datetime:
    """The end of the period's last local day, plus `lag_days`."""
    return day_window(PERIOD_END)[1] + timedelta(days=lag_days)


def evaluate(run: Run, as_of: datetime) -> Tally:
    """Controller adherence from the records that had arrived by `as_of`, naive and aware."""
    controllers = [s for s in enrol.sensors() if s.role == "controller"]
    known = {s.sensor_id for s in controllers}
    acts: dict[str, dict[int, datetime]] = defaultdict(dict)
    syncs: dict[str, dict[str, tuple[datetime, datetime, int]]] = defaultdict(dict)
    for d in run.deliveries:  # arrival order, so the first of a repeated record is kept
        if d.arrival > as_of:
            break
        try:
            rec = parse_record(d.value)
        except ValidationError:
            continue  # dead-lettered
        if rec.sensor_id not in known:
            continue
        if isinstance(rec, Actuation):
            acts[rec.sensor_id].setdefault(rec.seq, rec.sensor_time)
        elif isinstance(rec, Sync):
            syncs[rec.sensor_id].setdefault(
                rec.sync_id, (rec.phone_time, rec.sensor_time_at_sync, rec.last_seq)
            )
    true_by_day: dict[tuple[str, date], int] = defaultdict(int)
    for p in run.truth:
        true_by_day[(p.sensor_id, local_day(p.time))] += 1

    days = [PERIOD_START + timedelta(days=i) for i in range((PERIOD_END - PERIOD_START).days + 1)]
    tally = Tally()
    for s in controllers:
        regimen = Regimen("controller", s.puffs_per_dose, s.doses_per_day)
        per_day: dict[date, int] = defaultdict(int)
        for sensor_time in acts[s.sensor_id].values():
            per_day[local_day(sensor_time)] += 1  # raw sensor time, no correction
        results = dict(
            role_days(
                regimen,
                [SensorRecords(list(acts[s.sensor_id].items()), list(syncs[s.sensor_id].values()))],
            )
        )
        sched = s.doses_per_day or 0
        t = Tally()
        for day in days:
            true_doses = _doses(true_by_day[(s.sensor_id, day)], regimen)
            res = results.get(day)
            confirmed = res is not None and res.status == "confirmed"
            t += Tally(
                patient_days=1,
                confirmed_days=confirmed,
                scheduled=sched,
                true_taken=true_doses,
                naive_taken=_doses(per_day[day], regimen),
                confirmed_scheduled=sched if confirmed else 0,
                aware_taken=(res.doses_taken or 0) if confirmed and res else 0,
                true_taken_confirmed=true_doses if confirmed else 0,
            )
        tally += t
    return tally


def sweep(seeds: int = SEEDS) -> list[Row]:
    """Every scenario at every lag, summed over `seeds` seeded runs."""
    sensors = enrol.sensors()
    rows = []
    for name, near in SCENARIOS:
        settings = replace(Settings(), near_chance=near, settle_days=max(LAGS))
        runs = [plan_run(seed, sensors, settings) for seed in range(1, seeds + 1)]
        for lag in LAGS:
            total = Tally()
            for run in runs:
                total += evaluate(run, as_of_for(lag))
            rows.append(Row(name, lag, total))
    return rows


def _pct(x: float | None) -> str:
    return "none" if x is None else f"{round(100 * x)}%"


def format_table(rows: list[Row], seeds: int = SEEDS) -> str:
    out = [
        f"Controller doses taken over scheduled, {seeds} seeded runs of the cohort, read at a lag "
        "after the period ends.",
        "Synthetic data: a method demonstration, not a finding.",
        "",
        f"{'phone':26} {'lag':>4} {'true':>5} {'naive':>6} {'aware':>6} {'confirmed':>10} "
        f"{'aware off by':>13}",
    ]
    for r in rows:
        t = r.tally
        out.append(
            f"{r.scenario:26} {r.lag_days:>3}d {_pct(t.true_rate):>5} {_pct(t.naive_rate):>6} "
            f"{_pct(t.aware_rate):>6} {_pct(t.coverage):>10} "
            f"{t.aware_error_on_confirmed:>8} doses"
        )
    out += ["", NOT_MEDICAL]
    return "\n".join(out)
