from datetime import UTC, datetime, timedelta

import pytest

from late_sync.clocks import SyncPoint, is_suspect, place, suspect_windows
from late_sync.config import MARGIN_MINUTES
from late_sync.enrol import sensors
from late_sync.records import Actuation, Sync, parse_record
from late_sync.simulate import Clock, plan_run

ORIGIN = datetime(2026, 10, 1, 4, tzinfo=UTC)


def at(days: float) -> datetime:
    return ORIGIN + timedelta(days=days)


def point(phone_days: float, offset_s: float, last_seq: int) -> SyncPoint:
    phone = at(phone_days)
    return SyncPoint(phone, phone - timedelta(seconds=offset_s), last_seq)


def test_a_constant_offset_is_corrected_exactly() -> None:
    # the sensor runs 90 s behind the phone the whole time (offset phone - sensor = +90 s)
    points = [point(1, 90, 3), point(2, 90, 6)]
    true = at(1.5)
    sensor_time = true - timedelta(seconds=90)
    assert place(5, sensor_time, points, ORIGIN) == true


def test_linear_drift_between_syncs_is_followed() -> None:
    points = [point(1, 0, 3), point(3, 100, 6)]  # offset grows 0 to 100 s over two days
    true = at(2)  # halfway: offset 50 s
    assert place(5, true - timedelta(seconds=50), points, ORIGIN) == true


def test_a_puff_is_kept_inside_the_bracket_its_counter_gives() -> None:
    points = [point(1, 0, 3), point(2, 0, 6)]
    # a sensor time that would correct to before the earlier sync is held at that sync
    assert place(5, at(0.2), points, ORIGIN) == at(1)
    assert place(5, at(9), points, ORIGIN) == at(2)


def test_before_the_first_sync_its_offset_is_held_and_after_the_last_nothing_is_placed() -> None:
    points = [point(2, 30, 3), point(4, 30, 6)]
    assert place(1, at(1.5) - timedelta(seconds=30), points, ORIGIN) == at(1.5)
    # nothing later vouches for the clock, so a puff newer than every sync is not placed
    assert place(8, at(4.5) - timedelta(seconds=30), points, ORIGIN) is None


def test_no_syncs_means_no_placement() -> None:
    assert place(1, at(1), [], ORIGIN) is None


def test_ordinary_drift_is_not_a_reset() -> None:
    a, b = point(1, 0, 3), point(8, 0.0003 * 7 * 86400, 9)  # 300 ppm for a week
    assert not is_suspect(a, b)


def test_a_jump_or_time_running_backwards_is_a_reset() -> None:
    assert is_suspect(point(1, 0, 3), point(2, 3600, 6))  # clock jumped an hour
    a = SyncPoint(at(1), at(5), 3)
    b = SyncPoint(at(2), at(3), 6)  # sensor time went backwards while the phone moved on
    assert is_suspect(a, b)


def test_puffs_in_a_suspect_interval_are_not_placed_and_the_window_is_reported() -> None:
    points = [point(1, 0, 3), point(2, 7200, 6), point(3, 7200, 9)]
    assert place(5, at(1.5), points, ORIGIN) is None
    assert place(8, at(2.5) - timedelta(seconds=7200), points, ORIGIN) is not None
    assert suspect_windows(points, ORIGIN) == [(at(1), at(2))]


def test_an_interval_with_no_puffs_is_not_a_problem() -> None:
    points = [point(1, 0, 3), point(2, 7200, 3), point(3, 7200, 6)]
    assert suspect_windows(points, ORIGIN) == []  # the jump hid between syncs with no puffs


def test_a_clock_that_was_wrong_from_the_start_is_caught_at_the_first_sync() -> None:
    wrong = [point(2, 5 * 86400, 3)]  # five days off at its first sync
    assert suspect_windows(wrong, ORIGIN) == [(ORIGIN, at(2))]
    assert place(1, at(1), wrong, ORIGIN) is None
    assert suspect_windows([point(2, 100, 3)], ORIGIN) == []


def test_the_clock_model_resets_and_drifts() -> None:
    clock = Clock(ORIGIN, 10.0, (100.0, 100.0), ((at(3), -3600.0),))
    assert clock.offset(at(0)) == pytest.approx(10.0)
    assert clock.offset(at(2)) == pytest.approx(10.0 + 100e-6 * 2 * 86400)
    assert clock.offset(at(4)) < -3000  # after the reset


def test_the_margin_is_wider_than_the_error_the_simulator_makes() -> None:
    """MARGIN is not a guess: correcting every delivered puff of three seeded runs lands within it
    of the truth, except puffs the pipeline refuses to place."""
    margin = timedelta(minutes=MARGIN_MINUTES)
    worst = timedelta(0)
    placed = unplaced = 0
    for seed in (1, 2, 3):
        run = plan_run(seed, sensors())
        points: dict[str, list[SyncPoint]] = {}
        puffs: dict[str, list[Actuation]] = {}
        for d in run.deliveries:
            try:
                rec = parse_record(d.value)
            except ValueError:
                continue
            if isinstance(rec, Sync):
                points.setdefault(rec.sensor_id, []).append(
                    SyncPoint(rec.phone_time, rec.sensor_time_at_sync, rec.last_seq)
                )
            else:
                puffs.setdefault(rec.sensor_id, []).append(rec)
        truth = {(t.sensor_id, t.seq): t for t in run.truth}
        for sid, recs in puffs.items():
            for r in recs:
                real = truth.get((sid, r.seq))
                if real is None or real.sensor_time != r.sensor_time:
                    continue  # an injected bad record, which the ingester rejects
                got = place(r.seq, r.sensor_time, points.get(sid, []), ORIGIN)
                if got is None:
                    unplaced += 1
                    continue
                placed += 1
                worst = max(worst, abs(got - real.time))
    assert placed > 10_000
    assert unplaced > 0  # the injected resets are noticed
    assert worst < margin / 2, f"worst error {worst} is too close to the margin"
