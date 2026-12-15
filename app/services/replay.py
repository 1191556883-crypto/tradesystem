"""Replay daily entry/exit, 15-minute buy alerts, and next-day sell alerts.

Changing parameters and running this again is the recompute. Regime snapshots
are attached to pool rows and to every alert. They do not decide observe-pool
entry. A buy alert is emitted only inside the afternoon window, and only when
both series are 好 at that moment. A cross outside the window is kept and
marked blocked by time. A cross inside the window while either series is not
好 is kept and marked blocked by the market. A morning cross that is still in
effect at the first in-window bar is carried forward to that bar.

Sell alerts are reminders. They are emitted only for a recorded taken buy
whose next session is in floating profit. Recording a buy does not submit an
order.
"""

from __future__ import annotations

from collections import Counter
from datetime import date, datetime
from typing import Any, Callable

from app.data.average_price import EQUAL_WEIGHT_DETAIL, EQUAL_WEIGHT_SOURCE, build_equal_weight
from app.domain.buy import CarryForwardBuy, MovingAverageCross, plan_buy_signals
from app.domain.calendar import latest_closed_trading_day, session_close, shanghai_now, shift_sessions
from app.domain.models import (
    MARKET_BLOCK_LABEL,
    TIME_BLOCK_LABEL,
    AfternoonRally,
    Alert,
    AveragePriceSeries,
    BarSnapshot,
    DailyBar,
    DataWarning,
    EntryRejection,
    IntradayBar,
    Instrument,
    MarketDataset,
    MarketSnapshot,
    NextDayPnL,
    PoolMember,
    RegimeSnapshot,
    RuleParams,
    ScanResult,
    TakenBuy,
)
from app.domain.rally import measure_afternoon_rally
from app.domain.sell import evaluate_taken_buy
from app.domain.session import SessionVerdict, judge_session
from app.domain.observe import evaluate_observe_entry
from app.domain.pool import PoolBook, annotate_tenure
from app.domain.regime import build_regime_snapshot, market_is_risk_on
from app.domain.universe import LiquidityStatus, classify_instrument, liquidity_status
from app.safety import BUY_RULE_ID, OBSERVE_RULE_ID

IntradayLoader = Callable[[list[str]], dict[str, list[IntradayBar]]]

_DEGRADED = {"provider_unavailable", "universe_unavailable", "provider_rate_limited"}


