"""Scanner-level coverage: filters, pool life, buy gating, regime, recompute."""

from app.data.sample import (
    HAPPY_BUY_SYMBOLS,
    OUTSIDE_ZONE_SYMBOL,
    RECENT_NEW_LOW_SYMBOL,
    STAGE_LOW_EXIT_SYMBOL,
    SUPPRESSED_BUY_SYMBOL,
    TURNOVER_REJECT_SYMBOL,
    build_sample_dataset,
)
from app.domain.calendar import inclusive_sessions
from app.data.synthetic import (
    build_golden_cross_intraday,
    build_qualifying_daily,
    build_trend_daily,
)
from app.domain.buy import golden_cross_indexes
from app.domain.models import AveragePriceSeries, Instrument, MarketDataset, RuleParams
from app.services.replay import run_replay


def _index(dates, drift=0.002, start=3500.0):
    return build_trend_daily(dates, start_price=start, drift=drift)


def _average(dates, drift: float, *, start: float = 20.0, detail: str = "test series") -> AveragePriceSeries:
    return AveragePriceSeries(
        source="symbol",
        symbol="000985.SH",
        detail=detail,
        bars=build_trend_daily(dates, start_price=start, drift=drift),
        sample_size_by_date={day.isoformat(): 80 for day in dates},
    )


def _scan(dataset: MarketDataset, params: RuleParams | None = None):
    if params is None:
        params = RuleParams()
        loaded = dataset.average_price
        if loaded is not None and loaded.source == "symbol" and loaded.symbol:
            params = params.with_updates(average_price_mode="symbol", average_price_symbol=loaded.symbol)
    return run_replay(dataset, params, data_source="memory")


def _dataset(instruments, dates, *, index_drift=0.002, average=None, index_symbol="000001.SH"):
    if average is None:
        average = _average(dates, drift=0.003, detail="test uptrend")
    return MarketDataset(
        instruments=instruments,
        index_symbol=index_symbol,
        index_bars=_index(dates, drift=index_drift),
        average_price=average,
    )


def test_sample_universe_pool_and_buy_gating():
    dataset = build_sample_dataset()
    result = _scan(dataset)
    active = {member.symbol for member in result.pool if member.status == "active"}
    assert active == set(HAPPY_BUY_SYMBOLS) | {SUPPRESSED_BUY_SYMBOL}
    blocked = {
        "688001.SH",
        "830799.BJ",
        "002003.SZ",
        "000004.SZ",
        "159001.SZ",
        TURNOVER_REJECT_SYMBOL,
        "000002.SZ",
        RECENT_NEW_LOW_SYMBOL,
        OUTSIDE_ZONE_SYMBOL,
    }
    assert active.isdisjoint(blocked)
    buy_symbols = {alert.symbol for alert in result.alerts if alert.alert_type == "buy"}
    observe_symbols = {alert.symbol for alert in result.alerts if alert.alert_type == "observe"}
    assert buy_symbols == set(HAPPY_BUY_SYMBOLS)
    assert observe_symbols == active | {STAGE_LOW_EXIT_SYMBOL}
    # 000002 carries a 15-minute golden cross and still must not buy: it never entered.
    weak = next(item for item in dataset.instruments if item.symbol == "000002.SZ")
    assert golden_cross_indexes([bar.close for bar in weak.intraday], 5, 20)
    assert "000002.SZ" not in buy_symbols


