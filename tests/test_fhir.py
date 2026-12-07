import json
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
import synthetic_cohort
from hypothesis import given
from hypothesis import strategies as st

from late_sync import fhir, fhir_io
from late_sync.config import NOT_MEDICAL

PATIENT = "1b8464be-e7ab-03a6-1a44-8c7457e297c2"
DAY = date(2026, 9, 1)


def day(status: str, **kw: object) -> fhir.ExportDay:
    base: dict[str, object] = {
        "patient_id": PATIENT,
        "role": "rescue",
        "sensor_id": "sen-abc",
        "day": DAY,
        "status": status,
    }
    return fhir.ExportDay(**{**base, **kw})  # type: ignore[arg-type]


def test_a_confirmed_day_is_final_with_an_exact_count_and_zero_is_allowed() -> None:
    obs = fhir.observation(day("confirmed", puffs=0, updated_at=datetime(2026, 9, 3, tzinfo=UTC)))
    assert obs["status"] == "final"
    assert obs["valueQuantity"]["value"] == 0
    assert "comparator" not in obs["valueQuantity"]
    assert "dataAbsentReason" not in obs


def test_a_provisional_count_is_at_least_and_never_final() -> None:
    obs = fhir.observation(day("provisional", puffs=3))
    assert obs["status"] == "preliminary"
    assert obs["valueQuantity"]["comparator"] == ">="
    assert any("At least" in n["text"] for n in obs["note"])


def test_provisional_with_no_puffs_seen_has_no_number_not_a_zero() -> None:
    obs = fhir.observation(day("provisional", puffs=None))
    assert "valueQuantity" not in obs
    assert obs["dataAbsentReason"]["coding"][0]["code"] == "temp-unknown"


def test_an_unknown_day_is_registered_with_a_reason_and_no_value() -> None:
    obs = fhir.observation(day("unknown"))
    assert obs["status"] == "registered"
    assert "valueQuantity" not in obs
    assert obs["dataAbsentReason"]["coding"][0]["code"] == "temp-unknown"
    assert "issued" not in obs


def test_a_confirmed_day_that_changed_later_is_amended() -> None:
    assert fhir.observation(day("confirmed", puffs=2, amended=True))["status"] == "amended"


def test_a_clock_held_day_says_why() -> None:
    obs = fhir.observation(day("provisional", puffs=1, reason="clock_anomaly"))
    assert any("clock" in n["text"] for n in obs["note"])


def test_controller_days_carry_doses_only_with_a_count() -> None:
    d = day("confirmed", role="controller", puffs=2, doses_taken=2, doses_scheduled=2)
    comps = fhir.observation(d)["component"]
    assert [c["valueInteger"] for c in comps] == [2, 2]
    held = day("provisional", role="controller", puffs=None, doses_taken=None)
    assert "component" not in fhir.observation(held)


def test_the_25_hour_day_spans_its_real_offsets() -> None:
    obs = fhir.observation(day("unknown", day=date(2026, 11, 1)))
    period = obs["effectivePeriod"]
    assert period["start"].endswith("-04:00")
    assert period["end"].endswith("-05:00")
    start = datetime.fromisoformat(period["start"])
    end = datetime.fromisoformat(period["end"])
    assert (end - start).total_seconds() == 25 * 3600 - 1


def test_ids_are_stable_and_fit_fhir() -> None:
    a = fhir.observation_id(PATIENT, "controller", DAY)
    assert a == fhir.observation_id(PATIENT, "controller", DAY)
    assert len(a) <= 64
    assert a != fhir.observation_id(PATIENT, "rescue", DAY)
    assert a != fhir.observation_id(PATIENT, "controller", date(2026, 9, 2))


def test_every_observation_says_it_is_not_a_medical_device() -> None:
    for status in ("confirmed", "provisional", "unknown"):
        obs = fhir.observation(day(status, puffs=1))
        assert {"text": NOT_MEDICAL} in obs["note"]


def test_a_device_labels_the_regimen_as_assigned() -> None:
    s = fhir.ExportSensor("sen-abc", PATIENT, "controller", "896209", "an inhaler", 1, 2)
    dev = fhir.device(s)
    assert dev["patient"] == {"reference": f"Patient/{PATIENT}"}
    assert all("assigned" in p["type"]["text"] for p in dev["property"])
    assert "assigned by the synthetic cohort" in dev["note"][0]["text"]


def test_a_device_carries_the_last_sync_and_says_nothing_when_there_was_none() -> None:
    synced = datetime(2026, 9, 3, 14, 5, tzinfo=UTC)
    s = fhir.ExportSensor("sen-abc", PATIENT, "rescue", "1", "x", 1, None, synced)
    assert fhir.device(s)["extension"] == [
        {"url": fhir.LAST_SYNC_URL, "valueDateTime": "2026-09-03T10:05:00-04:00"}
    ]
    never = fhir.ExportSensor("sen-abc", PATIENT, "rescue", "1", "x", 1, None)
    assert "extension" not in fhir.device(never)  # never a guess


