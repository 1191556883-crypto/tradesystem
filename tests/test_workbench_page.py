"""The workbench is served by this process. Writes still require a login."""

from fastapi.testclient import TestClient

from app.data.sample import SampleProvider
from app.main import create_app
from app.safety import ORDERS_ENABLED
from app.settings import Settings, can_write_dir, choose_dir
from tests.helpers import TEST_AUTH_PASSWORD, TEST_AUTH_USERNAME, auth_headers
from tests.test_api import _settings


def test_root_serves_the_workbench_and_hides_secrets(tmp_path):
    app = create_app(settings=_settings(tmp_path), provider=SampleProvider())
    with TestClient(app) as client:
        page = client.get("/")
        assert page.status_code == 200
        assert "text/html" in page.headers["content-type"]
        html = page.text
        assert "纪律交易工作台" in html
        assert "绝不下单" in html
        assert "loginDialog" in html
        assert "阶梯低点" not in html
        assert TEST_AUTH_PASSWORD not in html
        assert TEST_AUTH_USERNAME not in html

        script = client.get("/app.js")
        assert script.status_code == 200
        assert "javascript" in script.headers["content-type"]
        js = script.text
        assert "阶段低点" in js
        assert "阶梯低点" not in js
        assert "数据不完整" in js
        assert "数据过期" in js
        assert "东方财富行情受限，本次改用备用数据源。" in js
        assert "上一交易日" not in js
        assert "Authorization" in js
        assert "sessionStorage" in js
        assert "location.search" not in js
        assert 'get("api")' not in js
        assert TEST_AUTH_PASSWORD not in js
        assert "AUTH_PASSWORD" not in js
        assert "DISCIPLINE_WRITE_TOKEN" not in js
        assert 'password = "' not in js
        assert "password:\"" not in js

        css = client.get("/styles.css")
        assert css.status_code == 200
        assert "text/css" in css.headers["content-type"]

        missing = client.get("/workbench/../app/settings.py")
        assert missing.status_code == 404
        assert "auth_password" not in missing.text


def test_session_and_unauthenticated_write(tmp_path):
    assert ORDERS_ENABLED is False
    app = create_app(settings=_settings(tmp_path), provider=SampleProvider())
    anon = TestClient(app)
    authed = TestClient(app, headers=auth_headers())
    with anon, authed:
        page = anon.get("/")
        assert page.status_code == 200
        denied = anon.post("/api/scan", json={"refresh": False})
        assert denied.status_code == 401
        assert denied.json()["detail"] == "Unauthorized"
        assert TEST_AUTH_PASSWORD not in denied.text
        assert anon.get("/api/session").json() == {"authenticated": False, "configured": True}
        assert authed.get("/api/session").json() == {"authenticated": True, "configured": True}
        wrong = anon.get("/api/session", headers=auth_headers(password="not-the-secret"))
        assert wrong.status_code == 401
        assert "not-the-secret" not in wrong.text
        assert anon.get("/api/health").json()["orders_enabled"] is False


def test_session_fails_closed_when_login_is_unset(tmp_path):
    settings = Settings(
        data_source="sample",
        state_path=tmp_path / "state.json",
        cache_dir=tmp_path / "cache",
        scan_on_startup=False,
    )
    app = create_app(settings=settings, provider=SampleProvider())
    with TestClient(app) as client:
        assert client.get("/api/session").json() == {"authenticated": False, "configured": False}
        denied = client.get("/api/session", headers=auth_headers())
        assert denied.status_code == 401
        assert client.post("/api/scan", json={"refresh": False}).status_code == 401


def test_generated_write_token_configures_login(monkeypatch, tmp_path):
    monkeypatch.delenv("AUTH_USERNAME", raising=False)
    monkeypatch.delenv("AUTH_PASSWORD", raising=False)
    monkeypatch.setenv("DISCIPLINE_WRITE_USER", "desk")
    monkeypatch.setenv("DISCIPLINE_WRITE_TOKEN", "generated-token-value")
    monkeypatch.setenv("STATE_PATH", str(tmp_path / "state.json"))
    monkeypatch.setenv("CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.delenv("VERCEL", raising=False)
    monkeypatch.delenv("CURSOR_APP_ID", raising=False)
    monkeypatch.delenv("DATA_SOURCE", raising=False)
    loaded = Settings.from_env()
    assert loaded.auth_configured is True
    assert loaded.auth_username == "desk"
    assert loaded.auth_password == "generated-token-value"
    assert "generated-token-value" not in repr(loaded)
    assert loaded.data_source == "sample"

    monkeypatch.setenv("AUTH_USERNAME", "ada")
    monkeypatch.setenv("AUTH_PASSWORD", "from-auth")
    preferred = Settings.from_env()
    assert preferred.auth_username == "ada"
    assert preferred.auth_password == "from-auth"


def test_hosted_process_defaults_to_akshare(monkeypatch, tmp_path):
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.delenv("DATA_SOURCE", raising=False)
    monkeypatch.delenv("SCAN_ON_STARTUP", raising=False)
    monkeypatch.setenv("STATE_PATH", str(tmp_path / "state.json"))
    monkeypatch.setenv("CACHE_DIR", str(tmp_path / "cache"))
    loaded = Settings.from_env()
    assert loaded.data_source == "akshare"
    assert loaded.startup_scan is False
    monkeypatch.setenv("DATA_SOURCE", "sample")
    assert Settings.from_env().data_source == "sample"


def test_unwritable_data_dir_uses_fallback(tmp_path):
    blocked = tmp_path / "blocked"
    blocked.write_text("not a directory", encoding="utf-8")
    fallback = tmp_path / "fallback"
    assert can_write_dir(blocked) is False
    assert choose_dir(blocked, fallback) == fallback
    assert fallback.is_dir()
