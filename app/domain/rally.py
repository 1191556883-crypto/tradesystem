"""Display-only afternoon rally annotation.

午后涨幅 is the change from the morning close (default 11:30) to the trigger
price. It is computed for the symbol and for 上证综指 (000001.SH). The 已大涨
flag describes the name. It does not emit or suppress a buy.
"""

from __future__ import annotations

from datetime import datetime, time

from app.domain.calendar import parse_clock
from app.domain.models import (
    RALLY_LABEL,
    RALLY_LABEL_QUIET,
    AfternoonRally,
    IntradayBar,
    RuleParams,
)

SHANGHAI_COMPOSITE = "000001.SH"


def measure_afternoon_rally(
    *,
    stock_bars: list[IntradayBar],
    index_bars: list[IntradayBar],
    index_series_symbol: str,
    trigger_time: datetime,
    trigger_price: float,
    params: RuleParams,
) -> AfternoonRally:
    """Measure 午后涨幅 at ``trigger_time``.

    The annotation is applicable once the trigger is at or after the morning
    close. Earlier bars, such as a 09:45 cross, leave the changes null so the
    workbench does not treat them as an afternoon move.
    """
    baseline_clock = parse_clock(params.afternoon_rally_baseline)
    trigger_clock = trigger_time.time().replace(second=0, microsecond=0)
    applicable = trigger_clock >= baseline_clock
    day = trigger_time.date()
    symbol_baseline = _close_at(stock_bars, day, baseline_clock) if applicable else None
    symbol_change = _change(trigger_price, symbol_baseline) if applicable else None
    index_baseline = None
    index_price = None
    index_change = None
    if applicable and index_series_symbol == SHANGHAI_COMPOSITE:
        index_baseline = _close_at(index_bars, day, baseline_clock)
        index_price = _close_at_or_before(index_bars, trigger_time)
        index_change = _change(index_price, index_baseline)
    threshold = params.afternoon_rally_threshold
    symbol_rallied = _at_or_above(symbol_change, threshold)
    index_rallied = _at_or_above(index_change, threshold)
    rallied = symbol_rallied
    label = None
    if applicable and rallied is not None:
        label = RALLY_LABEL if rallied else RALLY_LABEL_QUIET
    return AfternoonRally(
        threshold=threshold,
        baseline_time=params.afternoon_rally_baseline,
        applicable=applicable,
        symbol_baseline=symbol_baseline,
        symbol_price=trigger_price if applicable else None,
        symbol_change=symbol_change,
        index_symbol=SHANGHAI_COMPOSITE,
        index_baseline=index_baseline,
        index_price=index_price,
        index_change=index_change,
        symbol_rallied=symbol_rallied,
        index_rallied=index_rallied,
        rallied=rallied,
        label=label,
    )


def _change(price: float | None, baseline: float | None) -> float | None:
    if price is None or baseline is None or baseline <= 0:
        return None
    return (price - baseline) / baseline


def _at_or_above(change: float | None, threshold: float) -> bool | None:
    if change is None:
        return None
    return change >= threshold - 1e-9


def _close_at(bars: list[IntradayBar], day, clock: time) -> float | None:
    for bar in bars:
        stamp = bar.end_time
        if stamp.date() == day and stamp.time().replace(second=0, microsecond=0) == clock:
            return bar.close
    return None


def _close_at_or_before(bars: list[IntradayBar], when: datetime) -> float | None:
    chosen: IntradayBar | None = None
    for bar in bars:
        if bar.end_time.date() != when.date() or bar.end_time > when:
            continue
        if chosen is None or bar.end_time > chosen.end_time:
            chosen = bar
    return None if chosen is None else chosen.close
