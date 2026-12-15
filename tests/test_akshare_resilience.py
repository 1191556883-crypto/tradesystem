"""AkShare scan resilience. These tests do not open a socket."""

from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.data.akshare_provider import RATE_LIMIT_MESSAGE, AkshareProvider
from app.data.quotes import VendorRateLimit, fetch_eastmoney_spot_page, fetch_tencent_rank_page, is_rate_limit
from app.domain.models import DailyBar, DataWarning, MarketDataset, RuleParams
from app.main import create_app
from app.safety import ORDERS_ENABLED
from app.services.replay import run_replay
from app.settings import Settings
from tests.helpers import auth_headers

SESSION = "2026-12-04"


def _assert_loaded_session(result, session: date) -> None:
    """A loaded book keeps its shared session. It is ok only when that day is the latest close."""
    assert result.dates_agree is True
    assert result.stock_as_of == session
    assert result.index_as_of == session
    assert result.average_as_of == session
    assert result.as_of == session
    assert result.index_daily_empty is False
    latest = result.latest_closed_trading_day
    if session == latest:
        assert result.status == "ok"
    elif latest is not None and session < latest:
        assert result.status == "stale"
        assert result.buy_alerts == 0
        assert not any(alert.alert_type == "buy" for alert in result.alerts)
    else:
        assert result.status == "incomplete"
        assert result.buy_alerts == 0


class _Response:
    def __init__(self, status_code: int, payload: dict):
        self.status_code = status_code
        self._payload = payload

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self) -> dict:
        return self._payload


def _settings(tmp_path, **overrides) -> Settings:
    values = {
        "data_source": "akshare",
        "state_path": tmp_path / "state.json",
        "cache_dir": tmp_path / "cache",
        "scan_on_startup": False,
        "max_symbols": 1,
        "history_calendar_days": 30,
        "akshare_pause_seconds": 0,
        "akshare_retries": 2,
        "akshare_spot_max_pages": 4,
        "akshare_rate_limit_cooldown_seconds": 300,
        "auth_username": "discipline",
        "auth_password": "test-only-secret",
    }
    values.update(overrides)
    return Settings(**values)


def _params() -> RuleParams:
    return RuleParams(tech_etfs=["512480.SH"])


def _daily_row() -> dict:
    return {
        "日期": SESSION,
        "开盘": 10,
        "收盘": 11,
        "最高": 12,
        "最低": 9,
        "成交量": 1000,
        "成交额": 5_000_000_000,
    }


def _spot_rows() -> list[dict]:
    return [
        {"代码": "000001", "名称": "平安银行", "成交额": 2_000_000_000, "成交量": 1_000_000},
        {"代码": "688001", "名称": "科创", "成交额": 9_000_000_000, "成交量": 10},
    ]


def _bar_payload() -> list[dict]:
    return [
        {
            "trade_date": SESSION,
            "open": 10,
            "high": 12,
            "low": 9,
            "close": 11,
            "volume": 1000,
            "amount": 5_000_000_000,
        }
    ]


@pytest.fixture
def calls(monkeypatch):
    seen = {
        "spot": 0,
        "kline": 0,
        "tx_rank": 0,
        "tx_daily": 0,
        "tx_index": 0,
        "sina": 0,
        "halt": 0,
    }

    def spot_page(page, page_size):
        seen["spot"] += 1
        raise VendorRateLimit("push2 ban")

    def kline(**kwargs):
        seen["kline"] += 1
        raise AssertionError("Eastmoney K-line should not run after a ban")

    def tx_rank(offset, count):
        seen["tx_rank"] += 1
        return [], 0

    def tx_daily(symbol, start, end, adjust):
        seen["tx_daily"] += 1
        return []

    def tx_index(symbol, start, end):
        seen["tx_index"] += 1
        return []

    def sina(symbol, period="15"):
        seen["sina"] += 1
        return []

    def halt(session):
        seen["halt"] += 1
        return set()

    monkeypatch.setattr("app.data.akshare_provider.fetch_eastmoney_spot_page", spot_page)
    monkeypatch.setattr("app.data.akshare_provider.fetch_eastmoney_kline", kline)
    monkeypatch.setattr("app.data.akshare_provider.fetch_tencent_rank_page", tx_rank)
    monkeypatch.setattr("app.data.akshare_provider.fetch_tencent_daily", tx_daily)
    monkeypatch.setattr("app.data.akshare_provider.fetch_tencent_index", tx_index)
    monkeypatch.setattr("app.data.akshare_provider.fetch_sina_minutes", sina)
    monkeypatch.setattr("app.data.akshare_provider.fetch_halt_codes", halt)
    monkeypatch.setattr("app.data.akshare_provider.time.sleep", lambda _seconds: None)
    return seen


