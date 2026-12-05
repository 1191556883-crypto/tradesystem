"""Holds parameters, the last dataset, and the last scan."""

from __future__ import annotations

import logging
import threading
from typing import Protocol

from app.domain.models import (
    DataWarning,
    MarketDataset,
    RuleParams,
    RuleParamsPatch,
    ScanResult,
)
from app.services.replay import run_replay
from app.services.state import load_params, save_params
from app.settings import Settings

logger = logging.getLogger(__name__)

_UNIVERSE_FIELDS = ("tech_etfs", "index_symbol", "average_price_mode", "average_price_symbol")


class MarketDataProvider(Protocol):
    name: str

    def load(self, params: RuleParams, refresh: bool = False) -> MarketDataset: ...

    def load_intraday(self, symbols: list[str]) -> dict: ...


class AlertEngine:
    def __init__(self, provider: MarketDataProvider, settings: Settings) -> None:
        self.provider = provider
        self.settings = settings
        self.params = load_params(settings.state_path)
        self.dataset: MarketDataset | None = None
        self.result: ScanResult | None = None
        self._lock = threading.Lock()

    def scan(self, refresh: bool = False) -> ScanResult:
        with self._lock:
            return self._scan(refresh=refresh)

    def update_params(self, patch: RuleParamsPatch) -> tuple[RuleParams, ScanResult]:
        with self._lock:
            updated = self.params.with_updates(**patch.changes())
            universe_changed = any(getattr(updated, field) != getattr(self.params, field) for field in _UNIVERSE_FIELDS)
            self.params = updated
            save_params(self.settings.state_path, self.params)
            result = self._scan(refresh=universe_changed or self.dataset is None)
            return self.params, result

    def _scan(self, refresh: bool) -> ScanResult:
        if refresh or self.dataset is None:
            try:
                self.dataset = self.provider.load(self.params, refresh=refresh)
            except Exception as exc:  # noqa: BLE001 - keep the API up when the source fails
                logger.exception("Market data load failed")
                self.dataset = MarketDataset(
                    instruments=[],
                    index_symbol=self.params.index_symbol,
                    warnings=[
                        DataWarning(
                            code="provider_unavailable",
                            message=f"Data source failed: {exc}. No alerts were produced.",
                        )
                    ],
                )
        assert self.dataset is not None
        self.result = run_replay(
            self.dataset,
            self.params,
            data_source=self.provider.name,
            load_intraday=self.provider.load_intraday,
        )
        save_params(self.settings.state_path, self.params)
        logger.info(
            "scan source=%s universe=%s pool=%s observe=%s buy=%s warnings=%s",
            self.provider.name,
            self.result.universe_size,
            self.result.pool_active,
            self.result.observe_alerts,
            self.result.buy_alerts,
            len(self.result.warnings),
        )
        return self.result
