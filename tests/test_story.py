from datetime import date

from late_sync import story
from late_sync.config import NOT_MEDICAL
from late_sync.story import Change

D = date(2026, 9, 15)


def c(day: int, status: str, puffs: int | None, prev: str | None, prev_puffs: int | None) -> Change:
    return Change(date(2026, 9, day), status, puffs, prev, prev_puffs, None)


STORY = [
    c(15, "provisional", 1, None, None),
    c(17, "provisional", 3, "provisional", 1),
    c(21, "confirmed", 3, "provisional", 3),
]


def test_the_story_starts_from_unknown_and_ends_confirmed() -> None:
    text = story.describe("1b8464be-e7ab-03a6", "rescue", D, STORY)
    lines = text.splitlines()
    assert "unknown" in lines[3]
    assert lines[-1].split()[1] == "confirmed"


def test_a_provisional_count_says_at_least_and_a_confirmed_one_is_exact() -> None:
    text = story.describe("1b8464be-e7ab-03a6", "rescue", D, STORY)
    assert "at least 1 puff " in text
    assert "at least 3 puffs" in text
    assert "3 puffs  " in text.splitlines()[-1]
    assert "at least" not in text.splitlines()[-1]


def test_the_unknown_stage_has_no_number() -> None:
    text = story.describe("p", "controller", D, STORY)
    unknown = next(line for line in text.splitlines() if "unknown" in line)
    assert not any(ch.isdigit() for ch in unknown.split("unknown", 1)[1])


def test_each_change_gets_a_plain_reason() -> None:
    text = story.describe("p", "rescue", D, STORY)
    assert "first records for the day arrived" in text
    assert "more puffs arrived" in text
    assert "proved the sensor had sent everything" in text


def test_a_day_held_by_a_clock_jump_says_so() -> None:
    held = Change(date(2026, 9, 20), "provisional", 2, "provisional", 2, "clock_anomaly")
    assert "clock jumped" in story.describe("p", "rescue", D, [held])


def test_a_confirmed_day_changing_is_called_a_bug() -> None:
    again = Change(date(2026, 9, 25), "confirmed", 4, "confirmed", 3, None)
    assert "a bug until explained" in story.describe("p", "rescue", D, [*STORY, again])


def test_it_says_it_is_not_a_medical_device() -> None:
    assert NOT_MEDICAL in story.describe("p", "rescue", D, STORY)


def test_the_demo_runs_the_pipeline_in_order_and_ends_on_the_checker_report_and_story() -> None:
    from late_sync import demo

    names = [s[0] for s in demo.steps(1)]
    assert names == [
        "init", "reset", "simulate", "ingest", "archive", "work", "replay", "check", "report",
        "story",
    ]  # fmt: skip
    assert demo.steps(1)[7] == ["check", "runs/seed-1"]
    assert [s[:2] for s in demo.steps(1, fhir=True)[-3:]] == [
        ["fhir", "export"], ["fhir", "load"], ["fhir", "check"],
    ]  # fmt: skip


def test_a_failed_invariant_gives_a_failing_exit_but_the_report_still_runs() -> None:
    from late_sync import demo

    seen: list[str] = []

    def fake(argv: list[str]) -> int:
        seen.append(argv[0])
        return 1 if argv[0] == "check" else 0

    assert demo.run(fake) == 1
    assert seen[-2:] == ["report", "story"]


def test_any_other_failing_step_stops_the_demo() -> None:
    from late_sync import demo

    seen: list[str] = []

    def fake(argv: list[str]) -> int:
        seen.append(argv[0])
        return 2 if argv[0] == "ingest" else 0

    assert demo.run(fake) == 2
    assert seen[-1] == "ingest"
