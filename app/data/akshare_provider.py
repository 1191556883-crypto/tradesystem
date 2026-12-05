"""AkShare-backed daily and 15-minute bars.

Missing or failed requests become warnings. They do not become alerts.
Turnover (成交额) is taken from the source; it is not reconstructed.
Prices use forward adjustment (``qfq``) by default so splits do not fake a new low.
"""

from __future__ import annotations

import json
import logging
import time
from datetime import date, timedelta
from typing import Any, Callable

from app.data.frames import rows_to_daily, rows_to_intraday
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


class AkshareProvider:
    name = "akshare"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._etf_symbols: set[str] = set()

    def load(self, params: RuleParams, refresh: bool = False) -> MarketDataset:
        import akshare as ak

        warnings: list[DataWarning] = []
        self._etf_symbols = set(params.tech_etfs)
        try:
            spot = _records(self._call(ak.stock_zh_a_spot_em))
        except Exception as exc:  # noqa: BLE001 - provider boundary
            logger.exception("AkShare spot list failed")
            return MarketDataset(
                instruments=[],
                index_symbol=params.index_symbol,
                warnings=[
                    DataWarning(
                        code="provider_unavailable",
                        message=f"Could not load the A-share list from AkShare: {exc}",
                    )
                ],
            )

        st_codes = self._st_codes(ak, warnings)
        halted = self._halted_codes(ak, warnings)
        selected = _select_symbols(spot, params, st_codes, halted, self.settings.max_symbols)
        start = date.today() - timedelta(days=self.settings.history_calendar_days)
        instruments: list[Instrument] = []
        etf_symbols = set(params.tech_etfs)
        for symbol, name, suspended in selected:
            if suspended:
                instruments.append(Instrument(symbol=symbol, name=name, suspended=True, daily=[]))
                continue
            try:
                daily = self._daily_bars(ak, symbol, symbol in etf_symbols, start, refresh)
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

        index_bars, index_warning = self._index_bars(ak, params.index_symbol, start, refresh)
        if index_warning:
            warnings.append(index_warning)
        index_intraday, intraday_warning = self._index_intraday(ak, params.index_symbol)
        if intraday_warning:
            warnings.append(intraday_warning)
        average = self._average_series(ak, params, start, refresh, warnings)
        return MarketDataset(
            instruments=instruments,
            index_symbol=params.index_symbol,
            index_bars=index_bars,
            index_intraday=index_intraday,
            average_price=average,
            warnings=warnings,
        )

    def load_intraday(self, symbols: list[str]) -> dict[str, list[IntradayBar]]:
        import akshare as ak

        # The caller knows which names entered the pool. ETFs and stocks use
        # different Eastmoney endpoints; the code prefix is enough here because
        # the configured ETF list is what we fetched as ETFs.
        out: dict[str, list[IntradayBar]] = {}
        for symbol in symbols:
            try:
                out[symbol] = self._intraday_bars(ak, symbol)
            except Exception as exc:  # noqa: BLE001
                logger.warning("15-minute history failed for %s: %s", symbol, exc)
                out[symbol] = []
        return out

    def _st_codes(self, ak: Any, warnings: list[DataWarning]) -> set[str]:
        try:
            rows = _records(self._call(ak.stock_zh_a_st_em))
        except Exception as exc:  # noqa: BLE001
            warnings.append(
                DataWarning(
                    code="st_list_unavailable",
                    message=f"ST board list failed ({exc}). Names containing ST are still excluded.",
                )
            )
            return set()
        codes: set[str] = set()
        for row in rows:
            raw = row.get("代码") or row.get("code")
            if raw:
                codes.add(str(raw).zfill(6))
        return codes

    def _halted_codes(self, ak: Any, warnings: list[DataWarning]) -> set[str]:
        try:
            rows = _records(self._call(ak.stock_tfp_em, date=date.today().strftime("%Y%m%d")))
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
        codes: set[str] = set()
        for row in rows:
            raw = row.get("代码") or row.get("code")
            if raw:
                codes.add(str(raw).zfill(6))
        return codes

    def _daily_bars(self, ak: Any, symbol: str, is_etf: bool, start: date, refresh: bool) -> list[DailyBar]:
        cached = None if refresh else _read_cache(self.settings.cache_dir / "daily" / f"{symbol}.json")
        if cached is not None:
            bars = [DailyBar.model_validate(item) for item in cached]
            return [bar for bar in bars if bar.trade_date >= start]
        code, _exchange = split_symbol(symbol)
        start_text = start.strftime("%Y%m%d")
        end_text = date.today().strftime("%Y%m%d")
        adjust = self.settings.akshare_adjust
        if is_etf:
            frame = self._call(
                ak.fund_etf_hist_em,
                symbol=code,
                period="daily",
                start_date=start_text,
                end_date=end_text,
                adjust=adjust,
            )
        else:
            frame = self._call(
                ak.stock_zh_a_hist_em,
                symbol=code,
                period="daily",
                start_date=start_text,
                end_date=end_text,
                adjust=adjust,
            )
        bars = rows_to_daily(_records(frame))
        bars = [bar for bar in bars if bar.trade_date >= start]
        _write_cache(self.settings.cache_dir / "daily" / f"{symbol}.json", bars)
        return bars

    def _intraday_bars(self, ak: Any, symbol: str) -> list[IntradayBar]:
        path = self.settings.cache_dir / "intraday15" / f"{symbol}.json"
        cached = _read_cache(path)
        if cached is not None:
            return [IntradayBar.model_validate(item) for item in cached]
        code, _exchange = split_symbol(symbol)
        adjust = self.settings.akshare_adjust
        is_etf = symbol in self._etf_symbols or code.startswith(("15", "16", "51", "56", "58"))
        if is_etf:
            frame = self._call(ak.fund_etf_hist_min_em, symbol=code, period="15", adjust=adjust)
        else:
            frame = self._call(ak.stock_zh_a_hist_min_em, symbol=code, period="15", adjust=adjust)
        bars = rows_to_intraday(_records(frame))
        _write_cache(path, bars)
        return bars

    def _index_bars(
        self, ak: Any, symbol: str, start: date, refresh: bool
    ) -> tuple[list[DailyBar], DataWarning | None]:
        try:
            bars = self._load_symbol_as_index(ak, symbol, start, refresh)
        except Exception as exc:  # noqa: BLE001
            return [], DataWarning(
                code="missing_index",
                symbol=symbol,
                message=f"Index history failed for {symbol}: {exc}. The index leg is unavailable. Pool entry still runs. Buy alerts stay off.",
            )
        if not bars:
            return [], DataWarning(
                code="missing_index",
                symbol=symbol,
                message=f"No index bars for {symbol}. The index leg is unavailable. Pool entry still runs. Buy alerts stay off.",
            )
        return bars, None

    def _index_intraday(self, ak: Any, symbol: str) -> tuple[list[IntradayBar], DataWarning | None]:
        """15-minute bars for the 午后涨幅 index leg. A miss leaves that leg blank."""
        path = self.settings.cache_dir / "intraday15" / f"index-{symbol}.json"
        cached = _read_cache(path)
        if cached is not None:
            return [IntradayBar.model_validate(item) for item in cached], None
        fn = getattr(ak, "index_zh_a_hist_min_em", None)
        if fn is None:
            return [], DataWarning(
                code="missing_index_intraday",
                symbol=symbol,
                message=(
                    f"AkShare has no 15-minute history helper for {symbol}. "
                    "The 午后涨幅 index leg is left blank. Buy alerts are unchanged."
                ),
            )
        try:
            code, _exchange = split_symbol(symbol)
            frame = self._call(fn, symbol=code, period="15")
        except Exception as exc:  # noqa: BLE001 - the annotation is optional
            return [], DataWarning(
                code="missing_index_intraday",
                symbol=symbol,
                message=(
                    f"15-minute index history failed for {symbol}: {exc}. "
                    "The 午后涨幅 index leg is left blank. Buy alerts are unchanged."
                ),
            )
        bars = rows_to_intraday(_records(frame))
        _write_cache(path, bars)
        return bars, None

    def _average_series(
        self,
        ak: Any,
        params: RuleParams,
        start: date,
        refresh: bool,
        warnings: list[DataWarning],
    ) -> AveragePriceSeries | None:
        if params.average_price_mode != "symbol":
            return None
        symbol = params.average_price_symbol or ""
        try:
            bars = self._load_symbol_as_index(ak, symbol, start, refresh)
        except Exception as exc:  # noqa: BLE001
            warnings.append(
                DataWarning(
                    code="missing_average_price",
                    symbol=symbol,
                    message=f"Average-price symbol {symbol} failed to load: {exc}.",
                )
            )
            bars = []
        if not bars:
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

    def _load_symbol_as_index(self, ak: Any, symbol: str, start: date, refresh: bool) -> list[DailyBar]:
        cached = None if refresh else _read_cache(self.settings.cache_dir / "index" / f"{symbol}.json")
        if cached is not None:
            bars = [DailyBar.model_validate(item) for item in cached]
            return [bar for bar in bars if bar.trade_date >= start]
        code, _exchange = split_symbol(symbol)
        # Index endpoint. 000001 here is 上证综指, not the stock 000001.SZ.
        frame = self._call(ak.index_zh_hist_em, symbol=code, period="daily")
        bars = [bar for bar in rows_to_daily(_records(frame)) if bar.trade_date >= start]
        _write_cache(self.settings.cache_dir / "index" / f"{symbol}.json", bars)
        return bars

    def _call(self, fn: Callable[..., Any], **kwargs: Any) -> Any:
        last: Exception | None = None
        attempts = self.settings.akshare_retries + 1
        for attempt in range(attempts):
            try:
                value = fn(**kwargs)
                if self.settings.akshare_pause_seconds > 0:
                    time.sleep(self.settings.akshare_pause_seconds)
                return value
            except Exception as exc:  # noqa: BLE001
                last = exc
                time.sleep(self.settings.akshare_pause_seconds * (attempt + 1))
        assert last is not None
        raise last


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


def _records(frame: Any) -> list[dict[str, Any]]:
    if frame is None:
        return []
    if isinstance(frame, list):
        return frame
    if hasattr(frame, "empty") and frame.empty:
        return []
    if hasattr(frame, "to_dict"):
        return frame.to_dict(orient="records")
    return []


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


def _write_cache(path, bars: list[Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = [bar.model_dump(mode="json") for bar in bars]
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