def run_replay(
    dataset: MarketDataset,
    params: RuleParams,
    *,
    data_source: str,
    intraday: dict[str, list[IntradayBar]] | None = None,
    load_intraday: IntradayLoader | None = None,
    now: datetime | None = None,
    taken_buys: list[TakenBuy] | None = None,
    clock: datetime | None = None,
) -> ScanResult:
    warnings = list(dataset.warnings)
    param_snapshot = params.model_dump(mode="json")
    included: list[tuple[Instrument, str]] = []
    for instrument in dataset.instruments:
        prepared = _prepare(instrument)
        decision = classify_instrument(prepared, params)
        if not decision.include or decision.kind is None:
            continue
        if not prepared.daily:
            warnings.append(
                DataWarning(
                    code="missing_bars",
                    symbol=prepared.symbol,
                    message=f"{prepared.symbol} has no daily bars. No alert was created.",
                )
            )
            continue
        included.append((prepared, decision.kind))

    index_bars = list(dataset.index_bars)
    if dataset.index_symbol != params.index_symbol:
        warnings.append(
            DataWarning(
                code="index_mismatch",
                symbol=params.index_symbol,
                message=(
                    f"Loaded index is {dataset.index_symbol}, parameters ask for {params.index_symbol}. "
                    "The index regime is unavailable, so buy alerts are suppressed. Pool entry still runs."
                ),
            )
        )
        index_bars = []

    if index_bars:
        calendar = sorted({bar.trade_date for bar in index_bars})
    else:
        calendar = sorted({bar.trade_date for instrument, _kind in included for bar in instrument.daily})
        if calendar:
            warnings.append(
                DataWarning(
                    code="missing_index_calendar",
                    message=(
                        "Index sessions are missing. The calendar is the union of loaded daily bars. "
                        "Pool entry still runs. Buy alerts need both series 好, so they stay off until the index is available."
                    ),
                )
            )

    average = _resolve_average(dataset, params, included, warnings)
    stocks = [instrument for instrument, kind in included if kind == "stock"]
    if params.average_price_mode == "equal_weight_proxy":
        average = build_equal_weight(stocks)

    if not calendar:
        return _empty(data_source, warnings, now, clock)

    regime_cache: dict[date, RegimeSnapshot] = {}

    def regime_on(day: date) -> RegimeSnapshot:
        cached = regime_cache.get(day)
        if cached is None:
            cached = build_regime_snapshot(
                index_bars=index_bars,
                index_symbol=params.index_symbol,
                average_price=average,
                as_of=day,
                ma_period=params.regime_ma_period,
                require_ma_not_declining=params.regime_require_ma_not_declining,
            )
            regime_cache[day] = cached
        return cached

    book = PoolBook(params.pool_ttl_trading_days)
    alerts: dict[str, Alert] = {}
    rejections: Counter[str] = Counter()
    latest_rejections: dict[str, EntryRejection] = {}
    missing_turnover: set[str] = set()
    last_day = calendar[-1]
    series = {instrument.symbol: instrument for instrument, _kind in included}

    for day in calendar:
        book.begin_session(day, calendar)
        for symbol, instrument in series.items():
            bar_index = _index_on(instrument.daily, day)
            if bar_index is None:
                if day == last_day:
                    rejections["no_bar"] += 1
                continue
            if book.is_active(symbol):
                book.apply_close(symbol, day, instrument.daily[bar_index].close)
            if book.is_active(symbol) or book.exited_on_day(symbol, day):
                continue
            status = liquidity_status(instrument.daily, bar_index, params)
            if status == LiquidityStatus.MISSING and symbol not in missing_turnover:
                missing_turnover.add(symbol)
                warnings.append(
                    DataWarning(
                        code="missing_turnover",
                        symbol=symbol,
                        message=(
                            f"{symbol} is missing 成交额 on the turnover window. "
                            "Amount is not estimated from price × volume, so the symbol is not evaluated."
                        ),
                    )
                )
            if status != LiquidityStatus.PASS:
                if day == last_day:
                    rejections[status] += 1
                    latest_rejections[symbol] = _liquidity_rejection(
                        instrument, day, instrument.daily, bar_index, params, status
                    )
                continue
            evaluation = evaluate_observe_entry(instrument.daily, params, end=bar_index)
            if not evaluation.qualified or evaluation.stage_low is None:
                if day == last_day and evaluation.failed:
                    rejections[evaluation.failed[0]] += 1
                    latest_rejections[symbol] = _observe_rejection(instrument, day, evaluation)
                continue
            _enter(
                book,
                alerts,
                instrument,
                day,
                bar_index,
                evaluation.stage_low,
                evaluation.indicators,
                params,
                param_snapshot,
                regime_on(day),
                calendar,
            )

    intraday_map = {instrument.symbol: list(instrument.intraday) for instrument, _kind in included}
    if intraday:
        intraday_map.update(intraday)
    symbols = sorted({spell.symbol for spell in book.spells})
    if load_intraday is not None and symbols:
        try:
            loaded = load_intraday(symbols)
        except Exception as exc:  # noqa: BLE001 - provider boundary
            warnings.append(
                DataWarning(code="provider_error", message=f"15-minute load failed: {exc}")
            )
            loaded = {}
        for symbol, bars in loaded.items():
            if bars:
                intraday_map[symbol] = bars

    index_intraday = list(dataset.index_intraday)
    for spell in book.spells:
        bars = intraday_map.get(spell.symbol) or []
        if not bars:
            warnings.append(
                DataWarning(
                    code="missing_intraday",
                    symbol=spell.symbol,
                    message=(
                        f"No 15-minute bars for {spell.symbol}. "
                        "The observe alert stands and no buy alert was created."
                    ),
                )
            )
            continue
        before, inside, after, carries = plan_buy_signals(spell, bars, params)
        for hit in before + after:
            _store_buy(
                alerts,
                spell,
                bars,
                hit.index,
                hit,
                param_snapshot,
                regime_on(bars[hit.index].end_time.date()),
                params,
                index_intraday,
                dataset.index_symbol,
                blocked_by_time=True,
            )
        for hit in inside:
            regime = regime_on(bars[hit.index].end_time.date())
            _store_buy(
                alerts,
                spell,
                bars,
                hit.index,
                hit,
                param_snapshot,
                regime,
                params,
                index_intraday,
                dataset.index_symbol,
                blocked_by_market=not market_is_risk_on(regime),
            )
        for carry in carries:
            regime = regime_on(bars[carry.index].end_time.date())
            _store_buy(
                alerts,
                spell,
                bars,
                carry.index,
                carry,
                param_snapshot,
                regime,
                params,
                index_intraday,
                dataset.index_symbol,
                blocked_by_market=not market_is_risk_on(regime),
                carry=carry,
            )

    by_symbol = {
        instrument.symbol: instrument.model_copy(update={"intraday": intraday_map.get(instrument.symbol) or []})
        for instrument, _kind in included
    }
    positions: list[NextDayPnL] = []
    for position in taken_buys or []:
        instrument = by_symbol.get(position.symbol)
        view, sell = evaluate_taken_buy(
            position,
            calendar=calendar,
            instrument=instrument,
            params=params,
            param_snapshot=param_snapshot,
            regime_for=regime_on,
        )
        positions.append(view)
        if sell is not None:
            alerts[sell.id] = sell

    calendar_end = calendar[-1]
    for spell in book.spells:
        annotate_tenure(spell, calendar_end, calendar, params.pool_ttl_trading_days)

    entered = {spell.symbol for spell in book.spells}
    rejection_rows = sorted(
        (item for item in latest_rejections.values() if item.symbol not in entered),
        key=lambda item: item.symbol,
    )
    pool = sorted(book.spells, key=lambda item: (item.entered_on, item.symbol), reverse=True)
    ordered_alerts = sorted(alerts.values(), key=lambda item: item.triggered_at, reverse=True)
    verdict = _session_verdict(
        stocks=stocks,
        index_bars=index_bars,
        average=average,
        data_source=data_source,
        clock=clock,
    )
    if verdict.kind == "incomplete":
        warnings.append(DataWarning(code="session_incomplete", message=_incomplete_message(verdict)))
    elif verdict.kind == "stale":
        warnings.append(DataWarning(code="session_stale", message=_stale_message(verdict)))
    if verdict.blocks_buys:
        ordered_alerts = [item for item in ordered_alerts if item.alert_type != "buy"]
    active = sum(1 for item in pool if item.status == "active")
    if any(item.code in _DEGRADED for item in warnings):
        status = "degraded"
    elif verdict.kind == "incomplete":
        status = "incomplete"
    elif verdict.kind == "stale":
        status = "stale"
    else:
        status = "ok"
    return ScanResult(
        scanned_at=now or datetime.now(),
        data_source=data_source,
        status=status,
        as_of=verdict.displayed_as_of,
        stock_as_of=verdict.stock_as_of,
        index_as_of=verdict.index_as_of,
        average_as_of=verdict.average_as_of,
        dates_agree=verdict.dates_agree,
        latest_closed_trading_day=verdict.latest_closed_trading_day,
        index_daily_empty=verdict.index_daily_empty,
        universe_size=len(included),
        pool_active=active,
        observe_alerts=sum(1 for item in ordered_alerts if item.alert_type == "observe"),
        buy_alerts=sum(1 for item in ordered_alerts if item.alert_type == "buy"),
        suppressed_buy_alerts=sum(1 for item in ordered_alerts if item.alert_type == "buy_suppressed"),
        sell_alerts=sum(1 for item in ordered_alerts if item.alert_type == "sell"),
        warnings=warnings,
        latest_day_rejections=dict(rejections),
        rejections=rejection_rows,
        regime=regime_on(calendar_end),
        pool=pool,
        alerts=ordered_alerts,
        positions=positions,
    )