def test_rate_limit_type_is_not_a_generic_connection_error():
    class Push2RateLimitError(ConnectionError):
        pass

    assert is_rate_limit(Push2RateLimitError("东方财富 push2 行情服务器断开了连接，当前 IP 被临时限流"))
    assert is_rate_limit(VendorRateLimit("ban"))
    assert is_rate_limit(RuntimeError("HTTP 429 Too Many Requests"))
    assert not is_rate_limit(ConnectionError("timed out"))
    assert not is_rate_limit(ValueError("no bars"))


def test_spot_page_parses_one_page_and_rejects_an_empty_board(monkeypatch):
    payload = {
        "data": {
            "total": 2,
            "diff": {
                "1": {"f12": "600519", "f14": "贵州茅台", "f6": 10, "f5": 2},
                "0": {"f12": "000001", "f14": "平安银行", "f6": 9, "f5": 1},
            },
        }
    }
    monkeypatch.setattr(
        "app.data.quotes._http_get",
        lambda url, params: _Response(200, payload),
    )
    rows, total = fetch_eastmoney_spot_page(1, 100)
    assert total == 2
    assert [row["代码"] for row in rows] == ["000001", "600519"]
    assert rows[0]["名称"] == "平安银行"

    monkeypatch.setattr(
        "app.data.quotes._http_get",
        lambda url, params: _Response(200, {"data": None}),
    )
    with pytest.raises(VendorRateLimit):
        fetch_eastmoney_spot_page(1, 100)

    monkeypatch.setattr(
        "app.data.quotes._http_get",
        lambda url, params: _Response(429, {}),
    )
    with pytest.raises(VendorRateLimit):
        fetch_eastmoney_spot_page(1, 100)


def test_tencent_rank_page_converts_turnover_to_yuan(monkeypatch):
    payload = {
        "data": {
            "total": 5582,
            "rank_list": [
                {"code": "sz000001", "name": "平安银行", "turnover": "184994", "volume": "1533255"},
            ],
        }
    }
    monkeypatch.setattr("app.data.quotes._http_get", lambda url, params: _Response(200, payload))
    rows, total = fetch_tencent_rank_page(0, 20)
    assert total == 5582
    assert rows[0]["代码"] == "000001"
    assert rows[0]["成交额"] == 184994 * 10000


def test_call_does_not_retry_a_push2_ban(tmp_path, monkeypatch):
    sleeps: list[float] = []
    monkeypatch.setattr("app.data.akshare_provider.time.sleep", lambda seconds: sleeps.append(seconds))
    provider = AkshareProvider(_settings(tmp_path, akshare_retries=3, akshare_pause_seconds=0.2))
    hits = {"n": 0}

    def banned():
        hits["n"] += 1
        raise VendorRateLimit("ban")

    with pytest.raises(VendorRateLimit):
        provider._call(banned)
    assert hits["n"] == 1
    assert sleeps == []

    def flaky():
        hits["n"] += 1
        if hits["n"] < 4:
            raise ConnectionError("timed out")
        return "ok"

    hits["n"] = 0
    assert provider._call(flaky) == "ok"
    assert hits["n"] == 4


