"""Export the adherence days as FHIR bundles, load them with the cohort into HAPI, check them.

Only this module and `fhir.py` know about FHIR. It reads Postgres and the cohort's inhalers and
bundles, never the truth file.
"""

import json
import re
import time
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import psycopg
import synthetic_cohort

from late_sync import fhir, replay
from late_sync.completeness import day_window, local_day
from late_sync.config import PERIOD_END, PERIOD_START, REPLAY_SCHEMA, fhir_base, fhir_dir

_URN = re.compile(r'"urn:uuid:([0-9a-fA-F-]+)"')
SHARED_BUNDLES = ("resp-hospitalInformation.json", "resp-practitionerInformation.json")


def period_days() -> list[date]:
    return [PERIOD_START + timedelta(days=i) for i in range((PERIOD_END - PERIOD_START).days + 1)]


class ReplayMissing(Exception):
    """An as-of export needs the replay's history, and there is none yet."""


def effective_as_of(requested: datetime) -> datetime:
    """The replay applies records a simulated arrival day at a time and stamps each day's changes
    with that day's end. An as-of time therefore means the last day end at or before it
    (ADR 0014)."""
    day = local_day(requested)
    if day_window(day)[1] > requested:
        day -= timedelta(days=1)
    return day_window(day)[1]


def export_sensors(
    conn: psycopg.Connection, as_of: datetime | None = None
) -> list[fhir.ExportSensor]:
    """With `as_of`, read the replay schema: the last sync is the latest phone time among syncs
    that had arrived by then (not by phone time: a sync can arrive long after it happened)."""
    display = {(i["patient_id"], i["role"]): i["display"] for i in synthetic_cohort.inhalers()}
    if as_of is None:
        rows = conn.execute(
            "SELECT s.sensor_id, s.patient_id, s.role, s.rxnorm, s.puffs_per_dose,"
            " s.doses_per_day,"
            " (SELECT max(y.phone_time) FROM syncs y WHERE y.sensor_id = s.sensor_id)"
            " FROM sensors s ORDER BY s.patient_id, s.role"
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT s.sensor_id, s.patient_id, s.role, s.rxnorm, s.puffs_per_dose,"  # noqa: S608
            " s.doses_per_day,"
            f" (SELECT max(y.phone_time) FROM {REPLAY_SCHEMA}.syncs y"
            "  WHERE y.sensor_id = s.sensor_id AND y.received_at <= %s)"
            " FROM sensors s ORDER BY s.patient_id, s.role",
            (as_of,),
        ).fetchall()
    return [
        fhir.ExportSensor(r[0], r[1], r[2], r[3], display[(r[1], r[2])], r[4], r[5], r[6])
        for r in rows
    ]


def export_days(
    conn: psycopg.Connection, sensors: list[fhir.ExportSensor], as_of: datetime | None = None
) -> list[fhir.ExportDay]:
    """Every day of the period for every sensor: a day with no stored row is exported as unknown.
    With `as_of`, each day is its latest replay history row stamped at or before that time."""
    if as_of is None:
        stored = {
            (r[0], r[1], r[2]): r
            for r in conn.execute(
                "SELECT patient_id, role, day, status, puffs, doses_taken, doses_scheduled,"
                " reason, updated_at FROM adherence_days"
            ).fetchall()
        }
        amended = {
            (r[0], r[1], r[2])
            for r in conn.execute(
                "SELECT patient_id, role, day FROM adherence_history WHERE replaced_confirmed"
            ).fetchall()
        }
    else:
        stored = {
            (r[0], r[1], r[2]): r
            for r in conn.execute(
                "SELECT DISTINCT ON (patient_id, role, day) patient_id, role, day, status,"  # noqa: S608
                " puffs, doses_taken, doses_scheduled, reason, as_of"
                f" FROM {REPLAY_SCHEMA}.adherence_history WHERE as_of IS NOT NULL AND as_of <= %s"
                " ORDER BY patient_id, role, day, id DESC",
                (as_of,),
            ).fetchall()
        }
        amended = {
            (r[0], r[1], r[2])
            for r in conn.execute(
                "SELECT patient_id, role, day"  # noqa: S608
                f" FROM {REPLAY_SCHEMA}.adherence_history"
                " WHERE replaced_confirmed AND as_of IS NOT NULL AND as_of <= %s",
                (as_of,),
            ).fetchall()
        }
    out: list[fhir.ExportDay] = []
    for s in sensors:
        for day in period_days():
            key = (s.patient_id, s.role, day)
            row = stored.get(key)
            if row is None:
                out.append(fhir.ExportDay(s.patient_id, s.role, s.sensor_id, day, "unknown"))
            else:
                out.append(
                    fhir.ExportDay(
                        patient_id=s.patient_id,
                        role=s.role,
                        sensor_id=s.sensor_id,
                        day=day,
                        status=row[3],
                        puffs=row[4],
                        doses_taken=row[5],
                        doses_scheduled=row[6],
                        reason=row[7],
                        updated_at=row[8],
                        amended=key in amended,
                    )
                )
    return out


def build(
    conn: psycopg.Connection, as_of: datetime | None = None
) -> tuple[dict[str, dict[str, Any]], Counter[str]]:
    """A transaction bundle per patient, and the number of Observations by FHIR status.
    `as_of` is an effective time from `effective_as_of`, and the replay must have run."""
    if as_of is not None and not replay_has_history(conn):
        raise ReplayMissing("an as-of export reads the replay's history: run `late-sync replay`")
    sensors = export_sensors(conn, as_of)
    days = export_days(conn, sensors, as_of)
    bundles: dict[str, dict[str, Any]] = {}
    counts: Counter[str] = Counter()
    for patient in sorted({s.patient_id for s in sensors}):
        bundle = fhir.patient_bundle(
            [s for s in sensors if s.patient_id == patient],
            [d for d in days if d.patient_id == patient],
            as_of,
        )
        counts.update(
            e["resource"]["status"]
            for e in bundle["entry"]
            if e["resource"]["resourceType"] == "Observation"
        )
        bundles[patient] = bundle
    return bundles, counts


