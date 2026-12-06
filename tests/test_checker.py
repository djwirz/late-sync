from collections import Counter
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from late_sync.checker import StoredDay, check, failed, pipeline_reads_truth
from late_sync.truth import TruthPuff

T0 = datetime(2026, 11, 1, 12, tzinfo=UTC)
PUFFS = [
    TruthPuff("a", 1, T0, T0, 1),
    TruthPuff("a", 2, T0 + timedelta(hours=1), T0 + timedelta(hours=1), 2),  # sent twice
    TruthPuff("a", 3, T0 + timedelta(hours=2), T0 + timedelta(hours=2), 0),  # never arrived
]
GOOD = [("a", 1, T0), ("a", 2, T0 + timedelta(hours=1))]
META = {"injected": {"malformed": 1}}


def _by_invariant(
    stored: list[tuple[str, int, datetime]], rej: Counter[str] | None = None
) -> dict[str, bool | None]:
    results = check(PUFFS, META, stored, rej if rej is not None else Counter(malformed=1), [])
    return {r.invariant: r.ok for r in results}


def test_a_correct_state_holds() -> None:
    r = _by_invariant(GOOD)
    assert r["1"] is True
    assert r["2"] is True
    assert r["-"] is True
    assert r["6"] is True
    assert r["3, 4"] is None
    assert r["5"] is None


def test_a_missing_puff_breaks_invariant_1() -> None:
    assert _by_invariant(GOOD[:1])["1"] is False


def test_a_duplicate_row_breaks_invariant_1() -> None:
    assert _by_invariant([*GOOD, GOOD[0]])["1"] is False


def test_a_puff_never_sent_but_stored_breaks_invariant_1() -> None:
    assert _by_invariant([*GOOD, ("a", 3, T0 + timedelta(hours=2))])["1"] is False


def test_an_invented_puff_breaks_invariant_2() -> None:
    assert _by_invariant([*GOOD, ("a", 9, T0)])["2"] is False


def test_a_wrong_time_breaks_invariant_2() -> None:
    wrong = [GOOD[0], ("a", 2, T0 + timedelta(hours=1, minutes=5))]
    assert _by_invariant(wrong)["2"] is False


def test_invariant_2_compares_the_raw_sensor_time_not_the_true_time() -> None:
    drifted = [TruthPuff("a", 1, T0, T0 + timedelta(minutes=3), 1)]
    stored = [("a", 1, T0 + timedelta(minutes=3))]  # what the sensor said, as stored
    res = check(drifted, {"injected": {}}, stored, Counter(), [])
    assert {r.invariant: r.ok for r in res}["2"] is True
    res = check(drifted, {"injected": {}}, [("a", 1, T0)], Counter(), [])
    assert {r.invariant: r.ok for r in res}["2"] is False


def test_wrong_dead_letter_counts_are_reported() -> None:
    assert _by_invariant(GOOD, Counter())["-"] is False
    assert _by_invariant(GOOD, Counter(malformed=1, unknown_sensor=1))["-"] is False


def test_failed_only_counts_real_failures() -> None:
    assert not failed(check(PUFFS, META, GOOD, Counter(malformed=1), []))
    assert failed(check(PUFFS, META, GOOD[:1], Counter(malformed=1), []))


def test_invariant_6_scan_is_clean_for_the_package() -> None:
    assert pipeline_reads_truth() == []


def test_invariant_6_scan_catches_a_pipeline_module_that_reads_truth(tmp_path: Path) -> None:
    (tmp_path / "ingest.py").write_text("from late_sync import truth\n")
    (tmp_path / "db.py").write_text('PATH = "runs/x/truth.jsonl"\n')
    (tmp_path / "simulate.py").write_text("from late_sync import truth\n")  # allowed
    offenders = pipeline_reads_truth(tmp_path)
    assert len(offenders) == 2
    assert any(o.startswith("ingest.py") for o in offenders)
    assert any(o.startswith("db.py") for o in offenders)


# ---- invariants 3 and 4 ---------------------------------------------------------------------

DAY = date(2026, 11, 1)
SENSORS = {"a": ("p1", "rescue")}
DAY_PUFFS = [
    TruthPuff(
        "a", 1, datetime(2026, 11, 1, 15, tzinfo=UTC), datetime(2026, 11, 1, 15, tzinfo=UTC), 1
    ),
    TruthPuff(
        "a", 2, datetime(2026, 11, 1, 16, tzinfo=UTC), datetime(2026, 11, 1, 16, tzinfo=UTC), 0
    ),  # true, but never arrived
]


def _days(*days: StoredDay, replaced: int = 0) -> dict[str, bool | None]:
    results = check(
        DAY_PUFFS,
        {"injected": {}},
        [("a", 1, DAY_PUFFS[0].time)],
        Counter(),
        [],
        days=list(days),
        sensors=SENSORS,
        replaced_confirmed=replaced,
    )
    return {r.invariant: r.ok for r in results}


