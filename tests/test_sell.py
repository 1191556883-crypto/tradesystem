"""Next-day floating-profit sell alerts. A sell exists only after a recorded buy."""

from datetime import datetime, time

import pytest
from fastapi.testclient import TestClient

from app.data.sample import SampleProvider
from app.data.synthetic import build_golden_cross_intraday, build_qualifying_daily, build_trend_daily
from app.domain.models import AveragePriceSeries, Instrument, MarketDataset, RuleParams, TakenBuy
from app.main import create_app
from app.safety import ORDERS_ENABLED
from app.services.replay import run_replay
from app.settings import Settings


def _dataset(extra_price: float | None):
    built = build_qualifying_daily()
    cross = built.dates[built.signal_index + 1]
    nxt = built.dates[built.signal_index + 2]
    intraday = build_golden_cross_intraday(
        warmup_dates=[built.dates[built.signal_index - 1], built.dates[built.signal_index]],
        cross_date=cross,
        base_price=10.0,
        jump=1.2,
        extra_dates=None if extra_price is None else [nxt],
        extra_price=extra_price,
    )
    dataset = MarketDataset(
        instruments=[Instrument(symbol="000001.SZ", name="次日", daily=built.bars, intraday=intraday)],
        index_symbol="000001.SH",
        index_bars=build_trend_daily(built.dates, start_price=3500, drift=0.004),
        average_price=AveragePriceSeries(
            source="symbol",
            symbol="000985.SH",
            detail="test",
            bars=build_trend_daily(built.dates, start_price=20, drift=0.004),
        ),
    )
    params = RuleParams(average_price_mode="symbol", average_price_symbol="000985.SH")
    return built, dataset, params, cross


def _taken(cross, price: float = 12.0) -> TakenBuy:
    return TakenBuy(
        symbol="000001.SZ",
        name="次日",
        bought_at=datetime.combine(cross, time(13, 15)),
        price=price,
        alert_id=None,
        recorded_at=datetime.combine(cross, time(15, 0)),
    )


def test_profitable_next_day_emits_a_sell_only_after_a_recorded_buy():
    built, dataset, params, cross = _dataset(13.0)
    quiet = run_replay(dataset, params, data_source="memory")
    assert quiet.sell_alerts == 0
    assert quiet.positions == []
    assert quiet.buy_alerts == 1
    assert not any(alert.alert_type == "sell" for alert in quiet.alerts)

    result = run_replay(dataset, params, data_source="memory", taken_buys=[_taken(cross)])
    assert result.sell_alerts == 1
    assert len(result.positions) == 1
    view = result.positions[0]
    assert view.label == "已按提示买入"
    assert view.pnl_label == "次日盈亏"
    assert view.price == 12.0
    assert view.next_trade_date == built.dates[built.signal_index + 2]
    assert view.next_price == pytest.approx(13.0)
    assert view.next_price_source == "intraday_close"
    assert view.pnl == pytest.approx(1.0)
    assert view.pnl_ratio == pytest.approx(1.0 / 12.0)
    assert view.profitable is True
    sell = next(alert for alert in result.alerts if alert.alert_type == "sell")
    assert sell.rule_id == "sell.v1.next_day_floating_profit"
    assert sell.id == view.sell_alert_id
    assert sell.symbol == "000001.SZ"
    assert sell.trade_date == view.next_trade_date
    assert sell.market_snapshot.indicators["pnl_label"] == "次日盈亏"
    assert sell.market_snapshot.indicators["position_label"] == "已按提示买入"
    assert sell.market_snapshot.indicators["buy_price"] == 12.0
    assert sell.blocked_by_market is False
    assert sell.blocked_by_time is False


def test_no_sell_without_a_recorded_buy_or_without_a_profit():
    _built, dataset, params, cross = _dataset(11.0)
    recorded_loss = run_replay(dataset, params, data_source="memory", taken_buys=[_taken(cross)])
    assert recorded_loss.sell_alerts == 0
    assert recorded_loss.positions[0].profitable is False
    assert recorded_loss.positions[0].pnl == pytest.approx(-1.0)
    assert recorded_loss.positions[0].sell_alert_id is None
    assert not any(alert.alert_type == "sell" for alert in recorded_loss.alerts)

    _built, flat_book, flat_params, cross = _dataset(12.0)
    flat = run_replay(flat_book, flat_params, data_source="memory", taken_buys=[_taken(cross)])
    assert flat.positions[0].pnl == pytest.approx(0.0)
    assert flat.positions[0].profitable is False
    assert flat.sell_alerts == 0


def test_sell_ratio_is_adjustable_and_daily_close_is_the_fallback():
    built, dataset, params, cross = _dataset(13.0)
    tight = params.with_updates(sell_min_profit_ratio=0.1)
    held = run_replay(dataset, tight, data_source="memory", taken_buys=[_taken(cross)])
    assert held.positions[0].profitable is True
    assert held.positions[0].pnl_ratio == pytest.approx(1.0 / 12.0)
    assert held.sell_alerts == 0

    bars = [bar.model_copy() for bar in built.bars]
    next_index = built.signal_index + 2
    bars[next_index] = bars[next_index].model_copy(update={"open": 11, "high": 11, "low": 11, "close": 11})
    intraday = [
        bar
        for bar in dataset.instruments[0].intraday
        if bar.end_time.date() != built.dates[next_index]
    ]
    daily_book = dataset.model_copy(
        update={
            "instruments": [
                Instrument(symbol="000001.SZ", name="次日", daily=bars, intraday=intraday)
            ]
        }
    )
    result = run_replay(daily_book, params, data_source="memory", taken_buys=[_taken(cross, price=10.0)])
    assert result.sell_alerts == 1
    assert result.positions[0].next_price_source == "daily_close"
    assert result.positions[0].next_price == pytest.approx(11.0)
    assert result.positions[0].pnl == pytest.approx(1.0)


