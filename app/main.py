"""FastAPI entrypoint. The process never places orders."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app import __version__
from app.api.routes import router
from app.data.sample import SampleProvider
from app.safety import assert_no_order_capability
from app.services.engine import AlertEngine, MarketDataProvider
from app.settings import Settings

logger = logging.getLogger(__name__)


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
    return app


logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
app = create_app()
