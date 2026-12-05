"""Buy alert: 5/20 golden cross on the 15-minute chart, while in the pool.

The MA lengths are bar counts on the 15-minute series. They are not converted
from 5 and 20 trading days into bars. A symbol with no spell covering the bar
never produces a buy alert.

A buy prompt is emitted only inside ``buy_window_start``–``buy_window_end``
(default 13:00–15:00, inclusive of the close). A golden cross before that
window is reported by the scanner as blocked by time. If the fast MA is still
above the slow MA on the first bar inside the window, the same morning cross
is carried forward and can be emitted then. The market switch is applied by
the scanner at emission time, not here.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, time

from app.domain.calendar import parse_clock
from app.domain.indicators import sma
from app.domain.models import IntradayBar, PoolMember, RuleParams
from app.domain.pool import buy_window_contains


@dataclass(frozen=True)
class MovingAverageCross:
    index: int
    fast_prev: float
    slow_prev: float
    fast_now: float
    slow_now: float


@dataclass(frozen=True)
class CarryForwardBuy:
    """A morning cross that is still in effect on the first in-window bar.

    ``index`` is that afternoon bar. ``cross_index`` is the earlier golden cross.
    """

    index: int
    fast_prev: float
    slow_prev: float
    fast_now: float
    slow_now: float
    cross_index: int


def golden_cross_indexes(closes: list[float], fast: int, slow: int) -> list[int]:
    """Indexes where the fast MA crosses from at-or-below the slow MA to above it."""
    fast_ma = sma(closes, fast)
    slow_ma = sma(closes, slow)
    hits: list[int] = []
    for i in range(1, len(closes)):
        prev_fast, prev_slow = fast_ma[i - 1], slow_ma[i - 1]
        now_fast, now_slow = fast_ma[i], slow_ma[i]
        if None in (prev_fast, prev_slow, now_fast, now_slow):
            continue
        assert prev_fast is not None and prev_slow is not None
        assert now_fast is not None and now_slow is not None
        if prev_fast <= prev_slow and now_fast > now_slow:
            hits.append(i)
    return hits


def bar_in_buy_time_window(end_time, params: RuleParams) -> bool:
    """True when a 15-minute bar's end clock time is inside the afternoon window.

    The comparison is inclusive. The default window is 13:00–15:00, so the
    13:15 bar (the first afternoon bar) and the 15:00 bar are inside, and the
    11:30 morning close is outside.
    """
    start, end = _window_clocks(params)
    clock = end_time.time().replace(second=0, microsecond=0)
    return start <= clock <= end


def buy_crosses_for_spell(
    member: PoolMember,
    bars: list[IntradayBar],
    params: RuleParams,
) -> list[tuple[int, float, float, float, float]]:
    """Crosses whose bar falls inside this spell's buy window.

    Each hit is ``(index, fast_prev, slow_prev, fast_now, slow_now)``.
    The afternoon clock window is not applied here. Daily observe conditions
    are intentionally not re-checked.
    """
    return [
        (hit.index, hit.fast_prev, hit.slow_prev, hit.fast_now, hit.slow_now)
        for hit in _crosses_in_spell(member, bars, params)
    ]


def plan_buy_signals(
    member: PoolMember,
    bars: list[IntradayBar],
    params: RuleParams,
) -> tuple[list[MovingAverageCross], list[MovingAverageCross], list[MovingAverageCross], list[CarryForwardBuy]]:
    """Split spell crosses into before the window, inside it, and after it.

    Also returns at most one carry-forward per session: a morning cross whose
    fast MA is still strictly above the slow MA on the first bar inside the
    window. A fresh cross on that same bar is left in the inside list and is
    not also carried.
    """
    crosses = _crosses_in_spell(member, bars, params)
    if not crosses:
        return [], [], [], []
    start, end = _window_clocks(params)
    before: list[MovingAverageCross] = []
    inside: list[MovingAverageCross] = []
    after: list[MovingAverageCross] = []
    for hit in crosses:
        clock = bars[hit.index].end_time.time().replace(second=0, microsecond=0)
        if start <= clock <= end:
            inside.append(hit)
        elif clock < start:
            before.append(hit)
        else:
            after.append(hit)

    closes = [bar.close for bar in bars]
    fast_ma = sma(closes, params.buy_fast_period)
    slow_ma = sma(closes, params.buy_slow_period)
    carries: list[CarryForwardBuy] = []
    seen_days: set[date] = set()
    for hit in before:
        day = bars[hit.index].end_time.date()
        if day in seen_days:
            continue
        seen_days.add(day)
        first = _first_window_index(bars, day, start, end)
        if first is None or not buy_window_contains(member, bars[first].end_time):
            continue
        if any(item.index == first for item in inside):
            continue
        now_fast, now_slow = fast_ma[first], slow_ma[first]
        if now_fast is None or now_slow is None or not now_fast > now_slow:
            continue
        prev_fast = fast_ma[first - 1] if first else None
        prev_slow = slow_ma[first - 1] if first else None
        if prev_fast is None or prev_slow is None:
            prev_fast, prev_slow = now_fast, now_slow
        source = max(
            (item for item in before if bars[item.index].end_time.date() == day),
            key=lambda item: item.index,
        )
        carries.append(
            CarryForwardBuy(
                index=first,
                fast_prev=prev_fast,
                slow_prev=prev_slow,
                fast_now=now_fast,
                slow_now=now_slow,
                cross_index=source.index,
            )
        )
    return before, inside, after, carries


def _crosses_in_spell(
    member: PoolMember,
    bars: list[IntradayBar],
    params: RuleParams,
) -> list[MovingAverageCross]:
    if not bars:
        return []
    closes = [bar.close for bar in bars]
    fast_ma = sma(closes, params.buy_fast_period)
    slow_ma = sma(closes, params.buy_slow_period)
    hits: list[MovingAverageCross] = []
    for index in golden_cross_indexes(closes, params.buy_fast_period, params.buy_slow_period):
        if not buy_window_contains(member, bars[index].end_time):
            continue
        prev_fast = fast_ma[index - 1]
        prev_slow = slow_ma[index - 1]
        now_fast = fast_ma[index]
        now_slow = slow_ma[index]
        assert prev_fast is not None and prev_slow is not None
        assert now_fast is not None and now_slow is not None
        hits.append(
            MovingAverageCross(
                index=index,
                fast_prev=prev_fast,
                slow_prev=prev_slow,
                fast_now=now_fast,
                slow_now=now_slow,
            )
        )
    return hits


def _window_clocks(params: RuleParams) -> tuple[time, time]:
    return parse_clock(params.buy_window_start), parse_clock(params.buy_window_end)


def _first_window_index(bars: list[IntradayBar], day: date, start: time, end: time) -> int | None:
    for index, bar in enumerate(bars):
        if bar.end_time.date() != day:
            continue
        clock = bar.end_time.time().replace(second=0, microsecond=0)
        if start <= clock <= end:
            return index
    return None