def test_the_last_sync_keeps_the_local_day_across_the_utc_date_and_daylight_saving() -> None:
    # 02:34 UTC on 5 November is the evening of the 4th in New York (EST, after the change)
    late = datetime(2026, 11, 5, 2, 34, tzinfo=UTC)
    s = fhir.ExportSensor("sen-abc", PATIENT, "rescue", "1", "x", 1, None, late)
    value = fhir.device(s)["extension"][0]["valueDateTime"]
    assert value == "2026-11-04T21:34:00-05:00"
    assert value[:10] == "2026-11-04"  # what a reader that prints the first ten characters shows
    summer = datetime(2026, 10, 31, 3, 0, tzinfo=UTC)  # still EDT the night before the change
    s2 = fhir.ExportSensor("sen-abc", PATIENT, "rescue", "1", "x", 1, None, summer)
    assert fhir.device(s2)["extension"][0]["valueDateTime"] == "2026-10-30T23:00:00-04:00"


def test_a_bundle_is_puts_with_devices_first() -> None:
    s = fhir.ExportSensor("sen-abc", PATIENT, "rescue", "1", "x", 1, None)
    bundle = fhir.patient_bundle([s], [day("unknown")])
    assert [e["request"]["method"] for e in bundle["entry"]] == ["PUT", "PUT"]
    assert bundle["entry"][0]["request"]["url"] == "Device/sen-abc"


@given(
    status=st.sampled_from(["confirmed", "provisional", "unknown"]),
    puffs=st.none() | st.integers(0, 40),
    amended=st.booleans(),
    reason=st.none() | st.just("clock_anomaly"),
)
def test_a_zero_is_only_ever_on_a_final_or_amended_observation(
    status: str, puffs: int | None, amended: bool, reason: str | None
) -> None:
    obs = fhir.observation(day(status, puffs=puffs, amended=amended, reason=reason))
    value = obs.get("valueQuantity")
    if value is not None and value["value"] == 0:
        assert obs["status"] in ("final", "amended")
    if obs["status"] in ("preliminary", "registered") and value is not None:
        assert value["comparator"] == ">="
        assert value["value"] > 0
    assert ("valueQuantity" in obs) != ("dataAbsentReason" in obs)  # exactly one of the two


def test_cohort_conversion_keeps_ids_and_rewrites_urn_references() -> None:
    bundle = {
        "resourceType": "Bundle",
        "type": "transaction",
        "entry": [
            {
                "fullUrl": "urn:uuid:a1",
                "resource": {"resourceType": "Patient", "id": "a1"},
                "request": {"method": "POST", "url": "Patient"},
            },
            {
                "fullUrl": "urn:uuid:b2",
                "resource": {
                    "resourceType": "Encounter",
                    "id": "b2",
                    "subject": {"reference": "urn:uuid:a1"},
                    "participant": [{"individual": {"reference": "Practitioner?identifier=x|1"}}],
                },
                "request": {"method": "POST", "url": "Encounter"},
            },
        ],
    }
    out = fhir_io.convert_cohort_bundle(bundle)
    assert [e["request"] for e in out["entry"]] == [
        {"method": "PUT", "url": "Patient/a1"},
        {"method": "PUT", "url": "Encounter/b2"},
    ]
    enc = out["entry"][1]["resource"]
    assert enc["subject"]["reference"] == "Patient/a1"
    assert enc["participant"][0]["individual"]["reference"] == "Practitioner?identifier=x|1"
    assert "urn:uuid" not in json.dumps(out)


def test_a_real_cohort_bundle_converts_without_leftover_urn_references() -> None:
    path: Path = fhir_io.cohort_patients()[0]
    out = fhir_io.convert_cohort_bundle(json.loads(path.read_text()))
    assert "urn:uuid" not in json.dumps(out)
    assert all(e["request"]["method"] == "PUT" for e in out["entry"])
    patient_id = next(
        e["resource"]["id"] for e in out["entry"] if e["resource"]["resourceType"] == "Patient"
    )
    assert patient_id in {p.id for p in synthetic_cohort.patients()}


def test_the_period_has_91_days() -> None:
    assert len(fhir_io.period_days()) == 91


@pytest.mark.parametrize("status", ["confirmed", "provisional"])
def test_status_table_matches_the_spec(status: str) -> None:
    assert fhir.STATUS[status] == {"confirmed": "final", "provisional": "preliminary"}[status]


def test_an_as_of_time_means_the_last_day_end_at_or_before_it() -> None:
    from datetime import timedelta
    from zoneinfo import ZoneInfo

    from late_sync.completeness import day_window

    end = day_window(date(2026, 9, 15))[1]
    assert fhir_io.effective_as_of(end) == end  # exactly a day end
    assert fhir_io.effective_as_of(end + timedelta(hours=11)) == end  # mid-day, floored
    assert fhir_io.effective_as_of(end - timedelta(seconds=1)) == day_window(date(2026, 9, 14))[1]
    # The 25-hour day, 2026-11-01, ends at local midnight of the 2nd.
    nov = datetime(2026, 11, 1, 23, 0, tzinfo=ZoneInfo("America/New_York"))
    assert fhir_io.effective_as_of(nov) == day_window(date(2026, 10, 31))[1]


def test_an_as_of_bundle_says_when_it_is_as_of_and_a_normal_one_does_not() -> None:
    at = datetime(2026, 9, 2, 5, 0, tzinfo=UTC)
    assert fhir.patient_bundle([], [])["resourceType"] == "Bundle"
    assert "timestamp" not in fhir.patient_bundle([], [])
    assert fhir.patient_bundle([], [], at)["timestamp"] == at.isoformat()
