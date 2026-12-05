"""Price indicators used by the V1 rules. Pure functions, no I/O."""

from __future__ import annotations

import math


def sma(values: list[float], period: int) -> list[float | None]:
    """Simple moving average. Leading samples are ``None`` until `period` closes exist."""
    if period < 1:
        raise ValueError("SMA period must be >= 1")
    out: list[float | None] = [None] * len(values)
    running = 0.0
    for i, value in enumerate(values):
        running += value
        if i >= period:
            running -= values[i - period]
        if i >= period - 1:
            out[i] = running / period
    return out


def rsi_wilder(closes: list[float], period: int) -> list[float | None]:
    """Wilder RSI.

    The seed average uses the first `period` close-to-close changes. A flat
    stretch (no gain and no loss) yields ``None`` rather than a fake 50 or 100.
    An all-gain window is 100. An all-loss window is 0.
    """
    if period < 1:
        raise ValueError("RSI period must be >= 1")
    n = len(closes)
    out: list[float | None] = [None] * n
    if n <= period:
        return out
    gains = [0.0] * (n - 1)
    losses = [0.0] * (n - 1)
    for i in range(1, n):
        change = closes[i] - closes[i - 1]
        if change > 0:
            gains[i - 1] = change
        elif change < 0:
            losses[i - 1] = -change
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    out[period] = _rsi_from_averages(avg_gain, avg_loss)
    for i in range(period, n - 1):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period
        out[i + 1] = _rsi_from_averages(avg_gain, avg_loss)
    return out


def _rsi_from_averages(avg_gain: float, avg_loss: float) -> float | None:
    if avg_gain == 0 and avg_loss == 0:
        return None
    if avg_loss == 0:
        return 100.0
    if avg_gain == 0:
        return 0.0
    rs = avg_gain / avg_loss
    return 100.0 - (100.0 / (1.0 + rs))


def bias_series(closes: list[float], ma_period: int) -> list[float | None]:
    """BIAS = (close - MA) / MA. ``None`` until the MA exists or if MA is 0."""
    averages = sma(closes, ma_period)
    out: list[float | None] = [None] * len(closes)
    for i, ma in enumerate(averages):
        if ma is None or ma == 0:
            continue
        out[i] = (closes[i] - ma) / ma
    return out


def rolling_min(values: list[float], period: int) -> list[float | None]:
    out: list[float | None] = [None] * len(values)
    if period < 1:
        return out
    for i in range(period - 1, len(values)):
        out[i] = min(values[i - period + 1 : i + 1])
    return out


def is_strict_new_low(values: list[float], index: int, lookback: int) -> bool:
    """True when `values[index]` is strictly below the prior `lookback` values.

    Equality is not a new low. A tiny epsilon absorbs binary noise so a value
    that was copied forward is not treated as a fresh low.
    """
    if lookback < 1 or index < lookback or index >= len(values):
        return False
    prior = min(values[index - lookback : index])
    return values[index] < prior - 1e-12


def mean(values: list[float]) -> float:
    if not values:
        return 0.0
    return sum(values) / len(values)


def in_bottom_zone(price: float, stage_low: float, ratio: float) -> bool:
    """Inclusive upper band: ``price <= stage_low * (1 + ratio)``.

    Exactly ``ratio`` above the stage low is inside. Anything above that is out.
    There is no lower band; the early-exit rule handles a close under the stage low.
    """
    if stage_low <= 0 or not math.isfinite(price) or not math.isfinite(stage_low):
        return False
    limit = stage_low * (1.0 + ratio)
    return price < limit or math.isclose(price, limit, rel_tol=1e-9, abs_tol=1e-6)
