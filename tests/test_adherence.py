from datetime import date

from late_sync.adherence import DayRow, describe, summarise

D1, D5 = date(2026, 10, 1), date(2026, 10, 5)


def test_only_confirmed_days_count_and_the_rest_are_reported() -> None:
    rows = [
        DayRow(date(2026, 10, 1), "confirmed", 4, 2, 2),
        DayRow(date(2026, 10, 2), "confirmed", 2, 1, 2),
        DayRow(date(2026, 10, 3), "provisional", 1, 0, 2),  # not counted, not a zero either
        # 10-04 and 10-05 have no row: unknown
    ]
    f = summarise("controller", D1, D5, rows)
    assert (f.days_in_range, f.confirmed_days, f.left_out_days) == (5, 2, 3)
    assert (f.doses_taken, f.doses_scheduled) == (3, 4)
    assert "2 of 5 days confirmed" in describe(f)
    assert "3 of 4" in describe(f)


def test_rescue_counts_puffs_and_days_used() -> None:
    rows = [
        DayRow(date(2026, 10, 1), "confirmed", 0, None, None),
        DayRow(date(2026, 10, 2), "confirmed", 2, None, None),
    ]
    f = summarise("rescue", D1, D5, rows)
    assert (f.puffs, f.days_rescue_used, f.confirmed_days) == (2, 1, 2)


def test_nothing_confirmed_reports_nothing() -> None:
    f = summarise("controller", D1, D5, [DayRow(D1, "provisional", 3, 1, 2)])
    assert f.confirmed_days == 0
    assert describe(f).endswith("Nothing to report.")


def test_days_outside_the_range_are_ignored() -> None:
    f = summarise("rescue", D1, D5, [DayRow(date(2026, 9, 1), "confirmed", 9, None, None)])
    assert f.confirmed_days == 0
