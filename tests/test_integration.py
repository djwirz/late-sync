"""Needs `docker compose up -d --wait` and `late-sync init`. Run with `pytest -m integration`."""

import itertools
import json
import os
import random
import subprocess
import sys
import time
from collections import Counter
from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from confluent_kafka import Consumer

from late_sync import (
    archive,
    checker,
    db,
    enrol,
    fhir_io,
    ingest,
    kafka,
    metrics,
    replay,
    report,
    simulate,
    work,
)
from late_sync.config import REJECTED_TOPIC, fhir_base, kafka_bootstrap
from late_sync.records import Actuation, Sync
from late_sync.simulate import Run, Settings

pytestmark = pytest.mark.integration


@pytest.fixture
def stack() -> None:
    kafka.recreate_topics()
    with db.connect() as conn:
        db.apply_schema(conn)
        db.load_sensors(conn, enrol.sensors())
        db.reset(conn)


def _send(run: Run) -> None:
    kafka.produce_at((d.key, d.value, d.arrival) for d in run.deliveries)


def _check(run: Run, tmp_path: Path, rebuild: db.Rebuild | None = None) -> list[checker.Result]:
    simulate.save_truth(run, tmp_path)
    from late_sync import truth  # the test plays the checker's role

    puffs, meta = truth.read(tmp_path)
    with db.connect() as conn:
        return checker.check(
            puffs,
            meta,
            db.stored_actuations(conn),
            db.rejection_counts(conn),
            days=[checker.StoredDay(*d) for d in db.stored_days(conn)],
            sensors=db.sensor_roles(conn),
            replaced_confirmed=db.replaced_confirmed_count(conn),
            rebuild=rebuild,
        )


def _dead_letters() -> Counter[str]:
    c = Consumer(
        {
            "bootstrap.servers": kafka_bootstrap(),
            "group.id": f"test-{time.time_ns()}",
            "auto.offset.reset": "earliest",
        }
    )
    c.subscribe([REJECTED_TOPIC])
    reasons: Counter[str] = Counter()
    idle = 0
    while idle < 3:
        m = c.poll(1.0)
        if m is None or m.error():
            idle += 1
            continue
        idle = 0
        reasons[json.loads(m.value() or b"{}")["reason"]] += 1
    c.close()
    return reasons


def test_faulty_run_passes_the_checker_and_dead_letters_arrive(stack: None, tmp_path: Path) -> None:
    run = simulate.plan_run(1, enrol.sensors())
    _send(run)
    with db.connect() as conn:
        stats = ingest.run(conn, until_idle=True)
        work.run(conn)
    results = _check(run, tmp_path)
    assert not checker.failed(results), checker.format_report(results)
    assert {r.invariant: r.ok for r in results}["3"] is True  # really checked, not skipped
    assert {r.invariant: r.ok for r in results}["4"] is True
    assert dict(stats.rejected) == run.injected
    assert _dead_letters() == Counter(run.injected)

    # The clock work was really exercised, not just allowed for.
    assert run.clock_resets  # some sensor clocks jumped
    with db.connect() as conn:
        held = conn.execute(
            "SELECT count(*) FROM adherence_days WHERE reason = 'clock_anomaly'"
        ).fetchone()
        assert held is not None
        assert held[0] > 0  # and the days they touch were held back, not confirmed
        fall_back = conn.execute(
            "SELECT count(*), coalesce(sum(puffs), 0) FROM adherence_days"
            " WHERE day = '2026-11-01' AND status = 'confirmed' AND role = 'rescue'"
        ).fetchone()
        assert fall_back is not None
        assert fall_back[0] > 0  # the 25-hour day was confirmed for some patients
        assert fall_back[1] >= 2  # with puffs from both passes through the repeated hour

    # The checker has teeth: a confirmed day made wrong, or an unproven zero, is caught.
    with db.connect() as conn:
        key = conn.execute(
            "SELECT patient_id, role, day FROM adherence_days WHERE status = 'confirmed' LIMIT 1"
        ).fetchone()
        assert key is not None
        conn.execute(
            "UPDATE adherence_days SET puffs = puffs + 1"
            " WHERE (patient_id, role, day) = (%s, %s, %s)",
            key,
        )
        conn.commit()
        assert any(r.invariant == "3" and r.ok is False for r in _check(run, tmp_path))
        conn.execute(
            "UPDATE adherence_days SET puffs = puffs - 1"
            " WHERE (patient_id, role, day) = (%s, %s, %s)",
            key,
        )
        conn.execute(
            "UPDATE adherence_days SET puffs = 0 WHERE (patient_id, role, day) = "
            "(SELECT patient_id, role, day FROM adherence_days"
            " WHERE status = 'provisional' LIMIT 1)"
        )
        conn.commit()
        assert any(r.invariant == "4" and r.ok is False for r in _check(run, tmp_path))


