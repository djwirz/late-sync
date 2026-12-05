"""The archiver: every record from `sensor.records`, as received, to Parquet (ADR 0005, 0010).

It is its own consumer group, so a mistake in ingestion cannot touch it, and it parses nothing:
the raw bytes are kept, malformed records included. A batch is written to a temporary file and
renamed, then the offsets are committed, in that order. A crash in between writes the batch
again, so the archive can hold a record twice; readers deduplicate on (partition, offset).
"""

import os
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq
from confluent_kafka import KafkaError, Message

from late_sync import kafka
from late_sync.config import RECEIVED_AT_HEADER, archive_dir, batch_size

IDLE_POLLS_TO_STOP = 5
GROUP = "late-sync-archiver"

SCHEMA = pa.schema(
    [
        ("partition", pa.int32()),
        ("offset", pa.int64()),
        ("key", pa.string()),
        ("value", pa.binary()),
        ("kafka_timestamp", pa.timestamp("ms", tz="UTC")),
        ("received_at", pa.timestamp("us", tz="UTC")),  # the simulated arrival; may be empty
    ]
)


@dataclass(frozen=True)
class ArchivedRecord:
    partition: int
    offset: int
    key: str
    value: bytes
    kafka_timestamp: datetime
    received_at: datetime | None


def from_message(m: Message) -> ArchivedRecord:
    partition, offset = m.partition(), m.offset()
    if partition is None or offset is None:
        raise RuntimeError("a message without a position")
    received: datetime | None = None
    headers = m.headers() or []
    for name, raw in headers.items() if isinstance(headers, dict) else headers:
        if name == RECEIVED_AT_HEADER and isinstance(raw, bytes):
            try:
                received = datetime.fromisoformat(raw.decode())
            except ValueError:
                received = None  # archived as received, with no arrival time
    return ArchivedRecord(
        partition,
        offset,
        (m.key() or b"").decode("utf-8", "replace"),
        m.value() or b"",
        datetime.fromtimestamp(m.timestamp()[1] / 1000, UTC),
        received,
    )


def write_batch(records: Iterable[ArchivedRecord], out_dir: Path | None = None) -> list[Path]:
    """One file per partition: `p{partition}-o{first}-{last}.parquet`, renamed into place."""
    root = (out_dir or archive_dir()) / "records"
    root.mkdir(parents=True, exist_ok=True)
    by_partition: dict[int, list[ArchivedRecord]] = {}
    for r in records:
        by_partition.setdefault(r.partition, []).append(r)
    written: list[Path] = []
    for partition, rows in sorted(by_partition.items()):
        rows.sort(key=lambda r: r.offset)
        table = pa.table(
            {
                "partition": [r.partition for r in rows],
                "offset": [r.offset for r in rows],
                "key": [r.key for r in rows],
                "value": [r.value for r in rows],
                "kafka_timestamp": [r.kafka_timestamp for r in rows],
                "received_at": [r.received_at for r in rows],
            },
            schema=SCHEMA,
        )
        final = root / f"p{partition}-o{rows[0].offset:09d}-{rows[-1].offset:09d}.parquet"
        temp = final.with_suffix(".tmp")
        pq.write_table(table, temp)
        os.replace(temp, final)  # a reader never sees half a file
        written.append(final)
    return written


def read_unique(out_dir: Path | None = None) -> list[ArchivedRecord]:
    """Every archived record once, in (partition, offset) order."""
    root = (out_dir or archive_dir()) / "records"
    if not any(root.glob("*.parquet")):
        return []
    rows = (
        duckdb.connect()
        .execute(
            'SELECT DISTINCT ON (partition, "offset") partition, "offset", key, value,'  # noqa: S608
            " kafka_timestamp, received_at"
            f" FROM read_parquet('{root.as_posix()}/*.parquet') ORDER BY partition, \"offset\""
        )
        .fetchall()
    )
    return [ArchivedRecord(*r) for r in rows]


def count_files_rows(out_dir: Path | None = None) -> tuple[int, int]:
    """(rows on disk, unique rows): the difference is what a crash or a second pass added."""
    root = (out_dir or archive_dir()) / "records"
    total = sum(pq.ParquetFile(f).metadata.num_rows for f in root.glob("*.parquet"))
    return total, len(read_unique(out_dir))


def run(until_idle: bool = False, out_dir: Path | None = None, group: str = GROUP) -> int:
    """Archive until stopped (or until nothing new arrives). Returns the records written."""
    consumer = kafka.consumer(group)
    written = 0
    idle = 0
    try:
        while True:
            msgs = consumer.consume(batch_size(), timeout=1.0)
            if not msgs:
                if not consumer.assignment():
                    continue  # still joining the group
                idle += 1
                if until_idle and idle >= IDLE_POLLS_TO_STOP:
                    return written
                continue
            idle = 0
            batch: list[ArchivedRecord] = []
            for m in msgs:
                err = m.error()
                if err is not None:
                    if err.code() == KafkaError._PARTITION_EOF:
                        continue
                    raise RuntimeError(str(err))
                batch.append(from_message(m))
            write_batch(batch, out_dir)
            written += len(batch)
            consumer.commit(asynchronous=False)  # only after the files are in place
    finally:
        consumer.close()
