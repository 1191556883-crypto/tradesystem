"""Stock, 上证综指, and average-price dates in one scan. These tests do not open a socket."""

from datetime import date, datetime, timedelta

from fastapi.testclient import TestClient

from app.data.sample import SampleProvider
from app.data.synthetic import build_golden_cross_intraday, build_qualifying_daily, build_trend_daily
from app.domain.calendar import latest_closed_trading_day
from app.domain.models import AveragePriceSeries, Instrument, MarketDataset, RuleParams
from app.main import create_app
from app.safety import ORDERS_ENABLED
from app.services.replay import run_replay
from app.services.state import save_params
from tests.helpers import auth_headers
from tests.test_api import _settings

# Thursday 2026-12-10 and Friday 2026-12-11 are both cash sessions.
END = date(2026, 12, 10)
NEXT = date(2026, 12, 11)


def _weekdays_ending(end: date, count: int) -> list[date]:
    found: list[date] = []
    cursor = end
    while len(found) < count:
        if cursor.weekday() < 5:
            found.append(cursor)
        cursor -= timedelta(days=1)
    return list(reversed(found))


def _average(dates) -> AveragePriceSeries:
    return AveragePriceSeries(
        source="symbol",
        symbol="000985.SH",
        detail="rising test series",
        bars=build_trend_daily(dates, start_price=20, drift=0.004),
    )


def _book(*, extra_stock_day: date | None = None, index_bars=None, second_stock_end: date | None = None):
    dates = _weekdays_ending(END, 90)
    built = build_qualifying_daily(n=90, start=dates[0])
    assert built.dates[-1] == END
    daily = [bar.model_copy() for bar in built.bars]
    if extra_stock_day is not None:
        last = daily[-1]
        daily.append(
            last.model_copy(
                update={
                    "trade_date": extra_stock_day,
                    "open": last.close,
                    "high": last.close,
                    "low": last.close,
                    "close": last.close,
                }
            )
        )
    cross = built.dates[built.signal_index + 1]
    intraday = build_golden_cross_intraday(
        warmup_dates=[built.dates[built.signal_index - 1], built.dates[built.signal_index]],
        cross_date=cross,
    )
    instruments = [Instrument(symbol="000001.SZ", name="日期", daily=daily, intraday=intraday)]
    if second_stock_end is not None:
        other_dates = _weekdays_ending(second_stock_end, 90)
        other = build_qualifying_daily(n=90, start=other_dates[0])
        assert other.dates[-1] == second_stock_end
        instruments.append(Instrument(symbol="000002.SZ", name="另一日", daily=[bar.model_copy() for bar in other.bars]))
    params = RuleParams(average_price_mode="symbol", average_price_symbol="000985.SH")
    loaded_index = build_trend_daily(built.dates, start_price=3500, drift=0.004) if index_bars is None else index_bars
    dataset = MarketDataset(
        instruments=instruments,
        index_symbol="000001.SH",
        index_bars=loaded_index,
        average_price=_average(built.dates),
    )
    return params, dataset


def _replay(dataset, params, clock: datetime):
    return run_replay(dataset, params, data_source="memory", clock=clock)


def test_exchange_calendar_uses_the_shanghai_close_and_the_2026_holidays():
    assert latest_closed_trading_day(datetime(2026, 12, 11, 15, 0)) == NEXT
    assert latest_closed_trading_day(datetime(2026, 12, 11, 14, 59)) == END
    assert latest_closed_trading_day(datetime(2026, 12, 12, 12, 0)) == NEXT
    assert latest_closed_trading_day(datetime(2026, 12, 15, 8, 24)) == date(2026, 12, 14)
    assert latest_closed_trading_day(datetime(2026, 10, 8, 10, 0)) == date(2026, 9, 30)
    assert latest_closed_trading_day(datetime(2026, 1, 5, 9, 0)) == date(2025, 12, 31)
    assert latest_closed_trading_day(datetime(2026, 1, 2, 16, 0)) == date(2025, 12, 31)


def test_aligned_dates_on_the_latest_close_still_emit_buys():
    params, dataset = _book()
    result = _replay(dataset, params, datetime(2026, 12, 10, 16, 0))
    assert result.status == "ok"
    assert result.dates_agree is True
    assert result.stock_as_of == result.index_as_of == result.average_as_of == END
    assert result.as_of == END
    assert result.latest_closed_trading_day == END
    assert result.index_daily_empty is False
    assert result.buy_alerts >= 1
    assert any(alert.alert_type == "buy" for alert in result.alerts)


