from collections import Counter
from datetime import date

from late_sync.enrol import sensors
from late_sync.simulate import Settings, plan_run, true_puff_times


def test_forty_unique_sensors() -> None:
    s = sensors()
    assert len(s) == 40
    assert len({x.sensor_id for x in s}) == 40
    assert Counter(x.role for x in s) == {"controller": 20, "rescue": 20}


def test_true_puffs_same_seed_same_other_seed_differs() -> None:
    rescue = next(s for s in sensors() if s.role == "rescue")
    assert true_puff_times(rescue, 1) == true_puff_times(rescue, 1)
    assert true_puff_times(rescue, 1) != true_puff_times(rescue, 2)


def test_clean_controller_takes_every_scheduled_puff() -> None:
    c = next(s for s in sensors() if s.role == "controller")
    days = (date(2026, 11, 1) - date(2026, 8, 3)).days + 1
    assert days == 91
    assert c.doses_per_day is not None
    full = days * c.doses_per_day * c.puffs_per_dose
    assert len(true_puff_times(c, 1, Settings.clean())) == full


def test_controllers_miss_doses_some_a_few_some_many() -> None:
    controllers = [s for s in sensors() if s.role == "controller"]
    full = 91 * 2
    shares = []
    for c in controllers:
        assert c.doses_per_day == 2
        n = len(true_puff_times(c, 1)) / c.puffs_per_dose
        assert n <= full
        shares.append(n / full)
    assert min(shares) < 0.8  # somebody misses a lot
    assert max(shares) > 0.9  # somebody takes nearly every dose
    assert 0.6 < sum(shares) / len(shares) < 0.97  # visibly below 100% overall
    assert shares == [
        len(true_puff_times(c, 1)) / c.puffs_per_dose / full for c in controllers
    ]  # same seed, same doses


def test_missed_doses_do_not_move_rescue_puffs() -> None:
    rescue = next(s for s in sensors() if s.role == "rescue")
    assert true_puff_times(rescue, 1, Settings()) == true_puff_times(
        rescue, 1, Settings(controller_steady_share=1.0, spell_chance_per_day=0.0)
    )


def test_run_json_counts_scheduled_and_taken_doses() -> None:
    run = plan_run(1, sensors())
    d = run.controller_doses
    assert d["scheduled"] == 20 * 91 * 2
    assert 0 < d["taken"] < d["scheduled"]


def test_clean_run_sends_every_puff_once() -> None:
    run = plan_run(1, sensors(), Settings.clean())
    assert all(t.times_sent == 1 for t in run.truth)
    assert sum(run.injected.values()) == 0
    assert len(run.truth) == sum(len(true_puff_times(s, 1, Settings.clean())) for s in sensors())
    assert all(t.sensor_time == t.time for t in run.truth)  # a perfect clock


def test_edge_uses_put_rescue_puffs_at_midnight_and_in_the_repeated_hour() -> None:
    from datetime import UTC, datetime, timedelta

    rescue = next(s for s in sensors() if s.role == "rescue")
    with_edges = true_puff_times(rescue, 1, Settings())
    without = true_puff_times(rescue, 1, Settings(edge_uses=False))
    extra = [t for t in with_edges if t not in without]
    assert len(extra) >= 3 * rescue.puffs_per_dose
    # two pass through the repeated hour: 01:00-02:00 EDT is 05:00-06:00Z, then 01:00-02:00 EST
    fall_back = datetime(2026, 11, 1, 6, tzinfo=UTC)
    assert any(timedelta(0) < fall_back - t <= timedelta(hours=1) for t in extra)
    assert any(timedelta(0) <= t - fall_back <= timedelta(hours=1) for t in extra)