def test_the_same_records_sent_again_change_nothing(stack: None) -> None:
    run = simulate.plan_run(1, enrol.sensors(), Settings.clean())
    _send(run)
    with db.connect() as conn:
        ingest.run(conn, until_idle=True)
        work.run(conn)
        first = sorted(db.stored_actuations(conn))
        assert len(first) == len(run.truth)
        _send(run)  # invariant 1: the same puffs again are stored once
        ingest.run(conn, until_idle=True)
        assert sorted(db.stored_actuations(conn)) == first
        dirty = conn.execute("SELECT count(*) FROM dirty_days").fetchone()
        assert dirty == (0,)  # nothing new, so nothing marked dirty


def test_killed_mid_run_the_ingester_still_ends_right(stack: None, tmp_path: Path) -> None:
    run = simulate.plan_run(1, enrol.sensors())
    _send(run)
    expected = sum(t.delivered for t in run.truth)
    env = os.environ | {"LATE_SYNC_BATCH": "25"}
    proc = subprocess.Popen(
        [sys.executable, "-m", "late_sync.cli", "ingest", "--until-idle"], env=env
    )
    killed_at = 0
    with db.connect() as conn:
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            n = db.count_actuations(conn)
            if n > 0:
                killed_at = n
                proc.kill()
                break
            time.sleep(0.02)
        proc.wait()
        assert 0 < killed_at < expected, f"killed too late to prove anything ({killed_at})"
        ingest.run(conn, until_idle=True)
        work.run(conn)
    results = _check(run, tmp_path)
    assert not checker.failed(results), checker.format_report(results)


def _days(conn: object) -> list[tuple[object, ...]]:
    rows = conn.execute(  # type: ignore[attr-defined]
        "SELECT patient_id, role, day, status, puffs, doses_taken, doses_scheduled"
        " FROM adherence_days ORDER BY patient_id, role, day"
    ).fetchall()
    return [tuple(r) for r in rows]


