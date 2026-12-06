"""AkShare-backed daily and 15-minute bars.

The A-share list is the top of the Eastmoney 成交额 ranking, a few pages, not
``stock_zh_a_spot_em`` (that call walks the whole board and is what gets the
IP banned). A detected Eastmoney ban is not retried. The last good list and
bars are reused; if nothing is cached, Tencent daily history and a Tencent
ranking stand in so the last trading session can still load. When none of
that is available the scan is ``provider_rate_limited`` and the empty pool
is a failed fetch, not an empty market.

Missing or failed requests become warnings. They do not become alerts.
Turnover (成交额) is taken from the source; it is not reconstructed.
Prices use forward adjustment (``qfq``) by default so splits do not fake a new low.
ST names are dropped from the ranking by the name. The full ST-board download
is another push2 crawl, so it is not requested.
"""

from __future__ import annotations

import json
import logging
import time
from datetime import date, timedelta
from typing import Any, Callable

from app.data.frames import rows_to_daily, rows_to_intraday
from app.data.quotes import (
    VendorRateLimit,
    fetch_eastmoney_kline,
    fetch_eastmoney_spot_page,
    fetch_halt_codes,
    fetch_sina_minutes,
    fetch_tencent_daily,
    fetch_tencent_index,
    fetch_tencent_rank_page,
    is_rate_limit,
)
from app.domain.models import (
    AveragePriceSeries,
    DailyBar,
    DataWarning,
    Instrument,
    IntradayBar,
    MarketDataset,
    RuleParams,
)
from app.domain.symbols import (
    canonical_symbol,
    is_bse_code,
    is_eligible_ashare_code,
    is_star_code,
    split_symbol,
)
from app.domain.universe import is_st_name
from app.settings import Settings

logger = logging.getLogger(__name__)

SYMBOL_SOURCE_DETAIL = (
    "Series loaded from AkShare for the configured average_price_symbol. "
    "If that symbol is an index such as 000985.SH (中证全指), it is cap-weighted, "
    "not the equal-weight proxy and not the exchange 两市平均股价."
)

RATE_LIMIT_MESSAGE = (
    "Eastmoney (东方财富) rate-limited the A-share list and no cached universe was available. "
    "This empty pool is a failed fetch, not an empty market. "
    "Wait for the vendor cooldown before calling Eastmoney again; another push2 request extends the block."
)
CACHE_MESSAGE = (
    "Eastmoney (东方财富) rate-limited the live quote request. "
    "The scan reused the cached A-share list and bars. "
    "as_of is the trading session in that data."
)
FALLBACK_MESSAGE = (
    "Eastmoney (东方财富) rate-limited the live quote request. "
    "The scan loaded the A-share list and daily bars through another AkShare source. "
    "as_of is the trading session in that data."
)
FALLBACK_OTHER_MESSAGE = (
    "The Eastmoney A-share list was unavailable. "
    "The scan loaded the list and daily bars through another AkShare source. "
    "as_of is the trading session in that data."
)

_SPOT_PAGE_SIZE = 100
_TENCENT_PAGE_SIZE = 200


