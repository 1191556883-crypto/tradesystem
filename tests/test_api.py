import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.data.sample import (
    HAPPY_BUY_SYMBOLS,
    OUTSIDE_ZONE_SYMBOL,
    RECENT_NEW_LOW_SYMBOL,
    STAGE_LOW_EXIT_SYMBOL,
    SUPPRESSED_BUY_SYMBOL,
    TURNOVER_REJECT_SYMBOL,
    SampleProvider,
)
from app.data.synthetic import build_golden_cross_intraday, build_qualifying_daily, build_trend_daily
from app.domain.models import Instrument, MarketDataset, RuleParams
from app.main import create_app
from app.safety import ORDERS_ENABLED
from app.settings import Settings
from tests.helpers import TEST_AUTH_PASSWORD, TEST_AUTH_USERNAME, auth_headers


def _settings(tmp_path, **overrides) -> Settings:
    values = {
        "data_source": "sample",
        "state_path": tmp_path / "state.json",
        "cache_dir": tmp_path / "cache",
        "scan_on_startup": False,
        "auth_username": TEST_AUTH_USERNAME,
        "auth_password": TEST_AUTH_PASSWORD,
    }
    values.update(overrides)
    return Settings(**values)


def _client(tmp_path) -> TestClient:
    app = create_app(settings=_settings(tmp_path), provider=SampleProvider())
    return TestClient(app, headers=auth_headers())


