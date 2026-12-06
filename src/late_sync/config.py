"""Where the local stack lives. Defaults match compose.yaml."""

import os
from datetime import date
from pathlib import Path

TOPIC = "sensor.records"
REJECTED_TOPIC = "sensor.rejected"

# Spec 12 Q4: 13 weeks of local days ending on the cohort's reference date (2026-11-01, which is
# also a daylight saving change). Invented choice, a default and not a rule.
PERIOD_START = date(2026, 8, 3)
PERIOD_END = date(2026, 11, 1)  # inclusive
TIMEZONE = "America/New_York"

# Slice 5 (ADR 0010): the simulated time a record arrived, as a gateway would stamp it.
RECEIVED_AT_HEADER = "received-at"
CONSUMER_GROUPS = ("late-sync-ingester", "late-sync-archiver")
REPLAY_SCHEMA = "replay"

NOT_MEDICAL = "Synthetic data. Not a medical device; gives no clinical advice."


def archive_dir() -> Path:
    return Path(os.environ.get("LATE_SYNC_ARCHIVE", "archive"))


def fhir_dir() -> Path:
    return Path(os.environ.get("LATE_SYNC_FHIR_DIR", "fhir"))


def fhir_base() -> str:
    return os.environ.get("LATE_SYNC_FHIR", "http://127.0.0.1:8080/fhir")


def metrics_addr() -> str:
    return os.environ.get("LATE_SYNC_METRICS_ADDR", "127.0.0.1")


def metrics_port() -> int:
    return int(os.environ.get("LATE_SYNC_METRICS_PORT", "9108"))


def batch_size() -> int:
    return int(os.environ.get("LATE_SYNC_BATCH", "500"))


def kafka_bootstrap() -> str:
    return os.environ.get("LATE_SYNC_KAFKA", "127.0.0.1:9092")


def db_dsn() -> str:
    return os.environ.get(
        "LATE_SYNC_DB", "postgresql://late_sync:late_sync@localhost:5433/late_sync"
    )


# Clock correction (spec 5.4). The pipeline's assumptions, not the simulator's settings.
MARGIN_MINUTES = 15  # a puff this close to midnight may fall on either day (checker tolerance)
MAX_DRIFT_PPM = 500  # largest believable sensor clock drift between two syncs
RESET_SLACK_SECONDS = 60  # extra offset change allowed between syncs before it counts as a reset
ENROL_SLACK_SECONDS = 600  # a sensor's clock is assumed set to within this when it is enrolled
SETTLE_DAYS = 3  # syncs go on this long after the period, so its last days can be confirmed