def _enter(
    book: PoolBook,
    alerts: dict[str, Alert],
    instrument: Instrument,
    day: date,
    bar_index: int,
    stage_low: float,
    indicators: dict[str, Any],
    params: RuleParams,
    param_snapshot: dict[str, Any],
    regime: RegimeSnapshot,
    calendar: list[date],
) -> None:
    bar = instrument.daily[bar_index]
    snapshot = MarketSnapshot(
        timeframe="1d",
        trigger_bar=_daily_snapshot(bar),
        indicators=indicators,
        kline_context=[_daily_snapshot(item) for item in instrument.daily[max(0, bar_index - 19) : bar_index + 1]],
    )
    alert_id = f"{OBSERVE_RULE_ID}:{instrument.symbol}:{day.isoformat()}"
    alert = Alert(
        id=alert_id,
        rule_id=OBSERVE_RULE_ID,
        alert_type="observe",
        symbol=instrument.symbol,
        name=instrument.name,
        triggered_at=session_close(day),
        trade_date=day,
        market_snapshot=snapshot,
        param_snapshot=param_snapshot,
        regime_snapshot=regime,
    )
    alerts[alert_id] = alert
    book.enter(
        PoolMember(
            symbol=instrument.symbol,
            name=instrument.name,
            status="active",
            rule_id=OBSERVE_RULE_ID,
            entered_on=day,
            last_active_on=shift_sessions(calendar, day, params.pool_ttl_trading_days - 1),
            stage_low=stage_low,
            entry_close=bar.close,
            market_snapshot=snapshot,
            param_snapshot=param_snapshot,
            regime_snapshot=regime,
            entry_alert_id=alert_id,
        )
    )


