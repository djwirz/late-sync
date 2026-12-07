"""The checker: compares what the pipeline stored with the truth file (spec 7).

It is the only reader of the truth file. It checks invariants 1, 2, 3, 4 and 6 against the truth.
Invariant 5 needs no truth: it is the result of a replay of the archive, passed in when there is
one. Day boundaries are worked out here again, on their own, so a mistake in the pipeline's day
maths can't hide a matching mistake in the checker.
"""

import ast
from bisect import bisect_left
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from late_sync.config import MARGIN_MINUTES, TIMEZONE
from late_sync.db import Rebuild
from late_sync.truth import TruthPuff

# Only these modules may touch the truth file. `cli` just dispatches to them. `study` is a
# checker-side tool: it compares readings of the records with the simulator's truth (slice 8).
TRUTH_READERS = {"simulate.py", "truth.py", "checker.py", "cli.py", "study.py"}
_FORBIDDEN_IMPORTS = {"truth", "simulate", "checker"}
_FORBIDDEN_STRINGS = ("truth.jsonl", "run.json")


@dataclass(frozen=True)
class StoredDay:
    patient_id: str
    role: str
    day: date
    status: str
    puffs: int | None
    doses_taken: int | None
    reason: str | None = None
    doses_scheduled: int | None = None


@dataclass(frozen=True)
class Result:
    invariant: str
    name: str
    ok: bool | None  # None = not checked yet
    detail: str


def pipeline_reads_truth(package_dir: Path | None = None) -> list[str]:
    """Static check for invariant 6: pipeline modules that import or name the truth file."""
    package_dir = package_dir or Path(__file__).parent
    offenders: list[str] = []
    for path in sorted(package_dir.glob("*.py")):
        if path.name in TRUTH_READERS:
            continue
        for node in ast.walk(ast.parse(path.read_text())):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [part for a in node.names for part in a.name.split(".")]
            elif isinstance(node, ast.ImportFrom):
                names = (node.module or "").split(".") + [a.name for a in node.names]
            elif (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and any(s in node.value for s in _FORBIDDEN_STRINGS)
            ):
                offenders.append(f"{path.name}: names {node.value!r}")
            if _FORBIDDEN_IMPORTS & set(names):
                offenders.append(f"{path.name}: imports {sorted(_FORBIDDEN_IMPORTS & set(names))}")
    return offenders


def check(
    puffs: list[TruthPuff],
    meta: dict[str, Any],
    stored: list[tuple[str, int, datetime]],
    rejections: Counter[str],
    offenders: list[str] | None = None,
    days: list[StoredDay] | None = None,
    sensors: dict[str, tuple[str, str]] | None = None,
    replaced_confirmed: int = 0,
    rebuild: Rebuild | None = None,
) -> list[Result]:
    offenders = pipeline_reads_truth() if offenders is None else offenders
    truth_by_key = {(p.sensor_id, p.seq): p for p in puffs}
    delivered = {k for k, p in truth_by_key.items() if p.delivered}
    stored_keys = [(s, q) for s, q, _ in stored]
    stored_set = set(stored_keys)

    duplicates = len(stored_keys) - len(stored_set)
    missing = delivered - stored_set
    not_received = (stored_set & truth_by_key.keys()) - delivered
    absorbed = sum(p.times_sent - 1 for p in puffs if p.delivered)
    inv1 = not (duplicates or missing or not_received)

    invented = stored_set - truth_by_key.keys()
    wrong_time = [
        k
        for s, q, t in stored
        if (k := (s, q)) in truth_by_key and truth_by_key[k].sensor_time != t
    ]
    inv2 = not (invented or wrong_time)

    injected: dict[str, int] = meta.get("injected", {})
    faults_ok = all(rejections.get(r, 0) == n for r, n in injected.items()) and set(
        rejections
    ) <= set(injected)

    return [
        Result(
            "1",
            "Counted once",
            inv1,
            f"{len(stored_set)} puffs stored of {len(delivered)} delivered; {absorbed} repeat "
            f"sends absorbed; {len(missing)} missing, {duplicates} duplicate rows, "
            f"{len(not_received)} stored but never sent",
        ),
        Result(
            "2",
            "Nothing invented",
            inv2,
            f"{len(invented)} stored puffs not in the truth, {len(wrong_time)} with a wrong time",
        ),
        Result(
            "-",
            "Bad records dead-lettered",
            faults_ok,
            f"rejected {dict(sorted(rejections.items()))}, "
            f"injected {dict(sorted(injected.items()))}",
        ),
        *_check_days(puffs, days, sensors, replaced_confirmed, meta),
        check_rebuild(rebuild),
        Result(
            "6",
            "The pipeline never reads the truth file",
            not offenders,
            "static scan of the package: "
            + ("no pipeline module imports or names it" if not offenders else "; ".join(offenders)),
        ),
    ]


