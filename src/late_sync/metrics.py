"""Prometheus metrics, read from the database and Kafka at each scrape (spec 4, 10).

The pipeline's stages are short commands, so counters kept inside them would vanish when they
exit. This exporter instead reports what is true now: what is stored, what is waiting, and how
far each consumer is behind. It only reads.
"""

import threading
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field

import psycopg
from confluent_kafka import Consumer, TopicPartition
from prometheus_client import start_http_server
from prometheus_client.core import GaugeMetricFamily, Metric
from prometheus_client.registry import Collector, CollectorRegistry

from late_sync import db
from late_sync.config import TOPIC, kafka_bootstrap, metrics_addr, metrics_port

GROUPS = ("late-sync-ingester", "late-sync-archiver")  # INGESTER is the first
STATUSES = ("confirmed", "provisional")

# Every metric the exporter reports; the dashboard test checks its queries use only these.
NAMES = (
    "late_sync_puffs_stored",
    "late_sync_syncs_stored",
    "late_sync_adherence_days",
    "late_sync_confirmed_days_replaced",
    "late_sync_dirty_days",
    "late_sync_rejections",
    "late_sync_consumer_lag",
    "late_sync_repeats_absorbed",
)


@dataclass(frozen=True)
class Snapshot:
    puffs: int
    syncs: int
    days: dict[str, int]  # by status
    replaced_confirmed: int
    dirty_days: int
    rejections: dict[str, int]  # by reason
    lag: dict[str, int]  # by consumer group
    produced: int  # records on the topic


INGESTER = "late-sync-ingester"


def repeats_absorbed(s: Snapshot) -> int:
    """Records the ingester has handled that changed nothing: handled, less what was stored or
    dead-lettered. Never below zero (the database commits just before the offsets do)."""
    handled = s.produced - s.lag.get(INGESTER, 0)
    return max(0, handled - s.puffs - s.syncs - sum(s.rejections.values()))


def lag_for(end: int, start: int, committed: int | None) -> int:
    """Records not yet handled in one partition. Nothing committed yet means all of them."""
    return end - (committed if committed is not None and committed >= 0 else start)


def collect_snapshot(conn: psycopg.Connection, produced: int, lag: dict[str, int]) -> Snapshot:
    def one(sql: str) -> int:
        row = conn.execute(sql).fetchone()
        return int(row[0]) if row else 0

    days = {
        r[0]: int(r[1])
        for r in conn.execute("SELECT status, count(*) FROM adherence_days GROUP BY status")
    }
    return Snapshot(
        puffs=one("SELECT count(*) FROM actuations"),
        syncs=one("SELECT count(*) FROM syncs"),
        days={s: days.get(s, 0) for s in STATUSES},
        replaced_confirmed=db.replaced_confirmed_count(conn),
        dirty_days=one("SELECT count(*) FROM dirty_days"),
        rejections=dict(db.rejection_counts(conn)),
        lag=lag,
        produced=produced,
    )


def render(s: Snapshot) -> Iterator[Metric]:
    def gauge(name: str, doc: str, value: float, **labels: str) -> Metric:
        g = GaugeMetricFamily(name, doc, labels=list(labels))
        g.add_metric(list(labels.values()), value)
        return g

    def labelled(name: str, doc: str, label: str, values: dict[str, int]) -> Metric:
        g = GaugeMetricFamily(name, doc, labels=[label])
        for key, value in sorted(values.items()):
            g.add_metric([key], value)
        return g

    yield gauge("late_sync_puffs_stored", "Puffs stored, each once.", s.puffs)
    yield gauge("late_sync_syncs_stored", "Syncs stored, each once.", s.syncs)
    yield labelled("late_sync_adherence_days", "Stored patient-days by status.", "status", s.days)
    yield gauge(
        "late_sync_confirmed_days_replaced",
        "Confirmed days that changed later. Should stay 0 (spec 5.3).",
        s.replaced_confirmed,
    )
    yield gauge("late_sync_dirty_days", "Days waiting for the worker.", s.dirty_days)
    yield labelled(
        "late_sync_rejections", "Dead-lettered records by reason.", "reason", s.rejections
    )
    yield labelled(
        "late_sync_consumer_lag", "Records a consumer group has not handled.", "group", s.lag
    )
    yield gauge(
        "late_sync_repeats_absorbed",
        "Records sent again that the unique key swallowed.",
        repeats_absorbed(s),
    )


@dataclass(eq=False)  # the registry keeps collectors in a dict, so they must hash
class ScrapeCollector(Collector):
    """Reads Postgres and Kafka each time Prometheus asks."""

    consumers: dict[str, Consumer] = field(default_factory=dict)

    def _partitions(self, consumer: Consumer) -> list[TopicPartition]:
        meta = consumer.list_topics(TOPIC, timeout=10).topics[TOPIC]
        return [TopicPartition(TOPIC, p) for p in sorted(meta.partitions)]

    def kafka(self) -> tuple[int, dict[str, int]]:
        lag: dict[str, int] = {}
        produced = 0
        for group in GROUPS:
            consumer = self.consumers.setdefault(
                group, Consumer({"bootstrap.servers": kafka_bootstrap(), "group.id": group})
            )
            parts = self._partitions(consumer)
            committed = {p.partition: p.offset for p in consumer.committed(parts, timeout=10)}
            total, behind = 0, 0
            for p in parts:
                start, end = consumer.get_watermark_offsets(p, timeout=10)
                total += end - start
                behind += lag_for(end, start, committed.get(p.partition))
            lag[group] = behind
            produced = total
        return produced, lag

    def collect(self) -> Iterable[Metric]:
        produced, lag = self.kafka()
        with db.connect() as conn:
            yield from render(collect_snapshot(conn, produced, lag))

    def close(self) -> None:
        for consumer in self.consumers.values():
            consumer.close()


def start(
    port: int | None = None, addr: str | None = None, registry: CollectorRegistry | None = None
) -> ScrapeCollector:
    """Serve /metrics on a background thread and return the collector."""
    registry = registry or CollectorRegistry()
    collector = ScrapeCollector()
    registry.register(collector)
    start_http_server(
        port if port is not None else metrics_port(), addr or metrics_addr(), registry
    )
    return collector


def serve_forever() -> None:
    collector = start()
    print(f"serving metrics on http://{metrics_addr()}:{metrics_port()}/metrics (Ctrl-C to stop)")
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass
    finally:
        collector.close()
