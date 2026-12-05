"""A DuckDB report of when data arrived (spec 11, slice 5).

Two questions, both about delay: how long after a puff did the record reach the pipeline, and how
long after a day ended did it become `confirmed`. Arrival times are the simulated gateway stamps
in the archive; confirmation times come from the replay, which applies one simulated arrival day
at a time, so those are only as fine as a day. The sensor's own clock is off by minutes, which is
small next to the delays reported here.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta

import duckdb
import psycopg

from late_sync import archive
from late_sync.completeness import local_day
from late_sync.config import NOT_MEDICAL, REPLAY_SCHEMA
from late_sync.records import Actuation, parse_record


@dataclass(frozen=True)
class DelayStats:
    n: int
    median: float
    p90: float
    p99: float
    longest: float
    share_over_a_day: float


def delay_stats(seconds: list[float]) -> DelayStats | None:
    """Quantiles of a list of delays, computed by DuckDB."""
    if not seconds:
        return None
    con = duckdb.connect()
    con.execute("CREATE TABLE d (s DOUBLE)")
    con.executemany("INSERT INTO d VALUES (?)", [(s,) for s in seconds])
    row = con.execute(
        "SELECT count(*), quantile_cont(s, 0.5), quantile_cont(s, 0.9), quantile_cont(s, 0.99),"
        " max(s), avg(CASE WHEN s > 86400 THEN 1.0 ELSE 0.0 END) FROM d"
    ).fetchone()
    if row is None:
        raise RuntimeError("quantiles returned no row")
    return DelayStats(int(row[0]), row[1], row[2], row[3], row[4], row[5])


def arrival_delays(
    records: list[archive.ArchivedRecord], stored: dict[tuple[str, int], datetime]
) -> list[float]:
    """Seconds from each stored puff's (raw) sensor time to the first time it arrived."""
    first: dict[tuple[str, int], datetime] = {}
    for r in records:
        if r.received_at is None:
            continue
        try:
            rec = parse_record(r.value)
        except ValueError:
            continue
        if isinstance(rec, Actuation):
            key = (rec.sensor_id, rec.seq)
            if key in stored and (key not in first or r.received_at < first[key]):
                first[key] = r.received_at
    return [(at - stored[k]).total_seconds() for k, at in first.items()]


def confirm_lags(conn: psycopg.Connection) -> tuple[list[int], int, int]:
    """From the replay's history: whole simulated days from a day's end to the arrival day on
    which it first became confirmed (1 = the day after), how many of those were provisional
    first, and how many days ended the run provisional and never confirmed."""
    rows = conn.execute(
        f"SELECT patient_id, role, day, min(as_of), bool_or(previous_status = 'provisional')"  # noqa: S608
        f" FROM {REPLAY_SCHEMA}.adherence_history WHERE status = 'confirmed' AND as_of IS NOT NULL"
        " GROUP BY patient_id, role, day"
    ).fetchall()
    lags: list[int] = []
    provisional_first = 0
    for _, _, day, as_of, was_provisional in rows:
        arrival_day = local_day(as_of - timedelta(seconds=1))  # as_of is the end of that day
        lags.append((arrival_day - day).days)
        provisional_first += bool(was_provisional)
    never = conn.execute(
        f"SELECT count(*) FROM {REPLAY_SCHEMA}.adherence_days WHERE status <> 'confirmed'"  # noqa: S608
    ).fetchone()
    return lags, provisional_first, int(never[0]) if never else 0


def _words(seconds: float) -> str:
    hours = seconds / 3600
    return f"{hours:.0f} hours" if hours < 48 else f"{hours / 24:.0f} days"


def format_arrival(s: DelayStats | None) -> str:
    if s is None:
        return "Puff to arrival: no archived puffs."
    return (
        f"Puff to arrival ({s.n} puffs): half arrived within about {_words(s.median)}, nine in "
        f"ten within about {_words(s.p90)}, 99 in 100 within about {_words(s.p99)}; the longest "
        f"took about {_words(s.longest)}. About {s.share_over_a_day:.0%} arrived more than a day "
        "after the puff."
    )


def format_confirm(lags: list[int], provisional_first: int, never: int) -> str:
    if not lags:
        return "Day's end to confirmed: nothing in the replay history (run `late-sync replay`)."
    bands = [("the next day", 1, 1), ("2 to 3 days", 2, 3), ("4 to 7 days", 4, 7)]
    lines = [
        f"Day's end to confirmed ({len(lags)} days, counted in simulated arrival days, so no "
        "finer than a day):"
    ]
    for label, lo, hi in bands:
        lines.append(f"  {label}: {sum(lo <= x <= hi for x in lags)}")
    lines.append(f"  more than 7 days: {sum(x > 7 for x in lags)}")
    lines.append(
        f"{provisional_first} of those days showed as provisional first; {never} days were "
        "still not confirmed when the run ended."
    )
    return "\n".join(lines)


def build(conn: psycopg.Connection) -> str:
    stored = {
        (r[0], r[1]): r[2]
        for r in conn.execute("SELECT sensor_id, seq, sensor_time FROM actuations").fetchall()
    }
    part1 = format_arrival(delay_stats(arrival_delays(archive.read_unique(), stored)))
    exists = conn.execute(
        "SELECT 1 FROM information_schema.tables WHERE table_schema = %s"
        " AND table_name = 'adherence_history'",
        (REPLAY_SCHEMA,),
    ).fetchone()
    part2 = (
        format_confirm(*confirm_lags(conn))
        if exists
        else "Day's end to confirmed: run `late-sync replay` first."
    )
    return f"{part1}\n{part2}\n{NOT_MEDICAL}"


__all__ = ["DelayStats", "build", "delay_stats"]
