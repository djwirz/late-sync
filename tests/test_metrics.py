from prometheus_client.core import Metric
from prometheus_client.exposition import generate_latest
from prometheus_client.registry import Collector, CollectorRegistry

from late_sync import metrics
from late_sync.metrics import Snapshot


def snap(**kw: object) -> Snapshot:
    base: dict[str, object] = {
        "puffs": 100,
        "syncs": 20,
        "days": {"confirmed": 50, "provisional": 3},
        "replaced_confirmed": 0,
        "dirty_days": 4,
        "rejections": {"malformed": 2, "conflicting_seq": 1},
        "lag": {"late-sync-ingester": 0, "late-sync-archiver": 7},
        "produced": 140,
    }
    return Snapshot(**{**base, **kw})  # type: ignore[arg-type]


class Fixed(Collector):
    def __init__(self, s: Snapshot) -> None:
        self.s = s

    def collect(self) -> list[Metric]:
        return list(metrics.render(self.s))


def scrape(s: Snapshot) -> str:
    registry = CollectorRegistry()
    registry.register(Fixed(s))
    return generate_latest(registry).decode()


def test_every_named_metric_is_reported() -> None:
    text = scrape(snap())
    for name in metrics.NAMES:
        assert f"# TYPE {name} gauge" in text


def test_values_and_labels() -> None:
    text = scrape(snap())
    assert "late_sync_puffs_stored 100.0" in text
    assert 'late_sync_adherence_days{status="confirmed"} 50.0' in text
    assert 'late_sync_rejections{reason="malformed"} 2.0' in text
    assert 'late_sync_consumer_lag{group="late-sync-archiver"} 7.0' in text
    assert "late_sync_confirmed_days_replaced 0.0" in text


def test_repeats_absorbed_is_what_was_sent_but_not_stored_or_rejected() -> None:
    assert metrics.repeats_absorbed(snap()) == 140 - 100 - 20 - 3 == 17


def test_lag_is_the_end_less_the_committed_offset() -> None:
    assert metrics.lag_for(end=10, start=0, committed=4) == 6
    assert metrics.lag_for(end=10, start=0, committed=10) == 0


def test_a_group_that_has_committed_nothing_lags_by_the_whole_topic() -> None:
    assert metrics.lag_for(end=10, start=2, committed=None) == 8
    assert metrics.lag_for(end=10, start=2, committed=-1001) == 8  # Kafka's "no offset"


def test_the_dashboard_only_asks_for_metrics_the_exporter_reports() -> None:
    import json
    import re
    from pathlib import Path

    dash = json.loads(Path("ops/grafana/dashboards/late-sync.json").read_text())
    asked = {
        name
        for p in dash["panels"]
        for t in p.get("targets", [])
        for name in re.findall(r"late_sync_[a-z_]+", t["expr"])
    }
    assert asked
    assert asked <= set(metrics.NAMES)
    assert "Not a medical device" in dash["description"]


def test_prometheus_scrapes_the_port_the_exporter_serves() -> None:
    from pathlib import Path

    from late_sync.config import metrics_port

    assert f":{metrics_port()}" in Path("ops/prometheus.yml").read_text()


def test_repeats_absorbed_ignores_records_the_ingester_has_not_reached_yet() -> None:
    mid_run = snap(puffs=10, syncs=2, rejections={}, produced=100, lag={"late-sync-ingester": 80})
    assert metrics.repeats_absorbed(mid_run) == 100 - 80 - 12 == 8
    assert metrics.repeats_absorbed(snap(produced=0)) == 0  # never negative
