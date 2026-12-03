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


def test_controller_takes_every_scheduled_puff() -> None:
    c = next(s for s in sensors() if s.role == "controller")
    days = (date(2026, 11, 1) - date(2026, 8, 3)).days + 1
    assert days == 91
    assert c.doses_per_day is not None
    assert len(true_puff_times(c, 1)) == days * c.doses_per_day * c.puffs_per_dose


def test_clean_run_sends_every_puff_once() -> None:
    run = plan_run(1, sensors(), Settings.clean())
    assert all(t.times_sent == 1 for t in run.truth)
    assert sum(run.injected.values()) == 0
    assert len(run.truth) == 5186
