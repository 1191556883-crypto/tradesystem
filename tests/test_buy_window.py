"""Afternoon buy window, carry-forward, and the display-only 午后涨幅 flag."""

from datetime import datetime, time

import pytest
from pydantic import ValidationError

from app.data.sample import build_sample_dataset
from app.data.synthetic import build_golden_cross_intraday, build_qualifying_daily, build_trend_daily
from app.domain.calendar import session_bar_ends
from app.domain.models import AveragePriceSeries, IntradayBar, Instrument, MarketDataset, RuleParams
from app.services.replay import run_replay


def _average(dates, drift: float) -> AveragePriceSeries:
    return AveragePriceSeries(
        source="symbol",
        symbol="000985.SH",
        detail="test series",
        bars=build_trend_daily(dates, start_price=20, drift=drift),
    )


def _index_day(day, morning: float, afternoon: float) -> list[IntradayBar]:
    bars: list[IntradayBar] = []
    for end in session_bar_ends(day):
        price = afternoon if end.time() >= time(13, 15) else morning
        bars.append(
            IntradayBar(
                end_time=end,
                open=price,
                high=price,
                low=price,
                close=price,
                volume=1_000.0,
                amount=price * 1_000.0,
            )
        )
    return bars


def _scan(
    intraday,
    *,
    index_drift=0.004,
    average_drift=0.004,
    params: RuleParams | None = None,
    index_intraday=None,
    daily_bars=None,
):
    built = build_qualifying_daily()
    params = params or RuleParams(average_price_mode="symbol", average_price_symbol="000985.SH")
    dataset = MarketDataset(
        instruments=[
            Instrument(
                symbol="000001.SZ",
                name="窗口",
                daily=built.bars if daily_bars is None else daily_bars,
                intraday=intraday,
            )
        ],
        index_symbol="000001.SH",
        index_bars=build_trend_daily(built.dates, start_price=3500, drift=index_drift),
        index_intraday=index_intraday or [],
        average_price=_average(built.dates, average_drift),
    )
    return built, run_replay(dataset, params, data_source="memory")


def _intraday(built, *, jump_at: time, jump: float = 1.2, extra_price: float | None = None):
    cross = built.dates[built.signal_index + 1]
    nxt = built.dates[built.signal_index + 2]
    return build_golden_cross_intraday(
        warmup_dates=[built.dates[built.signal_index - 1], built.dates[built.signal_index]],
        cross_date=cross,
        jump_at=jump_at,
        jump=jump,
        extra_dates=[nxt] if extra_price is not None else None,
        extra_price=extra_price,
    )


def test_default_window_is_thirteen_to_fifteen():
    params = RuleParams()
    assert params.buy_window_start == "13:00"
    assert params.buy_window_end == "15:00"
    assert params.afternoon_rally_threshold == 0.01
    assert params.afternoon_rally_baseline == "11:30"
    with pytest.raises(ValidationError):
        RuleParams(buy_window_start="15:00", buy_window_end="13:00")


def test_morning_cross_is_blocked_by_time_and_carried_after_thirteen():
    built = build_qualifying_daily()
    intraday = _intraday(built, jump_at=time(9, 45))
    _built, result = _scan(intraday)
    cross_day = built.dates[built.signal_index + 1]
    blocked = [alert for alert in result.alerts if alert.blocked_by_time]
    assert len(blocked) == 1
    assert blocked[0].alert_type == "buy_suppressed"
    assert blocked[0].block_reason == "time"
    assert blocked[0].block_label == "被时间条件拦住"
    assert blocked[0].blocked_by_market is False
    assert blocked[0].triggered_at == datetime.combine(cross_day, time(9, 45))
    buys = [alert for alert in result.alerts if alert.alert_type == "buy"]
    assert len(buys) == 1
    assert result.buy_alerts == 1
    assert buys[0].triggered_at == datetime.combine(cross_day, time(13, 15))
    assert buys[0].market_snapshot.indicators["carry_forward"] is True
    assert buys[0].market_snapshot.indicators["cross_at"].endswith("T09:45")
    assert buys[0].blocked_by_time is False
    assert buys[0].blocked_by_market is False
    assert buys[0].block_reason is None
    assert not any(
        alert.alert_type == "buy" and alert.triggered_at.time() < time(13, 0) for alert in result.alerts
    )


