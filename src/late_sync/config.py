"""Where the local stack lives. Defaults match compose.yaml."""

import os
from datetime import date

TOPIC = "sensor.records"
REJECTED_TOPIC = "sensor.rejected"

# Spec 12 Q4: 13 weeks of local days ending on the cohort's reference date (2026-11-01, which is
# also a daylight saving change). Invented choice, a default and not a rule.
PERIOD_START = date(2026, 8, 3)
PERIOD_END = date(2026, 11, 1)  # inclusive
TIMEZONE = "America/New_York"

NOT_MEDICAL = "Synthetic data. Not a medical device; gives no clinical advice."


def batch_size() -> int:
    return int(os.environ.get("LATE_SYNC_BATCH", "500"))


def kafka_bootstrap() -> str:
    return os.environ.get("LATE_SYNC_KAFKA", "127.0.0.1:9092")


def db_dsn() -> str:
    return os.environ.get(
        "LATE_SYNC_DB", "postgresql://late_sync:late_sync@localhost:5433/late_sync"
    )