def test_taken_buy_api_records_clears_and_exposes_next_day_pnl(tmp_path):
    assert ORDERS_ENABLED is False
    settings = Settings(
        data_source="sample",
        state_path=tmp_path / "state.json",
        cache_dir=tmp_path / "cache",
        scan_on_startup=False,
    )
    app = create_app(settings=settings, provider=SampleProvider())
    with TestClient(app) as client:
        assert client.get("/api/taken-buys").json() == {"count": 0, "positions": []}
        scan = client.post("/api/scan", json={"refresh": False})
        assert scan.status_code == 200
        assert scan.json()["buy_alerts"] == 3
        assert scan.json()["sell_alerts"] == 0
        assert client.get("/api/alerts", params={"type": "sell"}).json()["total"] == 0

        params = client.get("/api/params").json()
        assert params["buy_window_start"] == "13:00"
        assert params["buy_window_end"] == "15:00"
        assert params["afternoon_rally_threshold"] == 0.01
        assert params["sell_min_profit_ratio"] == 0.0

        buy = client.get("/api/alerts", params={"type": "buy", "symbol": "000001.SZ"}).json()["alerts"][0]
        missing = client.post("/api/taken-buys", json={"symbol": "000001.SZ"})
        assert missing.status_code == 422
        recorded = client.post(
            "/api/taken-buys",
            json={"symbol": "000001.SZ", "alert_id": buy["id"]},
        )
        assert recorded.status_code == 200
        body = recorded.json()
        assert body["label"] == "已按提示买入"
        assert body["pnl_label"] == "次日盈亏"
        assert body["price"] == pytest.approx(buy["market_snapshot"]["trigger_bar"]["close"])
        assert body["profitable"] is True
        assert body["pnl"] > 0
        assert body["next_price_source"] == "intraday_close"
        assert body["sell_alert_id"]

        listed = client.get("/api/taken-buys").json()
        assert listed["count"] == 1
        sells = client.get("/api/alerts", params={"type": "sell"})
        assert sells.json()["total"] == 1
        assert sells.json()["alerts"][0]["rule_id"] == "sell.v1.next_day_floating_profit"
        assert sells.json()["alerts"][0]["market_snapshot"]["indicators"]["pnl_label"] == "次日盈亏"
        assert client.get("/api/health").json()["orders_enabled"] is False
        assert client.get("/api/health").json()["rule_ids"]["sell"] == "sell.v1.next_day_floating_profit"

        other = client.get("/api/alerts", params={"type": "buy", "symbol": "300001.SZ"}).json()["alerts"]
        assert other
        assert client.get("/api/alerts", params={"type": "sell", "symbol": "300001.SZ"}).json()["total"] == 0

        cleared = client.delete("/api/taken-buys/000001.SZ")
        assert cleared.status_code == 200
        assert cleared.json()["count"] == 0
        assert client.get("/api/alerts", params={"type": "sell"}).json()["total"] == 0
        assert client.delete("/api/taken-buys/000001.SZ").status_code == 404

        paths = client.get("/openapi.json").json()["paths"]
        assert "/api/taken-buys" in paths
        assert "/api/taken-buys/{symbol}" in paths
        for path in paths:
            lowered = path.lower()
            assert "order" not in lowered
            assert "broker" not in lowered


def test_api_window_is_adjustable_and_rejects_an_inverted_range(tmp_path):
    settings = Settings(
        data_source="sample",
        state_path=tmp_path / "state.json",
        cache_dir=tmp_path / "cache",
        scan_on_startup=False,
    )
    app = create_app(settings=settings, provider=SampleProvider())
    with TestClient(app) as client:
        assert client.post("/api/scan", json={}).json()["buy_alerts"] == 3
        narrowed = client.put(
            "/api/params",
            json={"buy_window_start": "10:00", "buy_window_end": "11:00"},
        )
        assert narrowed.status_code == 200
        assert narrowed.json()["scan"]["buy_alerts"] == 1
        buys = client.get("/api/alerts", params={"type": "buy"}).json()["alerts"]
        assert {item["symbol"] for item in buys} == {"000001.SZ"}
        assert buys[0]["triggered_at"].endswith("T10:00:00")
        assert buys[0]["market_snapshot"]["indicators"]["carry_forward"] is True
        blocked = client.get("/api/alerts", params={"type": "buy_suppressed", "symbol": "300001.SZ"}).json()
        assert blocked["total"] == 1
        assert blocked["alerts"][0]["block_label"] == "被时间条件拦住"
        assert blocked["alerts"][0]["blocked_by_time"] is True

        invalid = client.put("/api/params", json={"buy_window_start": "15:00", "buy_window_end": "13:00"})
        assert invalid.status_code == 422
        assert client.get("/api/params").json()["buy_window_start"] == "10:00"
        assert client.get("/api/params").json()["buy_window_end"] == "11:00"

        restored = client.put("/api/params", json={"buy_window_start": "13:00", "buy_window_end": "15:00"})
        assert restored.status_code == 200
        assert restored.json()["scan"]["buy_alerts"] == 3
