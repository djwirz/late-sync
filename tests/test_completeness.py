from bisect import bisect_right
from datetime import UTC, date, datetime, timedelta

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from late_sync.completeness import (
    Regimen,
    complete_through,
    day_result,
    day_window,
    local_day,
    role_complete_through,
)

CONTROLLER = Regimen("controller", puffs_per_dose=2, doses_per_day=2)
RESCUE = Regimen("rescue", puffs_per_dose=2, doses_per_day=None)
D = date(2026, 10, 10)
NOON = datetime(2026, 10, 10, 16, tzinfo=UTC)  # noon in New York (EDT)
START, END = day_window(D)


def test_daylight_saving_days_are_23_and_25_hours_long() -> None:
    spring = day_window(date(2026, 3, 8))  # clocks go forward
    fall = day_window(date(2026, 11, 1))  # clocks go back
    assert spring[1] - spring[0] == timedelta(hours=23)
    assert fall[1] - fall[0] == timedelta(hours=25)
    # the repeated hour: 01:30 happens twice on 2026-11-01, an hour apart, both on that day
    first, second = (
        datetime(2026, 11, 1, 5, 30, tzinfo=UTC),
        datetime(2026, 11, 1, 6, 30, tzinfo=UTC),
    )
    assert local_day(first) == local_day(second) == date(2026, 11, 1)
    assert local_day(datetime(2026, 11, 2, 4, 59, tzinfo=UTC)) == date(2026, 11, 1)
    assert local_day(datetime(2026, 11, 2, 5, 0, tzinfo=UTC)) == date(2026, 11, 2)


def test_both_passes_through_the_repeated_hour_count_on_the_long_day() -> None:
    day = date(2026, 11, 1)
    end = day_window(day)[1]
    puffs = [datetime(2026, 11, 1, 5, 30, tzinfo=UTC), datetime(2026, 11, 1, 6, 30, tzinfo=UTC)]
    r = day_result(day, end, puffs, [end], RESCUE)
    assert (r.status, r.puffs) == ("confirmed", 2)
    assert end - timedelta(seconds=1) < end  # and a sync at 23:59 EST does not confirm it
    late = day_result(day, end - timedelta(minutes=1), puffs, [end], RESCUE)
    assert late.status == "provisional"


def test_a_clock_jump_window_stops_a_complete_day_being_confirmed() -> None:
    window = (START - timedelta(hours=2), START + timedelta(hours=2))
    r = day_result(D, END, [NOON], [END], RESCUE, [window])
    assert (r.status, r.puffs, r.reason) == ("provisional", 1, "clock_anomaly")
    quiet = day_result(D, END, [], [NOON], RESCUE, [window])
    assert (quiet.status, quiet.puffs) == ("provisional", None)  # still no zero
    elsewhere = day_result(D, END, [NOON], [END], RESCUE, [(END, END + timedelta(days=1))])
    assert elsewhere.status == "confirmed"


def test_day_window_is_local() -> None:
    assert datetime(2026, 10, 10, 4, tzinfo=UTC) == START
    assert timedelta(hours=24) == END - START
    assert day_window(date(2026, 11, 1))[1] - day_window(date(2026, 11, 1))[0] == timedelta(
        hours=25
    )
    assert local_day(datetime(2026, 10, 11, 3, 59, tzinfo=UTC)) == D


def test_complete_through_needs_every_seq_up_to_last_seq() -> None:
    t1, t2 = NOON, NOON + timedelta(days=1)
    assert complete_through({1, 2, 3}, [(t1, 3)]) == t1
    assert complete_through({1, 3}, [(t1, 3)]) is None  # seq 2 is missing
    assert complete_through({1, 3}, [(t1, 1), (t2, 3)]) == t1  # the later sync isn't proven
    assert complete_through({1, 2, 3}, [(t1, 1), (t2, 3)]) == t2
    assert complete_through(set(), [(t1, 0)]) == t1  # a sync of nothing is proof of nothing
    assert complete_through({1, 2}, []) is None
    assert complete_through({1, 2, 3}, [(t1, 3), (t1, 3)]) == t1  # a repeated sync


def test_role_completeness_is_the_weakest_sensor() -> None:
    assert role_complete_through([NOON, NOON + timedelta(days=2)]) == NOON
    assert role_complete_through([NOON, None]) is None
    assert role_complete_through([]) is None


def test_confirmed_zero_is_a_real_zero() -> None:
    r = day_result(D, END, [], [], RESCUE)
    assert (r.status, r.puffs) == ("confirmed", 0)


def test_silence_is_not_zero() -> None:
    unknown = day_result(D, None, [], [], RESCUE)
    assert (unknown.status, unknown.puffs) == ("unknown", None)
    # a sync inside the day but nothing proven: provisional, and still no number
    inside = day_result(D, None, [], [NOON], RESCUE)
    assert (inside.status, inside.puffs) == ("provisional", None)
    # complete only through the middle of the day: not confirmed
    half = day_result(D, NOON, [], [NOON], CONTROLLER)
    assert half.status == "provisional"
    assert half.puffs is None
    assert half.doses_taken is None


def test_provisional_with_puffs_is_a_lower_bound() -> None:
    r = day_result(D, NOON, [NOON - timedelta(hours=1)], [NOON], CONTROLLER)
    assert (r.status, r.puffs, r.doses_taken, r.doses_scheduled) == ("provisional", 1, 0, 2)


def test_controller_doses_are_capped_and_extra_puffs_not_credited() -> None:
    puffs = [START + timedelta(hours=h) for h in range(1, 9)]  # 8 puffs = 4 doses of 2
    r = day_result(D, END, puffs, [END], CONTROLLER)
    assert (r.puffs, r.doses_taken, r.doses_scheduled) == (8, 2, 2)
    two = day_result(D, END, puffs[:2], [END], CONTROLLER)
    assert (two.doses_taken, two.doses_scheduled) == (1, 2)
    none = day_result(D, END, [], [END], CONTROLLER)
    assert (none.puffs, none.doses_taken) == (0, 0)


