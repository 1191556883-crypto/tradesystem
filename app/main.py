"""FastAPI entrypoint. The process never places orders."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from app import __version__
from app.api.routes import router
from app.data.sample import SampleProvider
from app.safety import assert_no_order_capability
from app.services.engine import AlertEngine, MarketDataProvider
from app.settings import Settings

logger = logging.getLogger(__name__)
_WORKBENCH_DIR = Path(__file__).resolve().parents[1] / "workbench"
_WORKBENCH_FILES = {
    "index.html": "text/html; charset=utf-8",
    "app.js": "text/javascript; charset=utf-8",
    "styles.css": "text/css; charset=utf-8",
}


def build_provider(settings: Settings) -> MarketDataProvider:
    if settings.data_source == "akshare":
        from app.data.akshare_provider import AkshareProvider

        return AkshareProvider(settings)
    if settings.data_source == "sample":
        return SampleProvider()
    raise ValueError(f"Unknown data source: {settings.data_source}")


def create_app(
    settings: Settings | None = None,
    provider: MarketDataProvider | None = None,
) -> FastAPI:
    settings = settings or Settings.from_env()
    provider = provider or build_provider(settings)
    engine = AlertEngine(provider, settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        assert_no_order_capability()
        if app.state.engine.settings.startup_scan:
            app.state.engine.scan(refresh=False)
        yield

    app = FastAPI(
        title="A-share Discipline Alerts",
        version=__version__,
        description=(
            "Observe-pool, buy, and next-day sell alerts for a personal A-share discipline system. "
            "Buy prompts are limited to the afternoon window. This service never places orders "
            "and does not talk to a broker. State-changing routes require HTTP Basic login "
            "from AUTH_USERNAME and AUTH_PASSWORD, and fail closed when those are unset."
        ),
        lifespan=lifespan,
    )
    app.state.engine = engine
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(router)
    _mount_workbench(app)
    return app


def _mount_workbench(app: FastAPI) -> None:
    """Serve the page from this process so one origin opens the system.

    Paths are fixed names. A request cannot choose the file.
    """

    def send(name: str) -> FileResponse:
        media_type = _WORKBENCH_FILES.get(name)
        path = _WORKBENCH_DIR / name
        if media_type is None or not path.is_file():
            raise HTTPException(status_code=404, detail="Workbench file is missing")
        response = FileResponse(path, media_type=media_type)
        response.headers["Cache-Control"] = "no-cache"
        return response

    @app.get("/", include_in_schema=False)
    def workbench_index() -> FileResponse:
        return send("index.html")

    @app.get("/app.js", include_in_schema=False)
    def workbench_script() -> FileResponse:
        return send("app.js")

    @app.get("/styles.css", include_in_schema=False)
    def workbench_styles() -> FileResponse:
        return send("styles.css")


logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
app = create_app()