def replay_has_history(conn: psycopg.Connection) -> bool:
    if not replay.exists(conn):
        return False
    row = conn.execute(
        f"SELECT 1 FROM {REPLAY_SCHEMA}.adherence_history WHERE as_of IS NOT NULL LIMIT 1"  # noqa: S608
    ).fetchone()
    return row is not None


def export(
    conn: psycopg.Connection, out_dir: Path | None = None, as_of: datetime | None = None
) -> tuple[Path, Counter[str]]:
    """Write the bundles to `fhir/`, one file per patient. With `as_of` (an effective time),
    the state at that time, by default in `fhir/as-of-<day>/` so the current export is kept."""
    out = out_dir or (
        fhir_dir()
        if as_of is None
        else fhir_dir() / f"as-of-{local_day(as_of - timedelta(seconds=1)).isoformat()}"
    )
    out.mkdir(parents=True, exist_ok=True)
    bundles, counts = build(conn, as_of)
    for patient, bundle in bundles.items():
        (out / f"adherence-{patient}.json").write_text(json.dumps(bundle))
    return out, counts


def convert_cohort_bundle(bundle: dict[str, Any]) -> dict[str, Any]:
    """Turn a Synthea transaction (POST, urn:uuid references) into PUTs that keep the resources'
    own ids, so the cohort's patient ids survive loading into HAPI (ADR 0011). Conditional
    references (`Practitioner?identifier=...`) are left alone."""
    target = {
        f"urn:uuid:{e['resource']['id']}": f"{e['resource']['resourceType']}/{e['resource']['id']}"
        for e in bundle["entry"]
    }
    text = _URN.sub(lambda m: json.dumps(target.get(m.group(0).strip('"'), m.group(0).strip('"'))),
                    json.dumps(bundle))  # fmt: skip
    out: dict[str, Any] = json.loads(text)
    for e in out["entry"]:
        r = e["resource"]
        e["fullUrl"] = f"{r['resourceType']}/{r['id']}"
        e["request"] = {"method": "PUT", "url": f"{r['resourceType']}/{r['id']}"}
    return out


def wait_ready(base: str | None = None, timeout: float = 300) -> None:
    deadline = time.monotonic() + timeout
    while True:
        try:
            if httpx.get(f"{base or fhir_base()}/metadata", timeout=5).status_code == 200:
                return
        except httpx.HTTPError:
            pass
        if time.monotonic() > deadline:
            raise RuntimeError("the FHIR server did not come up (docker compose --profile fhir)")
        time.sleep(3)


def _post(client: httpx.Client, base: str, bundle: dict[str, Any], what: str) -> None:
    r = client.post(base, json=bundle)
    if r.status_code >= 300:
        raise RuntimeError(f"loading {what} failed: {r.status_code} {r.text[:300]}")


def cohort_patients() -> list[Path]:
    ids = {i["patient_id"] for i in synthetic_cohort.inhalers()}
    return [p.bundle for p in synthetic_cohort.patients() if p.id in ids]


def load_cohort(base: str | None = None) -> int:
    """The 20 respiratory patients, after the shared hospital and practitioner bundles."""
    base = base or fhir_base()
    folder = Path(synthetic_cohort.bundle_dir())
    with httpx.Client(timeout=600) as client:
        for name in SHARED_BUNDLES:
            _post(client, base, json.loads((folder / name).read_text()), name)
        paths = cohort_patients()
        for path in paths:
            _post(client, base, convert_cohort_bundle(json.loads(path.read_text())), path.name)
    return len(paths)


def load_adherence(base: str | None = None, in_dir: Path | None = None) -> int:
    base = base or fhir_base()
    files = sorted((in_dir or fhir_dir()).glob("adherence-*.json"))
    with httpx.Client(timeout=600) as client:
        for f in files:
            _post(client, base, json.loads(f.read_text()), f.name)
    return len(files)


def _count(client: httpx.Client, base: str, params: dict[str, str]) -> int:
    # HAPI reuses a cached search for a minute, which would let the check read stale counts.
    r = client.get(
        f"{base}/Observation",
        params={**params, "_summary": "count"},
        headers={"Cache-Control": "no-cache"},
    )
    r.raise_for_status()
    return int(r.json()["total"])


def check(expected: Counter[str], base: str | None = None) -> list[str]:
    """Problems found asking HAPI: Observation counts by status that differ from what was
    exported, and any zero that is not on a `final` Observation (invariant 4 on the output)."""
    base = base or fhir_base()
    mine = {"code": f"{fhir.CODE_SYSTEM}|"}
    problems: list[str] = []
    with httpx.Client(timeout=120) as client:
        for status in sorted(set(expected) | {"final", "preliminary", "registered", "amended"}):
            got = _count(client, base, {**mine, "status": status})
            if got != expected.get(status, 0):
                problems.append(f"{status}: HAPI has {got}, exported {expected.get(status, 0)}")
        zeros = _count(client, base, {**mine, "value-quantity": "le0"})
        final_zeros = _count(client, base, {**mine, "value-quantity": "le0", "status": "final"})
        if zeros != final_zeros:
            problems.append(f"{zeros - final_zeros} zero counts are not on a final Observation")
    return problems