def test_morning_cross_that_fades_before_the_window_is_not_carried():
    built = build_qualifying_daily()
    cross_day = built.dates[built.signal_index + 1]
    bars = _intraday(built, jump_at=time(9, 45))
    faded = []
    for bar in bars:
        if bar.end_time.date() == cross_day and bar.end_time.time() > time(9, 45):
            faded.append(bar.model_copy(update={"open": 10.0, "high": 10.0, "low": 10.0, "close": 10.0, "amount": 1_000_000.0}))
        else:
            faded.append(bar)
    _built, result = _scan(faded)
    assert result.buy_alerts == 0
    blocked = [alert for alert in result.alerts if alert.blocked_by_time]
    assert len(blocked) == 1
    assert blocked[0].block_label == "被时间条件拦住"
    assert blocked[0].triggered_at.time() == time(9, 45)


def test_adjustable_window_moves_the_carry_and_can_include_the_morning():
    built = build_qualifying_daily()
    intraday = _intraday(built, jump_at=time(9, 45))
    cross_day = built.dates[built.signal_index + 1]
    narrowed = RuleParams(
        average_price_mode="symbol",
        average_price_symbol="000985.SH",
        buy_window_start="14:00",
        buy_window_end="15:00",
    )
    _built, later = _scan(intraday, params=narrowed)
    buys = [alert for alert in later.alerts if alert.alert_type == "buy"]
    assert len(buys) == 1
    assert buys[0].triggered_at == datetime.combine(cross_day, time(14, 0))
    assert buys[0].market_snapshot.indicators["carry_forward"] is True
    assert buys[0].param_snapshot["buy_window_start"] == "14:00"
    time_block = next(alert for alert in later.alerts if alert.blocked_by_time)
    assert time_block.triggered_at.time() == time(9, 45)

    widened = RuleParams(
        average_price_mode="symbol",
        average_price_symbol="000985.SH",
        buy_window_start="09:30",
        buy_window_end="15:00",
    )
    _built, early = _scan(intraday, params=widened)
    direct = [alert for alert in early.alerts if alert.alert_type == "buy"]
    assert len(direct) == 1
    assert direct[0].triggered_at == datetime.combine(cross_day, time(9, 45))
    assert direct[0].market_snapshot.indicators["carry_forward"] is False
    assert early.suppressed_buy_alerts == 0


def test_cross_after_the_window_is_time_blocked_and_not_pulled_forward():
    built = build_qualifying_daily()
    intraday = _intraday(built, jump_at=time(14, 0))
    params = RuleParams(
        average_price_mode="symbol",
        average_price_symbol="000985.SH",
        buy_window_start="13:00",
        buy_window_end="13:30",
    )
    _built, result = _scan(intraday, params=params)
    assert result.buy_alerts == 0
    blocked = [alert for alert in result.alerts if alert.alert_type == "buy_suppressed"]
    assert len(blocked) == 1
    assert blocked[0].blocked_by_time is True
    assert blocked[0].block_label == "被时间条件拦住"
    assert blocked[0].triggered_at.time() == time(14, 0)


def test_market_block_still_applies_inside_the_window():
    built = build_qualifying_daily()
    intraday = _intraday(built, jump_at=time(13, 15))
    _built, result = _scan(intraday, index_drift=-0.004, average_drift=-0.004)
    assert result.buy_alerts == 0
    suppressed = [alert for alert in result.alerts if alert.alert_type == "buy_suppressed"]
    assert len(suppressed) == 1
    blocked = suppressed[0]
    assert blocked.blocked_by_market is True
    assert blocked.blocked_by_time is False
    assert blocked.block_reason == "market"
    assert blocked.block_label == "被市场条件拦住"
    assert blocked.triggered_at.time() == time(13, 15)
    assert blocked.regime_snapshot.risk_on is False


def test_carry_forward_uses_the_market_switch_at_thirteen():
    built = build_qualifying_daily()
    intraday = _intraday(built, jump_at=time(9, 45))
    _built, result = _scan(intraday, index_drift=-0.004, average_drift=-0.004)
    assert result.buy_alerts == 0
    time_blocked = next(alert for alert in result.alerts if alert.blocked_by_time)
    market_blocked = next(alert for alert in result.alerts if alert.blocked_by_market)
    assert time_blocked.block_label == "被时间条件拦住"
    assert time_blocked.blocked_by_market is False
    assert time_blocked.triggered_at.time() == time(9, 45)
    assert market_blocked.block_label == "被市场条件拦住"
    assert market_blocked.blocked_by_time is False
    assert market_blocked.triggered_at.time() == time(13, 15)
    assert market_blocked.market_snapshot.indicators["carry_forward"] is True


