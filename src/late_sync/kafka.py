"""Kafka edges: topics, producers and the ingester's consumer."""

import time
from collections.abc import Iterable

from confluent_kafka import Consumer, KafkaException, Producer
from confluent_kafka.admin import AdminClient
from confluent_kafka.cimpl import NewTopic

from late_sync.config import REJECTED_TOPIC, TOPIC, kafka_bootstrap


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


def send(p: Producer, topic: str, key: str, value: bytes) -> None:
    while True:
        try:
            p.produce(topic, key=key.encode(), value=value)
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


def consumer() -> Consumer:
    # Offsets are committed by hand, only after the database commit (ADR 0003).
    c = Consumer(
        {
            "bootstrap.servers": kafka_bootstrap(),
            "group.id": "late-sync-ingester",
            "auto.offset.reset": "earliest",
            "enable.auto.commit": False,
            # A killed ingester's partitions are handed on after this long (the broker minimum).
            "session.timeout.ms": 6000,
        }
    )
    c.subscribe([TOPIC])
    return c
