"""Trading-session helpers. Sample data uses weekdays; live data uses real sessions."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone

SESSION_CLOSE = time(15, 0)
MORNING_CLOSE = time(11, 30)
# A-share cash times are China Standard Time. Aliyun hosts are not assumed to be UTC+8.
SHANGHAI = timezone(timedelta(hours=8))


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


def parse_clock(value: str) -> time:
    """Parse an ``HH:MM`` clock time. Seconds are not accepted."""
    text = value.strip()
    if len(text) != 5 or text[2] != ":":
        raise ValueError(f"Expected HH:MM, got {value!r}")
    hour_text, minute_text = text.split(":")
    if not (hour_text.isdigit() and minute_text.isdigit()):
        raise ValueError(f"Expected HH:MM, got {value!r}")
    hour, minute = int(hour_text), int(minute_text)
    if hour > 23 or minute > 59:
        raise ValueError(f"Expected HH:MM, got {value!r}")
    return time(hour, minute)


def clock_in_range(stamp: datetime, start: time, end: time) -> bool:
    """True when the clock time of ``stamp`` sits inside ``[start, end]``, inclusive."""
    current = stamp.time().replace(second=0, microsecond=0)
    return start <= current <= end


def session_bar_ends(day: date) -> list[datetime]:
    """End timestamps of the 16 fifteen-minute cash bars in one A-share session."""
    morning = [time(9, 45), time(10, 0), time(10, 15), time(10, 30), time(10, 45), time(11, 0), time(11, 15), time(11, 30)]
    afternoon = [time(13, 15), time(13, 30), time(13, 45), time(14, 0), time(14, 15), time(14, 30), time(14, 45), time(15, 0)]
    return [datetime.combine(day, stamp) for stamp in morning + afternoon]


def inclusive_sessions(calendar: list[date], start: date, end: date) -> int:
    if end < start:
        return 0
    return sum(1 for day in calendar if start <= day <= end)


def shanghai_now() -> datetime:
    return datetime.now(SHANGHAI)


def is_trading_day(day: date) -> bool:
    """True for an A-share cash session. Weekends are closed, plus the 2026 SSE holidays."""
    if day.weekday() >= 5:
        return False
    return day not in _SSE_CLOSED_2026


def latest_closed_trading_day(now: datetime | None = None) -> date:
    """Most recent A-share session whose 15:00 close is at or before ``now``.

    ``now`` without a timezone is exchange-local (Asia/Shanghai). A trading day
    before 15:00 is still open, so the previous session is the latest closed one.
    """
    current = _as_shanghai(shanghai_now() if now is None else now)
    day = current.date()
    if is_trading_day(day) and current.time() >= SESSION_CLOSE:
        return day
    return _previous_trading_day(day)


def _as_shanghai(now: datetime) -> datetime:
    if now.tzinfo is None:
        return now.replace(tzinfo=SHANGHAI)
    return now.astimezone(SHANGHAI)


def _previous_trading_day(day: date) -> date:
    cursor = day - timedelta(days=1)
    for _ in range(366):
        if is_trading_day(cursor):
            return cursor
        cursor -= timedelta(days=1)
    raise RuntimeError("No A-share trading day within the past year")


def _closed_ranges(*ranges: tuple[date, date]) -> frozenset[date]:
    closed: set[date] = set()
    for start, end in ranges:
        cursor = start
        while cursor <= end:
            closed.add(cursor)
            cursor += timedelta(days=1)
    return frozenset(closed)


# Weekday closures from 上证公告〔2025〕45号. A government makeup weekend is not
# an exchange session, so Saturday and Sunday stay closed. Years outside this
# notice use weekdays only: a holiday then looks earlier than the latest
# closed day, and the scan is stale instead of current.
_SSE_CLOSED_2026 = _closed_ranges(
    (date(2026, 1, 1), date(2026, 1, 3)),
    (date(2026, 2, 15), date(2026, 2, 23)),
    (date(2026, 4, 4), date(2026, 4, 6)),
    (date(2026, 5, 1), date(2026, 5, 5)),
    (date(2026, 6, 19), date(2026, 6, 21)),
    (date(2026, 9, 25), date(2026, 9, 27)),
    (date(2026, 10, 1), date(2026, 10, 7)),
)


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
