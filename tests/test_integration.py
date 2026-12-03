"""Needs `docker compose up -d --wait` and `late-sync init`. Run with `pytest -m integration`."""

import pytest

from late_sync import db, enrol, ingest, kafka
from late_sync.simulate import records_for

pytestmark = pytest.mark.integration


def _expected(seed: int) -> int:
    return sum(len(records_for(s, seed)) for s in enrol.sensors())


def test_stored_once_however_often_sent() -> None:
    kafka.create_topics()
    with db.connect() as conn:
        db.apply_schema(conn)
        db.load_sensors(conn, enrol.sensors())
        conn.execute("TRUNCATE actuations")
        conn.commit()

        sent = kafka.produce(r for s in enrol.sensors() for r in records_for(s, 1))
        assert sent == _expected(1)
        ingest.run(conn, until_idle=True)
        assert db.count_actuations(conn) == sent

        # Invariant 1: the same puffs sent again are stored once.
        kafka.produce(r for s in enrol.sensors() for r in records_for(s, 1))
        ingest.run(conn, until_idle=True)
        assert db.count_actuations(conn) == sent