def test_eastmoney_ranking_stops_once_the_cap_is_filled(tmp_path, calls):
    def spot_page(page, page_size):
        calls["spot"] += 1
        assert page == 1
        return _spot_rows(), 5000

    def kline(**kwargs):
        calls["kline"] += 1
        if kwargs["klt"] == "101":
            return [_daily_row()]
        return [{"时间": f"{SESSION} 15:00:00", "开盘": 10, "收盘": 11, "最高": 12, "最低": 9, "成交量": 100, "成交额": 1000}]

    calls_box = calls
    provider = AkshareProvider(_settings(tmp_path))
    # Replace the fixture's raising stubs for the path this test allows.
    import app.data.akshare_provider as provider_module

    provider_module.fetch_eastmoney_spot_page = spot_page
    provider_module.fetch_eastmoney_kline = kline
    dataset = provider.load(_params(), refresh=True)
    result = run_replay(dataset, _params(), data_source="akshare", load_intraday=lambda _symbols: {})
    assert calls_box["spot"] == 1
    assert calls_box["tx_rank"] == 0
    assert calls_box["tx_daily"] == 0
    _assert_loaded_session(result, date(2026, 12, 4))
    assert result.universe_size >= 1
    assert not any(item.code == "provider_rate_limited" for item in result.warnings)


def test_rate_limit_uses_tencent_and_keeps_the_session(tmp_path, calls):
    def tx_rank(offset, count):
        calls["tx_rank"] += 1
        return _spot_rows(), 5582

    def tx_daily(symbol, start, end, adjust):
        calls["tx_daily"] += 1
        return [{"date": SESSION, "open": 10, "close": 11, "high": 12, "low": 9, "volume": 1000, "amount": 5_000_000_000}]

    def tx_index(symbol, start, end):
        calls["tx_index"] += 1
        return [{"date": SESSION, "open": 3600, "close": 3618, "high": 3685, "low": 3607, "volume": 1000, "amount": 9_000_000_000}]

    import app.data.akshare_provider as provider_module

    provider_module.fetch_tencent_rank_page = tx_rank
    provider_module.fetch_tencent_daily = tx_daily
    provider_module.fetch_tencent_index = tx_index
    provider = AkshareProvider(_settings(tmp_path))
    dataset = provider.load(_params(), refresh=True)
    result = run_replay(dataset, _params(), data_source="akshare", load_intraday=provider.load_intraday)
    assert calls["spot"] == 1
    assert calls["kline"] == 0
    assert calls["tx_rank"] == 1
    assert calls["tx_daily"] >= 1
    _assert_loaded_session(result, date(2026, 12, 4))
    assert result.universe_size >= 1
    assert any(item.code == "history_fallback" for item in result.warnings)
    assert not any(item.code == "provider_rate_limited" for item in result.warnings)
    assert "failed fetch" not in " ".join(item.message for item in result.warnings)


def test_cached_book_is_reused_when_the_live_list_is_blocked(tmp_path, calls):
    cache = tmp_path / "cache"
    (cache / "meta").mkdir(parents=True)
    (cache / "daily").mkdir()
    (cache / "index").mkdir()
    (cache / "meta" / "spot.json").write_text(
        '[{"代码": "000001", "名称": "平安银行", "成交额": 2000000000, "成交量": 1000000}]',
        encoding="utf-8",
    )
    payload = __import__("json").dumps(_bar_payload(), ensure_ascii=False)
    (cache / "daily" / "000001.SZ.json").write_text(payload, encoding="utf-8")
    (cache / "daily" / "512480.SH.json").write_text(payload, encoding="utf-8")
    (cache / "index" / "000001.SH.json").write_text(payload, encoding="utf-8")
    provider = AkshareProvider(_settings(tmp_path))
    dataset = provider.load(_params(), refresh=True)
    result = run_replay(dataset, _params(), data_source="akshare", load_intraday=lambda _symbols: {})
    assert calls["spot"] == 1
    assert calls["kline"] == 0
    assert calls["tx_rank"] == 0
    assert calls["tx_daily"] == 0
    assert calls["tx_index"] == 0
    _assert_loaded_session(result, date(2026, 12, 4))
    assert any(item.code == "universe_from_cache" for item in result.warnings)


