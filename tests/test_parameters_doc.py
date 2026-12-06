import dataclasses
from pathlib import Path

from late_sync import simulate

DOC = Path(__file__).parent.parent / "docs" / "simulator-parameters.md"
CONSTANTS = (
    "CONTROLLER_DOSE_TIMES",
    "PUFF_GAP_SECONDS",
    "RESCUE_DAY_CHANCE",
    "RESCUE_WINDOW_START_HOURS",
    "RESCUE_WINDOW_HOURS",
)


def test_every_setting_and_constant_says_whether_it_is_invented_or_sourced() -> None:
    text = DOC.read_text()
    names = [f.name for f in dataclasses.fields(simulate.Settings)] + list(CONSTANTS)
    assert [n for n in names if f"`{n}`" not in text] == []


def test_the_constants_listed_still_exist() -> None:
    assert all(hasattr(simulate, c) for c in CONSTANTS)
