"""Turn provider rows into bars. Amount is never invented from price × volume."""

from __future__ import annotations

import math
from datetime import date, datetime
from typing import Any, Iterable, Mapping

from app.domain.models import DailyBar, IntradayBar

_DATE_KEYS = ("日期", "date", "trade_date", "时间")
_OPEN_KEYS = ("开盘", "open")
_HIGH_KEYS = ("最高", "high")
_LOW_KEYS = ("最低", "low")
_CLOSE_KEYS = ("收盘", "close")
_VOLUME_KEYS = ("成交量", "volume")
_AMOUNT_KEYS = ("成交额", "amount")


def rows_to_daily(rows: Iterable[Mapping[str, Any]]) -> list[DailyBar]:
    bars: list[DailyBar] = []
    for row in rows:
        parsed = _parse_ohlc(row)
        if parsed is None:
            continue
        stamp, open_, high, low, close, volume, amount = parsed
        if isinstance(stamp, datetime):
            trade_date = stamp.date()
        elif isinstance(stamp, date):
            trade_date = stamp
        else:
            continue
        bars.append(
            DailyBar(
                trade_date=trade_date,
                open=open_,
                high=high,
                low=low,
                close=close,
                volume=volume,
                amount=amount,
            )
        )
    return _dedupe_daily(bars)


def rows_to_intraday(rows: Iterable[Mapping[str, Any]]) -> list[IntradayBar]:
    bars: list[IntradayBar] = []
    for row in rows:
        parsed = _parse_ohlc(row)
        if parsed is None:
            continue
        stamp, open_, high, low, close, volume, amount = parsed
        if isinstance(stamp, datetime):
            end_time = stamp
        elif isinstance(stamp, date):
            end_time = datetime(stamp.year, stamp.month, stamp.day)
        else:
            continue
        bars.append(
            IntradayBar(
                end_time=end_time,
                open=open_,
                high=high,
                low=low,
                close=close,
                volume=volume,
                amount=amount,
            )
        )
    bars.sort(key=lambda bar: bar.end_time)
    return bars


def _parse_ohlc(row: Mapping[str, Any]):
    stamp = _pick(row, _DATE_KEYS)
    if stamp is None:
        return None
    stamp = _coerce_time(stamp)
    if stamp is None:
        return None
    try:
        open_ = _required_float(_pick(row, _OPEN_KEYS))
        high = _required_float(_pick(row, _HIGH_KEYS))
        low = _required_float(_pick(row, _LOW_KEYS))
        close = _required_float(_pick(row, _CLOSE_KEYS))
        volume = _required_float(_pick(row, _VOLUME_KEYS))
    except (TypeError, ValueError):
        return None
    amount = _optional_float(_pick(row, _AMOUNT_KEYS))
    high = max(high, open_, close, low)
    low = min(low, open_, close, high)
    return stamp, open_, high, low, close, volume, amount


def _pick(row: Mapping[str, Any], keys: tuple[str, ...]) -> Any:
    for key in keys:
        if key in row and row[key] is not None:
            return row[key]
    return None


def _coerce_time(value: Any) -> date | datetime | None:
    if hasattr(value, "to_pydatetime"):
        try:
            value = value.to_pydatetime()
        except (TypeError, ValueError):
            pass
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return value
    text = str(value).strip()
    if not text or text.lower() in {"nat", "none", "nan"}:
        return None
    for parser in (
        lambda raw: datetime.fromisoformat(raw),
        lambda raw: datetime.strptime(raw[:10], "%Y-%m-%d"),
        lambda raw: datetime.strptime(raw[:8], "%Y%m%d"),
    ):
        try:
            return parser(text)
        except ValueError:
            continue
    return None


def _required_float(value: Any) -> float:
    number = _optional_float(value)
    if number is None:
        raise ValueError("missing number")
    return number


def _optional_float(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, str):
        text = value.strip().replace(",", "")
        if text in {"", "-", "nan", "None", "NaN"}:
            return None
        value = text
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(number) or math.isinf(number):
        return None
    return number


def _dedupe_daily(bars: list[DailyBar]) -> list[DailyBar]:
    by_day: dict[date, DailyBar] = {}
    for bar in bars:
        by_day[bar.trade_date] = bar
    return [by_day[day] for day in sorted(by_day)]