def test_second_scan_does_not_call_eastmoney_during_cooldown(tmp_path, calls):
    provider = AkshareProvider(_settings(tmp_path))
    provider.load(_params(), refresh=True)
    assert calls["spot"] == 1
    provider.load(_params(), refresh=True)
    assert calls["spot"] == 1
    assert calls["kline"] == 0


def test_rate_limit_without_cache_is_not_an_empty_market(tmp_path, calls):
    assert ORDERS_ENABLED is False
    settings = _settings(tmp_path)
    provider = AkshareProvider(settings)
    app = create_app(settings=settings, provider=provider)
    with TestClient(app, headers=auth_headers()) as client:
        scan = client.post("/api/scan", json={"refresh": True})
        body = scan.json()
        assert body["status"] == "degraded"
        assert body["as_of"] is None
        assert body["universe_size"] == 0
        assert body["pool"] == []
        assert any(item["code"] == "provider_rate_limited" for item in body["warnings"])
        assert any("failed fetch" in item["message"] for item in body["warnings"])
        assert RATE_LIMIT_MESSAGE in {item["message"] for item in body["warnings"]}

        pool = client.get("/api/pool").json()
        assert pool["scan_status"] == "degraded"
        assert pool["count"] == 0
        assert pool["members"] == []
        assert pool["as_of"] is None
        assert any(item["code"] == "provider_rate_limited" for item in pool["warnings"])

        alerts = client.get("/api/alerts").json()
        assert alerts["scan_status"] == "degraded"
        assert alerts["total"] == 0
        assert alerts["alerts"] == []
        assert any(item["code"] == "provider_rate_limited" for item in alerts["warnings"])

        health = client.get("/api/health").json()
        assert health["status"] == "ok"
        assert health["orders_enabled"] is False
        assert health["scan_status"] == "degraded"
        assert health["as_of"] is None


def test_replay_stays_degraded_when_only_the_index_loaded():
    dataset = MarketDataset(
        instruments=[],
        index_symbol="000001.SH",
        index_bars=[
            DailyBar(
                trade_date=date(2026, 12, 4),
                open=1,
                high=1,
                low=1,
                close=1,
                volume=1,
                amount=1,
            )
        ],
        warnings=[DataWarning(code="provider_rate_limited", message=RATE_LIMIT_MESSAGE)],
    )
    result = run_replay(dataset, RuleParams(), data_source="akshare", load_intraday=lambda _symbols: {})
    assert result.status == "degraded"
    assert result.pool == []
    assert result.as_of is None
    assert result.dates_agree is False
    assert result.index_as_of == date(2026, 12, 4)
    assert result.stock_as_of is None
    assert result.buy_alerts == 0
    assert any(item.code == "provider_rate_limited" for item in result.warnings)


def test_akshare_startup_scan_stays_off_and_page_cap_defaults(monkeypatch):
    monkeypatch.setenv("DATA_SOURCE", "akshare")
    monkeypatch.delenv("SCAN_ON_STARTUP", raising=False)
    monkeypatch.delenv("AKSHARE_SPOT_MAX_PAGES", raising=False)
    monkeypatch.delenv("AKSHARE_RATE_LIMIT_COOLDOWN_SECONDS", raising=False)
    settings = Settings.from_env()
    assert settings.startup_scan is False
    assert settings.max_symbols == 80
    assert settings.akshare_spot_max_pages == 4
    assert settings.akshare_rate_limit_cooldown_seconds == 300
