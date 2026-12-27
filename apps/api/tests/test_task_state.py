"""The task state machine and the repeat rule: the two pieces of pure logic behind the write endpoints."""

from datetime import UTC, datetime, time
from zoneinfo import ZoneInfo

import pytest

from opsdesk_api.modules.tasks.enums import RepeatEvery, TaskStatus
from opsdesk_api.modules.tasks.schedule import next_run, zone_of
from opsdesk_api.modules.tasks.state import Command, IllegalTransitionError, transition

# Written out by hand, not read from the code: every command against every status. "-" means refused.
# Columns: queued, running, waiting_approval, paused, completed, failed, rejected, cancelled.
EXPECTED = """
start             running    -          -          -        -       -        -       -
pause             -          paused     -          -        -       -        -       -
resume            -          -          -          running  -       -        -       -
retry             -          -          -          -        -       running  -       -
skip              -          -          -          -        -       running  -       -
cancel            cancelled  cancelled  cancelled  cancelled -      cancelled -      -
request_approval  -          waiting_approval -    -        -       -        -       -
approve           -          -          running    -        -       -        -       -
reject            -          -          rejected   -        -       -        -       -
complete          -          completed  -          -        -       -        -       -
fail              -          failed     -          -        -       -        -       -
handoff           queued     queued     -          queued   queued  queued   queued  -
redo              -          -          -          -        queued  -        queued  -
send_back         -          queued     queued     -        -       queued   -       -
"""
STATUSES = [
    TaskStatus.QUEUED,
    TaskStatus.RUNNING,
    TaskStatus.WAITING_APPROVAL,
    TaskStatus.PAUSED,
    TaskStatus.COMPLETED,
    TaskStatus.FAILED,
    TaskStatus.REJECTED,
    TaskStatus.CANCELLED,
]
CASES = [
    (Command(row.split()[0]), status, None if cell == "-" else TaskStatus(cell))
    for row in EXPECTED.strip().splitlines()
    for status, cell in zip(STATUSES, row.split()[1:], strict=True)
]


def test_the_table_covers_every_command_and_status() -> None:
    assert len(CASES) == len(Command) * len(TaskStatus)


@pytest.mark.parametrize(("command", "status", "expected"), CASES, ids=lambda value: str(value))
def test_transition(command: Command, status: TaskStatus, expected: TaskStatus | None) -> None:
    if expected is None:
        with pytest.raises(IllegalTransitionError) as refused:
            transition(status, command)
        assert refused.value.status == 409
        assert refused.value.extra == {"taskStatus": status.value, "command": command.value}
    else:
        assert transition(status, command) is expected


def test_a_refusal_says_why_in_words() -> None:
    with pytest.raises(IllegalTransitionError) as refused:
        transition(TaskStatus.COMPLETED, Command.PAUSE)
    assert refused.value.detail == "This task is completed, so it cannot be paused."

    with pytest.raises(IllegalTransitionError) as waiting:
        transition(TaskStatus.WAITING_APPROVAL, Command.HANDOFF)
    assert waiting.value.detail == "Approve or reject the pending request before handing this task off."


KOLKATA = ZoneInfo("Asia/Kolkata")


def at(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=KOLKATA)


@pytest.mark.parametrize(
    ("every", "weekday", "month_day", "after", "expected"),
    [
        # Tuesday 8 December 2026.
        (RepeatEvery.DAY, None, None, "2026-12-08T08:00", "2026-12-08T09:00"),
        (RepeatEvery.DAY, None, None, "2026-12-08T09:00", "2026-12-09T09:00"),  # strictly after
        (RepeatEvery.DAY, None, None, "2026-12-08T17:30", "2026-12-09T09:00"),
        (RepeatEvery.WEEKDAY, None, None, "2026-12-11T10:00", "2026-12-14T09:00"),  # Friday to Monday
        (RepeatEvery.WEEKDAY, None, None, "2026-12-12T08:00", "2026-12-14T09:00"),  # Saturday
        (RepeatEvery.WEEK, 0, None, "2026-12-08T10:00", "2026-12-13T09:00"),  # 0 is Sunday
        (RepeatEvery.WEEK, 2, None, "2026-12-08T08:00", "2026-12-08T09:00"),  # 2 is Tuesday: today
        (RepeatEvery.WEEK, 2, None, "2026-12-08T10:00", "2026-12-15T09:00"),
        (RepeatEvery.MONTH, None, 1, "2026-12-08T10:00", "2027-01-01T09:00"),
        (RepeatEvery.MONTH, None, 28, "2026-12-08T10:00", "2026-12-28T09:00"),
    ],
)
def test_next_run(every: RepeatEvery, weekday: int | None, month_day: int | None, after: str, expected: str) -> None:
    result = next_run(every, time(9, 0), weekday=weekday, month_day=month_day, zone=KOLKATA, after=at(after))
    assert result == at(expected)


def test_next_run_is_a_wall_clock_time_where_the_company_is() -> None:
    after = datetime(2026, 12, 8, 3, 0, tzinfo=UTC)  # 08:30 in Kolkata
    result = next_run(RepeatEvery.DAY, time(9, 0), weekday=None, month_day=None, zone=KOLKATA, after=after)
    assert result.astimezone(UTC) == datetime(2026, 12, 8, 3, 30, tzinfo=UTC)


def test_an_unknown_time_zone_falls_back_to_utc() -> None:
    assert zone_of("Mars/Olympus").key == "UTC"
    assert zone_of("Asia/Kolkata").key == "Asia/Kolkata"
