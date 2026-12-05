"""Market regime for the index and the A-share average price.

偏多 / good for one series means both of the following on that series alone:

* the session close is strictly above its MA
* that MA is not declining versus the previous session (MA today >= MA yesterday)

The two series are scored independently. Observe-pool entry ignores them.
A buy alert requires both series to be 偏多 on the session of the 15-minute bar.
A missing series is not 偏多.
"""

from __future__ import annotations

from datetime import date

from app.domain.indicators import sma
from app.domain.models import AveragePriceSeries, DailyBar, RegimeLeg, RegimeSnapshot


def is_regime_good(close: float, ma: float, ma_prev: float) -> bool:
    return close > ma and ma >= ma_prev


def market_is_risk_on(snapshot: RegimeSnapshot) -> bool:
    """True when 沪深300 and the A-share average are both 偏多.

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
) -> RegimeLeg:
    by_date = {bar.trade_date: bar for bar in bars}
    bar = by_date.get(as_of)
    if bar is None:
        return _unavailable(role, source, detail, ma_period, symbol, as_of, "No bar on the signal date.")
    ordered = [item for item in bars if item.trade_date <= as_of]
    ordered.sort(key=lambda item: item.trade_date)
    closes = [item.close for item in ordered]
    averages = sma(closes, ma_period)
    if len(averages) < 2 or averages[-1] is None or averages[-2] is None:
        return _unavailable(
            role,
            source,
            detail,
            ma_period,
            symbol,
            as_of,
            f"Need at least {ma_period + 1} sessions to score the regime.",
        )
    ma = averages[-1]
    ma_prev = averages[-2]
    assert ma is not None and ma_prev is not None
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
        good=is_regime_good(bar.close, ma, ma_prev),
        sample_size=sample_size,
    )


def build_regime_snapshot(
    *,
    index_bars: list[DailyBar],
    index_symbol: str,
    average_price: AveragePriceSeries | None,
    as_of: date,
    ma_period: int,
) -> RegimeSnapshot:
    index_leg = evaluate_regime_leg(
        role="index",
        source="index",
        detail=(
            f"Index {index_symbol}. Both this series and the average price must be 偏多 "
            "for a buy alert. Pool entry does not use them."
        ),
        bars=index_bars,
        as_of=as_of,
        ma_period=ma_period,
        symbol=index_symbol,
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
        )
    snapshot = RegimeSnapshot(index=index_leg, average_price=average_leg)
    return snapshot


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
