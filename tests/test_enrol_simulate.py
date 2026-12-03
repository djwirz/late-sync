from collections import Counter
from datetime import date

import pytest

from late_sync.enrol import Sensor, sensors
from late_sync.simulate import records_for, true_puff_times


def test_forty_unique_sensors() -> None:
    s = sensors()
    assert len(s) == 40
    assert len({x.sensor_id for x in s}) == 40
    assert Counter(x.role for x in s) == {"controller": 20, "rescue": 20}


def test_same_seed_same_records_other_seed_differs() -> None:
    rescue = next(s for s in sensors() if s.role == "rescue")
    assert records_for(rescue, 1) == records_for(rescue, 1)
    assert true_puff_times(rescue, 1) != true_puff_times(rescue, 2)


@pytest.mark.parametrize("sensor", sensors()[:6], ids=lambda s: f"{s.role}-{s.sensor_id}")
def test_seq_is_contiguous_from_one_in_time_order(sensor: Sensor) -> None:
    recs = records_for(sensor, 1)
    assert [r.seq for r in recs] == list(range(1, len(recs) + 1))
    times = [r.sensor_time for r in recs]
    assert times == sorted(times)


def test_controller_takes_every_scheduled_puff() -> None:
    c = next(s for s in sensors() if s.role == "controller")
    days = (date(2026, 11, 1) - date(2026, 8, 3)).days + 1
    assert days == 91
    assert c.doses_per_day is not None
    assert len(records_for(c, 1)) == days * c.doses_per_day * c.puffs_per_dose
