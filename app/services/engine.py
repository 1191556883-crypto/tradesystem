"""Holds parameters, the last dataset, and the last scan."""

from __future__ import annotations

import logging
import threading
from datetime import datetime
from typing import Any, Protocol

from app.domain.models import (
    DataWarning,
    MarketDataset,
    NextDayPnL,
    RuleParams,
    RuleParamsPatch,
    ScanResult,
    TakenBuy,
)
from app.domain.calendar import shanghai_now
from app.domain.symbols import canonical_symbol
from app.services.positions import load_taken_buys, save_taken_buys, taken_buys_path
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
        self.taken_path = taken_buys_path(settings.state_path)
        self.taken_buys = load_taken_buys(self.taken_path)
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

    def list_positions(self) -> list[NextDayPnL]:
        result = self.result
        if result is not None:
            return list(result.positions)
        return [
            NextDayPnL(
                symbol=item.symbol,
                name=item.name,
                bought_at=item.bought_at,
                price=item.price,
                alert_id=item.alert_id,
                recorded_at=item.recorded_at,
            )
            for item in self.taken_buys
        ]

    def record_taken_buy(
        self,
        *,
        symbol: str,
        bought_at: datetime | None,
        price: float | None,
        alert_id: str | None,
        snapshot: dict[str, Any] | None,
    ) -> NextDayPnL:
        """Remember that the user took a buy prompt. This does not submit an order."""
        with self._lock:
            if self.result is None:
                self._scan(refresh=False)
            position = self._build_taken_buy(
                symbol=symbol,
                bought_at=bought_at,
                price=price,
                alert_id=alert_id,
                snapshot=snapshot,
            )
            self.taken_buys = [item for item in self.taken_buys if item.symbol != position.symbol]
            self.taken_buys.append(position)
            save_taken_buys(self.taken_path, self.taken_buys)
            result = self._scan(refresh=False)
            view = next(item for item in result.positions if item.symbol == position.symbol)
            return view

    def clear_taken_buy(self, symbol: str) -> bool:
        """Drop the recorded buy for ``symbol``. Returns False when nothing was stored."""
        with self._lock:
            canonical = canonical_symbol(symbol)
            kept = [item for item in self.taken_buys if item.symbol != canonical]
            if len(kept) == len(self.taken_buys):
                return False
            self.taken_buys = kept
            save_taken_buys(self.taken_path, self.taken_buys)
            self._scan(refresh=False)
            return True

    def _build_taken_buy(
        self,
        *,
        symbol: str,
        bought_at: datetime | None,
        price: float | None,
        alert_id: str | None,
        snapshot: dict[str, Any] | None,
    ) -> TakenBuy:
        canonical = canonical_symbol(symbol)
        alert = None
        if alert_id:
            alerts = [] if self.result is None else self.result.alerts
            alert = next((item for item in alerts if item.id == alert_id), None)
            if alert is None:
                raise ValueError(f"Unknown alert_id {alert_id}")
            if alert.alert_type != "buy":
                raise ValueError("alert_id must refer to a buy alert")
            if alert.symbol != canonical:
                raise ValueError("alert_id belongs to a different symbol")
        resolved = price
        if resolved is None and snapshot:
            resolved = _price_from_snapshot(snapshot)
        if resolved is None and alert is not None:
            resolved = alert.market_snapshot.trigger_bar.close
        if resolved is None or resolved <= 0:
            raise ValueError("price is required when it cannot be read from alert_id or snapshot")
        when = bought_at or (None if alert is None else alert.triggered_at)
        if when is None:
            raise ValueError("bought_at is required when alert_id is omitted")
        name = None if alert is None else alert.name
        if name is None and self.dataset is not None:
            instrument = next((item for item in self.dataset.instruments if item.symbol == canonical), None)
            if instrument is not None:
                name = instrument.name
        return TakenBuy(
            symbol=canonical,
            name=name,
            bought_at=when,
            price=resolved,
            alert_id=None if alert is None else alert.id,
            snapshot=snapshot,
            recorded_at=datetime.now(),
        )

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
            taken_buys=self.taken_buys,
            clock=shanghai_now(),
        )
        save_params(self.settings.state_path, self.params)
        logger.info(
            "scan source=%s status=%s as_of=%s universe=%s pool=%s observe=%s buy=%s warnings=%s",
            self.provider.name,
            self.result.status,
            self.result.as_of,
            self.result.universe_size,
            self.result.pool_active,
            self.result.observe_alerts,
            self.result.buy_alerts,
            len(self.result.warnings),
        )
        return self.result


def _price_from_snapshot(snapshot: dict[str, Any]) -> float | None:
    close = snapshot.get("close")
    if isinstance(close, (int, float)) and not isinstance(close, bool):
        return float(close)
    trigger = snapshot.get("trigger_bar")
    if isinstance(trigger, dict):
        trigger_close = trigger.get("close")
        if isinstance(trigger_close, (int, float)) and not isinstance(trigger_close, bool):
            return float(trigger_close)
    return None
