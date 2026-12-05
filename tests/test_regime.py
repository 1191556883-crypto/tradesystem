from datetime import date

from app.data.synthetic import build_trend_daily
from app.domain.calendar import weekday_dates
from app.domain.indicators import sma
from app.domain.regime import build_regime_snapshot, evaluate_regime_leg, is_regime_good, market_is_risk_on


def test_good_means_close_above_ma_and_ma_not_declining():
    assert is_regime_good(11, 10, 9) is True
    assert is_regime_good(11, 10, 10) is True
    assert is_regime_good(11, 10, 10.01) is False
    assert is_regime_good(10, 10, 9) is False
    assert is_regime_good(9, 10, 9) is False


def test_legs_are_scored_independently():
    dates = weekday_dates(date(2024, 1, 2), 40)
    rising = build_trend_daily(dates, start_price=100, drift=0.004)
    falling = build_trend_daily(dates, start_price=100, drift=-0.004)
    up = evaluate_regime_leg(
        role="index",
        source="index",
        detail="up",
        bars=rising,
        as_of=dates[-1],
        ma_period=20,
        symbol="000300.SH",
    )
    down = evaluate_regime_leg(
        role="average_price",
        source="equal_weight_proxy",
        detail="down",
        bars=falling,
        as_of=dates[-1],
        ma_period=20,
    )
    closes = [bar.close for bar in rising]
    averages = sma(closes, 20)
    assert up.status == "ok" and up.close is not None and up.ma is not None and up.ma_prev is not None
    assert up.good is (up.close > up.ma and up.ma >= up.ma_prev)
    assert up.good is True
    assert averages[-1] == up.ma
    assert down.good is False
    assert down.close is not None and down.ma is not None

    from app.domain.models import AveragePriceSeries

    snapshot = build_regime_snapshot(
        index_bars=rising,
        index_symbol="000300.SH",
        average_price=AveragePriceSeries(source="symbol", symbol="000985.SH", detail="down", bars=falling),
        as_of=dates[-1],
        ma_period=20,
    )
    assert snapshot.index.good is True
    assert snapshot.average_price.good is False
    assert snapshot.risk_on is False
    assert market_is_risk_on(snapshot) is False
