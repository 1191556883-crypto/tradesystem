"""Shared records for rules, market data, pool membership, and alerts."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.domain.calendar import parse_clock
from app.domain.symbols import canonical_index_symbol, canonical_symbol

AveragePriceMode = Literal["equal_weight_proxy", "symbol"]
PoolStatus = Literal["active", "expired", "exited_stage_low"]
AlertType = Literal["observe", "buy", "buy_suppressed", "sell"]
NextPriceSource = Literal["intraday_close", "daily_close"]
ScanStatus = Literal["ok", "degraded", "incomplete", "stale"]

# Shown on a golden cross that was not emitted because a market series was not 好.
MARKET_BLOCK_LABEL = "被市场条件拦住"
# Shown on a golden cross that fell outside the afternoon buy window.
TIME_BLOCK_LABEL = "被时间条件拦住"
RALLY_LABEL = "已大涨"
RALLY_LABEL_QUIET = "未大涨"
TAKEN_BUY_LABEL = "已按提示买入"
NEXT_DAY_PNL_LABEL = "次日盈亏"


def default_tech_etfs() -> list[str]:
    """Liquid technology ETFs. The list is configuration, not a recommendation."""
    return [
        "512480.SH",  # 半导体
        "512760.SH",  # 芯片ETF
        "159995.SZ",  # 芯片ETF
        "515000.SH",  # 科技ETF
        "159819.SZ",  # 人工智能
        "512720.SH",  # 计算机
        "515880.SH",  # 通信
        "159869.SZ",  # 游戏
    ]


class RuleParams(BaseModel):
    """Every numeric threshold the V1 rules read. Nothing in the engine is fixed
    except the shape of the rules themselves (which comparisons exist)."""

    model_config = ConfigDict(extra="forbid")

    min_avg_turnover: float = Field(
        50_000_000,
        ge=0,
        description="Minimum average daily turnover (成交额, CNY) over turnover_lookback sessions.",
    )
    turnover_lookback: int = Field(20, ge=1, description="Sessions in the turnover average, including the evaluation day.")
    tech_etfs: list[str] = Field(
        default_factory=default_tech_etfs,
        description="ETF symbols added on top of the filtered A-share universe. The same turnover filter applies.",
    )

    volume_multiplier: float = Field(
        1.5,
        gt=0,
        description="A bar's volume must be at least this multiple of the prior volume_avg_lookback average.",
    )
    volume_avg_lookback: int = Field(
        20,
        ge=1,
        description="Prior sessions used for average volume. The bar being tested is excluded.",
    )
    bottom_zone_ratio: float = Field(
        0.10,
        ge=0,
        description="Inclusive ceiling above the stage low. 0.10 means close <= stage_low * 1.10.",
    )
    consecutive_bottom_days: int = Field(
        3,
        ge=1,
        description="High-volume sessions that must follow the volume-down day while price is inside the bottom zone.",
    )
    new_low_lookback: int = Field(
        20,
        ge=1,
        description="Shared lookback for the price new-low test, the stage low, and the BIAS new-low comparison.",
    )
    no_new_low_days: int = Field(
        3,
        ge=1,
        description="Block entry when any of the last N sessions printed a fresh new low.",
    )

    rsi_period: int = Field(14, ge=2)
    rsi_threshold: float = Field(
        30,
        gt=0,
        le=100,
        description="Entry-day RSI must be strictly below this value and higher than the previous session. The threshold itself must be greater than 0.",
    )
    bias_ma_period: int = Field(
        20,
        ge=2,
        description="Moving-average length inside BIAS = (close - MA) / MA.",
    )

    pool_ttl_trading_days: int = Field(
        10,
        ge=1,
        description="Inclusive trading sessions a symbol stays in the observe pool, unless the close breaks the stage low first.",
    )

    buy_fast_period: int = Field(
        5,
        ge=1,
        description="Fast MA length in 15-minute bars. This is not 5 trading days.",
    )
    buy_slow_period: int = Field(
        20,
        ge=2,
        description="Slow MA length in 15-minute bars. This is not 20 trading days.",
    )
    buy_window_start: str = Field(
        "13:00",
        pattern=r"^([01]\d|2[0-3]):[0-5]\d$",
        description=(
            "Inclusive start of the afternoon buy window, HH:MM. "
            "A 15-minute bar is inside when its end clock time is >= this value and <= buy_window_end. "
            "Default 13:00, so the 13:15 bar (the first bar of the afternoon session) is inside."
        ),
    )
    buy_window_end: str = Field(
        "15:00",
        pattern=r"^([01]\d|2[0-3]):[0-5]\d$",
        description=(
            "Inclusive end of the afternoon buy window, HH:MM. "
            "Default 15:00, the A-share cash close, so the 15:00 bar is inside."
        ),
    )
    afternoon_rally_threshold: float = Field(
        0.01,
        ge=0,
        description=(
            "Display-only 午后涨幅 threshold as a fraction of the morning close. "
            "Default 0.01 (1%). The name is marked 已大涨 when its change is at or above this. "
            "The flag never emits or suppresses a buy."
        ),
    )
    afternoon_rally_baseline: str = Field(
        "11:30",
        pattern=r"^([01]\d|2[0-3]):[0-5]\d$",
        description=(
            "Clock time of the morning-close bar used as the 午后涨幅 baseline. Default 11:30."
        ),
    )
    sell_min_profit_ratio: float = Field(
        0.0,
        ge=0,
        description=(
            "A recorded buy emits a next-day sell alert only when floating profit / buy price "
            "is strictly greater than this fraction. Default 0 means any positive profit."
        ),
    )

    index_symbol: str = Field(
        "000001.SH",
        description="Benchmark for 好. Default is the Shanghai Composite (上证综指, 000001.SH), not CSI 300 and not the stock 000001.SZ.",
    )
    regime_ma_period: int = Field(
        20,
        ge=2,
        description="MA length for 好 on the index and the average price. A series is 好 when close >= this MA. Both must be 好 before a buy alert.",
    )
    regime_require_ma_not_declining: bool = Field(
        False,
        description="Optional extra gate, off by default. When true, 好 also requires MA today >= MA yesterday.",
    )
    average_price_mode: AveragePriceMode = Field(
        "equal_weight_proxy",
        description="equal_weight_proxy is the arithmetic mean of eligible A-share closes, excluding ST/*ST and halted names. symbol fetches average_price_symbol instead.",
    )
    average_price_symbol: str | None = Field(
        None,
        description="Required when average_price_mode is symbol. Example: 000985.SH (CSI All Share, cap-weighted).",
    )

    @model_validator(mode="after")
    def _check_relations(self) -> RuleParams:
        if self.buy_fast_period >= self.buy_slow_period:
            raise ValueError("buy_slow_period must be greater than buy_fast_period")
        if parse_clock(self.buy_window_start) >= parse_clock(self.buy_window_end):
            raise ValueError("buy_window_start must be earlier than buy_window_end")
        parse_clock(self.afternoon_rally_baseline)
        if self.average_price_mode == "symbol" and not self.average_price_symbol:
            raise ValueError("average_price_symbol is required when average_price_mode is symbol")
        object.__setattr__(self, "tech_etfs", [canonical_symbol(item) for item in self.tech_etfs])
        object.__setattr__(self, "index_symbol", canonical_index_symbol(self.index_symbol))
        if self.average_price_symbol:
            object.__setattr__(
                self,
                "average_price_symbol",
                canonical_index_symbol(self.average_price_symbol),
            )
        return self

    def with_updates(self, **changes: Any) -> RuleParams:
        data = self.model_dump()
        data.update(changes)
        return RuleParams.model_validate(data)


class RuleParamsPatch(BaseModel):
    """Partial update. Omitted fields stay as they are. Sent values are revalidated."""

    model_config = ConfigDict(extra="forbid")

    min_avg_turnover: float | None = Field(None, ge=0)
    turnover_lookback: int | None = Field(None, ge=1)
    tech_etfs: list[str] | None = None
    volume_multiplier: float | None = Field(None, gt=0)
    volume_avg_lookback: int | None = Field(None, ge=1)
    bottom_zone_ratio: float | None = Field(None, ge=0)
    consecutive_bottom_days: int | None = Field(None, ge=1)
    new_low_lookback: int | None = Field(None, ge=1)
    no_new_low_days: int | None = Field(None, ge=1)
    rsi_period: int | None = Field(None, ge=2)
    rsi_threshold: float | None = Field(None, gt=0, le=100)
    bias_ma_period: int | None = Field(None, ge=2)
    pool_ttl_trading_days: int | None = Field(None, ge=1)
    buy_fast_period: int | None = Field(None, ge=1)
    buy_slow_period: int | None = Field(None, ge=2)
    buy_window_start: str | None = Field(None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    buy_window_end: str | None = Field(None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    afternoon_rally_threshold: float | None = Field(None, ge=0)
    afternoon_rally_baseline: str | None = Field(None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    sell_min_profit_ratio: float | None = Field(None, ge=0)
    index_symbol: str | None = None
    regime_ma_period: int | None = Field(None, ge=2)
    regime_require_ma_not_declining: bool | None = None
    average_price_mode: AveragePriceMode | None = None
    average_price_symbol: str | None = None

    def changes(self) -> dict[str, Any]:
        return self.model_dump(exclude_unset=True)


class DailyBar(BaseModel):
    model_config = ConfigDict(extra="forbid")

    trade_date: date
    open: float
    high: float
    low: float
    close: float
    volume: float
    amount: float | None = None


class IntradayBar(BaseModel):
    model_config = ConfigDict(extra="forbid")

    end_time: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float = 0
    amount: float | None = None


class Instrument(BaseModel):
    model_config = ConfigDict(extra="forbid")

    symbol: str
    name: str
    suspended: bool = False
    daily: list[DailyBar] = Field(default_factory=list)
    intraday: list[IntradayBar] = Field(default_factory=list)


class DataWarning(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    message: str
    symbol: str | None = None


class RegimeLeg(BaseModel):
    """One series. `good` is 好 for that series alone: close >= MA."""

    model_config = ConfigDict(extra="forbid")

    role: Literal["index", "average_price"]
    source: str
    symbol: str | None = None
    detail: str
    status: Literal["ok", "unavailable"]
    as_of: date | None = None
    close: float | None = None
    ma: float | None = None
    ma_prev: float | None = None
    ma_period: int
    good: bool | None = None
    sample_size: int | None = None


class RegimeSnapshot(BaseModel):
    """Both series at one session.

    ``risk_on`` is true only when each series is 好 (close >= MA). Pool entry
    ignores it. Buy alerts require it.
    """

    model_config = ConfigDict(extra="forbid")

    index: RegimeLeg
    average_price: RegimeLeg
    risk_on: bool = False

    @model_validator(mode="after")
    def _set_risk_on(self) -> RegimeSnapshot:
        object.__setattr__(
            self,
            "risk_on",
            self.index.good is True and self.average_price.good is True,
        )
        return self


class BarSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    trade_date: date | None = None
    end_time: datetime | None = None
    open: float
    high: float
    low: float
    close: float
    volume: float
    amount: float | None = None


class MarketSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    timeframe: Literal["1d", "15m"]
    trigger_bar: BarSnapshot
    indicators: dict[str, Any]
    kline_context: list[BarSnapshot]


class AfternoonRally(BaseModel):
    """Display-only 午后涨幅. ``rallied`` is 已大涨 for the name and never gates a buy.

    Both changes are measured from the morning close (``baseline_time``, default
    11:30) to the trigger price. The index leg is 上证综指 ``000001.SH``. A leg
    is null when that 15-minute baseline or trigger price is missing, or when
    the trigger is still before the morning close.
    """

    model_config = ConfigDict(extra="forbid")

    threshold: float
    baseline_time: str
    applicable: bool
    symbol_baseline: float | None = None
    symbol_price: float | None = None
    symbol_change: float | None = None
    index_symbol: str = "000001.SH"
    index_baseline: float | None = None
    index_price: float | None = None
    index_change: float | None = None
    symbol_rallied: bool | None = None
    index_rallied: bool | None = None
    rallied: bool | None = None
    label: str | None = None


class Alert(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    rule_id: str
    alert_type: AlertType
    blocked_by_market: bool = False
    blocked_by_time: bool = False
    block_reason: Literal["market", "time"] | None = None
    block_label: str | None = None
    symbol: str
    name: str
    triggered_at: datetime
    trade_date: date
    market_snapshot: MarketSnapshot
    param_snapshot: dict[str, Any]
    regime_snapshot: RegimeSnapshot
    afternoon_rally: AfternoonRally | None = None


class PoolMember(BaseModel):
    model_config = ConfigDict(extra="forbid")

    symbol: str
    name: str
    status: PoolStatus
    rule_id: str
    entered_on: date
    last_active_on: date | None = None
    exited_on: date | None = None
    exit_reason: str | None = None
    exit_close: float | None = None
    stage_low: float
    entry_close: float
    trading_days_in_pool: int = 0
    trading_days_remaining: int = 0
    market_snapshot: MarketSnapshot
    param_snapshot: dict[str, Any]
    regime_snapshot: RegimeSnapshot
    entry_alert_id: str


class AveragePriceSeries(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: str
    detail: str
    symbol: str | None = None
    bars: list[DailyBar] = Field(default_factory=list)
    sample_size_by_date: dict[str, int] = Field(default_factory=dict)


class MarketDataset(BaseModel):
    model_config = ConfigDict(extra="forbid")

    instruments: list[Instrument]
    index_symbol: str
    index_bars: list[DailyBar] = Field(default_factory=list)
    index_intraday: list[IntradayBar] = Field(default_factory=list)
    average_price: AveragePriceSeries | None = None
    warnings: list[DataWarning] = Field(default_factory=list)


class EntryRejection(BaseModel):
    """Why an eligible name did not enter the observe pool on the session that was judged.

    Names that did enter are pool rows, including a spell that later exits.
    """

    model_config = ConfigDict(extra="forbid")

    symbol: str
    name: str
    trade_date: date
    reasons: list[str]
    summary: str
    detail: dict[str, Any] = Field(default_factory=dict)


class TakenBuy(BaseModel):
    """A user note that they bought after a prompt. Recording one does not submit an order."""

    model_config = ConfigDict(extra="forbid")

    symbol: str
    name: str | None = None
    bought_at: datetime
    price: float = Field(gt=0)
    alert_id: str | None = None
    snapshot: dict[str, Any] | None = None
    recorded_at: datetime


class NextDayPnL(BaseModel):
    """Recorded buy plus the next session's floating profit, when that session is in the book."""

    model_config = ConfigDict(extra="forbid")

    symbol: str
    name: str | None = None
    label: str = TAKEN_BUY_LABEL
    bought_at: datetime
    price: float
    alert_id: str | None = None
    recorded_at: datetime
    next_trade_date: date | None = None
    next_price: float | None = None
    next_price_source: NextPriceSource | None = None
    pnl: float | None = None
    pnl_ratio: float | None = None
    pnl_label: str = NEXT_DAY_PNL_LABEL
    profitable: bool | None = Field(
        None,
        description="True when the next session's price is strictly above the recorded buy price.",
    )
    sell_alert_id: str | None = None


class ScanResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scanned_at: datetime
    data_source: str
    status: ScanStatus
    as_of: date | None = None
    # The three session dates the workbench reads. as_of is the shared date, or null when they differ.
    stock_as_of: date | None = None
    index_as_of: date | None = None
    average_as_of: date | None = None
    dates_agree: bool = False
    latest_closed_trading_day: date | None = None
    index_daily_empty: bool = True
    universe_size: int
    pool_active: int
    observe_alerts: int
    buy_alerts: int
    suppressed_buy_alerts: int = 0
    sell_alerts: int = 0
    warnings: list[DataWarning]
    latest_day_rejections: dict[str, int]
    rejections: list[EntryRejection] = Field(default_factory=list)
    regime: RegimeSnapshot | None = None
    pool: list[PoolMember]
    alerts: list[Alert]
    positions: list[NextDayPnL] = Field(default_factory=list)