def test_any_order_and_repeats_give_the_same_tables(stack: None) -> None:
    run = simulate.plan_run(1, enrol.sensors(), replace(Settings(), conflicting=0))
    with db.connect() as conn:
        _send(run)
        ingest.run(conn, until_idle=True)
        work.run(conn)
        in_order = _days(conn)
        assert in_order

    kafka.recreate_topics()
    with db.connect() as conn:
        db.reset(conn)
    rng = random.Random(5)  # noqa: S311
    shuffled = list(run.deliveries) + rng.sample(run.deliveries, len(run.deliveries) // 3)
    rng.shuffle(shuffled)
    kafka.produce((d.key, d.value) for d in shuffled)
    with db.connect() as conn:
        ingest.run(conn, until_idle=True)
        work.run(conn)
        assert _days(conn) == in_order


def test_a_late_sync_takes_a_day_from_provisional_to_confirmed_and_history_says_so(
    stack: None,
) -> None:
    sensor = next(s for s in enrol.sensors() if s.role == "rescue")
    sid = sensor.sensor_id
    puff = datetime(2026, 10, 10, 15, tzinfo=UTC)  # 11:00 in New York
    noon = datetime(2026, 10, 10, 16, tzinfo=UTC)
    next_day = datetime(2026, 10, 11, 16, tzinfo=UTC)

    def sync(n: int, at: datetime, last_seq: int) -> Sync:
        return Sync(
            sensor_id=sid, sync_id=f"{sid}-{n}", last_seq=last_seq,
            sensor_time_at_sync=at, phone_time=at,
        )  # fmt: skip

    first: list[Actuation | Sync] = [
        Actuation(sensor_id=sid, seq=1, sensor_time=puff),
        sync(1, noon, 1),
    ]
    kafka.produce((sid, r.to_json()) for r in first)
    with db.connect() as conn:
        ingest.run(conn, until_idle=True)
        work.run(conn)
        row = conn.execute(
            "SELECT status, puffs FROM adherence_days WHERE patient_id = %s AND role = 'rescue'"
            " AND day = '2026-10-10'", (sensor.patient_id,),
        ).fetchone()  # fmt: skip
        # the sync proves the sensor through noon only, and the whole range back to the start
        assert row == ("provisional", 1)

    kafka.produce([(sid, sync(2, next_day, 1).to_json())])
    with db.connect() as conn:
        ingest.run(conn, until_idle=True)
        stats = work.run(conn)
        row = conn.execute(
            "SELECT status, puffs FROM adherence_days WHERE patient_id = %s AND role = 'rescue'"
            " AND day = '2026-10-10'", (sensor.patient_id,),
        ).fetchone()  # fmt: skip
        assert row == ("confirmed", 1)
        hist = conn.execute(
            "SELECT previous_status, status, replaced_confirmed FROM adherence_history"
            " WHERE patient_id = %s AND role = 'rescue' AND day = '2026-10-10' ORDER BY id",
            (sensor.patient_id,),
        ).fetchall()  # fmt: skip
        assert hist == [(None, "provisional", False), ("provisional", "confirmed", False)]
        assert stats.replaced_confirmed == 0
        # a confirmed zero before the first puff: the days since the period start are proven too
        zero = conn.execute(
            "SELECT status, puffs FROM adherence_days WHERE patient_id = %s AND role = 'rescue'"
            " AND day = '2026-10-09'", (sensor.patient_id,),
        ).fetchone()  # fmt: skip
        assert zero == ("confirmed", 0)


def test_the_archive_rebuilds_the_same_tables_and_the_check_can_fail(
    stack: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LATE_SYNC_ARCHIVE", str(tmp_path / "archive"))
    run = simulate.plan_run(1, enrol.sensors())
    _send(run)
    with db.connect() as conn:
        ingest.run(conn, until_idle=True)
        work.run(conn)
    archive.run(until_idle=True)

    # Every record sent is archived, as received, duplicates and bad records included.
    on_disk, unique = archive.count_files_rows()
    assert (on_disk, unique) == (len(run.deliveries), len(run.deliveries))
    assert all(r.received_at is not None for r in archive.read_unique())

    # Stepped by arrival day, the replay gives the same tables and never changes a confirmed day.
    replay.rebuild()
    with db.connect() as conn:
        rebuilt = replay.compare(conn)
        assert rebuilt.days > 0
        assert rebuilt.ok, rebuilt
        assert "Puff to arrival" in report.build(conn)
        assert "the next day" in report.build(conn)  # the replay history gave real lags
    results = _check(run, tmp_path, rebuilt)
    assert {r.invariant: r.ok for r in results}["5"] is True
    assert not checker.failed(results)

    # One pass gives the same tables as a day at a time. A second pass over Kafka from fresh
    # offsets repeats records in the files; reading deduplicates, so the tables stay the same.
    replay.rebuild(stepped=False)
    with db.connect() as conn:
        assert replay.compare(conn).ok
    monkeypatch.setenv("LATE_SYNC_BATCH", "333")  # cut differently, so the files don't coincide
    archive.run(until_idle=True, group=f"test-{time.time_ns()}")
    on_disk, unique = archive.count_files_rows()
    assert unique == len(run.deliveries)
    assert on_disk > unique  # some records are in the archive twice
    replay.rebuild(stepped=False)
    with db.connect() as conn:
        assert replay.compare(conn).ok

    # The comparison has teeth: an archive missing a record, or a live day made wrong, is caught.
    short = tmp_path / "short"
    archive.write_batch(archive.read_unique()[1:], short)
    monkeypatch.setenv("LATE_SYNC_ARCHIVE", str(short))
    replay.rebuild(stepped=False)
    with db.connect() as conn:
        broken = replay.compare(conn)
        assert not broken.ok
        assert checker.check_rebuild(broken).ok is False
    monkeypatch.setenv("LATE_SYNC_ARCHIVE", str(tmp_path / "archive"))
    replay.rebuild(stepped=False)
    with db.connect() as conn:
        conn.execute(
            "UPDATE adherence_days SET puffs = puffs + 1 WHERE (patient_id, role, day) ="
            " (SELECT patient_id, role, day FROM adherence_days WHERE status = 'confirmed' LIMIT 1)"
        )
        conn.commit()
        assert not replay.compare(conn).ok


def test_a_replay_in_any_order_gives_the_same_tables(
    stack: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Without conflicting puffs, which of two claims on one (sensor_id, seq) is kept would depend
    # on the order; everything else must not.
    monkeypatch.setenv("LATE_SYNC_ARCHIVE", str(tmp_path / "archive"))
    run = simulate.plan_run(2, enrol.sensors(), replace(Settings(), conflicting=0))
    _send(run)
    with db.connect() as conn:
        ingest.run(conn, until_idle=True)
        work.run(conn)
    archive.run(until_idle=True)
    for seed in (7, 8):
        replay.rebuild(shuffle_seed=seed)
        with db.connect() as conn:
            assert replay.compare(conn).ok


def test_the_fhir_output_loads_beside_the_cohort_with_its_ids_and_statuses(
    stack: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Needs `docker compose --profile fhir up -d` too."""
    import httpx
    import synthetic_cohort

    from late_sync import fhir

    fhir_io.wait_ready(timeout=300)
    monkeypatch.setenv("LATE_SYNC_FHIR_DIR", str(tmp_path / "fhir"))
    run = simulate.plan_run(1, enrol.sensors())
    _send(run)
    with db.connect() as conn:
        ingest.run(conn, until_idle=True)
        work.run(conn)
        _, expected = fhir_io.export(conn)
    assert expected["final"] > 0
    assert expected["registered"] > 0  # unknown days are exported, not left out
    assert sum(expected.values()) == 40 * 91

    fhir_io.load_cohort()
    fhir_io.load_adherence()
    base = fhir_base()
    assert fhir_io.check(expected) == []

    # The cohort's own patient ids survived loading (spec 12 Q5), and a patient's Observations
    # are there with their statuses.
    patient = synthetic_cohort.inhalers()[0]["patient_id"]
    assert httpx.get(f"{base}/Patient/{patient}").status_code == 200
    found = httpx.get(
        f"{base}/Observation",
        params={"subject": f"Patient/{patient}", "code": f"{fhir.CODE_SYSTEM}|", "_count": "500"},
    ).json()
    assert found["total"] == 2 * 91
    assert {e["resource"]["status"] for e in found["entry"]} <= {
        "final",
        "preliminary",
        "registered",
    }

    # Loading again changes nothing: ids come from patient, role and day.
    fhir_io.load_adherence()
    assert fhir_io.check(expected) == []

    # The check has teeth: a zero on a preliminary Observation, or a wrong count, is caught.
    entry = found["entry"][0]["resource"]
    bad = {**entry, "status": "preliminary", "valueQuantity": fhir._quantity(0)}
    bad.pop("dataAbsentReason", None)
    assert httpx.put(f"{base}/Observation/{bad['id']}", json=bad).status_code < 300
    problems = fhir_io.check(expected)
    assert any("zero" in p for p in problems)
    assert fhir_io.check(expected + Counter({"final": 1})) != []


def test_the_exporter_reports_what_the_tables_and_kafka_hold(
    stack: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import httpx

    from late_sync import story

    monkeypatch.setenv("LATE_SYNC_ARCHIVE", str(tmp_path / "archive"))
    run = simulate.plan_run(1, enrol.sensors())
    _send(run)
    collector = metrics.start(port=19108, addr="127.0.0.1")
    try:
        with db.connect() as conn:
            ingest.run(conn, until_idle=True)
            work.run(conn)
        archive.run(until_idle=True)
        text = httpx.get("http://127.0.0.1:19108/metrics").text
        with db.connect() as conn:
            stored = db.count_actuations(conn)
            replay.rebuild()  # fills the replay history the story reads
            told = story.tell(conn)
    finally:
        collector.close()

    def value(name: str) -> float:
        line = next(x for x in text.splitlines() if x.startswith(name))
        return float(line.rsplit(" ", 1)[1])

    assert value("late_sync_puffs_stored") == stored
    assert value('late_sync_consumer_lag{group="late-sync-ingester"}') == 0
    assert value('late_sync_consumer_lag{group="late-sync-archiver"}') == 0
    assert value("late_sync_confirmed_days_replaced") == 0
    assert value("late_sync_dirty_days") == 0
    assert value("late_sync_puffs_stored") + value("late_sync_syncs_stored") + sum(
        float(x.rsplit(" ", 1)[1])
        for x in text.splitlines()
        if x.startswith("late_sync_rejections{")
    ) + value("late_sync_repeats_absorbed") == len(run.deliveries)  # every record accounted for

    # The story finds a day that went from unknown, to provisional, to confirmed.
    assert "unknown" in told
    assert "provisional" in told
    assert "confirmed" in told


def test_an_as_of_export_shows_days_arrive_and_never_takes_a_confirmed_day_back(
    stack: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ADR 0014: states and last syncs as the replay knew them at each day's end."""
    from late_sync.completeness import day_window

    monkeypatch.setenv("LATE_SYNC_ARCHIVE", str(tmp_path / "archive"))
    run = simulate.plan_run(1, enrol.sensors())
    _send(run)
    with db.connect() as conn:
        conn.execute("DROP SCHEMA IF EXISTS replay CASCADE")  # a replay left by another test
        conn.commit()
        ingest.run(conn, until_idle=True)
        work.run(conn)
        with pytest.raises(fhir_io.ReplayMissing):  # no replay yet: say so, do not guess
            fhir_io.build(conn, day_window(date(2026, 9, 15))[1])
    archive.run(until_idle=True)
    replay.rebuild()

    def states(
        conn: object, as_of: datetime | None
    ) -> tuple[dict[str, tuple[str, object]], dict[str, str | None]]:
        bundles, _ = fhir_io.build(conn, as_of)  # type: ignore[arg-type]
        obs: dict[str, tuple[str, object]] = {}
        sync: dict[str, str | None] = {}
        for b in bundles.values():
            for e in b["entry"]:
                r = e["resource"]
                if r["resourceType"] == "Observation":
                    obs[r["id"]] = (r["status"], r.get("valueQuantity"))
                else:
                    ext = r.get("extension")
                    sync[r["id"]] = ext[0]["valueDateTime"] if ext else None
        return obs, sync

    times = [day_window(date(2026, m, d))[1] for m, d in [(8, 15), (9, 1), (9, 15), (10, 10)]]
    with db.connect() as conn:
        before = states(conn, day_window(date(2026, 8, 1))[1])
        assert {s for s, _ in before[0].values()} == {"registered"}  # nothing had arrived
        assert set(before[1].values()) == {None}
        live = states(conn, None)
        late = states(conn, day_window(date(2027, 3, 1))[1])  # after the last arrival
        seen = [states(conn, t) for t in times] + [late]
    # Last syncs only move forward, and a confirmed day stays confirmed with the same count.
    for earlier, later in itertools.pairwise(seen):
        for dev, at in earlier[1].items():
            after = later[1][dev]
            assert at is None or (after is not None and after >= at)
        for oid, (status, value) in earlier[0].items():
            if status == "final":
                assert later[0][oid] == ("final", value)
    # Days really did arrive between the exports.
    finals = [sum(s == "final" for s, _ in o.values()) for o, _ in seen]
    assert finals == sorted(finals)
    assert finals[0] < finals[-1]
    # At the end of the run the as-of export agrees with the live one.
    assert late[0] == live[0]
