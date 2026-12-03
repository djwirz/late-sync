"""The checker: compares what the pipeline stored with the truth file (spec 7).

It is the only reader of the truth file. Slice 2 checks invariants 1, 2 and 6; 3, 4 and 5 need
completeness and replay (slices 3 and 5) and are reported as not checked.
"""

import ast
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from late_sync.truth import TruthPuff

# Only these modules may touch the truth file. `cli` just dispatches to them.
TRUTH_READERS = {"simulate.py", "truth.py", "checker.py", "cli.py"}
_FORBIDDEN_IMPORTS = {"truth", "simulate", "checker"}
_FORBIDDEN_STRINGS = ("truth.jsonl", "run.json")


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
        Result(
            "3, 4",
            "Never confidently wrong; silence isn't zero",
            None,
            "not checked yet (slice 3)",
        ),
        Result("5", "Rebuildable", None, "not checked yet (slice 5)"),
        Result(
            "6",
            "The pipeline never reads the truth file",
            not offenders,
            "static scan of the package: "
            + ("no pipeline module imports or names it" if not offenders else "; ".join(offenders)),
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
