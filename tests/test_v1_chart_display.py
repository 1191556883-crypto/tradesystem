"""Chart display locks from the V1 acceptance cases (TC-C01–TC-C03).

Daily and 15-minute charts show RSI and volume. That display is not an extra
hard condition for entering the observe pool or firing a buy alert. Daily
RSI(period) must still rise and sit strictly below ``rsi_threshold``. The
shown period defaults to 14. The low threshold defaults to 30 and is a
discipline parameter.
"""

from fastapi.testclient import TestClient

from app.data.sample import SampleProvider
from app.domain.indicators import rsi_wilder
from app.main import create_app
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


def _assert_same_rsi(bars: list[dict], period: int) -> None:
    expected = rsi_wilder([bar["close"] for bar in bars], period)
    assert len(expected) == len(bars)
    for bar, value in zip(bars, expected, strict=True):
        assert isinstance(bar["volume"], (int, float))
        assert "rsi" in bar
        if value is None:
            assert bar["rsi"] is None
        else:
            assert bar["rsi"] == value


def test_daily_and_15m_charts_show_volume_and_rsi_14(tmp_path):
    with _client(tmp_path) as client:
        assert client.post("/api/scan", json={"refresh": False}).status_code == 200
        params = client.get("/api/params").json()
        assert params["rsi_period"] == 14
        assert params["rsi_threshold"] == 30
        assert params["index_symbol"] == "000001.SH"
        assert "000300" not in params["index_symbol"]

        for path, timeframe in (
            ("/api/charts/000001.SZ/daily", "1d"),
            ("/api/charts/000001.SZ/15m", "15m"),
        ):
            response = client.get(path)
            assert response.status_code == 200
            body = response.json()
            assert body["timeframe"] == timeframe
            assert body["rsi_period"] == 14
            assert body["bars"]
            assert all({"open", "high", "low", "close", "volume", "rsi"} <= set(bar) for bar in body["bars"])
            _assert_same_rsi(body["bars"], 14)
            assert any(isinstance(bar["rsi"], (int, float)) for bar in body["bars"])


def test_displayed_15m_rsi_does_not_gate_a_buy_and_daily_rsi_still_gates_entry(tmp_path):
    with _client(tmp_path) as client:
        scan = client.post("/api/scan", json={"refresh": False})
        assert scan.status_code == 200
        assert scan.json()["pool_active"] == 3
        assert scan.json()["buy_alerts"] == 3

        observe = client.get("/api/alerts", params={"type": "observe", "symbol": "000001.SZ"}).json()
        assert observe["total"] == 1
        indicators = observe["alerts"][0]["market_snapshot"]["indicators"]
        assert indicators["rsi"] < 30
        assert indicators["rsi_prev"] < indicators["rsi"]
        assert indicators["rsi_period"] == 14
        assert indicators["rsi_threshold"] == 30

        buy = client.get("/api/alerts", params={"type": "buy", "symbol": "000001.SZ"}).json()
        assert buy["total"] == 1
        alert = buy["alerts"][0]
        assert alert["blocked_by_market"] is False
        assert alert["regime_snapshot"]["index"]["symbol"] == "000001.SH"
        assert alert["regime_snapshot"]["risk_on"] is True
        assert "rsi" not in alert["market_snapshot"]["indicators"]

        intraday = client.get("/api/charts/000001.SZ/15m").json()
        matched = [bar for bar in intraday["bars"] if bar["end_time"] == alert["triggered_at"]]
        assert len(matched) == 1
        # The cross bar's RSI is above the low threshold. Displaying it must not block the buy.
        assert matched[0]["rsi"] is not None
        assert matched[0]["rsi"] >= 30
        assert isinstance(matched[0]["volume"], (int, float))

        blocked = client.put("/api/params", json={"rsi_threshold": 0})
        assert blocked.status_code == 200
        assert blocked.json()["params"]["rsi_threshold"] == 0
        assert blocked.json()["scan"]["pool_active"] == 0
        assert blocked.json()["scan"]["buy_alerts"] == 0
        # The threshold gates daily entry. Charts keep showing RSI and volume.
        for path in ("/api/charts/000001.SZ/daily", "/api/charts/000001.SZ/15m"):
            chart = client.get(path).json()
            assert chart["rsi_period"] == 14
            assert chart["bars"]
            _assert_same_rsi(chart["bars"], 14)

        restored = client.put("/api/params", json={"rsi_threshold": 30})
        assert restored.status_code == 200
        assert restored.json()["scan"]["pool_active"] == 3
        assert restored.json()["scan"]["buy_alerts"] == 3


def test_chart_rsi_period_follows_the_discipline_parameter(tmp_path):
    with _client(tmp_path) as client:
        assert client.post("/api/scan", json={"refresh": False}).status_code == 200
        updated = client.put("/api/params", json={"rsi_period": 21})
        assert updated.status_code == 200
        assert updated.json()["params"]["rsi_period"] == 21
        assert updated.json()["params"]["rsi_threshold"] == 30

        for path in ("/api/charts/000001.SZ/daily", "/api/charts/000001.SZ/15m"):
            chart = client.get(path).json()
            assert chart["rsi_period"] == 21
            assert chart["bars"]
            _assert_same_rsi(chart["bars"], 21)
            assert all(isinstance(bar["volume"], (int, float)) for bar in chart["bars"])

        daily = client.get("/api/charts/000001.SZ/daily").json()["bars"]
        assert daily[14]["rsi"] is None
        assert isinstance(daily[21]["rsi"], (int, float))

        rejected = client.put("/api/params", json={"rsi_period": 1, "rsi_threshold": 101})
        assert rejected.status_code == 422
        params = client.get("/api/params").json()
        assert params["rsi_period"] == 21
        assert params["rsi_threshold"] == 30
        assert client.get("/api/charts/000001.SZ/15m").json()["rsi_period"] == 21