def test_rally_below_the_threshold_still_buys_and_is_annotated():
    built = build_qualifying_daily()
    cross_day = built.dates[built.signal_index + 1]
    intraday = _intraday(built, jump_at=time(13, 15), jump=1.005)
    _built, result = _scan(intraday, index_intraday=_index_day(cross_day, morning=3000.0, afternoon=3015.0))
    buys = [alert for alert in result.alerts if alert.alert_type == "buy"]
    assert len(buys) == 1
    assert result.suppressed_buy_alerts == 0
    rally = buys[0].afternoon_rally
    assert rally is not None
    assert rally.applicable is True
    assert rally.baseline_time == "11:30"
    assert rally.threshold == 0.01
    assert rally.symbol_baseline == pytest.approx(10.0)
    assert rally.symbol_price == pytest.approx(10.05)
    assert rally.symbol_change == pytest.approx(0.005)
    assert rally.symbol_rallied is False
    assert rally.index_symbol == "000001.SH"
    assert rally.index_baseline == pytest.approx(3000.0)
    assert rally.index_price == pytest.approx(3015.0)
    assert rally.index_change == pytest.approx(0.005)
    assert rally.index_rallied is False
    assert rally.rallied is False
    assert rally.label == "未大涨"
    assert buys[0].market_snapshot.indicators["afternoon_rally"]["label"] == "未大涨"
    assert buys[0].blocked_by_market is False


def test_rally_at_or_above_the_threshold_is_marked_and_still_buys():
    built = build_qualifying_daily()
    cross_day = built.dates[built.signal_index + 1]
    intraday = _intraday(built, jump_at=time(13, 15), jump=1.02)
    _built, result = _scan(intraday, index_intraday=_index_day(cross_day, morning=3000.0, afternoon=3006.0))
    buys = [alert for alert in result.alerts if alert.alert_type == "buy"]
    assert len(buys) == 1
    rally = buys[0].afternoon_rally
    assert rally is not None
    assert rally.symbol_change == pytest.approx(0.02)
    assert rally.symbol_rallied is True
    assert rally.index_change == pytest.approx(0.002)
    assert rally.index_rallied is False
    assert rally.rallied is True
    assert rally.label == "已大涨"
    quiet = RuleParams(
        average_price_mode="symbol",
        average_price_symbol="000985.SH",
        afternoon_rally_threshold=0.05,
    )
    _built, raised = _scan(
        intraday,
        params=quiet,
        index_intraday=_index_day(cross_day, morning=3000.0, afternoon=3006.0),
    )
    still = [alert for alert in raised.alerts if alert.alert_type == "buy"]
    assert len(still) == 1
    assert still[0].afternoon_rally is not None
    assert still[0].afternoon_rally.threshold == 0.05
    assert still[0].afternoon_rally.rallied is False
    assert still[0].afternoon_rally.label == "未大涨"


def test_sample_book_keeps_three_buys_and_shows_the_morning_carry():
    result = run_replay(build_sample_dataset(), RuleParams(), data_source="sample")
    active = {member.symbol for member in result.pool if member.status == "active"}
    assert active == {"000001.SZ", "300001.SZ", "512480.SH", "601318.SH"}
    buys = {alert.symbol: alert for alert in result.alerts if alert.alert_type == "buy"}
    assert set(buys) == {"000001.SZ", "300001.SZ", "512480.SH"}
    assert result.buy_alerts == 3
    market = next(alert for alert in result.alerts if alert.symbol == "601318.SH")
    assert market.alert_type == "buy_suppressed"
    assert market.blocked_by_market is True
    assert market.blocked_by_time is False
    assert market.block_label == "被市场条件拦住"
    assert result.sell_alerts == 0
    carried = buys["000001.SZ"]
    assert carried.triggered_at.time() == time(13, 15)
    assert carried.market_snapshot.indicators["carry_forward"] is True
    assert carried.afternoon_rally is not None
    assert carried.afternoon_rally.symbol_change == pytest.approx(0.0)
    assert carried.afternoon_rally.rallied is False
    assert carried.afternoon_rally.label == "未大涨"
    assert carried.afternoon_rally.index_change == pytest.approx(0.004)
    blocked = [alert for alert in result.alerts if alert.symbol == "000001.SZ" and alert.blocked_by_time]
    assert len(blocked) == 1
    assert blocked[0].block_label == "被时间条件拦住"
    assert blocked[0].triggered_at.time() == time(9, 45)
    direct = buys["300001.SZ"]
    assert direct.triggered_at.time() == time(13, 15)
    assert direct.market_snapshot.indicators["carry_forward"] is False
    assert direct.afternoon_rally is not None
    assert direct.afternoon_rally.symbol_change == pytest.approx(0.2)
    assert direct.afternoon_rally.rallied is True
    assert direct.afternoon_rally.label == "已大涨"
    assert direct.blocked_by_time is False
    assert not any(alert.blocked_by_time and alert.symbol == "512480.SH" for alert in result.alerts)
