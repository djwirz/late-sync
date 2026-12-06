"""Export the adherence days as FHIR bundles, load them with the cohort into HAPI, check them.

Only this module and `fhir.py` know about FHIR. It reads Postgres and the cohort's inhalers and
bundles, never the truth file.
"""

import json
import re
import time
from collections import Counter
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import httpx
import psycopg
import synthetic_cohort

from late_sync import fhir
from late_sync.config import PERIOD_END, PERIOD_START, fhir_base, fhir_dir

_URN = re.compile(r'"urn:uuid:([0-9a-fA-F-]+)"')
SHARED_BUNDLES = ("resp-hospitalInformation.json", "resp-practitionerInformation.json")


def period_days() -> list[date]:
    return [PERIOD_START + timedelta(days=i) for i in range((PERIOD_END - PERIOD_START).days + 1)]


def export_sensors(conn: psycopg.Connection) -> list[fhir.ExportSensor]:
    display = {(i["patient_id"], i["role"]): i["display"] for i in synthetic_cohort.inhalers()}
    rows = conn.execute(
        "SELECT s.sensor_id, s.patient_id, s.role, s.rxnorm, s.puffs_per_dose, s.doses_per_day,"
        " (SELECT max(y.phone_time) FROM syncs y WHERE y.sensor_id = s.sensor_id)"
        " FROM sensors s ORDER BY s.patient_id, s.role"
    ).fetchall()
    return [
        fhir.ExportSensor(r[0], r[1], r[2], r[3], display[(r[1], r[2])], r[4], r[5], r[6])
        for r in rows
    ]


def export_days(conn: psycopg.Connection, sensors: list[fhir.ExportSensor]) -> list[fhir.ExportDay]:
    """Every day of the period for every sensor: a day with no stored row is exported as unknown."""
    stored = {
        (r[0], r[1], r[2]): r
        for r in conn.execute(
            "SELECT patient_id, role, day, status, puffs, doses_taken, doses_scheduled, reason,"
            " updated_at FROM adherence_days"
        ).fetchall()
    }
    amended = {
        (r[0], r[1], r[2])
        for r in conn.execute(
            "SELECT patient_id, role, day FROM adherence_history WHERE replaced_confirmed"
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


def build(conn: psycopg.Connection) -> tuple[dict[str, dict[str, Any]], Counter[str]]:
    """A transaction bundle per patient, and the number of Observations by FHIR status."""
    sensors = export_sensors(conn)
    days = export_days(conn, sensors)
    bundles: dict[str, dict[str, Any]] = {}
    counts: Counter[str] = Counter()
    for patient in sorted({s.patient_id for s in sensors}):
        bundle = fhir.patient_bundle(
            [s for s in sensors if s.patient_id == patient],
            [d for d in days if d.patient_id == patient],
        )
        counts.update(
            e["resource"]["status"]
            for e in bundle["entry"]
            if e["resource"]["resourceType"] == "Observation"
        )
        bundles[patient] = bundle
    return bundles, counts


def export(conn: psycopg.Connection, out_dir: Path | None = None) -> tuple[Path, Counter[str]]:
    """Write the bundles to `fhir/`, one file per patient."""
    out = out_dir or fhir_dir()
    out.mkdir(parents=True, exist_ok=True)
    bundles, counts = build(conn)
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
