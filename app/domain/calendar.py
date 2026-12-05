"""Trading-session helpers. Sample data uses weekdays; live data uses real sessions."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

SESSION_CLOSE = time(15, 0)


def weekday_dates(start: date, count: int) -> list[date]:
    out: list[date] = []
    cursor = start
    while len(out) < count:
        if cursor.weekday() < 5:
            out.append(cursor)
        cursor += timedelta(days=1)
    return out


def session_close(day: date) -> datetime:
    """Naive exchange-local close. A-share cash session ends at 15:00."""
    return datetime.combine(day, SESSION_CLOSE)


def session_bar_ends(day: date) -> list[datetime]:
    """End timestamps of the 16 fifteen-minute cash bars in one A-share session."""
    morning = [time(9, 45), time(10, 0), time(10, 15), time(10, 30), time(10, 45), time(11, 0), time(11, 15), time(11, 30)]
    afternoon = [time(13, 15), time(13, 30), time(13, 45), time(14, 0), time(14, 15), time(14, 30), time(14, 45), time(15, 0)]
    return [datetime.combine(day, stamp) for stamp in morning + afternoon]


def inclusive_sessions(calendar: list[date], start: date, end: date) -> int:
    if end < start:
        return 0
    return sum(1 for day in calendar if start <= day <= end)


def shift_sessions(calendar: list[date], start: date, offset: int) -> date | None:
    """Return the session `offset` steps after `start` (0 returns `start`)."""
    try:
        index = calendar.index(start)
    except ValueError:
        return None
    target = index + offset
    if target < 0 or target >= len(calendar):
        return None
    return calendar[target]