def test_health_scan_pool_alerts_and_param_recompute(tmp_path):
    assert ORDERS_ENABLED is False
    with _client(tmp_path) as client:
        health = client.get("/health")
        assert health.status_code == 200
        body = health.json()
        assert body["orders_enabled"] is False
        assert body["regime_role"] == "buy_gate"
        assert body["orders_enabled"] is False
        assert body["rule_ids"]["observe"] == "observe.v1.entry"
        assert body["pool_active"] == 0
        assert client.get("/api/health").status_code == 200

        scan = client.post("/api/scan", json={"refresh": False})
        assert scan.status_code == 200
        scanned = scan.json()
        assert scanned["status"] == "ok"
        assert scanned["pool_active"] == 4
        assert scanned["observe_alerts"] == 5
        assert scanned["buy_alerts"] == 3
        assert scanned["suppressed_buy_alerts"] == 2
        assert scanned["regime"]["risk_on"] is True
        assert scanned["regime"]["index"]["good"] is True
        assert scanned["regime"]["average_price"]["good"] is True

        pool = client.get("/api/pool")
        assert pool.status_code == 200
        symbols = {item["symbol"] for item in pool.json()["members"]}
        assert symbols == set(HAPPY_BUY_SYMBOLS) | {SUPPRESSED_BUY_SYMBOL}
        member = pool.json()["members"][0]
        assert "close" in member["regime_snapshot"]["index"]
        assert "ma" in member["regime_snapshot"]["index"]
        assert "good" in member["regime_snapshot"]["index"]
        assert "close" in member["regime_snapshot"]["average_price"]
        assert "ma" in member["regime_snapshot"]["average_price"]
        assert "good" in member["regime_snapshot"]["average_price"]
        assert member["param_snapshot"]["new_low_lookback"] == 20
        assert member["market_snapshot"]["indicators"]["stage_low"] > 0
        assert "688001.SH" not in symbols

        buys = client.get("/api/alerts", params={"type": "buy"})
        assert buys.json()["total"] == 3
        assert {item["symbol"] for item in buys.json()["alerts"]} == set(HAPPY_BUY_SYMBOLS)
        buy = buys.json()["alerts"][0]
        assert buy["rule_id"] == "buy.v1.ma_golden_cross_15m"
        assert buy["market_snapshot"]["timeframe"] == "15m"
        assert buy["market_snapshot"]["indicators"]["fast_period"] == 5
        assert buy["market_snapshot"]["indicators"]["slow_period"] == 20
        assert buy["param_snapshot"]["buy_fast_period"] == 5
        assert buy["regime_snapshot"]["risk_on"] is True
        assert buy["regime_snapshot"]["index"]["good"] is True
        assert buy["regime_snapshot"]["index"]["close"] is not None
        assert buy["regime_snapshot"]["index"]["ma"] is not None
        assert buy["regime_snapshot"]["average_price"]["good"] is True
        assert buy["regime_snapshot"]["average_price"]["close"] is not None
        assert buy["regime_snapshot"]["average_price"]["ma"] is not None
        assert buy["blocked_by_market"] is False
        assert buy["regime_snapshot"]["index"]["symbol"] == "000001.SH"

        observes = client.get("/api/alerts", params={"type": "observe", "symbol": "000001.SZ"})
        assert observes.json()["total"] == 1
        observe = observes.json()["alerts"][0]
        assert observe["rule_id"] == "observe.v1.entry"
        assert observe["market_snapshot"]["indicators"]["rsi"] < 30

        regime = client.get("/api/regime")
        assert regime.json()["risk_on"] is True
        assert regime.json()["regime"]["index"]["symbol"] == "000001.SH"
        assert client.get("/api/params").json()["index_symbol"] == "000001.SH"
        assert client.get("/api/params").json()["regime_require_ma_not_declining"] is False

        daily = client.get("/api/charts/000001.SZ/daily")
        assert daily.status_code == 200
        daily_body = daily.json()
        assert daily_body["timeframe"] == "1d"
        assert daily_body["rsi_period"] == 14
        assert daily_body["symbol"] == "000001.SZ"
        assert daily_body["bars"]
        assert daily_body["bars"][0]["rsi"] is None
        assert any(isinstance(bar["rsi"], (int, float)) for bar in daily_body["bars"])
        assert all(isinstance(bar["volume"], (int, float)) for bar in daily_body["bars"])
        assert all({"open", "high", "low", "close", "volume", "rsi"} <= set(bar) for bar in daily_body["bars"])

        intraday = client.get("/api/charts/000001.SZ/15m")
        assert intraday.status_code == 200
        intraday_body = intraday.json()
        assert intraday_body["timeframe"] == "15m"
        assert intraday_body["rsi_period"] == 14
        assert intraday_body["bars"]
        assert intraday_body["bars"][0]["rsi"] is None
        assert any(isinstance(bar["rsi"], (int, float)) for bar in intraday_body["bars"])
        assert all(isinstance(bar["volume"], (int, float)) for bar in intraday_body["bars"])
        assert all(bar["end_time"] for bar in intraday_body["bars"])
        assert all({"open", "high", "low", "close", "volume", "rsi"} <= set(bar) for bar in intraday_body["bars"])

        overridden = client.get("/api/charts/000001.SZ/daily", params={"rsi_period": 10})
        assert overridden.json()["rsi_period"] == 10
        missing = client.get("/api/charts/000099.SZ/daily")
        assert missing.status_code == 200
        assert missing.json()["bars"] == []

        blocked = client.put("/api/params", json={"no_new_low_days": 20})
        assert blocked.status_code == 200
        assert blocked.json()["params"]["no_new_low_days"] == 20
        assert blocked.json()["scan"]["pool_active"] == 0
        assert client.get("/api/pool").json()["count"] == 0
        assert client.get("/api/alerts", params={"type": "observe"}).json()["total"] == 0

        restored = client.put("/api/params", json={"no_new_low_days": 3})
        assert restored.status_code == 200
        assert restored.json()["scan"]["pool_active"] == 4
        restored_observe = client.get("/api/alerts", params={"type": "observe", "symbol": "000001.SZ"}).json()
        assert restored_observe["alerts"][0]["param_snapshot"]["no_new_low_days"] == 3

        invalid = client.put("/api/params", json={"volume_multiplier": -1})
        assert invalid.status_code == 422
        paths = client.get("/openapi.json").json()["paths"]
        for path in paths:
            lowered = path.lower()
            assert "order" not in lowered
            assert "broker" not in lowered
            assert "/trade" not in lowered
        assert "/api/charts/{symbol}/daily" in paths
        assert "/api/charts/{symbol}/15m" in paths