def test_shared_date_before_the_latest_close_is_stale_and_emits_no_buys():
    params, dataset = _book()
    current = _replay(dataset, params, datetime(2026, 12, 10, 16, 0))
    stale = _replay(dataset, params, datetime(2026, 12, 11, 16, 0))
    assert current.status == "ok"
    assert current.buy_alerts >= 1
    assert current.observe_alerts == stale.observe_alerts
    assert stale.status == "stale"
    assert stale.dates_agree is True
    assert stale.as_of == END
    assert stale.stock_as_of == stale.index_as_of == stale.average_as_of == END
    assert stale.latest_closed_trading_day == NEXT
    assert stale.buy_alerts == 0
    assert not any(alert.alert_type == "buy" for alert in stale.alerts)
    assert any(item.code == "session_stale" for item in stale.warnings)


def test_stock_ahead_of_the_index_is_incomplete_and_not_shown_as_the_trading_day():
    params, dataset = _book(extra_stock_day=NEXT)
    result = _replay(dataset, params, datetime(2026, 12, 11, 16, 0))
    assert result.status == "incomplete"
    assert result.dates_agree is False
    assert result.stock_as_of == NEXT
    assert result.index_as_of == END
    assert result.average_as_of == END
    assert result.as_of is None
    assert result.buy_alerts == 0
    assert not any(alert.alert_type == "buy" for alert in result.alerts)
    assert any(item.code == "session_incomplete" for item in result.warnings)


def test_stocks_that_do_not_share_a_date_leave_stock_as_of_blank():
    params, dataset = _book(second_stock_end=NEXT)
    result = _replay(dataset, params, datetime(2026, 12, 11, 16, 0))
    assert result.stock_as_of is None
    assert result.dates_agree is False
    assert result.status == "incomplete"
    assert result.as_of is None
    assert result.buy_alerts == 0


def test_empty_index_series_is_incomplete_and_emits_no_buys():
    params, aligned = _book()
    assert _replay(aligned, params, datetime(2026, 12, 10, 16, 0)).buy_alerts >= 1
    params, dataset = _book(index_bars=[])
    result = _replay(dataset, params, datetime(2026, 12, 10, 16, 0))
    assert result.status == "incomplete"
    assert result.index_daily_empty is True
    assert result.index_as_of is None
    assert result.dates_agree is False
    assert result.as_of is None
    assert result.buy_alerts == 0
    assert not any(alert.alert_type == "buy" for alert in result.alerts)


class _Provider:
    name = "memory"

    def __init__(self, dataset) -> None:
        self.dataset = dataset

    def load(self, params, refresh: bool = False):
        del params, refresh
        return self.dataset

    def load_intraday(self, symbols):
        del symbols
        return {}


def _client(tmp_path, monkeypatch, dataset, params, moment: datetime) -> TestClient:
    save_params(tmp_path / "state.json", params)
    monkeypatch.setattr("app.services.engine.shanghai_now", lambda: moment)
    app = create_app(settings=_settings(tmp_path), provider=_Provider(dataset))
    return TestClient(app, headers=auth_headers())


def test_health_and_regime_publish_the_workbench_date_fields(tmp_path, monkeypatch):
    params, dataset = _book()
    with _client(tmp_path, monkeypatch, dataset, params, datetime(2026, 12, 10, 16, 0)) as client:
        scan = client.post("/api/scan", json={"refresh": False})
        assert scan.status_code == 200
        body = scan.json()
        assert body["status"] == "ok"
        assert body["dates_agree"] is True
        assert body["stock_as_of"] == "2026-12-10"
        assert body["index_as_of"] == "2026-12-10"
        assert body["average_as_of"] == "2026-12-10"
        assert body["latest_closed_trading_day"] == "2026-12-10"
        assert body["index_daily_empty"] is False
        assert body["buy_alerts"] >= 1
        assert ORDERS_ENABLED is False
        health = client.get("/api/health").json()
        regime = client.get("/api/regime").json()
        for payload in (health, regime):
            assert payload["stock_as_of"] == "2026-12-10"
            assert payload["index_as_of"] == "2026-12-10"
            assert payload["average_as_of"] == "2026-12-10"
            assert payload["dates_agree"] is True
            assert payload["latest_closed_trading_day"] == "2026-12-10"
            assert payload["index_daily_empty"] is False
        assert health["orders_enabled"] is False
        assert health["scan_status"] == "ok"
        chart = client.get("/api/charts/000001.SH/daily")
        assert chart.status_code == 200
        payload = chart.json()
        assert payload["symbol"] == "000001.SH"
        assert payload["name"] == "上证综指"
        assert payload["bars"]
        assert payload["bars"][-1]["trade_date"] == health["index_as_of"]
        stock = client.get("/api/charts/000001.SZ/daily").json()
        assert stock["symbol"] == "000001.SZ"
        assert stock["bars"]