class AkshareProvider:
    name = "akshare"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._etf_symbols: set[str] = set()
        self._push2_until = 0.0
        self._rate_limited = False
        self._used_fallback = False
        self._used_cache_after_limit = False
        self._intraday_fallback = False

    def load(self, params: RuleParams, refresh: bool = False) -> MarketDataset:
        warnings: list[DataWarning] = []
        self._etf_symbols = set(params.tech_etfs)
        self._used_fallback = False
        self._used_cache_after_limit = False
        self._intraday_fallback = False
        self._rate_limited = self._push2_blocked()

        spot = self._load_spot(params, refresh, warnings)
        if not spot:
            return MarketDataset(
                instruments=[],
                index_symbol=params.index_symbol,
                warnings=warnings,
            )

        start = date.today() - timedelta(days=self.settings.history_calendar_days)
        end = date.today()
        index_bars, index_warning = self._index_bars(params.index_symbol, start, end, refresh)
        if index_warning:
            warnings.append(index_warning)
        session = index_bars[-1].trade_date if index_bars else None
        halted = self._halted_codes(session, warnings)
        selected = _select_symbols(spot, params, set(), halted, self.settings.max_symbols)
        instruments: list[Instrument] = []
        for index, (symbol, name, suspended) in enumerate(selected):
            if index:
                self._pause()
            if suspended:
                instruments.append(Instrument(symbol=symbol, name=name, suspended=True, daily=[]))
                continue
            try:
                daily = self._daily_bars(symbol, start, end, refresh)
            except Exception as exc:  # noqa: BLE001
                warnings.append(
                    DataWarning(
                        code="provider_error",
                        symbol=symbol,
                        message=f"Daily history failed for {symbol}: {exc}",
                    )
                )
                continue
            if not daily:
                warnings.append(
                    DataWarning(
                        code="missing_bars",
                        symbol=symbol,
                        message=f"No daily bars returned for {symbol}.",
                    )
                )
                continue
            instruments.append(Instrument(symbol=symbol, name=name, suspended=False, daily=daily))

        if session is None:
            for instrument in instruments:
                if instrument.daily:
                    session = instrument.daily[-1].trade_date
                    break
        index_intraday, intraday_warning = self._index_intraday(params.index_symbol, refresh)
        if intraday_warning:
            warnings.append(intraday_warning)
        tradable = [item for item in selected if not item[2]]
        loaded = [item for item in instruments if item.daily]
        self._note_source(warnings, loaded=bool(loaded), failed_universe=bool(tradable and not loaded))
        average = self._average_series(params, start, end, refresh, warnings)
        return MarketDataset(
            instruments=instruments,
            index_symbol=params.index_symbol,
            index_bars=index_bars,
            index_intraday=index_intraday,
            average_price=average,
            warnings=warnings,
        )

    def load_intraday(self, symbols: list[str]) -> dict[str, list[IntradayBar]]:
        out: dict[str, list[IntradayBar]] = {}
        for index, symbol in enumerate(symbols):
            if index:
                self._pause()
            try:
                out[symbol] = self._intraday_bars(symbol, refresh=False)
            except Exception as exc:  # noqa: BLE001
                logger.warning("15-minute history failed for %s: %s", symbol, exc)
                out[symbol] = []
        return out

    def _load_spot(self, params: RuleParams, refresh: bool, warnings: list[DataWarning]) -> list[dict[str, Any]]:
        path = self.settings.cache_dir / "meta" / "spot.json"
        if not refresh:
            cached = _read_spot(path)
            if cached is not None:
                return cached
        if not self._push2_blocked():
            rows = self._collect_spot(
                lambda page: fetch_eastmoney_spot_page(page, _SPOT_PAGE_SIZE),
                params,
            )
            if rows:
                _write_json(path, rows)
                return rows
        cached = _read_spot(path)
        if cached is not None:
            self._used_cache_after_limit = True
            return cached
        rows = self._collect_spot(
            lambda page: fetch_tencent_rank_page((page - 1) * _TENCENT_PAGE_SIZE, _TENCENT_PAGE_SIZE),
            params,
        )
        if rows:
            self._used_fallback = True
            _write_json(path, rows)
            return rows
        warnings.append(
            DataWarning(
                code="provider_rate_limited" if self._rate_limited else "provider_unavailable",
                message=RATE_LIMIT_MESSAGE if self._rate_limited else "Could not load the A-share list from AkShare.",
            )
        )
        return []

    def _collect_spot(self, fetch_page: Callable[[int], tuple[list[dict[str, Any]], int]], params: RuleParams) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for page in range(1, self.settings.akshare_spot_max_pages + 1):
            if page > 1:
                self._pause()
            try:
                batch, total = fetch_page(page)
            except VendorRateLimit:
                self._note_rate_limit()
                break
            except Exception:
                logger.exception("A-share ranking page %s failed", page)
                break
            rows.extend(batch)
            if _enough(rows, params, self.settings.max_symbols):
                break
            if not batch or (total and len(rows) >= total):
                break
        return rows

    def _halted_codes(self, session: date | None, warnings: list[DataWarning]) -> set[str]:
        if session is None:
            warnings.append(
                DataWarning(
                    code="halt_list_unavailable",
                    message="No trading session was loaded, so the halt calendar was not requested. Zero-volume rows are still treated as halted.",
                )
            )
            return set()
        try:
            return self._call(fetch_halt_codes, session=session)
        except VendorRateLimit as exc:
            warnings.append(
                DataWarning(
                    code="halt_list_unavailable",
                    message=f"Halt calendar was not requested after a rate limit ({exc}). Zero-volume rows are still treated as halted.",
                )
            )
            return set()
        except Exception as exc:  # noqa: BLE001
            warnings.append(
                DataWarning(
                    code="halt_list_unavailable",
                    message=(
                        f"Halt calendar failed ({exc}). "
                        "Names with zero spot volume and zero turnover are still treated as halted."
                    ),
                )
            )
            return set()

    def _daily_bars(self, symbol: str, start: date, end: date, refresh: bool) -> list[DailyBar]:
        path = self.settings.cache_dir / "daily" / f"{symbol}.json"
        if not refresh:
            cached = _read_daily(path, start)
            if cached is not None:
                return cached
        if not self._push2_blocked():
            try:
                bars = self._daily_eastmoney(symbol, start, end)
            except VendorRateLimit:
                self._note_rate_limit()
                bars = []
            except Exception:
                logger.warning("Eastmoney daily history failed for %s", symbol, exc_info=True)
                bars = []
            if bars:
                _write_cache(path, bars)
                return bars
        cached = _read_daily(path, start)
        if cached is not None:
            self._used_cache_after_limit = True
            return cached
        bars = _bars_since(rows_to_daily(fetch_tencent_daily(symbol, start, end, self.settings.akshare_adjust)), start)
        if bars:
            self._used_fallback = True
            _write_cache(path, bars)
        return bars

    def _daily_eastmoney(self, symbol: str, start: date, end: date) -> list[DailyBar]:
        rows = fetch_eastmoney_kline(
            secid=_secid(symbol),
            klt="101",
            adjust=self.settings.akshare_adjust,
            beg=start.strftime("%Y%m%d"),
            end=end.strftime("%Y%m%d"),
        )
        return _bars_since(rows_to_daily(rows), start)

    def _intraday_bars(self, symbol: str, refresh: bool) -> list[IntradayBar]:
        path = self.settings.cache_dir / "intraday15" / f"{symbol}.json"
        if not refresh:
            cached = _read_intraday(path)
            if cached is not None:
                return cached
        if not self._push2_blocked():
            try:
                bars = self._intraday_eastmoney(symbol)
            except VendorRateLimit:
                self._note_rate_limit()
                bars = []
            except Exception:
                logger.warning("Eastmoney 15-minute history failed for %s", symbol, exc_info=True)
                bars = []
            if bars:
                _write_cache(path, bars)
                return bars
        cached = _read_intraday(path)
        if cached is not None:
            return cached
        bars = rows_to_intraday(fetch_sina_minutes(symbol, "15"))
        if bars:
            self._intraday_fallback = True
            _write_cache(path, bars)
        return bars

    def _intraday_eastmoney(self, symbol: str) -> list[IntradayBar]:
        rows = fetch_eastmoney_kline(
            secid=_secid(symbol),
            klt="15",
            adjust=self.settings.akshare_adjust,
            beg="0",
            end="20500000",
        )
        return rows_to_intraday(rows)

    def _index_bars(
        self, symbol: str, start: date, end: date, refresh: bool
    ) -> tuple[list[DailyBar], DataWarning | None]:
        path = self.settings.cache_dir / "index" / f"{symbol}.json"
        bars = self._load_cached_or_live(
            path,
            refresh,
            lambda: self._index_eastmoney(symbol, start, end),
            lambda: _bars_since(rows_to_daily(fetch_tencent_index(symbol, start, end)), start),
            start,
        )
        if bars:
            return bars, None
        return [], DataWarning(
            code="missing_index",
            symbol=symbol,
            message=f"Index history failed for {symbol}. The index leg is unavailable. Pool entry still runs. Buy alerts stay off.",
        )

    def _index_eastmoney(self, symbol: str, start: date, end: date) -> list[DailyBar]:
        code, exchange = split_symbol(symbol)
        primary = "1" if exchange == "SH" else "0"
        secondary = "0" if primary == "1" else "1"
        beg = start.strftime("%Y%m%d")
        end_text = end.strftime("%Y%m%d")
        for market in (primary, secondary):
            rows = fetch_eastmoney_kline(
                secid=f"{market}.{code}",
                klt="101",
                adjust="",
                beg=beg,
                end=end_text,
            )
            bars = _bars_since(rows_to_daily(rows), start)
            if bars:
                return bars
        return []

    def _index_intraday(self, symbol: str, refresh: bool) -> tuple[list[IntradayBar], DataWarning | None]:
        """15-minute bars for the 午后涨幅 index leg. A miss leaves that leg blank."""
        path = self.settings.cache_dir / "intraday15" / f"index-{symbol}.json"
        try:
            bars = self._load_intraday_series(
                path,
                refresh,
                lambda: self._index_intraday_eastmoney(symbol),
                lambda: rows_to_intraday(fetch_sina_minutes(symbol, "15")),
            )
        except Exception as exc:  # noqa: BLE001 - the annotation is optional
            return [], DataWarning(
                code="missing_index_intraday",
                symbol=symbol,
                message=(
                    f"15-minute index history failed for {symbol}: {exc}. "
                    "The 午后涨幅 index leg is left blank. Buy alerts are unchanged."
                ),
            )
        if bars:
            return bars, None
        return [], DataWarning(
            code="missing_index_intraday",
            symbol=symbol,
            message=(
                f"No 15-minute index history for {symbol}. "
                "The 午后涨幅 index leg is left blank. Buy alerts are unchanged."
            ),
        )

    def _index_intraday_eastmoney(self, symbol: str) -> list[IntradayBar]:
        code, exchange = split_symbol(symbol)
        primary = "1" if exchange == "SH" else "0"
        secondary = "0" if primary == "1" else "1"
        for market in (primary, secondary):
            rows = fetch_eastmoney_kline(
                secid=f"{market}.{code}",
                klt="15",
                adjust="",
                beg="0",
                end="20500000",
            )
            bars = rows_to_intraday(rows)
            if bars:
                return bars
        return []

    def _load_cached_or_live(
        self,
        path,
        refresh: bool,
        live: Callable[[], list[DailyBar]],
        fallback: Callable[[], list[DailyBar]],
        start: date,
    ) -> list[DailyBar]:
        if not refresh:
            cached = _read_daily(path, start)
            if cached is not None:
                return cached
        if not self._push2_blocked():
            try:
                bars = live()
            except VendorRateLimit:
                self._note_rate_limit()
                bars = []
            except Exception:
                logger.warning("Eastmoney index history failed", exc_info=True)
                bars = []
            if bars:
                _write_cache(path, bars)
                return bars
        cached = _read_daily(path, start)
        if cached is not None:
            self._used_cache_after_limit = True
            return cached
        try:
            bars = fallback()
        except Exception:
            logger.warning("Fallback index history failed", exc_info=True)
            return []
        if bars:
            self._used_fallback = True
            _write_cache(path, bars)
        return bars

    def _load_intraday_series(
        self,
        path,
        refresh: bool,
        live: Callable[[], list[IntradayBar]],
        fallback: Callable[[], list[IntradayBar]],
    ) -> list[IntradayBar]:
        if not refresh:
            cached = _read_intraday(path)
            if cached is not None:
                return cached
        if not self._push2_blocked():
            try:
                bars = live()
            except VendorRateLimit:
                self._note_rate_limit()
                bars = []
            except Exception:
                logger.warning("Eastmoney 15-minute history failed", exc_info=True)
                bars = []
            if bars:
                _write_cache(path, bars)
                return bars
        cached = _read_intraday(path)
        if cached is not None:
            return cached
        bars = fallback()
        if bars:
            self._intraday_fallback = True
            _write_cache(path, bars)
        return bars

    def _average_series(
        self,
        params: RuleParams,
        start: date,
        end: date,
        refresh: bool,
        warnings: list[DataWarning],
    ) -> AveragePriceSeries | None:
        if params.average_price_mode != "symbol":
            return None
        symbol = params.average_price_symbol or ""
        try:
            bars, warning = self._index_bars(symbol, start, end, refresh)
        except Exception as exc:  # noqa: BLE001
            warnings.append(
                DataWarning(
                    code="missing_average_price",
                    symbol=symbol,
                    message=f"Average-price symbol {symbol} failed to load: {exc}.",
                )
            )
            bars = []
            warning = None
        if warning and not bars:
            warnings.append(
                DataWarning(
                    code="missing_average_price",
                    symbol=symbol,
                    message=f"No bars for average-price symbol {symbol}.",
                )
            )
        elif not bars:
            warnings.append(
                DataWarning(
                    code="missing_average_price",
                    symbol=symbol,
                    message=f"No bars for average-price symbol {symbol}.",
                )
            )
        return AveragePriceSeries(
            source="symbol",
            symbol=symbol,
            detail=SYMBOL_SOURCE_DETAIL,
            bars=bars,
        )

    def _note_source(self, warnings: list[DataWarning], *, loaded: bool, failed_universe: bool) -> None:
        if loaded and self._used_fallback:
            warnings.append(
                DataWarning(
                    code="history_fallback",
                    message=FALLBACK_MESSAGE if self._rate_limited else FALLBACK_OTHER_MESSAGE,
                )
            )
        elif loaded and self._used_cache_after_limit:
            warnings.append(DataWarning(code="universe_from_cache", message=CACHE_MESSAGE))
        elif failed_universe and not any(item.code == "provider_rate_limited" for item in warnings):
            warnings.append(
                DataWarning(
                    code="provider_rate_limited" if self._rate_limited else "provider_unavailable",
                    message=RATE_LIMIT_MESSAGE if self._rate_limited else "No daily bars were loaded for the A-share list.",
                )
            )
        if self._intraday_fallback and not any(item.code == "history_fallback" for item in warnings):
            warnings.append(
                DataWarning(
                    code="intraday_fallback",
                    message=(
                        "Eastmoney 15-minute history was unavailable. "
                        "Those bars were read from Sina without forward adjustment. "
                        "Buy alerts are unchanged aside from the bars themselves."
                    ),
                )
            )

    def _note_rate_limit(self) -> None:
        self._rate_limited = True
        cooldown = self.settings.akshare_rate_limit_cooldown_seconds
        self._push2_until = max(self._push2_until, time.monotonic() + cooldown)
        logger.warning(
            "Eastmoney rate limit recorded; further push2 calls are skipped for %.0f seconds",
            cooldown,
        )

    def _push2_blocked(self) -> bool:
        return time.monotonic() < self._push2_until

    def _pause(self) -> None:
        if self.settings.akshare_pause_seconds > 0:
            time.sleep(self.settings.akshare_pause_seconds)

    def _call(self, fn: Callable[..., Any], **kwargs: Any) -> Any:
        """Retry a transient failure. An Eastmoney ban is raised on the first hit."""
        last: Exception | None = None
        attempts = self.settings.akshare_retries + 1
        for attempt in range(attempts):
            try:
                value = fn(**kwargs)
                self._pause()
                return value
            except VendorRateLimit:
                self._note_rate_limit()
                raise
            except Exception as exc:  # noqa: BLE001
                if is_rate_limit(exc):
                    self._note_rate_limit()
                    raise VendorRateLimit(str(exc)) from exc
                last = exc
                if attempt + 1 < attempts:
                    delay = self.settings.akshare_pause_seconds * (2**attempt)
                    if delay > 0:
                        time.sleep(delay)
        assert last is not None
        raise last


