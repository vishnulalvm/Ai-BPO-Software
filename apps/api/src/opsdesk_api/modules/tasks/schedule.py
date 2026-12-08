"""When a repeating task runs next. Times are wall-clock times in the company's time zone."""

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .enums import RepeatEvery


def zone_of(timezone: str) -> ZoneInfo:
    """The company's zone. A name this server does not know falls back to UTC."""
    try:
        return ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def next_run(
    every: RepeatEvery, at: time, *, weekday: int | None, month_day: int | None, zone: ZoneInfo, after: datetime
) -> datetime:
    """The first run strictly after ``after`` that matches the rule.

    ``weekday``: 0 = Sunday … 6 = Saturday. ``month_day``: 1 to 28, so every month has that day.
    """
    start = after.astimezone(zone).date()
    # A day at a time: simple, and a monthly rule needs at most 31 steps.
    for offset in range(63):
        day = start + timedelta(days=offset)
        candidate = datetime.combine(day, at.replace(tzinfo=None), tzinfo=zone)
        if candidate <= after:
            continue
        day_of_week = (day.weekday() + 1) % 7  # Python counts from Monday, the rule from Sunday
        if (
            every is RepeatEvery.DAY
            or (every is RepeatEvery.WEEKDAY and 1 <= day_of_week <= 5)
            or (every is RepeatEvery.WEEK and day_of_week == weekday)
            or (every is RepeatEvery.MONTH and day.day == month_day)
        ):
            return candidate
    # The model's checks forbid a rule that matches no day.
    raise ValueError("The rule matches no day in the next two months")  # pragma: no cover