def test_api_marks_stale_mismatched_and_empty_index_scans(tmp_path, monkeypatch):
    params, dataset = _book()
    with _client(tmp_path, monkeypatch, dataset, params, datetime(2026, 12, 11, 16, 0)) as client:
        stale = client.post("/api/scan", json={"refresh": True}).json()
        assert stale["status"] == "stale"
        assert stale["dates_agree"] is True
        assert stale["as_of"] == "2026-12-10"
        assert stale["buy_alerts"] == 0
        assert not any(item["alert_type"] == "buy" for item in stale["alerts"])
        health = client.get("/api/health").json()
        regime = client.get("/api/regime").json()
        assert health["latest_closed_trading_day"] == regime["latest_closed_trading_day"] == "2026-12-11"
        assert health["stock_as_of"] == regime["stock_as_of"] == "2026-12-10"
        assert health["dates_agree"] is True

    params, mismatched = _book(extra_stock_day=NEXT)
    with _client(tmp_path, monkeypatch, mismatched, params, datetime(2026, 12, 11, 16, 0)) as client:
        mixed = client.post("/api/scan", json={"refresh": True}).json()
        assert mixed["status"] == "incomplete"
        assert mixed["dates_agree"] is False
        assert mixed["as_of"] is None
        assert mixed["stock_as_of"] == "2026-12-11"
        assert mixed["index_as_of"] == "2026-12-10"
        assert mixed["buy_alerts"] == 0
        assert not any(item["alert_type"] == "buy" for item in mixed["alerts"])
        assert client.get("/api/health").json()["dates_agree"] is False
        assert client.get("/api/regime").json()["average_as_of"] == "2026-12-10"

    params, empty = _book(index_bars=[])
    with _client(tmp_path, monkeypatch, empty, params, datetime(2026, 12, 10, 16, 0)) as client:
        missing = client.post("/api/scan", json={"refresh": True}).json()
        assert missing["status"] == "incomplete"
        assert missing["index_daily_empty"] is True
        assert missing["index_as_of"] is None
        assert missing["buy_alerts"] == 0
        assert client.get("/api/charts/000001.SH/daily").json()["bars"] == []
        assert client.get("/api/health").json()["index_daily_empty"] is True
        assert client.get("/api/regime").json()["index_daily_empty"] is True


def test_sample_index_daily_chart_returns_the_loaded_series(tmp_path):
    app = create_app(settings=_settings(tmp_path), provider=SampleProvider())
    with TestClient(app, headers=auth_headers()) as client:
        scan = client.post("/api/scan", json={"refresh": False})
        assert scan.status_code == 200
        body = scan.json()
        assert body["status"] == "ok"
        assert body["dates_agree"] is True
        assert body["buy_alerts"] == 3
        assert body["stock_as_of"] == body["index_as_of"] == body["average_as_of"] == body["as_of"]
        assert body["index_daily_empty"] is False
        health = client.get("/health").json()
        assert health["orders_enabled"] is False
        assert health["dates_agree"] is True
        assert health["index_as_of"] == body["index_as_of"]
        chart = client.get("/api/charts/000001.SH/daily").json()
        assert chart["name"] == "上证综指"
        assert chart["bars"]
        assert chart["bars"][-1]["trade_date"] == health["index_as_of"]
        minutes = client.get("/api/charts/000001.SH/15m").json()
        assert minutes["bars"]
        assert minutes["bars"][-1]["end_time"]
