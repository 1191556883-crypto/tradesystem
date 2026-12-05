"""REST API. There is no order, broker, or account route."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel

from app import __version__
from app.domain.models import Alert, DataWarning, PoolMember, RegimeSnapshot, RuleParams, RuleParamsPatch, ScanResult
from app.safety import BUY_RULE_ID, OBSERVE_RULE_ID, ORDERS_ENABLED
from app.services.engine import AlertEngine

router = APIRouter()


class HealthResponse(BaseModel):
    status: str
    service: str
    version: str
    orders_enabled: bool
    regime_role: str
    data_source: str
    rule_ids: dict[str, str]
    last_scan_at: str | None = None
    as_of: str | None = None
    pool_active: int
    alert_count: int


class ScanRequest(BaseModel):
    refresh: bool = False


class PoolResponse(BaseModel):
    as_of: str | None
    count: int
    members: list[PoolMember]


class AlertResponse(BaseModel):
    total: int
    alerts: list[Alert]


class RegimeResponse(BaseModel):
    regime: RegimeSnapshot | None
    risk_on: bool = False
    detail: str


class ParamsUpdateResponse(BaseModel):
    params: RuleParams
    scan: ScanResult


def _engine(request: Request) -> AlertEngine:
    return request.app.state.engine


@router.get("/health", response_model=HealthResponse, tags=["meta"])
@router.get("/api/health", response_model=HealthResponse, tags=["meta"])
def health(request: Request) -> HealthResponse:
    engine = _engine(request)
    result = engine.result
    return HealthResponse(
        status="ok",
        service="a-share-discipline-alerts",
        version=__version__,
        orders_enabled=ORDERS_ENABLED,
        regime_role="buy_gate",
        data_source=engine.provider.name,
        rule_ids={"observe": OBSERVE_RULE_ID, "buy": BUY_RULE_ID},
        last_scan_at=None if result is None else result.scanned_at.isoformat(timespec="seconds"),
        as_of=None if result is None or result.as_of is None else result.as_of.isoformat(),
        pool_active=0 if result is None else result.pool_active,
        alert_count=0 if result is None else result.observe_alerts + result.buy_alerts,
    )


@router.get("/api/params", response_model=RuleParams, tags=["params"])
def get_params(request: Request) -> RuleParams:
    return _engine(request).params


@router.put("/api/params", response_model=ParamsUpdateResponse, tags=["params"])
def put_params(patch: RuleParamsPatch, request: Request) -> ParamsUpdateResponse:
    """Replace any provided thresholds and recompute the pool and alerts."""
    params, scan = _engine(request).update_params(patch)
    return ParamsUpdateResponse(params=params, scan=scan)


@router.get("/api/pool", response_model=PoolResponse, tags=["pool"])
def get_pool(
    request: Request,
    status: Literal["active", "expired", "exited_stage_low", "all"] = "active",
) -> PoolResponse:
    result = _require_scan(request)
    members = result.pool if status == "all" else [item for item in result.pool if item.status == status]
    return PoolResponse(
        as_of=None if result.as_of is None else result.as_of.isoformat(),
        count=len(members),
        members=members,
    )


@router.get("/api/alerts", response_model=AlertResponse, tags=["alerts"])
def get_alerts(
    request: Request,
    alert_type: Literal["all", "observe", "buy"] = Query(default="all", alias="type"),
    symbol: str | None = None,
    limit: int = Query(default=200, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
) -> AlertResponse:
    result = _require_scan(request)
    alerts = result.alerts
    if alert_type != "all":
        alerts = [item for item in alerts if item.alert_type == alert_type]
    if symbol:
        alerts = [item for item in alerts if item.symbol == symbol]
    window = alerts[offset : offset + limit]
    return AlertResponse(total=len(alerts), alerts=window)


@router.post("/api/scan", response_model=ScanResult, tags=["scan"])
def post_scan(body: ScanRequest, request: Request) -> ScanResult:
    """Run the daily observe scan and the 15-minute buy scan.

    ``refresh`` bypasses the on-disk AkShare cache. Sample data ignores it.
    """
    return _engine(request).scan(refresh=body.refresh)


@router.get("/api/regime", response_model=RegimeResponse, tags=["regime"])
def get_regime(request: Request) -> RegimeResponse:
    result = _engine(request).result
    if result is None or result.regime is None:
        return RegimeResponse(
            regime=None,
            risk_on=False,
            detail="No scan yet. Buy alerts need both series 偏多. Pool entry does not.",
        )
    return RegimeResponse(
        regime=result.regime,
        risk_on=result.regime.risk_on,
        detail=(
            "Both series are 偏多, so buy alerts are allowed."
            if result.regime.risk_on
            else "At least one series is not 偏多, so buy alerts are suppressed. Names can still enter the observe pool."
        ),
    )


def _require_scan(request: Request) -> ScanResult:
    result = _engine(request).result
    if result is None:
        # Empty successful payload keeps the workbench from treating "not scanned" as a crash.
        return ScanResult(
            scanned_at=datetime.now(),
            data_source=_engine(request).provider.name,
            status="ok",
            universe_size=0,
            pool_active=0,
            observe_alerts=0,
            buy_alerts=0,
            warnings=[
                DataWarning(code="not_scanned", message="Call POST /api/scan before reading the pool or alerts.")
            ],
            latest_day_rejections={},
            pool=[],
            alerts=[],
        )
    return result
