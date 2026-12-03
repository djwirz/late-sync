"""Each delivery fault shows up when switched on, and the truth stays honest."""

from dataclasses import replace
from datetime import datetime, timedelta

from late_sync.enrol import sensors
from late_sync.records import Actuation, Sync, parse_record
from late_sync.simulate import Run, Settings, plan_run

CLEAN = Settings.clean()
SENSORS = sensors()


def _run(**changes: object) -> Run:
    return plan_run(1, SENSORS, replace(CLEAN, **changes))  # type: ignore[arg-type]


def _first_arrival(run: Run) -> dict[tuple[str, int], datetime]:
    first: dict[tuple[str, int], datetime] = {}
    for d in run.deliveries:
        rec = parse_record(d.value)
        if isinstance(rec, Actuation):
            first.setdefault((rec.sensor_id, rec.seq), d.arrival)
    return first


def test_same_seed_same_run() -> None:
    a, b = plan_run(1, SENSORS), plan_run(1, SENSORS)
    assert a.deliveries == b.deliveries
    assert a.truth == b.truth
    assert plan_run(2, SENSORS).deliveries != a.deliveries


def test_deliveries_are_in_arrival_order() -> None:
    run = plan_run(1, SENSORS)
    arrivals = [d.arrival for d in run.deliveries]
    assert arrivals == sorted(arrivals)


def test_truth_seq_is_contiguous_and_syncs_tell_the_truth() -> None:
    run = plan_run(1, SENSORS)
    by_sensor: dict[str, list[datetime]] = {}
    for t in run.truth:
        by_sensor.setdefault(t.sensor_id, []).append(t.time)
    for sid, times in by_sensor.items():
        assert times == sorted(times)
        seqs = [t.seq for t in run.truth if t.sensor_id == sid]
        assert seqs == list(range(1, len(seqs) + 1))
    for d in run.deliveries:
        rec = parse_record(d.value) if d.value.startswith(b'{"schema') else None
        if isinstance(rec, Sync):
            recorded = sum(1 for x in by_sensor[rec.sensor_id] if x <= rec.phone_time)
            assert rec.last_seq == recorded


def test_clean_run_is_prompt() -> None:
    run = _run()
    for key, at in _first_arrival(run).items():
        puff = next(t for t in run.truth if (t.sensor_id, t.seq) == key)
        assert at - puff.time < timedelta(days=1)


def test_resends_repeat_puffs() -> None:
    run = _run(resend_chance=0.5)
    assert any(t.times_sent > 1 for t in run.truth)


def test_gaps_make_data_late() -> None:
    run = _run(gap_chance_per_day=0.1, gap_days=(5, 10))
    times = {(t.sensor_id, t.seq): t.time for t in run.truth}
    late = [at - times[k] for k, at in _first_arrival(run).items()]
    assert max(late) > timedelta(days=4)


def test_lost_sensors_leave_puffs_unsent() -> None:
    run = _run(lost_sensor_chance=1.0)
    assert any(not t.delivered for t in run.truth)
    assert any(t.delivered for t in run.truth)


def test_a_sync_can_arrive_before_puffs_it_covers() -> None:
    for changes in ({"shuffle": True}, {"withhold_chance": 0.3}):
        run = _run(**changes)
        first = _first_arrival(run)
        found = False
        for d in run.deliveries:
            rec = parse_record(d.value) if d.value.startswith(b'{"schema') else None
            if isinstance(rec, Sync) and any(
                k[0] == rec.sensor_id and k[1] <= rec.last_seq and at > d.arrival
                for k, at in first.items()
            ):
                found = True
                break
        assert found, changes


def test_bad_records_are_injected_and_counted() -> None:
    run = _run(malformed=2, unknown_sensor=2, conflicting=2)
    assert run.injected == {"malformed": 2, "unknown_sensor": 2, "conflicting_seq": 2}
    assert len(run.deliveries) > 0


def test_conflicting_puff_arrives_after_the_real_one() -> None:
    run = _run(conflicting=5)
    seen: dict[tuple[str, int], datetime] = {}
    conflicts = 0
    truth_time = {(t.sensor_id, t.seq): t.time for t in run.truth}
    for d in run.deliveries:
        rec = parse_record(d.value) if d.value.startswith(b'{"schema') else None
        if isinstance(rec, Actuation):
            key = (rec.sensor_id, rec.seq)
            if rec.sensor_time != truth_time[key]:
                conflicts += 1
                assert key in seen
            else:
                seen.setdefault(key, d.arrival)
    assert conflicts == 5