def test_api_keeps_a_pool_entry_and_marks_a_buy_blocked_by_a_weak_market(tmp_path):
    built = build_qualifying_daily()
    intraday = build_golden_cross_intraday(
        warmup_dates=[built.dates[built.signal_index - 1], built.dates[built.signal_index]],
        cross_date=built.dates[built.signal_index + 1],
    )
    instrument = Instrument(symbol="000001.SZ", name="弱市", daily=built.bars, intraday=intraday)
    dataset = MarketDataset(
        instruments=[instrument],
        index_symbol="000001.SH",
        index_bars=build_trend_daily(built.dates, start_price=3000, drift=-0.004),
    )

    class Provider:
        name = "memory"

        def load(self, params, refresh: bool = False):
            del params, refresh
            return dataset

        def load_intraday(self, symbols):
            return {instrument.symbol: intraday} if instrument.symbol in symbols else {}

    app = create_app(settings=_settings(tmp_path), provider=Provider())
    with TestClient(app, headers=auth_headers()) as client:
        scan = client.post("/api/scan", json={"refresh": False})
        assert scan.status_code == 200
        body = scan.json()
        assert body["pool_active"] == 1
        assert body["buy_alerts"] == 0
        assert body["suppressed_buy_alerts"] >= 1
        assert body["regime"]["index"]["symbol"] == "000001.SH"
        assert body["regime"]["index"]["symbol"] != "000300.SH"
        assert body["regime"]["risk_on"] is False

        pool = client.get("/api/pool")
        assert pool.json()["count"] == 1
        member = pool.json()["members"][0]
        assert member["symbol"] == "000001.SZ"
        assert "close" in member["regime_snapshot"]["index"]
        assert "ma" in member["regime_snapshot"]["index"]
        assert "good" in member["regime_snapshot"]["index"]
        assert "close" in member["regime_snapshot"]["average_price"]
        assert "ma" in member["regime_snapshot"]["average_price"]
        assert "good" in member["regime_snapshot"]["average_price"]

        buys = client.get("/api/alerts", params={"type": "buy"})
        assert buys.json()["total"] == 0
        suppressed = client.get("/api/alerts", params={"type": "buy_suppressed"})
        assert suppressed.json()["total"] >= 1
        row = suppressed.json()["alerts"][0]
        assert row["blocked_by_market"] is True
        assert row["blocked_by_time"] is False
        assert row["block_reason"] == "market"
        assert row["block_label"] == "被市场条件拦住"
        assert row["market_snapshot"]["timeframe"] == "15m"
        assert row["regime_snapshot"]["risk_on"] is False
        assert row["regime_snapshot"]["index"]["symbol"] == "000001.SH"
        assert row["regime_snapshot"]["index"]["close"] is not None
        assert row["regime_snapshot"]["index"]["ma"] is not None
        assert row["regime_snapshot"]["index"]["good"] is False
        assert row["regime_snapshot"]["average_price"]["close"] is not None
        assert row["regime_snapshot"]["average_price"]["ma"] is not None
        assert row["regime_snapshot"]["average_price"]["good"] is False


