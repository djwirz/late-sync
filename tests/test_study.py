from dataclasses import replace
from datetime import UTC, datetime, timedelta

from late_sync import enrol, figures, study
from late_sync.completeness import Regimen, day_window
from late_sync.config import NOT_MEDICAL, PERIOD_START
from late_sync.days import SensorRecords, role_days
from late_sync.simulate import Settings, plan_run

SENSORS = enrol.sensors()


def test_a_role_with_no_records_has_only_unknown_days() -> None:
    days = role_days(Regimen("controller", 1, 2), [SensorRecords([], [])])
    assert {res.status for _, res in days} == {"unknown"}
    assert days[0][0] == PERIOD_START


def test_a_sensor_synced_past_a_days_end_with_every_puff_stored_confirms_it() -> None:
    start, end = day_window(PERIOD_START)
    puff = start + timedelta(hours=8)
    rec = SensorRecords([(1, puff)], [(end + timedelta(hours=1), end + timedelta(hours=1), 1)])
    first = role_days(Regimen("controller", 1, 2), [rec])[0][1]
    assert (first.status, first.puffs, first.doses_taken) == ("confirmed", 1, 1)


def test_on_a_clean_run_naive_aware_and_truth_agree_on_every_confirmed_day() -> None:
    run = plan_run(1, SENSORS, replace(Settings.clean(), settle_days=3))
    t = study.evaluate(run, study.as_of_for(3))
    assert t.confirmed_days > 0
    assert t.aware_error_on_confirmed == 0
    assert t.naive_taken == t.true_taken  # nothing is late or missing, so naive is right too


def test_with_every_fault_on_naive_falls_short_and_aware_is_exact_on_its_own_days() -> None:
    t = study.evaluate(plan_run(1, SENSORS), study.as_of_for(14))
    assert t.aware_error_on_confirmed == 0  # invariant 3
    assert t.naive_rate < t.true_rate  # silence counted as zero
    assert 0 < t.coverage <= 1


def test_looking_earlier_never_confirms_more_days() -> None:
    run = plan_run(1, SENSORS, replace(Settings(), settle_days=14))
    early = study.evaluate(run, study.as_of_for(0))
    late = study.evaluate(run, study.as_of_for(14))
    assert early.confirmed_days <= late.confirmed_days


def test_records_that_had_not_arrived_are_not_used() -> None:
    run = plan_run(1, SENSORS)
    before = datetime(2026, 8, 1, tzinfo=UTC)  # before the period starts: nothing has arrived
    t = study.evaluate(run, before)
    assert t.confirmed_days == 0
    assert t.aware_rate is None
    assert t.naive_taken == 0


def test_the_picture_says_it_is_synthetic_and_not_a_medical_device() -> None:
    tally = study.Tally(1, 1, 2, 2, 1, 2, 2, 2)
    rows = [study.Row(name, 0, tally) for name, _ in study.SCENARIOS]
    svg = figures.study_svg(rows, 1)
    assert NOT_MEDICAL in svg
    assert "not a finding" in svg