def _store_buy(
    alerts: dict[str, Alert],
    spell: PoolMember,
    bars: list[IntradayBar],
    index: int,
    hit: MovingAverageCross | CarryForwardBuy,
    param_snapshot: dict[str, Any],
    regime: RegimeSnapshot,
    params: RuleParams,
    index_intraday: list[IntradayBar],
    index_symbol: str,
    *,
    blocked_by_market: bool = False,
    blocked_by_time: bool = False,
    carry: CarryForwardBuy | None = None,
) -> None:
    bar = bars[index]
    rally = measure_afternoon_rally(
        stock_bars=bars,
        index_bars=index_intraday,
        index_series_symbol=index_symbol,
        trigger_time=bar.end_time,
        trigger_price=bar.close,
        params=params,
    )
    alert = _buy_alert(
        spell,
        bar,
        bars,
        index,
        hit.fast_prev,
        hit.slow_prev,
        hit.fast_now,
        hit.slow_now,
        param_snapshot,
        regime,
        params,
        blocked_by_market=blocked_by_market,
        blocked_by_time=blocked_by_time,
        carry=carry,
        rally=rally,
        cross_time=None if carry is None else bars[carry.cross_index].end_time,
    )
    alerts[alert.id] = alert


def _buy_alert(
    spell: PoolMember,
    bar: IntradayBar,
    bars: list[IntradayBar],
    index: int,
    fast_prev: float,
    slow_prev: float,
    fast_now: float,
    slow_now: float,
    param_snapshot: dict[str, Any],
    regime: RegimeSnapshot,
    params: RuleParams,
    blocked_by_market: bool = False,
    blocked_by_time: bool = False,
    carry: CarryForwardBuy | None = None,
    rally: AfternoonRally | None = None,
    cross_time: datetime | None = None,
) -> Alert:
    start = max(0, index - 39)
    carry_forward = carry is not None
    if blocked_by_time:
        alert_type = "buy_suppressed"
        block_reason = "time"
        block_label = TIME_BLOCK_LABEL
    elif blocked_by_market:
        alert_type = "buy_suppressed"
        block_reason = "market"
        block_label = MARKET_BLOCK_LABEL
    else:
        alert_type = "buy"
        block_reason = None
        block_label = None
    rally_payload = None if rally is None else rally.model_dump(mode="json")
    snapshot = MarketSnapshot(
        timeframe="15m",
        trigger_bar=_intraday_snapshot(bar),
        indicators={
            "ma_fast": fast_now,
            "ma_slow": slow_now,
            "ma_fast_prev": fast_prev,
            "ma_slow_prev": slow_prev,
            "fast_period": params.buy_fast_period,
            "slow_period": params.buy_slow_period,
            "bar_minutes": 15,
            "periods_are": "15-minute bars, not trading days",
            "pool_stage_low": spell.stage_low,
            "pool_entered_on": spell.entered_on.isoformat(),
            "blocked_by_market": blocked_by_market,
            "blocked_by_time": blocked_by_time,
            "carry_forward": carry_forward,
            "cross_at": None if cross_time is None else cross_time.isoformat(timespec="minutes"),
            "buy_window_start": params.buy_window_start,
            "buy_window_end": params.buy_window_end,
            "afternoon_rally": rally_payload,
        },
        kline_context=[_intraday_snapshot(item) for item in bars[start : index + 1]],
    )
    stamp = bar.end_time.isoformat(timespec="minutes")
    suffix = ":time" if blocked_by_time else (":carry" if carry_forward else "")
    return Alert(
        id=f"{BUY_RULE_ID}:{spell.symbol}:{stamp}{suffix}",
        rule_id=BUY_RULE_ID,
        alert_type=alert_type,
        blocked_by_market=blocked_by_market,
        blocked_by_time=blocked_by_time,
        block_reason=block_reason,
        block_label=block_label,
        symbol=spell.symbol,
        name=spell.name,
        triggered_at=bar.end_time,
        trade_date=bar.end_time.date(),
        market_snapshot=snapshot,
        param_snapshot=param_snapshot,
        regime_snapshot=regime,
        afternoon_rally=rally,
    )


