"""Next-day floating-profit sell alert.

A sell prompt exists only when the user recorded that they took a buy, and the
next trading session is in profit versus that recorded price. The record is a
note. It does not submit an order.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Callable

from app.domain.calendar import session_close
from app.domain.models import (
    NEXT_DAY_PNL_LABEL,
    TAKEN_BUY_LABEL,
    Alert,
    BarSnapshot,
    DailyBar,
    Instrument,
    IntradayBar,
    MarketSnapshot,
    NextDayPnL,
    RegimeSnapshot,
    RuleParams,
    TakenBuy,
)
from app.safety import SELL_RULE_ID

RegimeLookup = Callable[[date], RegimeSnapshot]


def next_trading_day(calendar: list[date], day: date) -> date | None:
    for item in calendar:
        if item > day:
            return item
    return None


def evaluate_taken_buy(
    position: TakenBuy,
    *,
    calendar: list[date],
    instrument: Instrument | None,
    params: RuleParams,
    param_snapshot: dict,
    regime_for: RegimeLookup,
) -> tuple[NextDayPnL, Alert | None]:
    """Return the position view and a sell alert when the next session is in profit.

    The reference price is the last 15-minute close of the next session when
    those bars exist, otherwise that session's daily close. Profit has to be
    strictly greater than ``sell_min_profit_ratio``. A flat session is not a sell.
    """
    name = position.name or (None if instrument is None else instrument.name)
    next_day = next_trading_day(calendar, position.bought_at.date())
    reference = None if instrument is None or next_day is None else _reference_bar(instrument, next_day)
    next_price = None
    source = None
    pnl = None
    pnl_ratio = None
    profitable = None
    alert = None
    sell_id = None
    if reference is not None and next_day is not None:
        bar, source = reference
        next_price = bar.close
        pnl = next_price - position.price
        pnl_ratio = pnl / position.price
        # Floating profit is any gain. The sell reminder can require a larger ratio.
        profitable = pnl > 0
        if pnl_ratio > params.sell_min_profit_ratio:
            sell_id = f"{SELL_RULE_ID}:{position.symbol}:{next_day.isoformat()}"
            alert = _sell_alert(
                position,
                name=name or position.symbol,
                next_day=next_day,
                bar=bar,
                source=source,
                pnl=pnl,
                pnl_ratio=pnl_ratio,
                param_snapshot=param_snapshot,
                regime=regime_for(next_day),
                params=params,
                alert_id=sell_id,
                context=_session_context(instrument, next_day) if instrument is not None else [bar],
            )
    view = NextDayPnL(
        symbol=position.symbol,
        name=name,
        label=TAKEN_BUY_LABEL,
        bought_at=position.bought_at,
        price=position.price,
        alert_id=position.alert_id,
        recorded_at=position.recorded_at,
        next_trade_date=next_day,
        next_price=next_price,
        next_price_source=source,
        pnl=pnl,
        pnl_ratio=pnl_ratio,
        pnl_label=NEXT_DAY_PNL_LABEL,
        profitable=profitable,
        sell_alert_id=sell_id,
    )
    return view, alert


def _reference_bar(instrument: Instrument, day: date) -> tuple[BarSnapshot, str] | None:
    intraday = [bar for bar in instrument.intraday if bar.end_time.date() == day]
    if intraday:
        last = max(intraday, key=lambda bar: bar.end_time)
        return _intraday_snapshot(last), "intraday_close"
    for bar in instrument.daily:
        if bar.trade_date == day:
            return _daily_snapshot(bar), "daily_close"
    return None


def _session_context(instrument: Instrument | None, day: date) -> list[BarSnapshot]:
    if instrument is None:
        return []
    intraday = [bar for bar in instrument.intraday if bar.end_time.date() == day]
    if intraday:
        intraday.sort(key=lambda bar: bar.end_time)
        return [_intraday_snapshot(bar) for bar in intraday[-16:]]
    for bar in instrument.daily:
        if bar.trade_date == day:
            return [_daily_snapshot(bar)]
    return []


def _sell_alert(
    position: TakenBuy,
    *,
    name: str,
    next_day: date,
    bar: BarSnapshot,
    source: str,
    pnl: float,
    pnl_ratio: float,
    param_snapshot: dict,
    regime: RegimeSnapshot,
    params: RuleParams,
    alert_id: str,
    context: list[BarSnapshot],
) -> Alert:
    triggered_at = bar.end_time or session_close(next_day)
    snapshot = MarketSnapshot(
        timeframe="15m" if source == "intraday_close" else "1d",
        trigger_bar=bar,
        indicators={
            "position_label": TAKEN_BUY_LABEL,
            "pnl_label": NEXT_DAY_PNL_LABEL,
            "buy_price": position.price,
            "bought_at": position.bought_at.isoformat(timespec="minutes"),
            "buy_alert_id": position.alert_id,
            "next_price": bar.close,
            "next_price_source": source,
            "pnl": pnl,
            "pnl_ratio": pnl_ratio,
            "sell_min_profit_ratio": params.sell_min_profit_ratio,
        },
        kline_context=context or [bar],
    )
    return Alert(
        id=alert_id,
        rule_id=SELL_RULE_ID,
        alert_type="sell",
        symbol=position.symbol,
        name=name,
        triggered_at=triggered_at,
        trade_date=next_day,
        market_snapshot=snapshot,
        param_snapshot=param_snapshot,
        regime_snapshot=regime,
    )


def _daily_snapshot(bar: DailyBar) -> BarSnapshot:
    return BarSnapshot(
        trade_date=bar.trade_date,
        end_time=session_close(bar.trade_date),
        open=bar.open,
        high=bar.high,
        low=bar.low,
        close=bar.close,
        volume=bar.volume,
        amount=bar.amount,
    )


def _intraday_snapshot(bar: IntradayBar) -> BarSnapshot:
    return BarSnapshot(
        end_time=bar.end_time,
        trade_date=bar.end_time.date(),
        open=bar.open,
        high=bar.high,
        low=bar.low,
        close=bar.close,
        volume=bar.volume,
        amount=bar.amount,
    )
