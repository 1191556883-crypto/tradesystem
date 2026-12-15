"""Small fixtures shared by rule and API tests."""

from __future__ import annotations

import base64
from datetime import date

from app.domain.models import (
    BarSnapshot,
    MarketSnapshot,
    PoolMember,
    RegimeLeg,
    RegimeSnapshot,
    RuleParams,
)


def unavailable_leg(role: str) -> RegimeLeg:
    return RegimeLeg(
        role=role,  # type: ignore[arg-type]
        source="test",
        detail="test",
        status="unavailable",
        ma_period=20,
        good=None,
    )


def bare_regime() -> RegimeSnapshot:
    return RegimeSnapshot(index=unavailable_leg("index"), average_price=unavailable_leg("average_price"))


def bare_market(day: date | None = None) -> MarketSnapshot:
    day = day or date(2024, 1, 2)
    bar = BarSnapshot(trade_date=day, open=1, high=1, low=1, close=1, volume=1, amount=1)
    return MarketSnapshot(timeframe="1d", trigger_bar=bar, indicators={}, kline_context=[bar])


TEST_AUTH_USERNAME = "discipline"
TEST_AUTH_PASSWORD = "test-only-secret"


def auth_headers(
    username: str = TEST_AUTH_USERNAME,
    password: str = TEST_AUTH_PASSWORD,
) -> dict[str, str]:
    token = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
    return {"Authorization": f"Basic {token}"}


def make_member(
    *,
    symbol: str = "000001.SZ",
    entered_on: date,
    last_active_on: date | None,
    stage_low: float = 10.0,
    status: str = "active",
    exited_on: date | None = None,
    exit_reason: str | None = None,
) -> PoolMember:
    return PoolMember(
        symbol=symbol,
        name="测试",
        status=status,  # type: ignore[arg-type]
        rule_id="observe.v1.entry",
        entered_on=entered_on,
        last_active_on=last_active_on,
        exited_on=exited_on,
        exit_reason=exit_reason,
        stage_low=stage_low,
        entry_close=stage_low * 1.05,
        market_snapshot=bare_market(entered_on),
        param_snapshot=RuleParams().model_dump(mode="json"),
        regime_snapshot=bare_regime(),
        entry_alert_id=f"observe.v1.entry:{symbol}:{entered_on.isoformat()}",
    )