def _enough(rows: list[dict[str, Any]], params: RuleParams, max_symbols: int) -> bool:
    if not rows:
        return False
    if max_symbols <= 0:
        return True
    chosen = _select_symbols(rows, params, set(), set(), max_symbols)
    etfs = set(params.tech_etfs)
    stocks = [symbol for symbol, _name, suspended in chosen if symbol not in etfs and not suspended]
    return len(stocks) >= max_symbols


def _secid(symbol: str) -> str:
    code, exchange = split_symbol(symbol)
    market = "1" if exchange == "SH" else "0"
    return f"{market}.{code}"


def _bars_since(bars: list[DailyBar], start: date) -> list[DailyBar]:
    return [bar for bar in bars if bar.trade_date >= start]


def _select_symbols(
    spot_rows: list[dict[str, Any]],
    params: RuleParams,
    st_codes: set[str],
    halted: set[str],
    max_symbols: int,
) -> list[tuple[str, str, bool]]:
    """Return ``(symbol, name, suspended)`` capped to the liquid end of the board.

    The cap is a fetch budget. The 20-session turnover rule still runs later,
    so a name that clears today's spot screen can still be rejected.
    """
    etfs = set(params.tech_etfs)
    ranked: list[tuple[float, str, str, bool]] = []
    seen: set[str] = set()
    for row in spot_rows:
        raw_code = str(row.get("代码") or row.get("code") or "").strip()
        if not raw_code or not raw_code.isdigit():
            continue
        code = raw_code.zfill(6)
        try:
            symbol = canonical_symbol(code)
        except ValueError:
            continue
        name = str(row.get("名称") or row.get("name") or symbol)
        if symbol in etfs:
            continue
        if is_star_code(code) or is_bse_code(code) or not is_eligible_ashare_code(code):
            continue
        if code in st_codes or is_st_name(name):
            continue
        amount = _float_or_zero(row.get("成交额"))
        volume = _float_or_zero(row.get("成交量"))
        suspended = code in halted or (volume == 0 and amount == 0)
        if suspended:
            continue
        ranked.append((amount, symbol, name, False))
        seen.add(symbol)
    ranked.sort(key=lambda item: item[0], reverse=True)
    chosen = [(symbol, name, suspended) for _amount, symbol, name, suspended in ranked[:max_symbols]]
    spot_by_code = {}
    for row in spot_rows:
        raw_code = str(row.get("代码") or "").strip()
        if raw_code.isdigit():
            spot_by_code[raw_code.zfill(6)] = row
    for symbol in etfs:
        if symbol in seen:
            continue
        code, _exchange = split_symbol(symbol)
        row = spot_by_code.get(code, {})
        name = str(row.get("名称") or symbol)
        amount = _float_or_zero(row.get("成交额"))
        volume = _float_or_zero(row.get("成交量"))
        suspended = code in halted or (row and volume == 0 and amount == 0)
        chosen.append((symbol, name, suspended))
    return chosen


def _float_or_zero(value: Any) -> float:
    try:
        if value is None:
            return 0.0
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    if number != number:  # NaN
        return 0.0
    return number


def _read_cache(path) -> list[dict[str, Any]] | None:
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, list) else None


def _read_spot(path) -> list[dict[str, Any]] | None:
    data = _read_cache(path)
    if not data:
        return None
    return data


def _read_daily(path, start: date) -> list[DailyBar] | None:
    cached = _read_cache(path)
    if not cached:
        return None
    bars = [bar for bar in (DailyBar.model_validate(item) for item in cached) if bar.trade_date >= start]
    return bars or None


def _read_intraday(path) -> list[IntradayBar] | None:
    cached = _read_cache(path)
    if not cached:
        return None
    return [IntradayBar.model_validate(item) for item in cached]


def _write_cache(path, bars: list[Any]) -> None:
    payload = [bar.model_dump(mode="json") for bar in bars]
    _write_json(path, payload)


def _write_json(path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