def test_sample_keeps_three_buys_and_a_later_market_block():
    dataset = build_sample_dataset()
    result = _scan(dataset)
    calendar = [bar.trade_date for bar in dataset.index_bars]
    buys = [alert for alert in result.alerts if alert.alert_type == "buy"]
    assert {alert.symbol for alert in buys} == set(HAPPY_BUY_SYMBOLS)
    assert len(buys) == 3
    assert len({alert.trade_date for alert in buys}) == 1
    buy_day = buys[0].trade_date
    for alert in buys:
        assert alert.blocked_by_market is False
        assert alert.block_reason is None
        assert alert.block_label is None
        _assert_regime_fields(alert.regime_snapshot, index_good=True, average_good=True)

    suppressed = [alert for alert in result.alerts if alert.alert_type == "buy_suppressed"]
    assert result.suppressed_buy_alerts == len(suppressed)
    timed = [alert for alert in suppressed if alert.blocked_by_time]
    assert len(timed) == 1
    assert timed[0].symbol == "000001.SZ"
    assert timed[0].block_reason == "time"
    assert timed[0].block_label == "被时间条件拦住"
    assert timed[0].blocked_by_market is False
    market = [alert for alert in suppressed if alert.symbol == SUPPRESSED_BUY_SYMBOL]
    assert len(market) == 1
    blocked = market[0]
    assert blocked.symbol == SUPPRESSED_BUY_SYMBOL
    assert blocked.trade_date != buy_day
    assert blocked.trade_date > buy_day
    assert blocked.blocked_by_market is True
    assert blocked.block_reason == "market"
    assert blocked.block_label == "被市场条件拦住"
    assert blocked.market_snapshot.timeframe == "15m"
    assert blocked.market_snapshot.indicators["blocked_by_market"] is True
    assert blocked.rule_id == "buy.v1.ma_golden_cross_15m"
    _assert_regime_fields(blocked.regime_snapshot, index_good=False, average_good=True)
    member = next(item for item in result.pool if item.symbol == SUPPRESSED_BUY_SYMBOL)
    assert member.status == "active"
    assert inclusive_sessions(calendar, member.entered_on, blocked.trade_date) <= 10
    assert blocked.trade_date > member.entered_on
    # The latest session is 好 again, so the three buys are not the current regime.
    assert result.regime is not None
    _assert_regime_fields(result.regime, index_good=True, average_good=True)
    assert result.regime.index.as_of != blocked.trade_date


def test_sample_shows_why_names_stay_out_and_who_breaks_the_stage_low():
    dataset = build_sample_dataset()
    result = _scan(dataset)
    pool_symbols = {member.symbol for member in result.pool}
    assert TURNOVER_REJECT_SYMBOL not in pool_symbols
    assert RECENT_NEW_LOW_SYMBOL not in pool_symbols
    assert OUTSIDE_ZONE_SYMBOL not in pool_symbols
    by_symbol = {row.symbol: row for row in result.rejections}
    assert SUPPRESSED_BUY_SYMBOL not in by_symbol
    assert STAGE_LOW_EXIT_SYMBOL not in by_symbol

    turnover = by_symbol[TURNOVER_REJECT_SYMBOL]
    assert turnover.reasons == ["turnover_below"]
    assert turnover.summary == "成交额均值低于门槛"
    assert turnover.detail["average_turnover"] < turnover.detail["min_avg_turnover"]
    assert turnover.detail["below_threshold"] is True

    recent = by_symbol[RECENT_NEW_LOW_SYMBOL]
    assert recent.reasons == ["recent_new_low"]
    assert recent.summary == "近端仍在创新低"
    assert recent.detail["recent_new_low"] is True
    assert recent.detail["checks"]["no_recent_new_low"] is False
    assert recent.detail["no_new_low_days"] == 3

    zone = by_symbol[OUTSIDE_ZONE_SYMBOL]
    assert zone.reasons == ["bottom_zone"]
    assert zone.summary == "放量不在底部区间"
    assert zone.detail["checks"]["bottom_zone"] is False
    assert zone.detail["checks"]["bottom_day_volume"] is True
    assert zone.detail["volume_expanded_outside_zone"] is True

    exited = next(member for member in result.pool if member.symbol == STAGE_LOW_EXIT_SYMBOL)
    assert exited.status == "exited_stage_low"
    assert exited.exit_reason == "close_below_stage_low"
    assert exited.exit_close is not None
    assert exited.exit_close < exited.stage_low
    assert exited.exited_on is not None
    assert any(alert.alert_type == "observe" and alert.symbol == STAGE_LOW_EXIT_SYMBOL for alert in result.alerts)
    assert not any(alert.alert_type == "buy" and alert.symbol == STAGE_LOW_EXIT_SYMBOL for alert in result.alerts)
    assert not any(
        alert.alert_type == "buy_suppressed" and alert.symbol == STAGE_LOW_EXIT_SYMBOL for alert in result.alerts
    )


