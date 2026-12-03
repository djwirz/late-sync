"""Enrolment: which sensor sits on which patient's inhaler. Comes from the cohort, not records."""

import hashlib
from dataclasses import dataclass

import synthetic_cohort


@dataclass(frozen=True)
class Sensor:
    sensor_id: str
    patient_id: str
    role: str
    rxnorm: str
    puffs_per_dose: int
    doses_per_day: int | None


def sensor_id_for(patient_id: str, role: str) -> str:
    # Hash, so ids are stable on any Python version and say nothing about the patient.
    digest = hashlib.sha256(f"{patient_id}|{role}".encode()).hexdigest()
    return f"sen-{digest[:12]}"


def sensors() -> list[Sensor]:
    """One sensor per (patient, role): 40 for cohort v0.3.0."""
    return [
        Sensor(
            sensor_id=sensor_id_for(i["patient_id"], i["role"]),
            patient_id=i["patient_id"],
            role=i["role"],
            rxnorm=i["rxnorm"],
            puffs_per_dose=i["puffs_per_dose"],
            doses_per_day=i["doses_per_day"],
        )
        for i in synthetic_cohort.inhalers()
    ]
