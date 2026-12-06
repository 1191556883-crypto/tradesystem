"""Bounded quote reads for the AkShare scan.

``stock_zh_a_spot_em`` walks the whole A-share board, about 60 Eastmoney push2
pages. That host drops the connection after a handful of calls and AkShare
raises ``Push2RateLimitError`` without retrying, because another request
extends the ban. The same crawl is hidden inside ``index_zh_hist_em`` (the
index-code map) and ``stock_zh_a_st_em``.

These helpers request one page, or one K-line, at a time. A detected ban is
``VendorRateLimit`` and is not retried here.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from app.domain.symbols import split_symbol

_SPOT_URL = "https://82.push2.eastmoney.com/api/qt/clist/get"
_KLINE_URL = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
_TENCENT_RANK_URL = "https://proxy.finance.qq.com/cgi/cgi-bin/rank/hs/getBoardRankList"
_SPOT_FS = "m:0 t:6,m:0 t:80,m:1 t:2,m:1 t:23,m:0 t:81 s:2048"
_FQT = {"": "0", "qfq": "1", "hfq": "2"}
_RATE_LIMIT_TYPES = {"VendorRateLimit", "RateLimitError", "Push2RateLimitError"}


class VendorRateLimit(Exception):
    """Eastmoney push2 refused the call. Retrying now extends the ban."""


def is_rate_limit(exc: BaseException) -> bool:
    """True for an Eastmoney ban or an HTTP 429. Ordinary connection errors are not."""
    seen: set[int] = set()
    stack = [exc]
    while stack:
        current = stack.pop()
        if current is None or id(current) in seen:
            continue
        seen.add(id(current))
        names = {cls.__name__ for cls in type(current).__mro__}
        if names & _RATE_LIMIT_TYPES:
            return True
        status = getattr(current, "status_code", None)
        if status == 429:
            return True
        text = str(current)
        lowered = text.lower()
        if "429" in text or "too many requests" in lowered or "rate limit" in lowered:
            return True
        if "限流" in text or "访问过于频繁" in text:
            return True
        stack.extend(arg for arg in getattr(current, "args", ()) if isinstance(arg, BaseException))
        cause = current.__cause__
        context = current.__context__
        if cause is not None:
            stack.append(cause)
        if context is not None and context is not cause:
            stack.append(context)
    return False


def fetch_eastmoney_spot_page(page: int, page_size: int) -> tuple[list[dict[str, Any]], int]:
    """One page of the A-share board, sorted by 成交额 descending.

    Page 1 with no rows is a failed list, not an empty market. Later empty
    pages just end the walk.
    """
    params = {
        "pn": str(page),
        "pz": str(page_size),
        "po": "1",
        "np": "1",
        "ut": "bd1d9ddb04089700cf9c27f6f7426281",
        "fltt": "2",
        "invt": "2",
        "fid": "f6",
        "fs": _SPOT_FS,
        "fields": "f5,f6,f12,f14",
    }
    response = _eastmoney_get(_SPOT_URL, params)
    if response.status_code == 429:
        raise VendorRateLimit("Eastmoney returned HTTP 429 for the A-share ranking")
    response.raise_for_status()
    payload = response.json()
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict):
        if page == 1:
            raise VendorRateLimit("Eastmoney returned no A-share ranking")
        return [], 0
    total = int(data.get("total") or 0)
    rows: list[dict[str, Any]] = []
    for item in _as_rows(data.get("diff")):
        code = str(item.get("f12") or "").strip()
        if not code.isdigit():
            continue
        rows.append(
            {
                "代码": code.zfill(6),
                "名称": str(item.get("f14") or ""),
                "成交额": item.get("f6"),
                "成交量": item.get("f5"),
            }
        )
    if page == 1 and not rows:
        raise VendorRateLimit("Eastmoney returned no A-share ranking")
    return rows, total


def fetch_eastmoney_kline(
    *,
    secid: str,
    klt: str,
    adjust: str,
    beg: str,
    end: str,
) -> list[dict[str, Any]]:
    """One Eastmoney K-line request. ``klt`` 101 is daily; 15 is 15-minute."""
    params = {
        "fields1": "f1,f2,f3,f4,f5,f6",
        "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61",
        "ut": "7eea3edcaed734bea9cbfc24409ed989",
        "klt": klt,
        "fqt": _FQT.get(adjust, "1"),
        "secid": secid,
        "beg": beg,
        "end": end,
    }
    response = _eastmoney_get(_KLINE_URL, params)
    if response.status_code == 429:
        raise VendorRateLimit("Eastmoney returned HTTP 429 for K-line history")
    response.raise_for_status()
    payload = response.json()
    data = payload.get("data") if isinstance(payload, dict) else None
    klines = [] if not isinstance(data, dict) else data.get("klines") or []
    stamp_key = "日期" if klt in {"101", "102", "103"} else "时间"
    rows: list[dict[str, Any]] = []
    for line in klines:
        parts = str(line).split(",")
        if len(parts) < 6:
            continue
        row: dict[str, Any] = {
            stamp_key: parts[0],
            "开盘": parts[1],
            "收盘": parts[2],
            "最高": parts[3],
            "最低": parts[4],
            "成交量": parts[5],
        }
        if len(parts) > 6:
            row["成交额"] = parts[6]
        rows.append(row)
    return rows


def fetch_tencent_rank_page(offset: int, count: int) -> tuple[list[dict[str, Any]], int]:
    """One page of Tencent's A-share rank, sorted by turnover descending.

    Used only after Eastmoney has rate-limited the ranking. ``turnover`` on
    this board is 万元; it is stored as yuan so it matches Eastmoney 成交额.
    """
    params = {
        "_appver": "11.17.0",
        "board_code": "aStock",
        "sort_type": "turnover",
        "direct": "down",
        "offset": str(offset),
        "count": str(count),
    }
    response = _http_get(_TENCENT_RANK_URL, params)
    response.raise_for_status()
    payload = response.json()
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict):
        return [], 0
    total = int(data.get("total") or 0)
    rows: list[dict[str, Any]] = []
    for item in data.get("rank_list") or []:
        mapped = _tencent_rank_row(item)
        if mapped is not None:
            rows.append(mapped)
    return rows, total


def fetch_tencent_daily(symbol: str, start: date, end: date, adjust: str) -> list[dict[str, Any]]:
    """Daily bars from Tencent via AkShare. Amount stays the source value, in yuan."""
    import akshare as ak

    frame = ak.stock_zh_a_hist_tx(
        symbol=_prefixed(symbol),
        start_date=start.strftime("%Y%m%d"),
        end_date=end.strftime("%Y%m%d"),
        adjust=adjust,
    )
    return _frame_records(frame)


def fetch_tencent_index(symbol: str, start: date, end: date) -> list[dict[str, Any]]:
    """Daily index bars from Tencent. Avoids Eastmoney's full index-code crawl."""
    import akshare as ak

    frame = ak.index_zh_daily_tx(
        symbol=_prefixed(symbol),
        start_date=start.strftime("%Y%m%d"),
        end_date=end.strftime("%Y%m%d"),
    )
    return _frame_records(frame)


