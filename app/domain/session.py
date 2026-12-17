"""One scan's stock, index, and average dates have to be the same closed session.

The displayed trading day is that shared date. It is not the later of the
stock bars and 上证综指.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Literal

SessionKind = Literal["current", "incomplete", "stale"]


@dataclass(frozen=True)
class SessionVerdict:
    stock_as_of: date | None
    index_as_of: date | None
    average_as_of: date | None
    dates_agree: bool
    latest_closed_trading_day: date
    index_daily_empty: bool
    kind: SessionKind

    @property
    def blocks_buys(self) -> bool:
        """A scan that is not current does not emit buy alerts."""
        return self.kind != "current"

    @property
    def displayed_as_of(self) -> date | None:
        """Shared session when the three dates agree. Missing or mixed dates stay blank."""
        if self.kind == "incomplete" or not self.dates_agree:
            return None
        return self.stock_as_of


def judge_session(
    *,
    stock_as_of: date | None,
    index_as_of: date | None,
    average_as_of: date | None,
    index_daily_empty: bool,
    latest_closed_trading_day: date,
    enforce_exchange_clock: bool,
) -> SessionVerdict:
    """Classify the scan. Missing dates, a mismatch, or an empty index are incomplete.

    ``enforce_exchange_clock`` is on for a live scan. The sample book and a
    historical rule replay leave it off: those dates are not a claim about
    today's exchange session. When it is on, a shared date before
    ``latest_closed_trading_day`` is stale, and any other inequality is incomplete.
    """
    dates_agree = (
        not index_daily_empty
        and stock_as_of is not None
        and stock_as_of == index_as_of == average_as_of
    )
    if not dates_agree:
        kind: SessionKind = "incomplete"
    elif not enforce_exchange_clock:
        kind = "current"
    elif stock_as_of < latest_closed_trading_day:  # type: ignore[operator]
        kind = "stale"
    elif stock_as_of != latest_closed_trading_day:
        kind = "incomplete"
    else:
        kind = "current"
    return SessionVerdict(
        stock_as_of=stock_as_of,
        index_as_of=index_as_of,
        average_as_of=average_as_of,
        dates_agree=dates_agree,
        latest_closed_trading_day=latest_closed_trading_day,
        index_daily_empty=index_daily_empty,
        kind=kind,
    )
