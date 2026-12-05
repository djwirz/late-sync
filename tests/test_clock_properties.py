"""Generated worlds with a drifting, sometimes resetting sensor clock: the day rules must hold."""

from bisect import bisect_left, bisect_right
from datetime import UTC, date, datetime, timedelta

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from late_sync.clocks import SyncPoint, place, suspect_windows
from late_sync.completeness import (
    Regimen,
    complete_through,
    day_result,
    day_window,
    local_day,
)
from late_sync.config import MARGIN_MINUTES
from late_sync.simulate import Clock

BASE = datetime(2026, 10, 8, 4, tzinfo=UTC)
ORIGIN = BASE - timedelta(days=1)  # when the sensor was enrolled
RESCUE = Regimen("rescue", puffs_per_dose=1, doses_per_day=None)
MARGIN = timedelta(minutes=MARGIN_MINUTES)
DAYS = [local_day(BASE) + timedelta(days=k) for k in range(-1, 11)]


@st.composite
def worlds(draw: st.DrawFn) -> dict[str, object]:
    anywhere = st.integers(0, 6 * 24 * 60).map(lambda m: BASE + timedelta(minutes=m))
    # many puffs right around local midnight, where the day they belong to is least certain
    near_midnight = st.builds(
        lambda k, m: day_window(local_day(BASE) + timedelta(days=k))[0] + timedelta(minutes=m),
        st.integers(1, 6),
        st.integers(-20, 20),
    )
    puffs = sorted(draw(st.lists(st.one_of(anywhere, near_midnight), max_size=25)))
    rates = tuple(draw(st.lists(st.floats(-130, 130), min_size=3, max_size=3)))
    resets: tuple[tuple[datetime, float], ...] = ()
    if draw(st.booleans()):
        at = BASE + timedelta(minutes=draw(st.integers(0, 6 * 24 * 60)))
        jump = draw(st.floats(3600, 3 * 86400)) * draw(st.sampled_from((-1, 1)))
        resets = ((at, jump),)
    clock = Clock(ORIGIN, draw(st.floats(-120, 120)), rates, resets)
    sync_times = sorted(
        BASE + timedelta(minutes=m) for m in draw(st.lists(st.integers(0, 8 * 24 * 60), max_size=8))
    )
    got_sync = draw(st.lists(st.booleans(), min_size=len(sync_times), max_size=len(sync_times)))
    got_puff = draw(st.lists(st.booleans(), min_size=len(puffs), max_size=len(puffs)))
    return {
        "puffs": puffs,
        "clock": clock,
        "syncs": [t for t, g in zip(sync_times, got_sync, strict=True) if g],
        "all_syncs": sync_times,
        "got_puff": got_puff,
    }


def _days(w: dict[str, object]) -> dict[date, tuple[str, int | None, str | None]]:
    puffs: list[datetime] = w["puffs"]  # type: ignore[assignment]
    clock: Clock = w["clock"]  # type: ignore[assignment]
    got: list[bool] = w["got_puff"]  # type: ignore[assignment]
    points = [
        SyncPoint(p, clock.sensor_time(p), bisect_right(puffs, p))
        for p in w["syncs"]  # type: ignore[attr-defined]
    ]
    seqs = [i + 1 for i, g in enumerate(got) if g]
    placed = []
    for i, g in enumerate(got):
        if g:
            at = place(i + 1, clock.sensor_time(puffs[i]), points, ORIGIN)
            if at is not None:
                placed.append(at)
    ct = complete_through(seqs, [(p.phone, p.last_seq) for p in points])
    windows = suspect_windows(points, ORIGIN)
    out: dict[date, tuple[str, int | None, str | None]] = {}
    for day in DAYS:
        r = day_result(day, ct, placed, [p.phone for p in points], RESCUE, windows)
        out[day] = (r.status, r.puffs, r.reason)
    return out


def _true_between(puffs: list[datetime], a: datetime, b: datetime) -> int:
    return bisect_left(puffs, b) - bisect_left(puffs, a)


PROP = settings(max_examples=400, deadline=None, suppress_health_check=[HealthCheck.too_slow])


@PROP
@given(worlds())
def test_confirmed_counts_are_within_the_midnight_margin_of_the_truth(
    w: dict[str, object],
) -> None:
    puffs: list[datetime] = w["puffs"]  # type: ignore[assignment]
    for day, (status, n, _reason) in _days(w).items():
        start, end = day_window(day)
        lo = _true_between(puffs, start + MARGIN, end - MARGIN)
        hi = _true_between(puffs, start - MARGIN, end + MARGIN)
        if status == "confirmed":
            assert lo <= (n or 0) <= hi, (day, n, lo, hi)
        elif n is not None:
            assert 0 < n <= hi  # at least n, never more than could be there


@PROP
@given(worlds())
def test_a_day_touching_a_clock_jump_is_never_confirmed(w: dict[str, object]) -> None:
    puffs: list[datetime] = w["puffs"]  # type: ignore[assignment]
    clock: Clock = w["clock"]  # type: ignore[assignment]
    got: list[bool] = w["got_puff"]  # type: ignore[assignment]
    points = [
        SyncPoint(p, clock.sensor_time(p), bisect_right(puffs, p))
        for p in w["syncs"]  # type: ignore[attr-defined]
    ]
    windows = suspect_windows(points, ORIGIN)
    results = _days(w)
    for day, (status, _n, _r) in results.items():
        start, end = day_window(day)
        if status == "confirmed":
            assert not any(a < end and b > start for a, b in windows), day
    assert len(got) == len(puffs)
