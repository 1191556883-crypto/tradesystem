"""REST API. There is no order, broker, or account route."""

from __future__ import annotations

import math
from datetime import date, datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field, ValidationError

from app import __version__
from app.api.auth import require_writer
from app.domain.calendar import latest_closed_trading_day
from app.domain.indicators import rsi_wilder
from app.domain.models import (
    Alert,
    DailyBar,
    DataWarning,
    EntryRejection,
    IntradayBar,
    NextDayPnL,
    PoolMember,
    RegimeSnapshot,
    RuleParams,
    RuleParamsPatch,
    ScanResult,
    ScanStatus,
)
from app.domain.symbols import canonical_symbol
from app.safety import BUY_RULE_ID, OBSERVE_RULE_ID, ORDERS_ENABLED, SELL_RULE_ID
from app.services.engine import AlertEngine

router = APIRouter()


class SessionResponse(BaseModel):
    """Whether this request's login may write. The secret is not returned."""

    authenticated: bool
    configured: bool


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
    scan_status: str | None = None
    stock_as_of: date | None = None
    index_as_of: date | None = None
    average_as_of: date | None = None
    dates_agree: bool = False
    latest_closed_trading_day: date | None = None
    index_daily_empty: bool = True
    pool_active: int
    alert_count: int
    warnings: list[DataWarning] = Field(default_factory=list)


class ScanRequest(BaseModel):
    refresh: bool = False


class PoolResponse(BaseModel):
    scan_status: ScanStatus
    as_of: str | None
    count: int
    members: list[PoolMember]
    warnings: list[DataWarning] = Field(default_factory=list)


class AlertResponse(BaseModel):
    scan_status: ScanStatus
    as_of: str | None = None
    total: int
    alerts: list[Alert]
    warnings: list[DataWarning] = Field(default_factory=list)


class RejectionResponse(BaseModel):
    scan_status: ScanStatus
    as_of: str | None = None
    total: int
    rejections: list[EntryRejection]
    warnings: list[DataWarning] = Field(default_factory=list)


class RegimeResponse(BaseModel):
    regime: RegimeSnapshot | None
    risk_on: bool = False
    detail: str
    stock_as_of: date | None = None
    index_as_of: date | None = None
    average_as_of: date | None = None
    dates_agree: bool = False
    latest_closed_trading_day: date | None = None
    index_daily_empty: bool = True


class ParamsUpdateResponse(BaseModel):
    params: RuleParams
    scan: ScanResult


class ChartBar(BaseModel):
    trade_date: date | None = None
    end_time: datetime | None = None
    open: float
    high: float
    low: float
    close: float
    volume: float
    rsi: float | None = None


class ChartResponse(BaseModel):
    symbol: str
    name: str | None = None
    timeframe: Literal["1d", "15m"]
    rsi_period: int
    bars: list[ChartBar] = Field(default_factory=list)


class TakenBuyRequest(BaseModel):
    """Record that the user took a buy prompt. This does not submit an order."""

    model_config = {"extra": "forbid"}

    symbol: str
    bought_at: datetime | None = None
    price: float | None = Field(default=None, gt=0)
    alert_id: str | None = None
    snapshot: dict | None = None


class TakenBuyListResponse(BaseModel):
    count: int
    positions: list[NextDayPnL]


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
        rule_ids={"observe": OBSERVE_RULE_ID, "buy": BUY_RULE_ID, "sell": SELL_RULE_ID},
        last_scan_at=None if result is None else result.scanned_at.isoformat(timespec="seconds"),
        as_of=None if result is None or result.as_of is None else result.as_of.isoformat(),
        scan_status="not_scanned" if result is None else result.status,
        pool_active=0 if result is None else result.pool_active,
        alert_count=0 if result is None else result.observe_alerts + result.buy_alerts + result.sell_alerts,
        warnings=[] if result is None else result.warnings,
        **_session_kwargs(result),
    )


