"""The truth file: what the simulator really did. Written by the simulator, read only by the
checker (invariant 6). Nothing in the pipeline imports this module."""

import json
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

TRUTH_FILE = "truth.jsonl"
RUN_FILE = "run.json"


@dataclass(frozen=True)
class TruthPuff:
    sensor_id: str
    seq: int
    time: datetime  # when it really happened
    sensor_time: datetime  # what the sensor's clock said (the raw time that gets stored)
    times_sent: int  # how often the pipeline was sent this puff (0 = never arrived)

    @property
    def delivered(self) -> bool:
        return self.times_sent > 0


def write(out_dir: Path, puffs: list[TruthPuff], meta: dict[str, Any]) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    with (out_dir / TRUTH_FILE).open("w") as f:
        for p in puffs:
            row = asdict(p) | {
                "time": p.time.isoformat(),
                "sensor_time": p.sensor_time.isoformat(),
            }
            f.write(json.dumps(row) + "\n")
    (out_dir / RUN_FILE).write_text(json.dumps(meta, indent=2, sort_keys=True, default=str) + "\n")


def read(run_dir: Path) -> tuple[list[TruthPuff], dict[str, Any]]:
    puffs = [
        TruthPuff(
            sensor_id=r["sensor_id"],
            seq=r["seq"],
            time=datetime.fromisoformat(r["time"]),
            sensor_time=datetime.fromisoformat(r["sensor_time"]),
            times_sent=r["times_sent"],
        )
        for r in map(json.loads, (run_dir / TRUTH_FILE).read_text().splitlines())
    ]
    meta: dict[str, Any] = json.loads((run_dir / RUN_FILE).read_text())
    return puffs, meta
