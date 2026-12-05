"""Universe filters applied before any observe-pool rule runs."""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.domain.models import DailyBar, Instrument, RuleParams
from app.domain.symbols import (
    is_bse_code,
    is_eligible_ashare_code,
    is_star_code,
    split_symbol,
)

# ST / *ST / S*ST / SST. A letter before "ST" (as in an English token) does not match,
# except the explicit SST and S*ST prefixes used on the risk-warning board.
_ST_NAME = re.compile(r"(?:\*ST|S\*ST|SST|(?<![A-Za-z])ST)", re.IGNORECASE)


@dataclass(frozen=True)
class UniverseDecision:
    include: bool
    reason: str
    kind: str | None = None


def is_st_name(name: str) -> bool:
    compact = name.replace(" ", "")
    return _ST_NAME.search(compact) is not None


def bar_looks_halted(bar: DailyBar) -> bool:
    """A session with no volume and no turnover is treated as halted."""
    amount = 0.0 if bar.amount is None else bar.amount
    return bar.volume == 0 and amount == 0


def classify_instrument(instrument: Instrument, params: RuleParams) -> UniverseDecision:
    """Board, ST, suspension, and the tech-ETF allow-list.

    Liquidity is a separate check because it depends on the evaluation date.
    """
    code, _exchange = split_symbol(instrument.symbol)
    etf_symbols = set(params.tech_etfs)
    if instrument.symbol in etf_symbols:
        if _suspended(instrument):
            return UniverseDecision(False, "suspended", "etf")
        return UniverseDecision(True, "etf", "etf")
    if is_star_code(code):
        return UniverseDecision(False, "star")
    if is_bse_code(code):
        return UniverseDecision(False, "bse")
    if not is_eligible_ashare_code(code):
        return UniverseDecision(False, "not_in_universe")
    if is_st_name(instrument.name):
        return UniverseDecision(False, "st")
    if _suspended(instrument):
        return UniverseDecision(False, "suspended")
    return UniverseDecision(True, "stock", "stock")


def _suspended(instrument: Instrument) -> bool:
    if instrument.suspended:
        return True
    if not instrument.daily:
        return False
    return bar_looks_halted(instrument.daily[-1])


class LiquidityStatus:
    PASS = "pass"
    BELOW = "below"
    MISSING = "missing"
    SHORT = "short"


def liquidity_status(bars: list[DailyBar], end: int, params: RuleParams) -> str:
    """20-session average of 成交额, including the evaluation session.

    Missing ``amount`` is not filled in from price × volume. The symbol is skipped.
    """
    lookback = params.turnover_lookback
    if end < 0 or end >= len(bars) or end + 1 < lookback:
        return LiquidityStatus.SHORT
    window = bars[end - lookback + 1 : end + 1]
    if any(bar.amount is None for bar in window):
        return LiquidityStatus.MISSING
    average = sum(bar.amount or 0.0 for bar in window) / lookback
    if average >= params.min_avg_turnover:
        return LiquidityStatus.PASS
    return LiquidityStatus.BELOW


def passes_liquidity(bars: list[DailyBar], end: int, params: RuleParams) -> bool:
    return liquidity_status(bars, end, params) == LiquidityStatus.PASS