@router.get("/api/session", response_model=SessionResponse, tags=["meta"])
def get_session(request: Request) -> SessionResponse:
    """Check a write login without changing parameters, the scan, or a taken buy.

    No ``Authorization`` header is a normal read: ``authenticated`` is false.
    A header is checked with the same rule as the write routes. A missing
    server login still fails closed when a header is sent.
    """
    settings = _engine(request).settings
    if not request.headers.get("authorization"):
        return SessionResponse(authenticated=False, configured=settings.auth_configured)
    require_writer(request)
    return SessionResponse(authenticated=True, configured=True)


@router.get("/api/params", response_model=RuleParams, tags=["params"])
def get_params(request: Request) -> RuleParams:
    return _engine(request).params


@router.put(
    "/api/params",
    response_model=ParamsUpdateResponse,
    tags=["params"],
    dependencies=[Depends(require_writer)],
)
def put_params(patch: RuleParamsPatch, request: Request) -> ParamsUpdateResponse:
    """Replace any provided thresholds and recompute the pool and alerts.

    A threshold that fails validation, including ``rsi_threshold <= 0``, a
    slow MA period that is not longer than the fast period, and an inverted
    buy window, is a 422. The stored parameters are left unchanged.
    """
    try:
        params, scan = _engine(request).update_params(patch)
    except ValidationError as exc:
        raise _parameter_error(exc) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail=[{"loc": ["body"], "msg": str(exc), "type": "value_error"}],
        ) from exc
    return ParamsUpdateResponse(params=params, scan=scan)


@router.get("/api/pool", response_model=PoolResponse, tags=["pool"])
def get_pool(
    request: Request,
    status: Literal["active", "expired", "exited_stage_low", "all"] = "active",
) -> PoolResponse:
    result = _require_scan(request)
    members = result.pool if status == "all" else [item for item in result.pool if item.status == status]
    return PoolResponse(
        scan_status=result.status,
        as_of=None if result.as_of is None else result.as_of.isoformat(),
        count=len(members),
        members=members,
        warnings=result.warnings,
    )


@router.get("/api/rejections", response_model=RejectionResponse, tags=["pool"])
def get_rejections(
    request: Request,
    symbol: str | None = None,
) -> RejectionResponse:
    """Names judged on the last session that never entered the observe pool.

    ``reasons`` and ``detail`` say which rule stopped entry. A name that
    entered and later left is a pool row (``status=exited_stage_low``), not a
    rejection. Optional ``symbol`` filters the list.
    """
    result = _require_scan(request)
    rows = result.rejections
    if symbol:
        try:
            wanted = canonical_symbol(symbol)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        rows = [item for item in rows if item.symbol == wanted]
    return RejectionResponse(
        scan_status=result.status,
        as_of=None if result.as_of is None else result.as_of.isoformat(),
        total=len(rows),
        rejections=rows,
        warnings=result.warnings,
    )