_REASON_SUMMARY = {
    "turnover_below": "成交额均值低于门槛",
    "missing_turnover": "成交额缺失，不能评估",
    "short": "历史长度不够，无法计算成交额",
    "recent_new_low": "近端仍在创新低",
    "bottom_zone": "放量不在底部区间",
    "bottom_day_volume": "底部区间成交量不足",
    "volume_down_volume": "放量下跌的成交量不足",
    "volume_down_not_yin": "下跌当日不是阴线",
    "volume_down_not_new_low": "下跌当日没有创出新低",
    "bias_divergence": "BIAS 没有背离",
    "rsi_level": "RSI 没有低于低位阈值",
    "rsi_rising": "RSI 没有较前一日抬升",
    "insufficient_history": "历史长度不够",
}


def _summary(reasons: list[str]) -> str:
    parts = [_REASON_SUMMARY.get(reason, reason) for reason in reasons]
    return "；".join(parts) if parts else "未进入观察池"


def _liquidity_rejection(
    instrument: Instrument,
    day: date,
    bars: list[DailyBar],
    end: int,
    params: RuleParams,
    status: str,
) -> EntryRejection:
    lookback = params.turnover_lookback
    average: float | None = None
    if end + 1 >= lookback and end < len(bars):
        window = bars[end - lookback + 1 : end + 1]
        if window and all(bar.amount is not None for bar in window):
            average = sum(bar.amount or 0.0 for bar in window) / lookback
    if status == LiquidityStatus.BELOW:
        reasons = ["turnover_below"]
    elif status == LiquidityStatus.MISSING:
        reasons = ["missing_turnover"]
    else:
        reasons = [status]
    return EntryRejection(
        symbol=instrument.symbol,
        name=instrument.name,
        trade_date=day,
        reasons=reasons,
        summary=_summary(reasons),
        detail={
            "average_turnover": average,
            "min_avg_turnover": params.min_avg_turnover,
            "turnover_lookback": lookback,
            "below_threshold": average is not None and average < params.min_avg_turnover,
        },
    )


def _observe_rejection(instrument: Instrument, day: date, evaluation) -> EntryRejection:
    reasons = list(evaluation.failed)
    indicators = evaluation.indicators or {}
    checks = indicators.get("checks") or {}
    bottom_days = indicators.get("bottom_days") or []
    return EntryRejection(
        symbol=instrument.symbol,
        name=instrument.name,
        trade_date=day,
        reasons=reasons,
        summary=_summary(reasons),
        detail={
            "failed": reasons,
            "checks": checks,
            "stage_low": indicators.get("stage_low"),
            "bottom_zone_limit": indicators.get("bottom_zone_limit"),
            "bottom_zone_ratio": indicators.get("bottom_zone_ratio"),
            "bottom_days": bottom_days,
            "recent_new_low": indicators.get("recent_new_low"),
            "recent_window": indicators.get("recent_window"),
            "no_new_low_days": indicators.get("no_new_low_days"),
            "new_low_lookback": indicators.get("new_low_lookback"),
            "rsi": indicators.get("rsi"),
            "rsi_prev": indicators.get("rsi_prev"),
            "rsi_threshold": indicators.get("rsi_threshold"),
            "volume_expanded_outside_zone": any(
                bool(row.get("volume_ok")) and not bool(row.get("in_zone")) for row in bottom_days
            ),
        },
    )


def _resolve_average(
    dataset: MarketDataset,
    params: RuleParams,
    included: list[tuple[Instrument, str]],
    warnings: list[DataWarning],
) -> AveragePriceSeries:
    del included
    if params.average_price_mode == "symbol":
        loaded = dataset.average_price
        if (
            loaded
            and loaded.bars
            and loaded.symbol == params.average_price_symbol
        ):
            return loaded
        warnings.append(
            DataWarning(
                code="missing_average_price",
                symbol=params.average_price_symbol,
                message=(
                    "The configured average-price symbol is not in the loaded dataset. "
                    "That leg is unavailable, so the market is not 好 and buy alerts are suppressed. "
                    "Pool entry still runs."
                ),
            )
        )
        return AveragePriceSeries(
            source="symbol",
            symbol=params.average_price_symbol,
            detail="Configured average-price series is missing.",
            bars=[],
        )
    return AveragePriceSeries(source=EQUAL_WEIGHT_SOURCE, detail=EQUAL_WEIGHT_DETAIL, bars=[])


