import pytest
from pydantic import ValidationError

from late_sync.records import Actuation

GOOD = (
    b'{"schema_version":1,"type":"actuation","sensor_id":"s1","seq":1,'
    b'"sensor_time":"2026-11-01T12:00:00Z"}'
)


def test_round_trip() -> None:
    rec = Actuation.from_json(GOOD)
    assert Actuation.from_json(rec.to_json()) == rec


@pytest.mark.parametrize(
    "bad",
    [
        GOOD.replace(b'"seq":1', b'"seq":0'),
        GOOD.replace(b"2026-11-01T12:00:00Z", b"2026-11-01T12:00:00"),  # no time zone
        GOOD.replace(b'"schema_version":1', b'"schema_version":2'),
        GOOD.replace(b'"sensor_id":"s1"', b'"sensor_id":""'),
        GOOD[:-1] + b',"extra":1}',
    ],
)
def test_rejects_bad_records(bad: bytes) -> None:
    with pytest.raises(ValidationError):
        Actuation.from_json(bad)