@router.get("/api/alerts", response_model=AlertResponse, tags=["alerts"])
def get_alerts(
    request: Request,
    alert_type: Literal["all", "observe", "buy", "buy_suppressed", "sell"] = Query(default="all", alias="type"),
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
    return AlertResponse(
        scan_status=result.status,
        as_of=None if result.as_of is None else result.as_of.isoformat(),
        total=len(alerts),
        alerts=window,
        warnings=result.warnings,
    )


@router.get("/api/taken-buys", response_model=TakenBuyListResponse, tags=["taken-buys"])
def get_taken_buys(request: Request) -> TakenBuyListResponse:
    """Recorded buys and their next-session floating profit. Empty until the user records one."""
    positions = _engine(request).list_positions()
    return TakenBuyListResponse(count=len(positions), positions=positions)


@router.post(
    "/api/taken-buys",
    response_model=NextDayPnL,
    tags=["taken-buys"],
    dependencies=[Depends(require_writer)],
)
def post_taken_buy(body: TakenBuyRequest, request: Request) -> NextDayPnL:
    """Record that the user took a buy prompt.

    Pass ``price``, or ``alert_id`` of a buy alert, or a ``snapshot`` with
    ``close`` / ``trigger_bar.close``. ``bought_at`` defaults to the buy alert
    time when ``alert_id`` is set. One open record is kept per symbol. This
    does not submit an order.
    """
    try:
        return _engine(request).record_taken_buy(
            symbol=body.symbol,
            bought_at=body.bought_at,
            price=body.price,
            alert_id=body.alert_id,
            snapshot=body.snapshot,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.delete(
    "/api/taken-buys/{symbol}",
    response_model=TakenBuyListResponse,
    tags=["taken-buys"],
    dependencies=[Depends(require_writer)],
)
def delete_taken_buy(symbol: str, request: Request) -> TakenBuyListResponse:
    """Clear the recorded buy for one symbol. The next-day sell alert goes with it."""
    try:
        removed = _engine(request).clear_taken_buy(symbol)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not removed:
        raise HTTPException(status_code=404, detail=f"No taken buy recorded for {symbol}")
    positions = _engine(request).list_positions()
    return TakenBuyListResponse(count=len(positions), positions=positions)


@router.post(
    "/api/scan",
    response_model=ScanResult,
    tags=["scan"],
    dependencies=[Depends(require_writer)],
)
def post_scan(body: ScanRequest, request: Request) -> ScanResult:
    """Run the daily observe scan and the 15-minute buy scan.

    ``refresh`` bypasses the on-disk AkShare cache. Sample data ignores it.
    """
    return _engine(request).scan(refresh=body.refresh)


@router.get("/api/regime", response_model=RegimeResponse, tags=["regime"])
def get_regime(request: Request) -> RegimeResponse:
    result = _engine(request).result
    fields = _session_kwargs(result)
    if result is None or result.regime is None:
        return RegimeResponse(
            regime=None,
            risk_on=False,
            detail="No scan yet. Buy alerts need both 上证综指 and the all-A average to be 好. Pool entry does not.",
            **fields,
        )
    return RegimeResponse(
        regime=result.regime,
        risk_on=result.regime.risk_on,
        detail=(
            "Both 上证综指 and the all-A average are 好, so buy alerts are allowed."
            if result.regime.risk_on
            else "At least one series is not 好, so buy alerts are suppressed. Names can still enter the observe pool. A golden cross is kept and marked blocked by the market."
        ),
        **fields,
    )


@router.get("/api/charts/{symbol}/daily", response_model=ChartResponse, tags=["charts"])
def get_daily_chart(
    symbol: str,
    request: Request,
    rsi_period: int | None = Query(default=None, ge=2),
) -> ChartResponse:
    """Daily bars with OHLC, volume, and RSI. Missing bars are omitted."""
    return _chart(request, symbol, "1d", rsi_period)


@router.get("/api/charts/{symbol}/15m", response_model=ChartResponse, tags=["charts"])
def get_intraday_chart(
    symbol: str,
    request: Request,
    rsi_period: int | None = Query(default=None, ge=2),
) -> ChartResponse:
    """15-minute bars with OHLC, volume, and RSI. Missing bars are omitted."""
    return _chart(request, symbol, "15m", rsi_period)


def _chart(
    request: Request,
    raw_symbol: str,
    timeframe: Literal["1d", "15m"],
    rsi_period: int | None,
) -> ChartResponse:
    engine = _engine(request)
    try:
        symbol = canonical_symbol(raw_symbol)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    period = engine.params.rsi_period if rsi_period is None else rsi_period
    name, bars = _chart_bars(engine, symbol, timeframe)
    return ChartResponse(
        symbol=symbol,
        name=name,
        timeframe=timeframe,
        rsi_period=period,
        bars=_chart_points(bars, timeframe, period),
    )


def _chart_bars(engine: AlertEngine, symbol: str, timeframe: Literal["1d", "15m"]):
    dataset = engine.dataset
    if dataset is None:
        return None, []
    # 上证综指 is stored on the dataset, not in the stock list. Looking only at
    # instruments made GET /api/charts/000001.SH/daily an empty series.
    if symbol == dataset.index_symbol:
        name = "上证综指" if symbol == "000001.SH" else dataset.index_symbol
        if timeframe == "1d":
            return name, list(dataset.index_bars)
        return name, list(dataset.index_intraday)
    instrument = next((item for item in dataset.instruments if item.symbol == symbol), None)
    if instrument is None:
        return None, []
    if timeframe == "1d":
        return instrument.name, list(instrument.daily)
    if instrument.intraday:
        return instrument.name, list(instrument.intraday)
    try:
        loaded = engine.provider.load_intraday([symbol]).get(symbol) or []
    except Exception:  # noqa: BLE001 - a chart read must not invent bars
        loaded = []
    return instrument.name, list(loaded)


def _chart_points(
    bars: list[DailyBar] | list[IntradayBar],
    timeframe: Literal["1d", "15m"],
    rsi_period: int,
) -> list[ChartBar]:
    usable: list[DailyBar | IntradayBar] = []
    for bar in bars:
        if not _finite_bar(bar):
            continue
        usable.append(bar)
    rsi_values = rsi_wilder([bar.close for bar in usable], rsi_period) if usable else []
    points: list[ChartBar] = []
    for bar, rsi in zip(usable, rsi_values, strict=True):
        if timeframe == "1d":
            assert isinstance(bar, DailyBar)
            points.append(
                ChartBar(
                    trade_date=bar.trade_date,
                    open=bar.open,
                    high=bar.high,
                    low=bar.low,
                    close=bar.close,
                    volume=bar.volume,
                    rsi=rsi,
                )
            )
        else:
            assert isinstance(bar, IntradayBar)
            points.append(
                ChartBar(
                    trade_date=bar.end_time.date(),
                    end_time=bar.end_time,
                    open=bar.open,
                    high=bar.high,
                    low=bar.low,
                    close=bar.close,
                    volume=bar.volume,
                    rsi=rsi,
                )
            )
    return points


def _finite_bar(bar: DailyBar | IntradayBar) -> bool:
    return all(math.isfinite(value) for value in (bar.open, bar.high, bar.low, bar.close, bar.volume))


def _parameter_error(exc: ValidationError) -> HTTPException:
    """Turn a merged-parameter ValidationError into a JSON 422, not a 500."""
    detail: list[dict[str, object]] = []
    for err in exc.errors():
        message = str(err.get("msg", "Invalid parameters"))
        prefix = "Value error, "
        if message.startswith(prefix):
            message = message[len(prefix) :]
        location = tuple(err.get("loc") or ())
        detail.append(
            {
                "loc": ["body", *[str(part) for part in location]],
                "msg": message,
                "type": str(err.get("type", "value_error")),
            }
        )
    if not detail:
        detail.append({"loc": ["body"], "msg": "Invalid parameters", "type": "value_error"})
    return HTTPException(status_code=422, detail=detail)


def _session_kwargs(result: ScanResult | None) -> dict[str, object]:
    """Date fields the workbench reads on health and on the regime body."""
    if result is None:
        return {
            "stock_as_of": None,
            "index_as_of": None,
            "average_as_of": None,
            "dates_agree": False,
            "latest_closed_trading_day": latest_closed_trading_day(),
            "index_daily_empty": True,
        }
    return {
        "stock_as_of": result.stock_as_of,
        "index_as_of": result.index_as_of,
        "average_as_of": result.average_as_of,
        "dates_agree": result.dates_agree,
        "latest_closed_trading_day": result.latest_closed_trading_day,
        "index_daily_empty": result.index_daily_empty,
    }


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
            dates_agree=False,
            latest_closed_trading_day=latest_closed_trading_day(),
            index_daily_empty=True,
            latest_day_rejections={},
            pool=[],
            alerts=[],
        )
    return result