def test_alerts_carry_rule_market_param_and_regime_snapshots():
    result = _scan(build_sample_dataset())
    assert result.alerts
    for alert in result.alerts:
        assert alert.rule_id in {"observe.v1.entry", "buy.v1.ma_golden_cross_15m"}
        assert alert.market_snapshot.trigger_bar.close > 0
        assert alert.market_snapshot.kline_context
        assert alert.param_snapshot["volume_multiplier"] == 1.5
        assert alert.param_snapshot["new_low_lookback"] == 20
        assert alert.param_snapshot["no_new_low_days"] == 3
        assert alert.param_snapshot["bottom_zone_ratio"] == 0.10
        assert alert.regime_snapshot.index.status == "ok"
        assert alert.regime_snapshot.index.close is not None
        assert alert.regime_snapshot.index.ma is not None
        assert alert.regime_snapshot.average_price.close is not None
        assert alert.regime_snapshot.average_price.ma is not None
        assert alert.regime_snapshot.average_price.good is not None
        if alert.alert_type == "buy":
            assert alert.regime_snapshot.risk_on is True
            assert alert.regime_snapshot.index.good is True
            assert alert.regime_snapshot.average_price.good is True
    observe = next(alert for alert in result.alerts if alert.alert_type == "observe" and alert.symbol == "000001.SZ")
    assert observe.market_snapshot.timeframe == "1d"
    assert observe.market_snapshot.indicators["rsi"] < 30
    assert observe.market_snapshot.indicators["stage_low"] > 0
    buy = next(alert for alert in result.alerts if alert.alert_type == "buy" and alert.symbol == "000001.SZ")
    assert buy.market_snapshot.timeframe == "15m"
    assert buy.market_snapshot.indicators["fast_period"] == 5
    assert buy.market_snapshot.indicators["slow_period"] == 20
    assert buy.market_snapshot.indicators["periods_are"] == "15-minute bars, not trading days"


def _crossed_qualifier(label: str):
    built = build_qualifying_daily()
    intraday = build_golden_cross_intraday(
        warmup_dates=[built.dates[built.signal_index - 1], built.dates[built.signal_index]],
        cross_date=built.dates[built.signal_index + 1],
    )
    assert golden_cross_indexes([bar.close for bar in intraday], 5, 20)
    instrument = Instrument(symbol="000001.SZ", name=label, daily=built.bars, intraday=intraday)
    return built, instrument


def _assert_regime_fields(regime, *, index_good: bool, average_good: bool):
    assert regime.index.status == "ok"
    assert regime.average_price.status == "ok"
    assert regime.index.good is index_good
    assert regime.average_price.good is average_good
    assert regime.risk_on is (index_good and average_good)
    assert regime.index.symbol == "000001.SH"
    assert regime.index.symbol != "000300.SH"
    assert regime.index.close is not None and regime.index.ma is not None and regime.index.ma_prev is not None
    assert regime.average_price.close is not None and regime.average_price.ma is not None
    assert regime.average_price.ma_prev is not None


def test_weak_market_still_enters_the_pool_but_blocks_the_buy():
    built, instrument = _crossed_qualifier("弱市样本")
    result = _scan(
        _dataset(
            [instrument],
            built.dates,
            index_drift=-0.004,
            average=_average(built.dates, drift=-0.004, detail="both weak"),
        )
    )
    member = next(item for item in result.pool if item.symbol == "000001.SZ")
    assert member.status == "active"
    _assert_regime_fields(member.regime_snapshot, index_good=False, average_good=False)
    observes = [alert for alert in result.alerts if alert.alert_type == "observe"]
    assert observes
    _assert_regime_fields(observes[0].regime_snapshot, index_good=False, average_good=False)
    assert result.buy_alerts == 0
    suppressed = [alert for alert in result.alerts if alert.alert_type == "buy_suppressed"]
    assert suppressed
    assert result.suppressed_buy_alerts == len(suppressed)
    assert len(suppressed) == 1
    blocked = suppressed[0]
    assert blocked.blocked_by_market is True
    assert blocked.blocked_by_time is False
    assert blocked.block_reason == "market"
    assert blocked.block_label == "被市场条件拦住"
    assert blocked.market_snapshot.timeframe == "15m"
    assert blocked.market_snapshot.indicators["blocked_by_market"] is True
    _assert_regime_fields(blocked.regime_snapshot, index_good=False, average_good=False)


def test_one_series_risk_on_does_not_emit_a_buy_alert():
    built, instrument = _crossed_qualifier("单边偏多")
    index_only = _scan(
        _dataset(
            [instrument],
            built.dates,
            index_drift=0.004,
            average=_average(built.dates, drift=-0.004, detail="average weak"),
        )
    )
    assert any(item.status == "active" for item in index_only.pool)
    assert index_only.buy_alerts == 0
    observe = next(alert for alert in index_only.alerts if alert.alert_type == "observe")
    _assert_regime_fields(observe.regime_snapshot, index_good=True, average_good=False)
    blocked = next(alert for alert in index_only.alerts if alert.alert_type == "buy_suppressed")
    assert blocked.blocked_by_market is True
    assert blocked.blocked_by_time is False
    assert blocked.block_label == "被市场条件拦住"
    _assert_regime_fields(blocked.regime_snapshot, index_good=True, average_good=False)

    average_only = _scan(
        _dataset(
            [instrument],
            built.dates,
            index_drift=-0.004,
            average=_average(built.dates, drift=0.004, detail="average strong"),
        )
    )
    assert any(item.status == "active" for item in average_only.pool)
    assert average_only.buy_alerts == 0
    observe = next(alert for alert in average_only.alerts if alert.alert_type == "observe")
    _assert_regime_fields(observe.regime_snapshot, index_good=False, average_good=True)
    blocked = next(alert for alert in average_only.alerts if alert.alert_type == "buy_suppressed")
    assert blocked.blocked_by_market is True
    _assert_regime_fields(blocked.regime_snapshot, index_good=False, average_good=True)