def _prepare(instrument: Instrument) -> Instrument:
    by_day: dict[date, DailyBar] = {}
    for bar in instrument.daily:
        by_day[bar.trade_date] = bar
    daily = [by_day[day] for day in sorted(by_day)]
    by_time = {}
    for bar in instrument.intraday:
        by_time[bar.end_time] = bar
    intraday = [by_time[stamp] for stamp in sorted(by_time)]
    return instrument.model_copy(update={"daily": daily, "intraday": intraday})


def _index_on(bars: list[DailyBar], day: date) -> int | None:
    for index, bar in enumerate(bars):
        if bar.trade_date == day:
            return index
    return None


def _daily_snapshot(bar: DailyBar) -> BarSnapshot:
    return BarSnapshot(
        trade_date=bar.trade_date,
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


def _last_date(bars: list[DailyBar]) -> date | None:
    if not bars:
        return None
    return max(bar.trade_date for bar in bars)


def _common_last_date(instruments: list[Instrument]) -> date | None:
    """The one date every stock ends on. Differing last bars are not a trading day."""
    if not instruments:
        return None
    lasts: set[date] = set()
    for instrument in instruments:
        last = _last_date(instrument.daily)
        if last is None:
            return None
        lasts.add(last)
        if len(lasts) > 1:
            return None
    return next(iter(lasts))


def _exchange_clock(data_source: str, clock: datetime | None) -> datetime | None:
    """Clock for a live scan. Sample data is not an exchange session.

    A memory replay of the V1 rules is judged against the exchange only when
    the caller passes ``clock``. AkShare always is. The sample book stays on
    its own dates so the bundled cases still show their buy alerts.
    """
    if data_source == "sample":
        return None
    if clock is not None:
        return clock
    if data_source == "akshare":
        return shanghai_now()
    return None


def _session_verdict(
    *,
    stocks: list[Instrument],
    index_bars: list[DailyBar],
    average: AveragePriceSeries | None,
    data_source: str,
    clock: datetime | None,
) -> SessionVerdict:
    exchange_clock = _exchange_clock(data_source, clock)
    return judge_session(
        stock_as_of=_common_last_date(stocks),
        index_as_of=_last_date(index_bars),
        average_as_of=None if average is None else _last_date(average.bars),
        index_daily_empty=not index_bars,
        latest_closed_trading_day=latest_closed_trading_day(exchange_clock),
        enforce_exchange_clock=exchange_clock is not None,
    )


def _iso(day: date | None) -> str:
    return "missing" if day is None else day.isoformat()


def _incomplete_message(verdict: SessionVerdict) -> str:
    empty = " The 上证综指 daily series is empty." if verdict.index_daily_empty else ""
    return (
        "Stock, 上证综指, and average-price dates are not one session "
        f"(stocks={_iso(verdict.stock_as_of)}, index={_iso(verdict.index_as_of)}, "
        f"average={_iso(verdict.average_as_of)}).{empty} "
        "This scan is incomplete. No buy alert was emitted."
    )


def _stale_message(verdict: SessionVerdict) -> str:
    return (
        f"Stock, 上证综指, and average-price dates agree on {_iso(verdict.stock_as_of)}, "
        f"which is earlier than the latest closed trading day {_iso(verdict.latest_closed_trading_day)}. "
        "This scan is stale. No buy alert was emitted."
    )


def _empty(data_source: str, warnings: list[DataWarning], now: datetime | None, clock: datetime | None) -> ScanResult:
    if not any(item.code == "universe_unavailable" for item in warnings):
        warnings.append(
            DataWarning(
                code="universe_unavailable",
                message="No trading calendar was available, so no signals were produced.",
            )
        )
    return ScanResult(
        scanned_at=now or datetime.now(),
        data_source=data_source,
        status="degraded",
        as_of=None,
        dates_agree=False,
        latest_closed_trading_day=latest_closed_trading_day(clock),
        index_daily_empty=True,
        universe_size=0,
        pool_active=0,
        observe_alerts=0,
        buy_alerts=0,
        warnings=warnings,
        latest_day_rejections={},
        regime=None,
        pool=[],
        alerts=[],
    )
