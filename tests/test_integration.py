"""Needs `docker compose up -d --wait` and `late-sync init`. Run with `pytest -m integration`."""

import json
import os
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

import pytest
from confluent_kafka import Consumer

from late_sync import checker, db, enrol, ingest, kafka, simulate
from late_sync.config import REJECTED_TOPIC, kafka_bootstrap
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
    kafka.produce((d.key, d.value) for d in run.deliveries)


def _check(run: Run, tmp_path: Path) -> list[checker.Result]:
    simulate.save_truth(run, tmp_path)
    from late_sync import truth  # the test plays the checker's role

    puffs, meta = truth.read(tmp_path)
    with db.connect() as conn:
        return checker.check(puffs, meta, db.stored_actuations(conn), db.rejection_counts(conn))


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
    results = _check(run, tmp_path)
    assert not checker.failed(results), checker.format_report(results)
    assert dict(stats.rejected) == run.injected
    assert _dead_letters() == Counter(run.injected)


def test_the_same_records_sent_again_change_nothing(stack: None) -> None:
    run = simulate.plan_run(1, enrol.sensors(), Settings.clean())
    _send(run)
    with db.connect() as conn:
        ingest.run(conn, until_idle=True)
        first = sorted(db.stored_actuations(conn))
        assert len(first) == len(run.truth)
        _send(run)  # invariant 1: the same puffs again are stored once
        ingest.run(conn, until_idle=True)
        assert sorted(db.stored_actuations(conn)) == first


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
    results = _check(run, tmp_path)
    assert not checker.failed(results), checker.format_report(results)
