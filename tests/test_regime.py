from datetime import date

from app.data.synthetic import build_trend_daily
from app.domain.calendar import weekday_dates
from app.domain.indicators import sma
from app.domain.models import AveragePriceSeries, DailyBar, RuleParams
from app.domain.regime import build_regime_snapshot, evaluate_regime_leg, is_regime_good, market_is_risk_on


def _flat(dates: list[date], close: float) -> list[DailyBar]:
    return [
        DailyBar(
            trade_date=day,
            open=close,
            high=close,
            low=close,
            close=close,
            volume=1_000.0,
            amount=1_000.0,
        )
        for day in dates
    ]


def test_good_is_close_at_or_above_ma_and_ignores_a_declining_ma():
    assert is_regime_good(11, 10, 9) is True
    assert is_regime_good(10, 10, 9) is True
    assert is_regime_good(10, 10, 10.01) is True
    assert is_regime_good(9, 10, 9) is False
    assert RuleParams().regime_require_ma_not_declining is False
    assert is_regime_good(10, 10, 10.01, require_ma_not_declining=True) is False
    assert is_regime_good(11, 10, 10, require_ma_not_declining=True) is True


def test_close_exactly_at_ma20_is_good_and_a_close_below_is_not():
    dates = weekday_dates(date(2024, 1, 2), 20)
    touched = evaluate_regime_leg(
        role="index",
        source="index",
        detail="touch",
        bars=_flat(dates, 10),
        as_of=dates[-1],
        ma_period=20,
        symbol="000001.SH",
    )
    assert touched.status == "ok"
    assert touched.close == 10
    assert touched.ma == 10
    assert touched.good is True
    assert touched.symbol == "000001.SH"

    below_bars = _flat(dates, 10)
    below_bars[-1] = below_bars[-1].model_copy(update={"close": 9})
    below = evaluate_regime_leg(
        role="index",
        source="index",
        detail="below",
        bars=below_bars,
        as_of=dates[-1],
        ma_period=20,
        symbol="000001.SH",
    )
    assert below.close == 9
    assert below.ma is not None and below.close < below.ma
    assert below.good is False


def test_benchmark_is_shanghai_composite_not_csi_300():
    params = RuleParams()
    assert params.index_symbol == "000001.SH"
    assert "000300" not in params.index_symbol
    assert params.index_symbol != "000001.SZ"
    dates = weekday_dates(date(2024, 1, 2), 40)
    rising = build_trend_daily(dates, start_price=3000, drift=0.004)
    snapshot = build_regime_snapshot(
        index_bars=rising,
        index_symbol=params.index_symbol,
        average_price=AveragePriceSeries(
            source="equal_weight_proxy",
            detail="up",
            bars=build_trend_daily(dates, start_price=20, drift=0.004),
        ),
        as_of=dates[-1],
        ma_period=20,
    )
    assert snapshot.index.symbol == "000001.SH"
    assert snapshot.index.good is True
    assert snapshot.risk_on is True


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
        symbol="000001.SH",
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
    assert up.good is (up.close >= up.ma)
    assert up.good is True
    assert averages[-1] == up.ma
    assert down.good is False
    assert down.close is not None and down.ma is not None

    snapshot = build_regime_snapshot(
        index_bars=rising,
        index_symbol="000001.SH",
        average_price=AveragePriceSeries(source="symbol", symbol="000985.SH", detail="down", bars=falling),
        as_of=dates[-1],
        ma_period=20,
    )
    assert snapshot.index.symbol == "000001.SH"
    assert snapshot.index.good is True
    assert snapshot.average_price.good is False
    assert snapshot.risk_on is False
    assert market_is_risk_on(snapshot) is False
