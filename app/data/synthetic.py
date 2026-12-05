"""Deterministic daily and 15-minute series for tests and the sample provider.

The qualifying path is a long decline (RSI pinned at the floor), a volume-down
day whose low undercuts the trend while the close only softens (so BIAS does
not make a new low), then three high-volume sessions inside the bottom zone.
The third of those sessions closes exactly 10% above the stage low.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from app.domain.calendar import session_bar_ends, weekday_dates
from app.domain.models import DailyBar, IntradayBar


@dataclass
class BuiltSeries:
    bars: list[DailyBar]
    dates: list[date]
    signal_index: int
    volume_down_index: int
    stage_low: float


def build_qualifying_daily(
    *,
    n: int = 90,
    signal_index: int = 84,
    amount: float | None = 80_000_000.0,
    base_volume: float = 1_000_000.0,
    spike_volume: float = 3_000_000.0,
    start: date | None = None,
) -> BuiltSeries:
    if signal_index < 3 or signal_index >= n:
        raise ValueError("signal_index must sit inside the series with room for the volume-down day")
    dates = weekday_dates(start or date(2024, 1, 2), n)
    volume_down_index = signal_index - 3
    opens = [0.0] * n
    highs = [0.0] * n
    lows = [0.0] * n
    closes = [0.0] * n

    price = 40.0
    for i in range(volume_down_index):
        opens[i] = price
        closes[i] = price * 0.985
        highs[i] = price
        lows[i] = closes[i]
        price = closes[i]

    previous = closes[volume_down_index - 1]
    # Mild yin close so BIAS stays off its low; the wick prints the N-day low.
    opens[volume_down_index] = previous
    closes[volume_down_index] = previous * 0.997
    lows[volume_down_index] = previous * 0.70
    highs[volume_down_index] = previous
    stage = lows[volume_down_index]

    # Last close is exactly 10% above the stage low. Earlier closes stay inside
    # and step up so RSI can rise without leaving the zone.
    for offset, multiple in enumerate((1.090, 1.095, 1.100), start=1):
        cursor = volume_down_index + offset
        closes[cursor] = stage * multiple
        opens[cursor] = stage * (multiple - 0.005)
        lows[cursor] = stage * 1.02
        highs[cursor] = stage * (multiple + 0.005)

    for cursor in range(signal_index + 1, n):
        closes[cursor] = stage * 1.05
        opens[cursor] = stage * 1.045
        lows[cursor] = stage * 1.03
        highs[cursor] = stage * 1.06

    bars: list[DailyBar] = []
    for i, day in enumerate(dates):
        high = max(highs[i], opens[i], closes[i], lows[i])
        low = min(lows[i], opens[i], closes[i])
        volume = spike_volume if volume_down_index <= i <= signal_index else base_volume
        bars.append(
            DailyBar(
                trade_date=day,
                open=opens[i],
                high=high,
                low=low,
                close=closes[i],
                volume=volume,
                amount=amount,
            )
        )
    return BuiltSeries(
        bars=bars,
        dates=dates,
        signal_index=signal_index,
        volume_down_index=volume_down_index,
        stage_low=stage,
    )


def build_trend_daily(
    dates: list[date],
    *,
    start_price: float,
    drift: float,
    amount: float | None = 80_000_000.0,
    volume: float = 1_000_000.0,
) -> list[DailyBar]:
    """Steady fractional drift. Positive drift is an uptrend; negative is a decline."""
    bars: list[DailyBar] = []
    price = start_price
    for day in dates:
        close = price * (1.0 + drift)
        open_ = price
        high = max(open_, close) * (1.001 if drift >= 0 else 1.0)
        low = min(open_, close) * (0.999 if drift >= 0 else 1.0)
        bars.append(
            DailyBar(
                trade_date=day,
                open=open_,
                high=max(high, open_, close, low),
                low=min(low, open_, close),
                close=close,
                volume=volume,
                amount=amount,
            )
        )
        price = close
    return bars


def build_golden_cross_intraday(
    *,
    warmup_dates: list[date],
    cross_date: date,
    base_price: float = 10.0,
    jump: float = 1.2,
) -> list[IntradayBar]:
    """Flat 15-minute bars, then one bar that crosses MA5 above MA20.

    Two warmup sessions (32 bars) are enough for a 20-bar average. A 5-day
    average expressed as 5 * 16 bars would not be ready, which is how tests
    tell the periods apart.
    """
    bars: list[IntradayBar] = []
    for day in warmup_dates:
        for end in session_bar_ends(day):
            bars.append(_flat_bar(end, base_price))
    jumped = False
    for end in session_bar_ends(cross_date):
        price = base_price * jump if not jumped else base_price * jump
        if not jumped:
            bars.append(_flat_bar(end, base_price * jump))
            jumped = True
        else:
            bars.append(_flat_bar(end, price))
    return bars


def _flat_bar(end, price: float) -> IntradayBar:
    return IntradayBar(
        end_time=end,
        open=price,
        high=price,
        low=price,
        close=price,
        volume=100_000.0,
        amount=price * 100_000.0,
    )
