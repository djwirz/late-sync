"""The checker: compares what the pipeline stored with the truth file (spec 7).

It is the only reader of the truth file. It checks invariants 1, 2, 3, 4 and 6; 5 needs replay
(slice 5) and is reported as not checked. Day boundaries are worked out here again, on their own,
so a mistake in the pipeline's day maths can't hide a matching mistake in the checker.
"""

import ast
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from late_sync.config import TIMEZONE
from late_sync.truth import TruthPuff

# Only these modules may touch the truth file. `cli` just dispatches to them.
TRUTH_READERS = {"simulate.py", "truth.py", "checker.py", "cli.py"}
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
        k for s, q, t in stored if (k := (s, q)) in truth_by_key and truth_by_key[k].time != t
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
        *_check_days(puffs, days, sensors, replaced_confirmed),
        Result("5", "Rebuildable", None, "not checked yet (slice 5)"),
        Result(
            "6",
            "The pipeline never reads the truth file",
            not offenders,
            "static scan of the package: "
            + ("no pipeline module imports or names it" if not offenders else "; ".join(offenders)),
        ),
    ]


def _check_days(
    puffs: list[TruthPuff],
    days: list[StoredDay] | None,
    sensors: dict[str, tuple[str, str]] | None,
    replaced_confirmed: int,
) -> list[Result]:
    if days is None or sensors is None:
        return [Result("3, 4", "Day statuses", None, "not checked (no adherence data given)")]
    tz = ZoneInfo(TIMEZONE)
    true_count: Counter[tuple[str, str, date]] = Counter()
    for p in puffs:  # every true puff, delivered or not
        patient, role = sensors[p.sensor_id]
        true_count[(patient, role, p.time.astimezone(tz).date())] += 1

    confirmed = [d for d in days if d.status == "confirmed"]
    wrong = [d for d in confirmed if d.puffs != true_count[(d.patient_id, d.role, d.day)]]
    over = [
        d
        for d in days
        if d.status != "confirmed"
        and d.puffs is not None
        and d.puffs > true_count[(d.patient_id, d.role, d.day)]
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
    return [
        Result(
            "3",
            "Never confidently wrong",
            inv3,
            f"{len(confirmed)} confirmed days checked, {len(wrong)} with a wrong count, "
            f"{len(over)} unconfirmed days over-reported, {replaced_confirmed} confirmed days "
            f"changed later; {true_zero} confirmed days were true zeros",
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