def test_a_correct_confirmed_day_holds() -> None:
    r = _days(StoredDay("p1", "rescue", DAY, "confirmed", 2, None))
    assert r["3"] is True
    assert r["4"] is True


def test_confirming_a_day_with_unsent_puffs_breaks_invariant_3() -> None:
    # the second puff never arrived, so a confirmed count of 1 is confidently wrong
    assert _days(StoredDay("p1", "rescue", DAY, "confirmed", 1, None))["3"] is False


def test_a_confirmed_zero_on_a_day_with_puffs_breaks_invariant_3() -> None:
    assert _days(StoredDay("p1", "rescue", DAY, "confirmed", 0, None))["3"] is False


def test_over_reporting_an_unconfirmed_day_breaks_invariant_3() -> None:
    assert _days(StoredDay("p1", "rescue", DAY, "provisional", 3, None))["3"] is False


def test_a_confirmed_day_that_changed_later_breaks_invariant_3() -> None:
    day = StoredDay("p1", "rescue", DAY, "confirmed", 2, None)
    assert _days(day, replaced=1)["3"] is False


def test_a_zero_on_an_unproven_day_breaks_invariant_4() -> None:
    assert _days(StoredDay("p1", "rescue", DAY, "provisional", 0, None))["4"] is False
    assert _days(StoredDay("p1", "rescue", DAY, "unknown", 0, None))["4"] is False


def test_doses_without_a_puff_count_break_invariant_4() -> None:
    assert _days(StoredDay("p1", "controller", DAY, "provisional", None, 0))["4"] is False


def test_a_provisional_lower_bound_is_fine() -> None:
    r = _days(StoredDay("p1", "rescue", DAY, "provisional", 1, None))
    assert r["3"] is True
    assert r["4"] is True


def test_day_checks_are_not_run_without_adherence_data() -> None:
    results = check(PUFFS, META, GOOD, Counter(malformed=1), [])
    assert {r.invariant: r.ok for r in results}["3, 4"] is None


def test_a_puff_within_the_margin_of_midnight_may_fall_on_either_day() -> None:
    # 00:05 local on 2026-11-02 is 05:05Z; a true puff 5 minutes after midnight may be counted
    # on the day before (clock error) or on its own day: both are accepted, a third is not.
    midnight = datetime(2026, 11, 2, 5, 0, tzinfo=UTC)
    t = midnight + timedelta(minutes=5)
    puffs = [TruthPuff("a", 1, t, t, 1)]
    stored = [("a", 1, t)]

    def run(day: date, n: int) -> bool | None:
        res = check(
            puffs, {"injected": {}}, stored, Counter(), [],
            days=[StoredDay("p1", "rescue", day, "confirmed", n, None)],
            sensors=SENSORS,
        )  # fmt: skip
        return {r.invariant: r.ok for r in res}["3"]

    assert run(date(2026, 11, 2), 1) is True  # its own day
    assert run(date(2026, 11, 1), 1) is True  # the day before: within the margin
    assert run(date(2026, 11, 1), 0) is True  # and not counting it there is fine too
    assert run(date(2026, 11, 2), 0) is True  # either way
    assert run(date(2026, 11, 1), 2) is False  # more than could be there
    assert run(date(2026, 10, 30), 1) is False  # two days off is never fine


def test_a_clearly_inside_puff_must_be_counted() -> None:
    noon = datetime(2026, 11, 2, 17, tzinfo=UTC)
    puffs = [TruthPuff("a", 1, noon, noon, 1)]
    res = check(
        puffs, {"injected": {}}, [("a", 1, noon)], Counter(), [],
        days=[StoredDay("p1", "rescue", date(2026, 11, 2), "confirmed", 0, None)],
        sensors=SENSORS,
    )  # fmt: skip
    assert {r.invariant: r.ok for r in res}["3"] is False


def test_controller_day_below_the_schedule_is_checked_like_any_other() -> None:
    puffs = [
        TruthPuff(
            "c", 1, datetime(2026, 11, 1, 13, tzinfo=UTC), datetime(2026, 11, 1, 13, tzinfo=UTC), 1
        )
    ]
    sensors = {"c": ("p1", "controller")}

    def go(day: StoredDay) -> dict[str, bool | None]:
        res = check(
            puffs,
            {"injected": {}},
            [("c", 1, puffs[0].time)],
            Counter(),
            [],
            days=[day],
            sensors=sensors,
        )
        return {r.invariant: r.ok for r in res}

    # one of two doses was really taken: confirmed 1 dose / 1 puff is right ...
    ok = go(StoredDay("p1", "controller", DAY, "confirmed", 1, 1, None, 2))
    assert ok["3"] is True
    assert ok["4"] is True
    # ... but claiming the full schedule is confidently wrong
    assert go(StoredDay("p1", "controller", DAY, "confirmed", 2, 2, None, 2))["3"] is False
    # a day with no dose proven by nothing must not be reported as zero doses
    assert go(StoredDay("p1", "controller", DAY, "provisional", 0, 0, None, 2))["4"] is False
