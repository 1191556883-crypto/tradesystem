"""Replay daily entry/exit and 15-minute buy alerts from a loaded dataset.

Changing parameters and running this again is the recompute. Regime snapshots
are attached to pool rows and to every alert. They do not decide observe-pool
entry. A buy alert is emitted only when both series are 好; otherwise the
cross is kept and marked blocked by the market.
"""

from __future__ import annotations

from collections import Counter
from datetime import date, datetime
from typing import Any, Callable

from app.data.average_price import EQUAL_WEIGHT_DETAIL, EQUAL_WEIGHT_SOURCE, build_equal_weight
from app.domain.buy import buy_crosses_for_spell
from app.domain.calendar import session_close, shift_sessions
from app.domain.models import (
    MARKET_BLOCK_LABEL,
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
    PoolMember,
    RegimeSnapshot,
    RuleParams,
    ScanResult,
)
from app.domain.observe import evaluate_observe_entry
from app.domain.pool import PoolBook, annotate_tenure
from app.domain.regime import build_regime_snapshot, market_is_risk_on
from app.domain.universe import LiquidityStatus, classify_instrument, liquidity_status
from app.safety import BUY_RULE_ID, OBSERVE_RULE_ID

IntradayLoader = Callable[[list[str]], dict[str, list[IntradayBar]]]

_DEGRADED = {"provider_unavailable", "universe_unavailable"}


def run_replay(
    dataset: MarketDataset,
    params: RuleParams,
    *,
    data_source: str,
    intraday: dict[str, list[IntradayBar]] | None = None,
    load_intraday: IntradayLoader | None = None,
    now: datetime | None = None,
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
        return _empty(data_source, warnings, now)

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
        for index, fast_prev, slow_prev, fast_now, slow_now in buy_crosses_for_spell(spell, bars, params):
            bar = bars[index]
            regime = regime_on(bar.end_time.date())
            alert = _buy_alert(
                spell,
                bar,
                bars,
                index,
                fast_prev,
                slow_prev,
                fast_now,
                slow_now,
                param_snapshot,
                regime,
                params,
                blocked_by_market=not market_is_risk_on(regime),
            )
            alerts[alert.id] = alert

    as_of = calendar[-1]
    for spell in book.spells:
        annotate_tenure(spell, as_of, calendar, params.pool_ttl_trading_days)

    entered = {spell.symbol for spell in book.spells}
    rejection_rows = sorted(
        (item for item in latest_rejections.values() if item.symbol not in entered),
        key=lambda item: item.symbol,
    )
    pool = sorted(book.spells, key=lambda item: (item.entered_on, item.symbol), reverse=True)
    ordered_alerts = sorted(alerts.values(), key=lambda item: item.triggered_at, reverse=True)
    active = sum(1 for item in pool if item.status == "active")
    return ScanResult(
        scanned_at=now or datetime.now(),
        data_source=data_source,
        status="degraded" if any(item.code in _DEGRADED for item in warnings) else "ok",
        as_of=as_of,
        universe_size=len(included),
        pool_active=active,
        observe_alerts=sum(1 for item in ordered_alerts if item.alert_type == "observe"),
        buy_alerts=sum(1 for item in ordered_alerts if item.alert_type == "buy"),
        suppressed_buy_alerts=sum(1 for item in ordered_alerts if item.alert_type == "buy_suppressed"),
        warnings=warnings,
        latest_day_rejections=dict(rejections),
        rejections=rejection_rows,
        regime=regime_on(as_of),
        pool=pool,
        alerts=ordered_alerts,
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
) -> Alert:
    start = max(0, index - 39)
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
        },
        kline_context=[_intraday_snapshot(item) for item in bars[start : index + 1]],
    )
    stamp = bar.end_time.isoformat(timespec="minutes")
    return Alert(
        id=f"{BUY_RULE_ID}:{spell.symbol}:{stamp}",
        rule_id=BUY_RULE_ID,
        alert_type="buy_suppressed" if blocked_by_market else "buy",
        blocked_by_market=blocked_by_market,
        block_reason="market" if blocked_by_market else None,
        block_label=MARKET_BLOCK_LABEL if blocked_by_market else None,
        symbol=spell.symbol,
        name=spell.name,
        triggered_at=bar.end_time,
        trade_date=bar.end_time.date(),
        market_snapshot=snapshot,
        param_snapshot=param_snapshot,
        regime_snapshot=regime,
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


def _empty(data_source: str, warnings: list[DataWarning], now: datetime | None) -> ScanResult:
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