def fetch_sina_minutes(symbol: str, period: str = "15") -> list[dict[str, Any]]:
    """Recent intraday bars from Sina. Unadjusted, so this does not pull a second daily history."""
    import akshare as ak

    frame = ak.stock_zh_a_hist_min_sina(symbol=_prefixed(symbol), period=period, adjust="")
    rows: list[dict[str, Any]] = []
    for item in _frame_records(frame):
        row = dict(item)
        if row.get("时间") is None and row.get("day") is not None:
            row["时间"] = row["day"]
        rows.append(row)
    return rows


def fetch_halt_codes(session: date) -> set[str]:
    """Halt calendar from Eastmoney's data center, which is not the push2 quote host."""
    import akshare as ak

    frame = ak.stock_tfp_em(date=session.strftime("%Y%m%d"))
    codes: set[str] = set()
    for row in _frame_records(frame):
        raw = row.get("代码") or row.get("code")
        if raw:
            codes.add(str(raw).zfill(6))
    return codes


def _prefixed(symbol: str) -> str:
    code, exchange = split_symbol(symbol)
    return f"{exchange.lower()}{code}"


def _tencent_rank_row(item: dict[str, Any]) -> dict[str, Any] | None:
    raw = str(item.get("code") or "").strip().lower()
    if len(raw) < 8 or raw[:2] not in {"sh", "sz", "bj"}:
        return None
    code = raw[2:]
    if not code.isdigit():
        return None
    try:
        amount = float(item.get("turnover") or 0) * 10000.0
        volume = float(item.get("volume") or 0)
    except (TypeError, ValueError):
        return None
    return {
        "代码": code.zfill(6),
        "名称": str(item.get("name") or code),
        "成交额": amount,
        "成交量": volume,
    }


def _as_rows(diff: Any) -> list[dict[str, Any]]:
    if isinstance(diff, list):
        return [row for row in diff if isinstance(row, dict)]
    if isinstance(diff, dict):
        keys = sorted(diff, key=lambda key: int(key) if str(key).isdigit() else str(key))
        return [diff[key] for key in keys if isinstance(diff[key], dict)]
    return []


def _frame_records(frame: Any) -> list[dict[str, Any]]:
    if frame is None:
        return []
    if isinstance(frame, list):
        return [row for row in frame if isinstance(row, dict)]
    if hasattr(frame, "empty") and frame.empty:
        return []
    if hasattr(frame, "to_dict"):
        records = frame.to_dict(orient="records")
        return [row for row in records if isinstance(row, dict)]
    return []


def _eastmoney_get(url: str, params: dict[str, str]):
    try:
        return _http_get(url, params)
    except VendorRateLimit:
        raise
    except Exception as exc:
        if is_rate_limit(exc):
            raise VendorRateLimit(str(exc)) from exc
        raise


def _http_get(url: str, params: dict[str, str]):
    from akshare.utils import http

    return http.get(url, params=params)
