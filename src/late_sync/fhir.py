"""Adherence days as FHIR R4 resources (spec 6, ADR 0008, ADR 0011). Pure: dicts in, dicts out.

One `Observation` per patient, role and day of the period, and one `Device` per sensor. The
status says how sure the pipeline is: `final` (confirmed), `preliminary` (provisional),
`amended` (a confirmed day changed, which should never happen) and `registered` (nothing proves
anything about the day yet, so no value). A number is only ever exported as zero on a `final`
Observation (invariant 4); a provisional count says "at least".
"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from late_sync.completeness import day_window
from late_sync.config import NOT_MEDICAL, TIMEZONE

CODE_SYSTEM = "http://example.org/late-sync/CodeSystem/inhaler-use"  # local; spec 12 Q7
UCUM = "http://unitsofmeasure.org"
DATA_ABSENT = "http://terminology.hl7.org/CodeSystem/data-absent-reason"
RXNORM = "http://www.nlm.nih.gov/research/umls/rxnorm"
LAST_SYNC_URL = "http://example.org/late-sync/StructureDefinition/last-sync"  # ADR 0013
ROLE_CODES = {"controller": "controller-puffs", "rescue": "rescue-puffs"}
CLOCK_NOTE = (
    "Not confirmed: the sensor's clock jumped during or around this day, so the count cannot be "
    "proven complete."
)
STATUS = {"confirmed": "final", "provisional": "preliminary", "unknown": "registered"}


@dataclass(frozen=True)
class ExportDay:
    patient_id: str
    role: str
    sensor_id: str
    day: date
    status: str  # confirmed, provisional or unknown (no stored row)
    puffs: int | None = None
    doses_taken: int | None = None
    doses_scheduled: int | None = None
    reason: str | None = None
    updated_at: datetime | None = None
    amended: bool = False  # the day was confirmed and later replaced (should never happen)


@dataclass(frozen=True)
class ExportSensor:
    sensor_id: str
    patient_id: str
    role: str
    rxnorm: str
    display: str
    puffs_per_dose: int | None
    doses_per_day: int | None
    last_sync: datetime | None = None  # latest sync's phone time; None if it never synced


def observation_id(patient_id: str, role: str, day: date) -> str:
    return f"adh-{role}-{patient_id}-{day.isoformat()}"  # at most 62 characters


def _quantity(value: int, comparator: str | None = None) -> dict[str, Any]:
    q: dict[str, Any] = {"value": value, "unit": "puffs", "system": UCUM, "code": "{puff}"}
    if comparator:
        q["comparator"] = comparator
    return q


def observation(d: ExportDay) -> dict[str, Any]:
    tz = ZoneInfo(TIMEZONE)
    start, end = day_window(d.day)
    status = "amended" if d.amended and d.status == "confirmed" else STATUS[d.status]
    notes = [{"text": NOT_MEDICAL}]
    obs: dict[str, Any] = {
        "resourceType": "Observation",
        "id": observation_id(d.patient_id, d.role, d.day),
        "status": status,
        "code": {
            "coding": [{"system": CODE_SYSTEM, "code": ROLE_CODES[d.role]}],
            "text": f"{d.role} inhaler puffs in a local day",
        },
        "subject": {"reference": f"Patient/{d.patient_id}"},
        "device": {"reference": f"Device/{d.sensor_id}"},
        "effectivePeriod": {
            "start": start.astimezone(tz).isoformat(),
            "end": (end - timedelta(seconds=1)).astimezone(tz).isoformat(),
        },
    }
    if d.updated_at is not None:
        obs["issued"] = d.updated_at.isoformat()
    # A number only where the pipeline may give one: exact on a confirmed day (zero included),
    # "at least" on a provisional day that saw puffs, nothing otherwise (invariant 4).
    if d.status == "confirmed" and d.puffs is not None:
        obs["valueQuantity"] = _quantity(d.puffs)
    elif d.status == "provisional" and d.puffs:
        obs["valueQuantity"] = _quantity(d.puffs, ">=")
        notes.append({"text": "At least this many: the day is not proven complete yet."})
    else:
        obs["dataAbsentReason"] = {"coding": [{"system": DATA_ABSENT, "code": "temp-unknown"}]}
        if d.status == "unknown":
            notes.append({"text": "Nothing yet proves anything about this day."})
        elif d.status == "provisional":
            notes.append({"text": "Not proven complete, and no puffs seen so far."})
    if d.reason == "clock_anomaly":
        notes.append({"text": CLOCK_NOTE})
    if "valueQuantity" in obs and d.doses_taken is not None and d.role == "controller":
        obs["component"] = [
            _component("doses-taken", d.doses_taken),
            _component("doses-scheduled", d.doses_scheduled),
        ]
    obs["note"] = notes
    return obs


def _component(code: str, value: int | None) -> dict[str, Any]:
    comp: dict[str, Any] = {"code": {"coding": [{"system": CODE_SYSTEM, "code": code}]}}
    if value is not None:
        comp["valueInteger"] = value
    return comp


def device(s: ExportSensor) -> dict[str, Any]:
    props = []
    if s.puffs_per_dose is not None:
        props.append(
            {
                "type": {"text": "puffs per dose (assigned)"},
                "valueQuantity": [{"value": s.puffs_per_dose, "unit": "puffs"}],
            }
        )
    if s.doses_per_day is not None:
        props.append(
            {
                "type": {"text": "doses per day (assigned)"},
                "valueQuantity": [{"value": s.doses_per_day, "unit": "doses per day"}],
            }
        )
    dev: dict[str, Any] = {
        "resourceType": "Device",
        "id": s.sensor_id,
        "status": "active",
        "deviceName": [{"name": f"Sensor on the {s.role} inhaler", "type": "user-friendly-name"}],
        "type": {"coding": [{"system": RXNORM, "code": s.rxnorm, "display": s.display}]},
        "patient": {"reference": f"Patient/{s.patient_id}"},
        "property": props,
        "note": [
            {
                "text": "The regimen is assigned by the synthetic cohort; it is not read from a "
                "prescription in the patient's record. " + NOT_MEDICAL
            }
        ],
    }
    if s.last_sync is not None:  # never a guess: no sync, no extension (invariant 4, ADR 0013)
        local = s.last_sync.astimezone(ZoneInfo(TIMEZONE)).isoformat()  # the local day (ADR 0015)
        dev["extension"] = [{"url": LAST_SYNC_URL, "valueDateTime": local}]
    return dev


def patient_bundle(
    sensors: list[ExportSensor], days: list[ExportDay], as_of: datetime | None = None
) -> dict[str, Any]:
    """A transaction of PUTs (devices first), so loading it again updates rather than adds.
    An as-of bundle says so in `timestamp`: the simulated time its states are as of."""
    resources = [device(s) for s in sensors] + [observation(d) for d in days]
    stamp = {} if as_of is None else {"timestamp": as_of.isoformat()}
    return {
        "resourceType": "Bundle",
        "type": "transaction",
        **stamp,
        "entry": [
            {
                "resource": r,
                "request": {"method": "PUT", "url": f"{r['resourceType']}/{r['id']}"},
            }
            for r in resources
        ],
    }
