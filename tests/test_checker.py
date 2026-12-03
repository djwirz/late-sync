from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path

from late_sync.checker import check, failed, pipeline_reads_truth
from late_sync.truth import TruthPuff

T0 = datetime(2026, 11, 1, 12, tzinfo=UTC)
PUFFS = [
    TruthPuff("a", 1, T0, 1),
    TruthPuff("a", 2, T0 + timedelta(hours=1), 2),  # sent twice
    TruthPuff("a", 3, T0 + timedelta(hours=2), 0),  # never arrived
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