def check_rebuild(rebuild: Rebuild | None) -> Result:
    if rebuild is None:
        return Result("5", "Rebuildable", None, "not checked (run `late-sync replay` first)")
    diffs = {t: n for t, n in rebuild.differences.items() if n}
    return Result(
        "5",
        "Rebuildable",
        rebuild.ok,
        f"replay of the archive gave {rebuild.days} day rows; rows that differ from the live "
        f"tables: {diffs or 'none'}; {rebuild.replaced_confirmed} confirmed days changed "
        f"during the replay",
    )


def _check_days(
    puffs: list[TruthPuff],
    days: list[StoredDay] | None,
    sensors: dict[str, tuple[str, str]] | None,
    replaced_confirmed: int,
    meta: dict[str, Any],
) -> list[Result]:
    if days is None or sensors is None:
        return [Result("3, 4", "Day statuses", None, "not checked (no adherence data given)")]
    tz = ZoneInfo(TIMEZONE)
    true_count: Counter[tuple[str, str, date]] = Counter()
    for p in puffs:  # every true puff, delivered or not
        patient, role = sensors[p.sensor_id]
        true_count[(patient, role, p.time.astimezone(tz).date())] += 1

    # A puff within the margin of midnight may fall on either day (spec 5.4): a confirmed count
    # must hold every puff clearly inside the day and no puff clearly outside it.
    margin = timedelta(minutes=MARGIN_MINUTES)
    true_times: dict[tuple[str, str], list[datetime]] = {}
    for p in puffs:
        true_times.setdefault(sensors[p.sensor_id], []).append(p.time)
    for times in true_times.values():
        times.sort()

    def between(d: StoredDay, a: datetime, b: datetime) -> int:
        times = true_times.get((d.patient_id, d.role), [])
        return bisect_left(times, b) - bisect_left(times, a)

    def window(d: StoredDay) -> tuple[datetime, datetime]:
        start = datetime.combine(d.day, time(0), tzinfo=tz).astimezone(UTC)
        end = datetime.combine(d.day + timedelta(days=1), time(0), tzinfo=tz).astimezone(UTC)
        return start, end

    def lowest(d: StoredDay) -> int:
        a, b = window(d)
        return between(d, a + margin, b - margin)

    def highest(d: StoredDay) -> int:
        a, b = window(d)
        return between(d, a - margin, b + margin)

    confirmed = [d for d in days if d.status == "confirmed"]
    wrong = [d for d in confirmed if not lowest(d) <= (d.puffs or 0) <= highest(d)]
    over = [
        d for d in days if d.status != "confirmed" and d.puffs is not None and d.puffs > highest(d)
    ]
    inv3 = not (wrong or over or replaced_confirmed)

    zero_reported = [d for d in days if d.status != "confirmed" and d.puffs == 0]
    doses_without_puffs = [d for d in days if d.puffs is None and d.doses_taken is not None]
    inv4 = not (zero_reported or doses_without_puffs)

    by_status = Counter(d.status for d in days)
    true_zero = sum(1 for d in confirmed if d.puffs == 0)
    confirmed_keys = {(d.patient_id, d.role, d.day) for d in confirmed}
    unproven_but_active = sum(
        1 for key, n in true_count.items() if n > 0 and key not in confirmed_keys
    )
    # Controller days with fewer doses than scheduled: their counts are held to the same exact
    # bounds as every other confirmed day (doses are worked out from puffs).
    short = [
        d
        for d in confirmed
        if d.role == "controller"
        and d.doses_scheduled is not None
        and (d.doses_taken or 0) < d.doses_scheduled
    ]
    missed_all = sum(1 for d in short if not d.doses_taken)
    doses = meta.get("controller_doses", {})
    held = sum(1 for d in days if d.reason == "clock_anomaly")
    resets = len(meta.get("clock_resets", []))
    return [
        Result(
            "3",
            "Never confidently wrong",
            inv3,
            f"{len(confirmed)} confirmed days checked (margin {MARGIN_MINUTES} min at midnight), "
            f"{len(wrong)} with a wrong count, {len(over)} unconfirmed days over-reported, "
            f"{replaced_confirmed} confirmed days changed later; {true_zero} confirmed days were "
            f"true zeros; {len(short)} confirmed controller days below the schedule ({missed_all} "
            f"with no dose; the run missed {doses.get('scheduled', 0) - doses.get('taken', 0)} of "
            f"{doses.get('scheduled', 0)} scheduled doses); {held} days held back by clock "
            f"anomalies ({resets} clock resets injected)",
        ),
        Result(
            "4",
            "Silence isn't zero",
            inv4,
            f"{len(zero_reported)} unconfirmed days reported as zero, {len(doses_without_puffs)} "
            f"with doses but no puff count; {unproven_but_active} days with real puffs stayed "
            f"unconfirmed; days stored: {dict(sorted(by_status.items()))}",
        ),
    ]


def format_report(results: list[Result]) -> str:
    lines = []
    for r in results:
        mark = "not checked" if r.ok is None else ("holds" if r.ok else "FAILS")
        lines.append(f"[{mark:^11}] {r.invariant:>4}  {r.name}: {r.detail}")
    return "\n".join(lines)


def failed(results: list[Result]) -> bool:
    return any(r.ok is False for r in results)
