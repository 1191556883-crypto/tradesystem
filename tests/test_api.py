from fastapi.testclient import TestClient

from app.data.sample import SampleProvider
from app.main import create_app
from app.safety import ORDERS_ENABLED
from app.settings import Settings


def _client(tmp_path) -> TestClient:
    settings = Settings(
        data_source="sample",
        state_path=tmp_path / "state.json",
        cache_dir=tmp_path / "cache",
        scan_on_startup=False,
    )
    app = create_app(settings=settings, provider=SampleProvider())
    return TestClient(app)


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
        assert scanned["pool_active"] == 3
        assert scanned["observe_alerts"] == 3
        assert scanned["buy_alerts"] == 3
        assert scanned["regime"]["risk_on"] is True
        assert scanned["regime"]["index"]["good"] is True
        assert scanned["regime"]["average_price"]["good"] is True

        pool = client.get("/api/pool")
        assert pool.status_code == 200
        symbols = {item["symbol"] for item in pool.json()["members"]}
        assert symbols == {"000001.SZ", "300001.SZ", "512480.SH"}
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

        observes = client.get("/api/alerts", params={"type": "observe", "symbol": "000001.SZ"})
        assert observes.json()["total"] == 1
        observe = observes.json()["alerts"][0]
        assert observe["rule_id"] == "observe.v1.entry"
        assert observe["market_snapshot"]["indicators"]["rsi"] < 30

        regime = client.get("/api/regime")
        assert regime.json()["risk_on"] is True
        assert regime.json()["regime"]["index"]["symbol"] == "000300.SH"

        blocked = client.put("/api/params", json={"no_new_low_days": 20})
        assert blocked.status_code == 200
        assert blocked.json()["params"]["no_new_low_days"] == 20
        assert blocked.json()["scan"]["pool_active"] == 0
        assert client.get("/api/pool").json()["count"] == 0
        assert client.get("/api/alerts", params={"type": "observe"}).json()["total"] == 0

        restored = client.put("/api/params", json={"no_new_low_days": 3})
        assert restored.status_code == 200
        assert restored.json()["scan"]["pool_active"] == 3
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
