"""Market regime for 上证综指 and the A-share average price.

好 / good for one series means the session close is at or above its MA,
including an exact touch (``close >= MA``). The MA's slope is not part of
the test unless ``require_ma_not_declining`` is set.

The two series are scored independently. Observe-pool entry ignores them.
A buy alert requires both series to be 好 on the session of the 15-minute bar.
A missing series is not 好.
"""

from __future__ import annotations

from datetime import date

from app.domain.indicators import sma
from app.domain.models import AveragePriceSeries, DailyBar, RegimeLeg, RegimeSnapshot


def is_regime_good(
    close: float,
    ma: float,
    ma_prev: float | None = None,
    *,
    require_ma_not_declining: bool = False,
) -> bool:
    """好 when ``close >= ma``. The declining-MA gate is optional and defaults off."""
    if close < ma:
        return False
    if not require_ma_not_declining:
        return True
    if ma_prev is None:
        return False
    return ma >= ma_prev


def market_is_risk_on(snapshot: RegimeSnapshot) -> bool:
    """True when 上证综指 and the A-share average are both 好.

    ``good is True`` rejects a weak reading and an unavailable series.
    """
    return snapshot.index.good is True and snapshot.average_price.good is True


def evaluate_regime_leg(
    *,
    role: str,
    source: str,
    detail: str,
    bars: list[DailyBar],
    as_of: date,
    ma_period: int,
    symbol: str | None = None,
    sample_size: int | None = None,
    require_ma_not_declining: bool = False,
) -> RegimeLeg:
    by_date = {bar.trade_date: bar for bar in bars}
    bar = by_date.get(as_of)
    if bar is None:
        return _unavailable(role, source, detail, ma_period, symbol, as_of, "No bar on the signal date.")
    ordered = [item for item in bars if item.trade_date <= as_of]
    ordered.sort(key=lambda item: item.trade_date)
    closes = [item.close for item in ordered]
    averages = sma(closes, ma_period)
    ma = averages[-1] if averages else None
    ma_prev = averages[-2] if len(averages) >= 2 else None
    if ma is None or (require_ma_not_declining and ma_prev is None):
        needed = ma_period + 1 if require_ma_not_declining else ma_period
        return _unavailable(
            role,
            source,
            detail,
            ma_period,
            symbol,
            as_of,
            f"Need at least {needed} sessions to score the regime.",
        )
    return RegimeLeg(
        role=role,  # type: ignore[arg-type]
        source=source,
        symbol=symbol,
        detail=detail,
        status="ok",
        as_of=as_of,
        close=bar.close,
        ma=ma,
        ma_prev=ma_prev,
        ma_period=ma_period,
        good=is_regime_good(
            bar.close,
            ma,
            ma_prev,
            require_ma_not_declining=require_ma_not_declining,
        ),
        sample_size=sample_size,
    )


def build_regime_snapshot(
    *,
    index_bars: list[DailyBar],
    index_symbol: str,
    average_price: AveragePriceSeries | None,
    as_of: date,
    ma_period: int,
    require_ma_not_declining: bool = False,
) -> RegimeSnapshot:
    index_leg = evaluate_regime_leg(
        role="index",
        source="index",
        detail=(
            f"Index {index_symbol} (上证综指 when this is 000001.SH). "
            "Both this series and the average price must be 好 for a buy alert. "
            "Pool entry does not use them."
        ),
        bars=index_bars,
        as_of=as_of,
        ma_period=ma_period,
        symbol=index_symbol,
        require_ma_not_declining=require_ma_not_declining,
    )
    if average_price is None or not average_price.bars:
        average_leg = _unavailable(
            "average_price",
            average_price.source if average_price else "equal_weight_proxy",
            average_price.detail if average_price else "Average-price series was not produced.",
            ma_period,
            average_price.symbol if average_price else None,
            as_of,
            "Average-price series is empty.",
        )
    else:
        sample = average_price.sample_size_by_date.get(as_of.isoformat())
        average_leg = evaluate_regime_leg(
            role="average_price",
            source=average_price.source,
            detail=average_price.detail,
            bars=average_price.bars,
            as_of=as_of,
            ma_period=ma_period,
            symbol=average_price.symbol,
            sample_size=sample,
            require_ma_not_declining=require_ma_not_declining,
        )
    return RegimeSnapshot(index=index_leg, average_price=average_leg)


def _unavailable(
    role: str,
    source: str,
    detail: str,
    ma_period: int,
    symbol: str | None,
    as_of: date | None,
    reason: str,
) -> RegimeLeg:
    text = detail if not reason else f"{detail} {reason}".strip()
    return RegimeLeg(
        role=role,  # type: ignore[arg-type]
        source=source,
        symbol=symbol,
        detail=text,
        status="unavailable",
        as_of=as_of,
        close=None,
        ma=None,
        ma_prev=None,
        ma_period=ma_period,
        good=None,
    )