def test_sample_alerts_include_the_three_buys_and_one_market_block(tmp_path):
    with _client(tmp_path) as client:
        scan = client.post("/api/scan", json={"refresh": False})
        assert scan.status_code == 200
        body = scan.json()
        assert body["buy_alerts"] == 3
        assert body["suppressed_buy_alerts"] == 2
        assert body["regime"]["risk_on"] is True
        assert body["regime"]["index"]["symbol"] == "000001.SH"
        assert body["regime"]["index"]["good"] is True
        assert body["regime"]["average_price"]["good"] is True

        buys = client.get("/api/alerts", params={"type": "buy"}).json()
        assert buys["total"] == 3
        assert {item["symbol"] for item in buys["alerts"]} == set(HAPPY_BUY_SYMBOLS)
        buy_day = buys["alerts"][0]["trade_date"]
        for item in buys["alerts"]:
            assert item["trade_date"] == buy_day
            assert item["blocked_by_market"] is False
            assert item["regime_snapshot"]["risk_on"] is True
            assert item["regime_snapshot"]["index"]["good"] is True
            assert item["regime_snapshot"]["average_price"]["good"] is True

        suppressed = client.get("/api/alerts", params={"type": "buy_suppressed"}).json()
        assert suppressed["total"] == 2
        blocked = next(item for item in suppressed["alerts"] if item["symbol"] == SUPPRESSED_BUY_SYMBOL)
        timed = next(item for item in suppressed["alerts"] if item["blocked_by_time"])
        assert timed["symbol"] == "000001.SZ"
        assert timed["block_reason"] == "time"
        assert timed["block_label"] == "被时间条件拦住"
        assert timed["blocked_by_market"] is False
        assert blocked["blocked_by_market"] is True
        assert blocked["block_reason"] == "market"
        assert blocked["block_label"] == "被市场条件拦住"
        assert blocked["trade_date"] != buy_day
        assert blocked["market_snapshot"]["timeframe"] == "15m"
        assert blocked["regime_snapshot"]["risk_on"] is False
        assert blocked["regime_snapshot"]["index"]["symbol"] == "000001.SH"
        assert blocked["regime_snapshot"]["index"]["close"] is not None
        assert blocked["regime_snapshot"]["index"]["ma"] is not None
        assert blocked["regime_snapshot"]["index"]["good"] is False
        assert blocked["regime_snapshot"]["average_price"]["close"] is not None
        assert blocked["regime_snapshot"]["average_price"]["ma"] is not None
        assert blocked["regime_snapshot"]["average_price"]["good"] is True

        everyone = client.get("/api/alerts", params={"type": "all"}).json()
        assert any(item["alert_type"] == "buy_suppressed" and item["symbol"] == SUPPRESSED_BUY_SYMBOL for item in everyone["alerts"])
        assert sum(1 for item in everyone["alerts"] if item["alert_type"] == "buy") == 3

        active = client.get("/api/pool", params={"status": "active"}).json()
        held = next(item for item in active["members"] if item["symbol"] == SUPPRESSED_BUY_SYMBOL)
        assert held["status"] == "active"
        assert blocked["trade_date"] > held["entered_on"]


def test_sample_rejections_and_stage_low_exit_are_queryable(tmp_path):
    with _client(tmp_path) as client:
        assert client.post("/api/scan", json={"refresh": False}).status_code == 200

        turnover = client.get("/api/rejections", params={"symbol": TURNOVER_REJECT_SYMBOL}).json()
        assert turnover["total"] == 1
        row = turnover["rejections"][0]
        assert row["reasons"] == ["turnover_below"]
        assert row["summary"] == "成交额均值低于门槛"
        assert row["detail"]["average_turnover"] < row["detail"]["min_avg_turnover"]

        recent = client.get("/api/rejections", params={"symbol": RECENT_NEW_LOW_SYMBOL}).json()
        assert recent["total"] == 1
        assert recent["rejections"][0]["reasons"] == ["recent_new_low"]
        assert recent["rejections"][0]["summary"] == "近端仍在创新低"
        assert recent["rejections"][0]["detail"]["recent_new_low"] is True
        assert recent["rejections"][0]["detail"]["no_new_low_days"] == 3

        zone = client.get("/api/rejections", params={"symbol": OUTSIDE_ZONE_SYMBOL}).json()
        assert zone["total"] == 1
        assert zone["rejections"][0]["reasons"] == ["bottom_zone"]
        assert zone["rejections"][0]["summary"] == "放量不在底部区间"
        assert zone["rejections"][0]["detail"]["volume_expanded_outside_zone"] is True
        assert zone["rejections"][0]["detail"]["checks"]["bottom_day_volume"] is True

        listed = {item["symbol"] for item in client.get("/api/pool", params={"status": "all"}).json()["members"]}
        for symbol in (TURNOVER_REJECT_SYMBOL, RECENT_NEW_LOW_SYMBOL, OUTSIDE_ZONE_SYMBOL):
            assert symbol not in listed
            assert client.get("/api/alerts", params={"type": "observe", "symbol": symbol}).json()["total"] == 0

        exited = client.get("/api/pool", params={"status": "exited_stage_low"}).json()
        assert exited["count"] == 1
        member = exited["members"][0]
        assert member["symbol"] == STAGE_LOW_EXIT_SYMBOL
        assert member["status"] == "exited_stage_low"
        assert member["exit_reason"] == "close_below_stage_low"
        assert member["exit_close"] < member["stage_low"]
        assert client.get("/api/pool", params={"status": "active"}).json()
        active_symbols = {item["symbol"] for item in client.get("/api/pool").json()["members"]}
        assert STAGE_LOW_EXIT_SYMBOL not in active_symbols
        assert client.get("/api/alerts", params={"type": "observe", "symbol": STAGE_LOW_EXIT_SYMBOL}).json()["total"] == 1
        assert client.get("/api/alerts", params={"type": "buy", "symbol": STAGE_LOW_EXIT_SYMBOL}).json()["total"] == 0
        assert client.get("/api/rejections", params={"symbol": STAGE_LOW_EXIT_SYMBOL}).json()["total"] == 0
        chart = client.get(f"/api/charts/{STAGE_LOW_EXIT_SYMBOL}/daily").json()
        assert any(bar["trade_date"] == member["exited_on"] and bar["close"] < member["stage_low"] for bar in chart["bars"])