def test_complete_through_exactly_the_end_of_the_day_confirms_it() -> None:
    assert day_result(D, END, [], [], RESCUE).status == "confirmed"
    assert day_result(D, END - timedelta(seconds=1), [], [], RESCUE).status != "confirmed"


# ---- properties over generated worlds ------------------------------------------------------

BASE = datetime(2026, 10, 8, tzinfo=UTC)


@st.composite
def worlds(draw: st.DrawFn) -> dict[str, object]:
    minutes = draw(st.lists(st.integers(0, 6 * 24 * 60), max_size=25))
    puffs = sorted(BASE + timedelta(minutes=m) for m in minutes)
    sync_minutes = draw(st.lists(st.integers(0, 7 * 24 * 60), max_size=8))
    syncs = [(BASE + timedelta(minutes=m), 0) for m in sorted(sync_minutes)]
    syncs = [(at, bisect_right(puffs, at)) for at, _ in syncs]  # a sync tells the truth
    got_puff = draw(st.lists(st.booleans(), min_size=len(puffs), max_size=len(puffs)))
    got_sync = draw(st.lists(st.booleans(), min_size=len(syncs), max_size=len(syncs)))
    return {"puffs": puffs, "syncs": syncs, "got_puff": got_puff, "got_sync": got_sync}


def _results(
    puffs: list[datetime],
    syncs: list[tuple[datetime, int]],
    got_puff: list[bool],
    got_sync: list[bool],
    regimen: Regimen = CONTROLLER,
) -> dict[date, tuple[object, ...]]:
    seqs = [i + 1 for i, g in enumerate(got_puff) if g]
    times = [t for t, g in zip(puffs, got_puff, strict=True) if g]
    delivered = [s for s, g in zip(syncs, got_sync, strict=True) if g]
    ct = complete_through(seqs, delivered)
    out: dict[date, tuple[object, ...]] = {}
    day = local_day(BASE) - timedelta(days=1)
    for _ in range(12):
        r = day_result(day, ct, times, [s[0] for s in delivered], regimen)
        out[day] = (r.status, r.puffs, r.doses_taken, r.doses_scheduled)
        day += timedelta(days=1)
    return out


def _true_count(puffs: list[datetime], day: date) -> int:
    start, end = day_window(day)
    return sum(1 for t in puffs if start <= t < end)


PROP = settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.too_slow])


@PROP
@given(worlds())
def test_property_a_confirmed_days_have_exactly_the_true_count(w: dict[str, object]) -> None:
    puffs: list[datetime] = w["puffs"]  # type: ignore[assignment]
    res = _results(puffs, w["syncs"], w["got_puff"], w["got_sync"])  # type: ignore[arg-type]
    for day, (status, count, *_rest) in res.items():
        true = _true_count(puffs, day)
        if status == "confirmed":
            assert count == true
        elif isinstance(count, int):
            assert 0 < count <= true  # silence isn't zero, and never over-reported
        else:
            assert status in ("provisional", "unknown")


@PROP
@given(worlds(), st.randoms(use_true_random=False))
def test_property_b_order_and_repeated_syncs_change_nothing(
    w: dict[str, object], rnd: object
) -> None:
    puffs: list[datetime] = w["puffs"]  # type: ignore[assignment]
    syncs: list[tuple[datetime, int]] = w["syncs"]  # type: ignore[assignment]
    got_puff: list[bool] = w["got_puff"]  # type: ignore[assignment]
    got_sync: list[bool] = w["got_sync"]  # type: ignore[assignment]
    expected = _results(puffs, syncs, got_puff, got_sync)

    delivered_puffs = [
        (i + 1, t) for i, (t, g) in enumerate(zip(puffs, got_puff, strict=True)) if g
    ]
    delivered_syncs = [s for s, g in zip(syncs, got_sync, strict=True) if g]
    rnd.shuffle(delivered_puffs)  # type: ignore[attr-defined]
    delivered_syncs = delivered_syncs + delivered_syncs  # every sync sent twice
    rnd.shuffle(delivered_syncs)  # type: ignore[attr-defined]
    ct = complete_through([q for q, _ in delivered_puffs], delivered_syncs)
    day = local_day(BASE) - timedelta(days=1)
    for _ in range(12):
        r = day_result(
            day, ct, [t for _, t in delivered_puffs], [s[0] for s in delivered_syncs], CONTROLLER
        )
        assert (r.status, r.puffs, r.doses_taken, r.doses_scheduled) == expected[day]
        day += timedelta(days=1)


@PROP
@given(worlds(), st.lists(st.booleans(), min_size=40, max_size=40))
def test_property_c_more_true_records_never_change_a_confirmed_day(
    w: dict[str, object], extra: list[bool]
) -> None:
    puffs: list[datetime] = w["puffs"]  # type: ignore[assignment]
    syncs: list[tuple[datetime, int]] = w["syncs"]  # type: ignore[assignment]
    got_puff: list[bool] = w["got_puff"]  # type: ignore[assignment]
    got_sync: list[bool] = w["got_sync"]  # type: ignore[assignment]
    more_puff = [g or extra[i] for i, g in enumerate(got_puff)]
    more_sync = [g or extra[20 + i] for i, g in enumerate(got_sync)]
    before = _results(puffs, syncs, got_puff, got_sync)
    after = _results(puffs, syncs, more_puff, more_sync)
    for day, res in before.items():
        if res[0] == "confirmed":
            assert after[day] == res
