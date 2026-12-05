"""Buy alert: 5/20 golden cross on the 15-minute chart, while in the pool, while the market is 好.

The MA lengths are bar counts on the 15-minute series. They are not converted
from 5 and 20 trading days into bars. A symbol with no spell covering the bar
never produces a buy alert. The scanner emits the alert only when both
上证综指 and the A-share average are 好 on that session. A cross in a weak
market is kept as a blocked record instead of being dropped.
"""

from __future__ import annotations

from app.domain.indicators import sma
from app.domain.models import IntradayBar, PoolMember, RuleParams
from app.domain.pool import buy_window_contains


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


def buy_crosses_for_spell(
    member: PoolMember,
    bars: list[IntradayBar],
    params: RuleParams,
) -> list[tuple[int, float, float, float, float]]:
    """Crosses whose bar falls inside this spell's buy window.

    Each hit is ``(index, fast_prev, slow_prev, fast_now, slow_now)``.
    Daily observe conditions are intentionally not re-checked.
    """
    if not bars:
        return []
    closes = [bar.close for bar in bars]
    fast_ma = sma(closes, params.buy_fast_period)
    slow_ma = sma(closes, params.buy_slow_period)
    hits: list[tuple[int, float, float, float, float]] = []
    for index in golden_cross_indexes(closes, params.buy_fast_period, params.buy_slow_period):
        if not buy_window_contains(member, bars[index].end_time):
            continue
        prev_fast = fast_ma[index - 1]
        prev_slow = slow_ma[index - 1]
        now_fast = fast_ma[index]
        now_slow = slow_ma[index]
        assert prev_fast is not None and prev_slow is not None
        assert now_fast is not None and now_slow is not None
        hits.append((index, prev_fast, prev_slow, now_fast, now_slow))
    return hits