def test_rsi_threshold_must_be_positive_and_slow_ma_must_exceed_fast(tmp_path):
    with pytest.raises(ValidationError):
        RuleParams(rsi_threshold=0)
    with pytest.raises(ValidationError):
        RuleParams(rsi_threshold=-5)
    RuleParams(rsi_threshold=0.1)
    RuleParams(rsi_threshold=100)
    with pytest.raises(ValidationError) as caught:
        RuleParams(buy_fast_period=5, buy_slow_period=5)
    assert "buy_slow_period must be greater than buy_fast_period" in str(caught.value)

    with _client(tmp_path) as client:
        assert client.post("/api/scan", json={"refresh": False}).status_code == 200
        for payload in ({"rsi_threshold": 0}, {"rsi_threshold": -1}, {"rsi_threshold": -0.01}):
            response = client.put("/api/params", json=payload)
            assert response.status_code == 422, response.text
            assert "rsi_threshold" in response.text
            assert "greater than 0" in response.text
        assert client.get("/api/params").json()["rsi_threshold"] == 30

        accepted = client.put("/api/params", json={"rsi_threshold": 25})
        assert accepted.status_code == 200
        assert accepted.json()["params"]["rsi_threshold"] == 25

        equal_slow = client.put("/api/params", json={"buy_slow_period": 5})
        assert equal_slow.status_code == 422
        assert "buy_slow_period must be greater than buy_fast_period" in equal_slow.text
        both_equal = client.put("/api/params", json={"buy_fast_period": 8, "buy_slow_period": 8})
        assert both_equal.status_code == 422
        assert "buy_slow_period must be greater than buy_fast_period" in both_equal.text
        fast_matches_slow = client.put("/api/params", json={"buy_fast_period": 20})
        assert fast_matches_slow.status_code == 422
        assert "buy_slow_period must be greater than buy_fast_period" in fast_matches_slow.text

        params = client.get("/api/params").json()
        assert params["buy_fast_period"] == 5
        assert params["buy_slow_period"] == 20
        assert params["rsi_threshold"] == 25
        assert client.get("/api/alerts", params={"type": "buy"}).json()["total"] == 3

        widened = client.put("/api/params", json={"buy_slow_period": 30, "rsi_threshold": 30})
        assert widened.status_code == 200
        assert widened.json()["params"]["buy_slow_period"] == 30
        assert widened.json()["params"]["rsi_threshold"] == 30