def test_both_series_risk_on_emits_a_buy_alert_with_the_snapshot():
    built, instrument = _crossed_qualifier("双偏多")
    result = _scan(
        _dataset(
            [instrument],
            built.dates,
            index_drift=0.004,
            average=_average(built.dates, drift=0.004, detail="both strong"),
        )
    )
    assert any(item.status == "active" for item in result.pool)
    buys = [alert for alert in result.alerts if alert.alert_type == "buy"]
    assert len(buys) == 1
    assert result.suppressed_buy_alerts == 0
    assert buys[0].blocked_by_market is False
    assert buys[0].block_reason is None
    _assert_regime_fields(buys[0].regime_snapshot, index_good=True, average_good=True)
    assert buys[0].market_snapshot.timeframe == "15m"
    assert buys[0].market_snapshot.indicators["fast_period"] == 5
    assert buys[0].market_snapshot.indicators["slow_period"] == 20
    assert buys[0].rule_id == "buy.v1.ma_golden_cross_15m"


def test_buy_does_not_recheck_daily_conditions():
    built = build_qualifying_daily()
    bars = [bar.model_copy() for bar in built.bars]
    for index in range(built.signal_index + 1, len(bars)):
        bars[index] = bars[index].model_copy(update={"open": 80, "high": 82, "low": 79, "close": 81, "volume": 1_000_000})
    intraday = build_golden_cross_intraday(
        warmup_dates=[built.dates[built.signal_index - 1], built.dates[built.signal_index]],
        cross_date=built.dates[built.signal_index + 1],
    )
    dataset = _dataset(
        [Instrument(symbol="000001.SZ", name="反弹", daily=bars, intraday=intraday)],
        built.dates,
    )
    result = _scan(dataset)
    observe = next(alert for alert in result.alerts if alert.alert_type == "observe")
    assert observe.market_snapshot.indicators["rsi"] < 30
    assert any(bar.close == 81 for bar in bars)
    assert any(alert.alert_type == "buy" for alert in result.alerts)


def test_not_in_pool_means_no_buy_even_with_a_golden_cross():
    built = build_qualifying_daily()
    daily = build_trend_daily(built.dates, start_price=20, drift=0.001)
    intraday = build_golden_cross_intraday(
        warmup_dates=built.dates[-3:-1],
        cross_date=built.dates[-1],
    )
    assert golden_cross_indexes([bar.close for bar in intraday], 5, 20)
    dataset = _dataset(
        [Instrument(symbol="000001.SZ", name="无观察", daily=daily, intraday=intraday)],
        built.dates,
    )
    result = _scan(dataset)
    assert result.pool == []
    assert result.buy_alerts == 0
    assert result.observe_alerts == 0


def test_early_exit_on_close_below_stage_low_stops_later_buys():
    built = build_qualifying_daily(n=100, signal_index=70)
    stage = built.stage_low
    bars = [bar.model_copy() for bar in built.bars]
    exit_index = built.signal_index + 2
    bars[exit_index] = bars[exit_index].model_copy(
        update={"open": stage - 0.02, "high": stage - 0.01, "low": stage - 0.08, "close": stage - 0.01}
    )
    later = build_golden_cross_intraday(
        warmup_dates=[built.dates[exit_index - 1], built.dates[exit_index]],
        cross_date=built.dates[exit_index + 1],
    )
    dataset = _dataset(
        [Instrument(symbol="000001.SZ", name="跌破", daily=bars, intraday=later)],
        built.dates,
    )
    result = _scan(dataset)
    spell = next(member for member in result.pool if member.symbol == "000001.SZ")
    assert spell.status == "exited_stage_low"
    assert spell.exit_reason == "close_below_stage_low"
    assert result.buy_alerts == 0

    # A cross on the exit session itself is still inside the window; the next session is not.
    on_exit_day = build_golden_cross_intraday(
        warmup_dates=[built.dates[exit_index - 2], built.dates[exit_index - 1]],
        cross_date=built.dates[exit_index],
    )
    before = build_golden_cross_intraday(
        warmup_dates=[built.dates[built.signal_index - 1], built.dates[built.signal_index]],
        cross_date=built.dates[built.signal_index + 1],
    )
    held = _scan(
        _dataset(
            [Instrument(symbol="000001.SZ", name="跌破", daily=bars, intraday=before)],
            built.dates,
        )
    )
    assert held.buy_alerts == 1
    assert any(
        alert.trade_date == built.dates[built.signal_index + 1]
        for alert in held.alerts
        if alert.alert_type == "buy"
    )
    # The exit session is still inside the buy window; the break is known at the close.
    same_day = _scan(
        _dataset(
            [Instrument(symbol="000001.SZ", name="跌破", daily=bars, intraday=on_exit_day)],
            built.dates,
        )
    )
    assert same_day.buy_alerts == 1
    assert any(alert.trade_date == built.dates[exit_index] for alert in same_day.alerts if alert.alert_type == "buy")


