"""Observe-pool state machine.

Membership lasts ``ttl`` trading sessions, counting the entry session as day 1.
The session after that window expires the symbol before any buy alert is
considered. A daily close strictly below the stage low snapshotted at entry
removes the symbol at that close. A close equal to the stage low stays in.

Buy alerts are not decided here. Callers use ``buy_window_contains`` so a
15-minute bar is eligible only while the spell was active.
"""

from __future__ import annotations

from datetime import date, datetime

from app.domain.calendar import inclusive_sessions, session_close
from app.domain.models import PoolMember


class PoolBook:
    def __init__(self, ttl_trading_days: int) -> None:
        if ttl_trading_days < 1:
            raise ValueError("ttl must be at least 1")
        self.ttl = ttl_trading_days
        self.spells: list[PoolMember] = []

    def enter(self, member: PoolMember) -> None:
        if member.status != "active":
            raise ValueError("New spells start active")
        if self.active(member.symbol) is not None:
            raise ValueError(f"{member.symbol} is already active")
        self.spells.append(member)

    def active(self, symbol: str) -> PoolMember | None:
        for member in reversed(self.spells):
            if member.symbol == symbol and member.status == "active":
                return member
        return None

    def is_active(self, symbol: str) -> bool:
        return self.active(symbol) is not None

    def begin_session(self, day: date, calendar: list[date]) -> None:
        """Expire spells whose inclusive session count would exceed the TTL.

        Called at the start of `day`, before that session's buy alerts.
        """
        for member in self.spells:
            if member.status != "active":
                continue
            if inclusive_sessions(calendar, member.entered_on, day) > self.ttl:
                member.status = "expired"
                member.exited_on = day
                member.exit_reason = "ttl"

    def apply_close(self, symbol: str, day: date, close: float) -> PoolMember | None:
        """Early-exit when the daily close breaks below the entry stage low."""
        member = self.active(symbol)
        if member is None:
            return None
        if close < member.stage_low:
            member.status = "exited_stage_low"
            member.exited_on = day
            member.exit_reason = "close_below_stage_low"
            member.exit_close = close
        return member

    def exited_on_day(self, symbol: str, day: date) -> bool:
        return any(
            spell.symbol == symbol and spell.exited_on == day and spell.status != "active"
            for spell in self.spells
        )


def buy_window_contains(member: PoolMember, bar_end: datetime) -> bool:
    """True when a 15-minute bar ends while this spell is allowed to buy.

    The entry is known at the daily close, so bars at or before that close are
    excluded. The exit session's bars are included: a stage-low break is known
    at the close, and expiry removes the symbol before the following session.
    """
    if bar_end <= session_close(member.entered_on):
        return False
    end_day = _window_end_day(member)
    if end_day is not None and bar_end > session_close(end_day):
        return False
    return True


def _window_end_day(member: PoolMember) -> date | None:
    if member.status == "exited_stage_low" and member.exited_on is not None:
        return member.exited_on
    if member.status == "expired":
        return member.last_active_on
    return member.last_active_on


def annotate_tenure(member: PoolMember, as_of: date, calendar: list[date], ttl: int) -> None:
    """Fill the day counts a workbench shows. Active spells count through `as_of`."""
    if member.status == "active":
        end = as_of
    elif member.status == "exited_stage_low" and member.exited_on is not None:
        end = member.exited_on
    elif member.last_active_on is not None:
        end = member.last_active_on
    else:
        end = member.entered_on
    if end < member.entered_on:
        end = member.entered_on
    days = inclusive_sessions(calendar, member.entered_on, end)
    member.trading_days_in_pool = days
    if member.status == "active":
        member.trading_days_remaining = max(ttl - days, 0)
    else:
        member.trading_days_remaining = 0
