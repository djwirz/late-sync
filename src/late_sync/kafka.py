"""Kafka edges: topics, producers and the ingester's consumer."""

import time
from collections.abc import Iterable
from datetime import UTC, datetime

from confluent_kafka import Consumer, KafkaException, Producer
from confluent_kafka.admin import AdminClient
from confluent_kafka.cimpl import NewTopic

from late_sync.config import RECEIVED_AT_HEADER, REJECTED_TOPIC, TOPIC, kafka_bootstrap


def _admin() -> AdminClient:
    return AdminClient({"bootstrap.servers": kafka_bootstrap()})


def create_topics() -> None:
    admin = _admin()  # keep a reference: the futures die if the client is collected
    futures = admin.create_topics(
        [NewTopic(t, num_partitions=3, replication_factor=1) for t in (TOPIC, REJECTED_TOPIC)]
    )
    for topic, future in futures.items():
        try:
            future.result()
        except KafkaException as err:
            if err.args[0].name() != "TOPIC_ALREADY_EXISTS":
                raise
            print(f"topic {topic} exists")


def recreate_topics() -> None:
    """Start from empty topics (and so no committed offsets). Used by `reset` and tests."""
    admin = _admin()
    for future in admin.delete_topics([TOPIC, REJECTED_TOPIC]).values():
        try:
            future.result()
        except KafkaException as err:
            if err.args[0].name() != "UNKNOWN_TOPIC_OR_PART":
                raise
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if not {TOPIC, REJECTED_TOPIC} & set(admin.list_topics(timeout=5).topics):
            break
        time.sleep(0.5)
    create_topics()


def producer() -> Producer:
    return Producer({"bootstrap.servers": kafka_bootstrap(), "enable.idempotence": True})


def send(
    p: Producer,
    topic: str,
    key: str,
    value: bytes,
    headers: list[tuple[str, str | bytes | None]] | None = None,
) -> None:
    while True:
        try:
            p.produce(topic, key=key.encode(), value=value, headers=headers)
            break
        except BufferError:
            p.poll(0.5)
    p.poll(0)


def flush(p: Producer) -> None:
    if p.flush(30) != 0:
        raise RuntimeError("some records were not delivered")


def produce(items: Iterable[tuple[str, bytes]]) -> int:
    """Send (key, value) pairs in the order given. Keyed by sensor id (ADR 0002)."""
    p = producer()
    sent = 0
    for key, value in items:
        send(p, TOPIC, key, value)
        sent += 1
    flush(p)
    return sent


def produce_at(items: Iterable[tuple[str, bytes, datetime]]) -> int:
    """Like `produce`, with the simulated time each record arrives in a `received-at` header.

    The simulator replays months of delivery in minutes, so Kafka's own timestamps say nothing
    about when a record "arrived". The header stands in for a gateway's stamp (ADR 0010).
    """
    p = producer()
    sent = 0
    for key, value, arrival in items:
        header: list[tuple[str, str | bytes | None]] = [
            (RECEIVED_AT_HEADER, arrival.astimezone(UTC).isoformat().encode())
        ]
        send(p, TOPIC, key, value, header)
        sent += 1
    flush(p)
    return sent


def consumer(group: str = "late-sync-ingester") -> Consumer:
    # Offsets are committed by hand, only after the data is safe (ADR 0003).
    c = Consumer(
        {
            "bootstrap.servers": kafka_bootstrap(),
            "group.id": group,
            "auto.offset.reset": "earliest",
            "enable.auto.commit": False,
            # A killed ingester's partitions are handed on after this long (the broker minimum).
            "session.timeout.ms": 6000,
        }
    )
    c.subscribe([TOPIC])
    return c
