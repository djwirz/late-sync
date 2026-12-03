"""Kafka edges: topics, the simulator's producer, the ingester's consumer."""

from collections.abc import Iterable

from confluent_kafka import Consumer, KafkaException, Producer
from confluent_kafka.admin import AdminClient
from confluent_kafka.cimpl import NewTopic

from late_sync.config import REJECTED_TOPIC, TOPIC, kafka_bootstrap
from late_sync.records import Actuation


def create_topics() -> None:
    admin = AdminClient({"bootstrap.servers": kafka_bootstrap()})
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


def produce(records: Iterable[Actuation]) -> int:
    """Send records keyed by sensor id, so a sensor's records share a partition (ADR 0002)."""
    producer = Producer({"bootstrap.servers": kafka_bootstrap(), "enable.idempotence": True})
    sent = 0
    for rec in records:
        while True:
            try:
                producer.produce(TOPIC, key=rec.sensor_id.encode(), value=rec.to_json())
                break
            except BufferError:
                producer.poll(0.5)
        producer.poll(0)
        sent += 1
    if producer.flush(30) != 0:
        raise RuntimeError("some records were not delivered")
    return sent


def consumer() -> Consumer:
    # Offsets are committed by hand, only after the database commit (ADR 0003).
    c = Consumer(
        {
            "bootstrap.servers": kafka_bootstrap(),
            "group.id": "late-sync-ingester",
            "auto.offset.reset": "earliest",
            "enable.auto.commit": False,
        }
    )
    c.subscribe([TOPIC])
    return c
