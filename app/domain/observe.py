"""Observe-pool entry on the daily chart.

A symbol enters on session T only when every check below is true. Entry is
automatic. There is no manual confirm, and there is no "decline of X% over Y
days" rule — the decline is the volume-down day that also prints an N-day low.

Pattern, with N = ``new_low_lookback`` (default 20) and K = ``consecutive_bottom_days``
(default 3):

1. Session V = T - K is the volume-down day (放量下跌):
   yin candle (close < open), volume >= ``volume_multiplier`` times the prior
   ``volume_avg_lookback`` average (the day itself is excluded), and the low is
   a fresh N-day low.
2. BIAS divergence is measured on V. BIAS = (close - MA) / MA. Price made an
   N-day low, and BIAS did not (BIAS is not strictly below the prior N sessions).
3. The next K sessions (the last K sessions, ending at T) each have
   close <= stage_low * (1 + bottom_zone_ratio) and volume >= the same multiple
   of their own prior average. The boundary is inclusive.
4. Stage low (阶段低点) on a session is the lowest low of the last N sessions,
   including that session. It is not a separate decline-wave low. N is the same
   parameter as the new-low lookback.
5. RSI(period) on T is strictly below ``rsi_threshold`` and strictly above the
   previous session's RSI.
6. None of the last ``no_new_low_days`` sessions (default 3, i.e. T-2, T-1, T)
   printed a fresh N-day low. With the defaults, the climax new low sits on V,
   immediately before that window. A fresh low inside the window blocks entry
   even when volume, RSI, and BIAS all pass.

Market regime is not an input to this function.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.domain.indicators import (
    bias_series,
    in_bottom_zone,
    is_strict_new_low,
    mean,
    rsi_wilder,
    rolling_min,
)
from app.domain.models import DailyBar, RuleParams

FAILED_INSUFFICIENT = "insufficient_history"

_CHECK_CODES = {
    "volume_down_yin": "volume_down_not_yin",
    "volume_down_volume": "volume_down_volume",
    "volume_down_new_low": "volume_down_not_new_low",
    "bias_divergence": "bias_divergence",
    "bottom_zone": "bottom_zone",
    "bottom_day_volume": "bottom_day_volume",
    "no_recent_new_low": "recent_new_low",
    "rsi_below_threshold": "rsi_level",
    "rsi_rising": "rsi_rising",
}


@dataclass
class ObserveEvaluation:
    qualified: bool
    failed: list[str]
    checks: dict[str, bool]
    signal_index: int
    volume_down_index: int | None
    stage_low: float | None
    indicators: dict[str, Any] = field(default_factory=dict)


def evaluate_observe_entry(
    bars: list[DailyBar],
    params: RuleParams,
    end: int | None = None,
) -> ObserveEvaluation:
    """Evaluate whether the bar at `end` (default: the last bar) completes entry."""
    index = len(bars) - 1 if end is None else end
    if index < 0 or index >= len(bars):
        return _insufficient(index, None, "Signal index is outside the series.")

    bottom_days = params.consecutive_bottom_days
    volume_down_index = index - bottom_days
    if not _history_is_long_enough(index, volume_down_index, params):
        return _insufficient(
            index,
            volume_down_index if volume_down_index >= 0 else None,
            "Not enough sessions before the volume-down day to compute volume, RSI, MA, and the new-low window.",
        )

    closes = [bar.close for bar in bars]
    lows = [bar.low for bar in bars]
    volumes = [bar.volume for bar in bars]
    rsi = rsi_wilder(closes, params.rsi_period)
    bias = bias_series(closes, params.bias_ma_period)
    stage_lows = rolling_min(lows, params.new_low_lookback)

    volume_down = bars[volume_down_index]
    prior_volume = volumes[volume_down_index - params.volume_avg_lookback : volume_down_index]
    average_volume = mean(prior_volume)
    price_new_low = is_strict_new_low(lows, volume_down_index, params.new_low_lookback)
    bias_ok, bias_value, bias_prior_min = _bias_divergence(
        bias, volume_down_index, params.new_low_lookback, price_new_low
    )

    checks: dict[str, bool] = {
        "volume_down_yin": volume_down.close < volume_down.open,
        "volume_down_volume": average_volume > 0 and volume_down.volume >= params.volume_multiplier * average_volume,
        "volume_down_new_low": price_new_low,
        "bias_divergence": bias_ok,
    }

    bottom_details: list[dict[str, Any]] = []
    zone_ok = True
    volume_ok = True
    for cursor in range(volume_down_index + 1, index + 1):
        stage = stage_lows[cursor]
        close = bars[cursor].close
        inside = stage is not None and in_bottom_zone(close, stage, params.bottom_zone_ratio)
        window = volumes[cursor - params.volume_avg_lookback : cursor]
        avg = mean(window)
        vol_pass = avg > 0 and bars[cursor].volume >= params.volume_multiplier * avg
        if not inside:
            zone_ok = False
        if not vol_pass:
            volume_ok = False
        bottom_details.append(
            {
                "trade_date": bars[cursor].trade_date.isoformat(),
                "open": bars[cursor].open,
                "high": bars[cursor].high,
                "low": bars[cursor].low,
                "close": close,
                "volume": bars[cursor].volume,
                "average_volume": avg,
                "stage_low": stage,
                "zone_limit": None if stage is None else stage * (1.0 + params.bottom_zone_ratio),
                "in_zone": inside,
                "volume_ok": vol_pass,
                "is_new_low": is_strict_new_low(lows, cursor, params.new_low_lookback),
            }
        )
    checks["bottom_zone"] = zone_ok
    checks["bottom_day_volume"] = volume_ok

    recent_start = index - params.no_new_low_days + 1
    recent_dates: list[str] = []
    recent_hit = False
    for cursor in range(recent_start, index + 1):
        hit = is_strict_new_low(lows, cursor, params.new_low_lookback)
        recent_dates.append(bars[cursor].trade_date.isoformat())
        if hit:
            recent_hit = True
    checks["no_recent_new_low"] = not recent_hit

    rsi_now = rsi[index]
    rsi_prev = rsi[index - 1]
    checks["rsi_below_threshold"] = rsi_now is not None and rsi_now < params.rsi_threshold
    checks["rsi_rising"] = (
        rsi_now is not None and rsi_prev is not None and rsi_now > rsi_prev
    )

    stage_low = stage_lows[index]
    failed = [_CHECK_CODES[name] for name, passed in checks.items() if not passed]
    ma_value = None
    if bias_value is not None and volume_down.close != 0:
        # BIAS = (close - MA) / MA => MA = close / (1 + BIAS)
        denom = 1.0 + bias_value
        if denom != 0:
            ma_value = volume_down.close / denom

    indicators: dict[str, Any] = {
        "stage_low": stage_low,
        "bottom_zone_limit": None if stage_low is None else stage_low * (1.0 + params.bottom_zone_ratio),
        "bottom_zone_ratio": params.bottom_zone_ratio,
        "new_low_lookback": params.new_low_lookback,
        "volume_down": {
            "trade_date": volume_down.trade_date.isoformat(),
            "open": volume_down.open,
            "high": volume_down.high,
            "low": volume_down.low,
            "close": volume_down.close,
            "volume": volume_down.volume,
            "amount": volume_down.amount,
            "average_volume": average_volume,
            "volume_ratio": None if average_volume == 0 else volume_down.volume / average_volume,
            "is_yin": checks["volume_down_yin"],
            "is_new_low": price_new_low,
            "bias": bias_value,
            "bias_prior_min": bias_prior_min,
            "ma": ma_value,
            "bias_ma_period": params.bias_ma_period,
        },
        "bottom_days": bottom_details,
        "rsi": rsi_now,
        "rsi_prev": rsi_prev,
        "rsi_period": params.rsi_period,
        "rsi_threshold": params.rsi_threshold,
        "no_new_low_days": params.no_new_low_days,
        "recent_window": recent_dates,
        "recent_new_low": recent_hit,
        "checks": checks,
    }
    return ObserveEvaluation(
        qualified=not failed,
        failed=failed,
        checks=checks,
        signal_index=index,
        volume_down_index=volume_down_index,
        stage_low=stage_low,
        indicators=indicators,
    )


def _history_is_long_enough(index: int, volume_down_index: int, params: RuleParams) -> bool:
    if volume_down_index < 0 or index <= volume_down_index:
        return False
    if volume_down_index < params.volume_avg_lookback:
        return False
    if volume_down_index < params.new_low_lookback:
        return False
    earliest_bias = volume_down_index - params.new_low_lookback
    if earliest_bias < params.bias_ma_period - 1:
        return False
    if index < params.rsi_period or index - params.no_new_low_days + 1 < 0:
        return False
    # Each bottom day also needs a prior volume window.
    first_bottom = volume_down_index + 1
    if first_bottom < params.volume_avg_lookback:
        return False
    return True


def _bias_divergence(
    bias: list[float | None],
    index: int,
    lookback: int,
    price_new_low: bool,
) -> tuple[bool, float | None, float | None]:
    value = bias[index]
    window = bias[index - lookback : index]
    if value is None or any(item is None for item in window):
        return False, value, None
    prior_min = min(item for item in window if item is not None)
    if not price_new_low:
        return False, value, prior_min
    made_bias_low = value < prior_min - 1e-12
    return (not made_bias_low), value, prior_min


def _insufficient(index: int, volume_down_index: int | None, reason: str) -> ObserveEvaluation:
    checks = {name: False for name in _CHECK_CODES}
    return ObserveEvaluation(
        qualified=False,
        failed=[FAILED_INSUFFICIENT],
        checks=checks,
        signal_index=index,
        volume_down_index=volume_down_index,
        stage_low=None,
        indicators={"reason": reason, "checks": checks},
    )
