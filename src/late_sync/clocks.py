"""Putting puffs on the right day when the sensor's clock drifts (spec 5.4). Pure.

The phone's clock is taken as true (an invented simplification: phones take network time). Each
sync pairs the phone's time P with the sensor's time S, so `P - S` is the sensor's offset then.
A puff with counter value q lies between the two delivered syncs whose `last_seq` surround it
(a puff newer than every delivered sync is not placed until a later sync arrives):
that bracket (P_prev, P_next] needs no trust in any clock. Inside it the offset is interpolated
linearly between the two syncs, and the result is clamped into the bracket. Raw sensor time is
never changed; corrected time is derived each time.

If the offset jumps more than drift can explain (a clock reset), the interval is *suspect*: puffs
in it are not placed on any day, and days that overlap it cannot be confirmed. The sensor's clock
is assumed to have been set, to within ENROL_SLACK_SECONDS, when it was enrolled, so the stretch
before its first sync is checked the same way.
"""

from bisect import bisect_left
from dataclasses import dataclass
from datetime import datetime, timedelta
from itertools import pairwise

from late_sync.config import ENROL_SLACK_SECONDS, MAX_DRIFT_PPM, RESET_SLACK_SECONDS

Window = tuple[datetime, datetime]


@dataclass(frozen=True)
class SyncPoint:
    phone: datetime
    sensor: datetime
    last_seq: int

    @property
    def offset(self) -> timedelta:
        return self.phone - self.sensor


def _order(points: list[SyncPoint]) -> list[SyncPoint]:
    return sorted(set(points), key=lambda p: (p.last_seq, p.phone))


def is_suspect(a: SyncPoint, b: SyncPoint) -> bool:
    """Did the sensor's clock do something drift cannot explain between these two syncs?"""
    elapsed = (b.phone - a.phone).total_seconds()
    jump = abs((b.offset - a.offset).total_seconds())
    return (
        b.sensor < a.sensor or jump > MAX_DRIFT_PPM * 1e-6 * max(elapsed, 0) + RESET_SLACK_SECONDS
    )


def _first_suspect(first: SyncPoint, origin: datetime) -> bool:
    elapsed = (first.phone - origin).total_seconds()
    return abs(first.offset.total_seconds()) > ENROL_SLACK_SECONDS + MAX_DRIFT_PPM * 1e-6 * max(
        elapsed, 0
    )


def suspect_windows(points: list[SyncPoint], origin: datetime) -> list[Window]:
    """Phone-time windows that hold puffs and a clock jump. Days overlapping them can't be
    confirmed."""
    pts = _order(points)
    windows = [
        (a.phone, b.phone) for a, b in pairwise(pts) if b.last_seq > a.last_seq and is_suspect(a, b)
    ]
    if pts and pts[0].last_seq > 0 and _first_suspect(pts[0], origin):
        windows.append((origin, pts[0].phone))
    return windows


def place(
    seq: int, sensor_time: datetime, points: list[SyncPoint], origin: datetime
) -> datetime | None:
    """The puff's time on the phone's clock, or None when its interval is suspect or no sync
    has been seen at all."""
    pts = _order(points)
    if not pts:
        return None
    lasts = [p.last_seq for p in pts]
    i = bisect_left(lasts, seq)  # first sync that covers this puff
    if i == len(pts):  # newer than every sync: nothing later checks its clock, so don't place it
        return None
    nxt = pts[i]
    if i == 0:  # before the first sync: hold its offset, it can't be after that sync
        if _first_suspect(nxt, origin):
            return None
        return min(sensor_time + nxt.offset, nxt.phone)
    prev = pts[i - 1]  # the last sync that did not yet cover it
    if is_suspect(prev, nxt):
        return None
    span = (nxt.sensor - prev.sensor).total_seconds()
    frac = 0.0 if span <= 0 else min(max((sensor_time - prev.sensor).total_seconds() / span, 0), 1)
    offset = prev.offset + (nxt.offset - prev.offset) * frac
    return min(max(sensor_time + offset, prev.phone), nxt.phone)