def test_close_equal_to_stage_low_does_not_exit_during_replay():
    built = build_qualifying_daily(n=80, signal_index=70)
    stage = built.stage_low
    bars = [bar.model_copy() for bar in built.bars]
    index = built.signal_index + 2
    bars[index] = bars[index].model_copy(update={"open": stage, "high": stage, "low": stage, "close": stage})
    result = _scan(_dataset([Instrument(symbol="000001.SZ", name="持平", daily=bars)], built.dates))
    spell = result.pool[0]
    assert spell.status == "active"
    assert spell.stage_low == stage


def test_ten_trading_day_expiry_blocks_the_next_sessions_buy():
    built = build_qualifying_daily(n=100, signal_index=70)
    last_day = built.signal_index + 9
    after = built.signal_index + 10
    allowed = build_golden_cross_intraday(
        warmup_dates=[built.dates[last_day - 2], built.dates[last_day - 1]],
        cross_date=built.dates[last_day],
    )
    too_late = build_golden_cross_intraday(
        warmup_dates=[built.dates[after - 2], built.dates[after - 1]],
        cross_date=built.dates[after],
    )
    allowed_result = _scan(
        _dataset([Instrument(symbol="000001.SZ", name="到期", daily=built.bars, intraday=allowed)], built.dates)
    )
    late_result = _scan(
        _dataset([Instrument(symbol="000001.SZ", name="到期", daily=built.bars, intraday=too_late)], built.dates)
    )
    assert any(alert.alert_type == "buy" and alert.trade_date == built.dates[last_day] for alert in allowed_result.alerts)
    assert late_result.buy_alerts == 0
    assert any(member.status == "expired" for member in late_result.pool)


def test_parameter_changes_recompute_pool_and_alerts():
    dataset = _dataset(
        [Instrument(symbol="000001.SZ", name="重算", daily=build_qualifying_daily().bars)],
        build_qualifying_daily().dates,
    )
    first = _scan(dataset, RuleParams())
    assert any(member.status == "active" and member.symbol == "000001.SZ" for member in first.pool)
    assert first.observe_alerts == 1
    blocked = _scan(dataset, RuleParams().with_updates(no_new_low_days=20))
    assert blocked.pool == []
    assert blocked.observe_alerts == 0
    tightened = _scan(dataset, RuleParams().with_updates(bottom_zone_ratio=0.01))
    assert tightened.pool == []
    huge_volume = _scan(dataset, RuleParams().with_updates(volume_multiplier=10))
    assert huge_volume.pool == []
    illiquid = _scan(dataset, RuleParams().with_updates(min_avg_turnover=500_000_000))
    assert illiquid.pool == []
    restored = _scan(dataset, RuleParams())
    assert restored.observe_alerts == 1
    assert restored.alerts[0].param_snapshot["no_new_low_days"] == 3
    assert restored.alerts[0].param_snapshot["bottom_zone_ratio"] == 0.10


def test_missing_turnover_skips_the_symbol():
    built = build_qualifying_daily(amount=None)
    result = _scan(_dataset([Instrument(symbol="000001.SZ", name="缺额", daily=built.bars)], built.dates))
    assert result.pool == []
    assert any(warning.code == "missing_turnover" and warning.symbol == "000001.SZ" for warning in result.warnings)


def test_missing_bars_do_not_invent_an_alert():
    dates = build_qualifying_daily().dates
    result = _scan(_dataset([Instrument(symbol="000001.SZ", name="空", daily=[])], dates))
    assert result.pool == []
    assert result.alerts == []
    assert any(warning.code == "missing_bars" for warning in result.warnings)
