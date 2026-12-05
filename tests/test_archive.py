from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from late_sync import archive, replay, report
from late_sync.archive import ArchivedRecord
from late_sync.checker import check_rebuild
from late_sync.db import Rebuild

T0 = datetime(2026, 8, 4, 12, 0, tzinfo=UTC)


def rec(
    partition: int, offset: int, at: datetime | None = T0, value: bytes = b"{}"
) -> ArchivedRecord:
    return ArchivedRecord(partition, offset, "k", value, T0, at)


def test_a_batch_is_one_file_per_partition_named_by_its_offsets(tmp_path: Path) -> None:
    files = archive.write_batch([rec(1, 5), rec(0, 2), rec(0, 3)], tmp_path)
    assert sorted(f.name for f in files) == [
        "p0-o000000002-000000003.parquet",
        "p1-o000000005-000000005.parquet",
    ]
    assert not list(tmp_path.rglob("*.tmp"))  # renamed into place, no half files left


def test_the_same_batch_written_twice_reads_back_once(tmp_path: Path) -> None:
    batch = [rec(0, 1), rec(0, 2), rec(0, 3)]
    archive.write_batch(batch, tmp_path)
    archive.write_batch(batch[1:], tmp_path)  # a crash re-read part of it, cut differently
    assert archive.count_files_rows(tmp_path) == (5, 3)
    assert [r.offset for r in archive.read_unique(tmp_path)] == [1, 2, 3]


def test_raw_bytes_and_missing_arrival_survive_the_round_trip(tmp_path: Path) -> None:
    archive.write_batch([rec(0, 1, None, b"not json \xff")], tmp_path)
    (back,) = archive.read_unique(tmp_path)
    assert back.value == b"not json \xff"
    assert back.received_at is None


def test_an_empty_archive_reads_as_empty(tmp_path: Path) -> None:
    assert archive.read_unique(tmp_path) == []


def test_replay_steps_follow_simulated_arrival_days_and_keep_archive_order() -> None:
    day1, day2 = T0, T0 + timedelta(days=1)
    records = [rec(0, 1, day2), rec(0, 2, day1), rec(1, 1, day1), rec(1, 2, None)]
    steps = replay.plan_steps(records)
    assert [[(r.partition, r.offset) for r in s.records] for s in steps] == [
        [(0, 2), (1, 1)],
        [(0, 1)],
        [(1, 2)],
    ]
    assert steps[0].as_of is not None
    assert steps[2].as_of is None  # no arrival time: applied last, on no particular day


def test_a_shuffled_replay_is_one_step_with_every_record_once() -> None:
    records = [rec(0, i) for i in range(50)]
    (step,) = replay.plan_steps(records, shuffle_seed=3)
    assert sorted(r.offset for r in step.records) == list(range(50))
    assert [r.offset for r in step.records] != list(range(50))


def test_delays_from_puff_to_first_arrival() -> None:
    from late_sync.records import Actuation

    def act(seq: int, sensor_time: datetime) -> bytes:
        return Actuation(sensor_id="s", seq=seq, sensor_time=sensor_time).to_json()

    puff1, puff2 = T0, T0 + timedelta(hours=1)
    records = [
        rec(0, 1, T0 + timedelta(hours=2), act(1, puff1)),  # arrives 2 h after the puff
        rec(0, 2, T0 + timedelta(hours=5), act(1, puff1)),  # sent again later: not counted
        rec(0, 3, T0 + timedelta(days=2, hours=1), act(2, puff2)),  # 2 days late
        rec(0, 4, T0, b"not json"),
    ]
    stored = {("s", 1): puff1, ("s", 2): puff2}
    delays = report.arrival_delays(records, stored)
    assert sorted(delays) == [2 * 3600, 2 * 86400]
    stats = report.delay_stats(delays)
    assert stats is not None
    assert stats.n == 2
    assert stats.longest == 2 * 86400
    assert stats.share_over_a_day == 0.5
    assert "2 days" in report.format_arrival(stats)


def test_no_delays_is_said_plainly() -> None:
    assert report.delay_stats([]) is None
    assert "no archived puffs" in report.format_arrival(None)


def test_confirmation_lags_are_counted_in_bands() -> None:
    text = report.format_confirm([1, 1, 2, 9], provisional_first=3, never=5)
    assert "the next day: 2" in text
    assert "2 to 3 days: 1" in text
    assert "more than 7 days: 1" in text
    assert "3 of those days showed as provisional first; 5 days" in text


@pytest.mark.parametrize(
    ("rebuild", "ok"),
    [
        (Rebuild(10, {"adherence_days": 0, "actuations": 0}, 0), True),
        (Rebuild(10, {"adherence_days": 2, "actuations": 0}, 0), False),
        (Rebuild(10, {"adherence_days": 0}, 1), False),  # a confirmed day changed in replay
    ],
)
def test_invariant_5_holds_only_for_an_exact_rebuild(rebuild: Rebuild, ok: bool) -> None:
    assert check_rebuild(rebuild).ok is ok


def test_invariant_5_is_not_checked_without_a_replay() -> None:
    assert check_rebuild(None).ok is None
