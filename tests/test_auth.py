"""Write authentication. These tests do not open a socket."""

import logging

from fastapi.testclient import TestClient

from app.data.sample import SampleProvider
from app.main import create_app
from app.safety import ORDERS_ENABLED
from app.settings import Settings
from tests.helpers import TEST_AUTH_PASSWORD, TEST_AUTH_USERNAME, auth_headers
from tests.test_api import _settings


def test_unauthenticated_param_update_is_rejected_and_stored_params_stay(tmp_path):
    app = create_app(settings=_settings(tmp_path), provider=SampleProvider())
    anon = TestClient(app)
    authed = TestClient(app, headers=auth_headers())
    with anon, authed:
        before = anon.get("/api/params").json()
        denied = anon.put("/api/params", json={"volume_multiplier": 2.0})
        assert denied.status_code == 401
        assert denied.json()["detail"] == "Unauthorized"
        assert TEST_AUTH_PASSWORD not in denied.text
        assert anon.get("/api/params").json() == before
        assert not (tmp_path / "state.json").exists()

        wrong = anon.put(
            "/api/params",
            json={"volume_multiplier": 2.0},
            headers=auth_headers(password="not-the-secret"),
        )
        assert wrong.status_code == 401
        assert "not-the-secret" not in wrong.text
        assert anon.get("/api/params").json()["volume_multiplier"] == before["volume_multiplier"]

        updated = authed.put("/api/params", json={"volume_multiplier": 2.0})
        assert updated.status_code == 200
        assert updated.json()["params"]["volume_multiplier"] == 2.0
        assert TEST_AUTH_PASSWORD not in updated.text
        assert anon.get("/api/params").json()["volume_multiplier"] == 2.0
        stored = (tmp_path / "state.json").read_text(encoding="utf-8")
        assert TEST_AUTH_PASSWORD not in stored
        assert TEST_AUTH_USERNAME not in stored


def test_missing_secret_fails_closed_for_every_write(tmp_path, caplog):
    settings = Settings(
        data_source="sample",
        state_path=tmp_path / "state.json",
        cache_dir=tmp_path / "cache",
        scan_on_startup=False,
    )
    assert settings.auth_configured is False
    app = create_app(settings=settings, provider=SampleProvider())
    with TestClient(app) as client, caplog.at_level(logging.WARNING):
        denied = client.put(
            "/api/params",
            json={"volume_multiplier": 3.0},
            headers=auth_headers(),
        )
        assert denied.status_code == 401
        assert client.post("/api/scan", json={"refresh": True}).status_code == 401
        assert (
            client.post(
                "/api/taken-buys",
                json={"symbol": "000001.SZ", "price": 10, "bought_at": "2024-06-03T13:15:00"},
            ).status_code
            == 401
        )
        assert client.delete("/api/taken-buys/000001.SZ").status_code == 401
        assert client.get("/api/params").json()["volume_multiplier"] == 1.5
        assert client.get("/api/health").json()["orders_enabled"] is False
        assert not (tmp_path / "state.json").exists()
        assert TEST_AUTH_PASSWORD not in caplog.text
        text = caplog.text.lower()
        assert "authorization" not in text
        assert "basic " not in text


def test_scan_and_taken_buys_reject_anonymous_writes(tmp_path, caplog):
    class Provider(SampleProvider):
        def __init__(self) -> None:
            self.loads = 0

        def load(self, params, refresh: bool = False):
            self.loads += 1
            return super().load(params, refresh=refresh)

    provider = Provider()
    app = create_app(settings=_settings(tmp_path), provider=provider)
    anon = TestClient(app)
    authed = TestClient(app, headers=auth_headers())
    with anon, authed, caplog.at_level(logging.WARNING):
        assert anon.post("/api/scan", json={"refresh": True}).status_code == 401
        assert provider.loads == 0
        scanned = authed.post("/api/scan", json={"refresh": False})
        assert scanned.status_code == 200
        assert scanned.json()["buy_alerts"] == 3
        assert provider.loads == 1
        assert anon.post("/api/scan", json={"refresh": True}).status_code == 401
        assert provider.loads == 1

        body = {"symbol": "000001.SZ", "price": 10.5, "bought_at": "2024-06-03T13:15:00"}
        assert anon.post("/api/taken-buys", json=body).status_code == 401
        assert anon.get("/api/taken-buys").json()["count"] == 0
        recorded = authed.post("/api/taken-buys", json=body)
        assert recorded.status_code == 200
        assert anon.delete("/api/taken-buys/000001.SZ").status_code == 401
        assert anon.get("/api/taken-buys").json()["count"] == 1
        cleared = authed.delete("/api/taken-buys/000001.SZ")
        assert cleared.status_code == 200
        assert anon.get("/api/taken-buys").json()["count"] == 0

        assert anon.get("/api/health").json()["orders_enabled"] is False
        assert ORDERS_ENABLED is False
        rejected = authed.put("/api/params", json={"orders_enabled": True})
        assert rejected.status_code == 422
        assert anon.get("/api/health").json()["orders_enabled"] is False
        for path in anon.get("/openapi.json").json()["paths"]:
            lowered = path.lower()
            assert "order" not in lowered
            assert "broker" not in lowered
        assert TEST_AUTH_PASSWORD not in caplog.text


def test_auth_env_stays_out_of_repr(monkeypatch):
    monkeypatch.delenv("AUTH_USERNAME", raising=False)
    monkeypatch.delenv("AUTH_PASSWORD", raising=False)
    assert Settings.from_env().auth_configured is False
    monkeypatch.setenv("AUTH_USERNAME", "ada")
    monkeypatch.setenv("AUTH_PASSWORD", "s3cret-value")
    loaded = Settings.from_env()
    assert loaded.auth_configured is True
    assert loaded.auth_username == "ada"
    assert "s3cret-value" not in repr(loaded)
    monkeypatch.setenv("AUTH_PASSWORD", "   ")
    assert Settings.from_env().auth_configured is False
