"""Bundled synthetic market so the API runs with no network and no credentials.

The prices are not real A-share history. They exist so a workbench can list a
pool, open alerts, and edit parameters. Symbols that should be excluded (STAR,
Beijing, ST, suspended, illiquid, an ETF that is not on the allow-list) are
included on purpose.

The three happy-path names still produce one buy on the session after they
enter, while both 上证综指 and the equal-weight average are 好. ``000001.SZ``
crosses at 09:45 (kept as blocked by time) and is carried to 13:15. The other
two cross at 13:15, inside the window. A later session, still inside the
10-trading-day pool TTL, dips only the index below its MA. ``601318.SH``
crosses there, inside the window, and is kept as blocked by the market. The
last session is 好 again, so the latest regime stays risk-on.

The same book also holds names that must not enter, and one name that enters
and then leaves because its close breaks the stage low stored at entry.
"""

from __future__ import annotations

from datetime import date, time

from app.data.synthetic import (
    BuiltSeries,
    build_golden_cross_intraday,
    build_qualifying_daily,
    build_split_session_intraday,
    build_trend_daily,
)
from app.domain.models import DailyBar, Instrument, MarketDataset, RuleParams

# Names the default sample is built around. Tests and the README share these.
HAPPY_BUY_SYMBOLS = ("000001.SZ", "300001.SZ", "512480.SH")
SUPPRESSED_BUY_SYMBOL = "601318.SH"
STAGE_LOW_EXIT_SYMBOL = "000008.SZ"
TURNOVER_REJECT_SYMBOL = "600000.SH"
RECENT_NEW_LOW_SYMBOL = "000009.SZ"
OUTSIDE_ZONE_SYMBOL = "600009.SH"

# Sessions after the observe signal. The happy-path cross is the next session.
# The stage-low break is the session after that. The index is not 好 on the
# session after the break, still inside the default 10-trading-day TTL.
_HAPPY_CROSS_OFFSET = 1
_STAGE_BREAK_OFFSET = 2
_BLOCKED_CROSS_OFFSET = 3


class SampleProvider:
    name = "sample"

    def load(self, params: RuleParams, refresh: bool = False) -> MarketDataset:
        del params, refresh
        return build_sample_dataset()

    def load_intraday(self, symbols: list[str]) -> dict:
        dataset = build_sample_dataset()
        wanted = set(symbols)
        return {
            instrument.symbol: instrument.intraday
            for instrument in dataset.instruments
            if instrument.symbol in wanted
        }


def build_sample_dataset() -> MarketDataset:
    qualified = build_qualifying_daily()
    dates = qualified.dates
    signal = qualified.signal_index
    happy_cross = dates[signal + _HAPPY_CROSS_OFFSET]
    next_after_happy = dates[signal + _STAGE_BREAK_OFFSET]
    blocked_cross = dates[signal + _BLOCKED_CROSS_OFFSET]
    warmup = [dates[signal - 1], dates[signal]]
    # The session after the happy-path cross is above the jumped price so a
    # recorded buy can show next-day floating profit. That flat session does
    # not cross again.
    next_price = 10.0 * 1.2 * 1.03
    afternoon = build_golden_cross_intraday(
        warmup_dates=warmup,
        cross_date=happy_cross,
        base_price=10.0,
        jump_at=time(13, 15),
        extra_dates=[next_after_happy],
        extra_price=next_price,
    )
    morning = build_golden_cross_intraday(
        warmup_dates=warmup,
        cross_date=happy_cross,
        base_price=10.0,
        jump_at=time(9, 45),
        extra_dates=[next_after_happy],
        extra_price=next_price,
    )
    # Flat through the 好 session, then one cross inside the afternoon window
    # on the later soft index session.
    blocked_intraday = build_golden_cross_intraday(
        warmup_dates=[dates[signal + _HAPPY_CROSS_OFFSET], dates[signal + _STAGE_BREAK_OFFSET]],
        cross_date=blocked_cross,
        base_price=10.0,
        jump_at=time(13, 15),
    )
    flat_intraday = build_golden_cross_intraday(
        warmup_dates=warmup,
        cross_date=happy_cross,
        base_price=10.0,
        jump=1.0,
    )

    def qualifying(symbol: str, name: str, **kwargs) -> Instrument:
        series = build_qualifying_daily(**kwargs) if kwargs else qualified
        daily = [bar.model_copy() for bar in series.bars]
        # 000001.SZ crosses at 09:45 and is carried into the afternoon window.
        # The other qualifying names cross on the 13:15 bar, inside the window.
        path = morning if symbol == HAPPY_BUY_SYMBOLS[0] and not kwargs else afternoon
        return Instrument(symbol=symbol, name=name, daily=daily, intraday=[bar.model_copy() for bar in path])

    # The qualifying names trend down, so a handful of them would pull the
    # equal-weight average out of 好 and hide the buy alerts. These extra
    # rising A-shares keep the sample average 好. They do not enter the pool.
    background = [
        Instrument(
            symbol=symbol,
            name=name,
            daily=build_trend_daily(dates, start_price=price, drift=0.004),
        )
        for symbol, name, price in (
            ("000011.SZ", "样例背景甲", 28.0),
            ("000012.SZ", "样例背景乙", 32.0),
            ("600011.SH", "样例背景丙", 30.0),
            ("600012.SH", "样例背景丁", 26.0),
        )
    ]
    background.extend(
        Instrument(
            symbol=f"{code}.SZ" if code.startswith("0") else f"{code}.SH",
            name=f"样例上升{offset:02d}",
            daily=build_trend_daily(dates, start_price=30.0, drift=0.004),
        )
        for offset, code in enumerate(
            [f"000{number:03d}" for number in range(21, 41)]
            + [f"600{number:03d}" for number in range(21, 41)],
            start=1,
        )
    )
    main, chinext, etf = HAPPY_BUY_SYMBOLS
    start = dates[0]
    length = len(dates)
    instruments = [
        qualifying(main, "样例主线"),
        qualifying(chinext, "样例创业板"),
        qualifying(etf, "样例半导体ETF"),
        Instrument(
            symbol=SUPPRESSED_BUY_SYMBOL,
            name="样例市场拦截",
            daily=[bar.model_copy() for bar in qualified.bars],
            intraday=[bar.model_copy() for bar in blocked_intraday],
        ),
        Instrument(
            symbol=STAGE_LOW_EXIT_SYMBOL,
            name="样例跌破阶段低点",
            daily=_stage_break_bars(qualified),
            intraday=[bar.model_copy() for bar in flat_intraday],
        ),
        qualifying("000002.SZ", "样例量能不足", spike_volume=1_200_000),
        qualifying(TURNOVER_REJECT_SYMBOL, "样例成交额不足", amount=10_000_000),
        Instrument(
            symbol=RECENT_NEW_LOW_SYMBOL,
            name="样例近端创新低",
            daily=_recent_new_low_bars(length, start),
        ),
        Instrument(
            symbol=OUTSIDE_ZONE_SYMBOL,
            name="样例放量不在底部",
            daily=_outside_zone_bars(length, start),
        ),
        qualifying("688001.SH", "样例科创"),
        qualifying("830799.BJ", "样例北交"),
        qualifying("002003.SZ", "*ST样例"),
        Instrument(
            symbol="000004.SZ",
            name="样例停牌",
            suspended=True,
            daily=build_qualifying_daily().bars,
        ),
        qualifying("159001.SZ", "样例名单外ETF"),
        *background,
    ]
    symbols = [item.symbol for item in instruments]
    duplicates = sorted({symbol for symbol in symbols if symbols.count(symbol) > 1})
    if duplicates:
        raise RuntimeError(f"Sample book has duplicate symbols: {duplicates}")
    # 000001.SZ crosses in the morning and is carried to 13:15. The other two
    # happy-path names cross at 13:15. Excluded names keep that afternoon cross
    # so tests can prove the filter, not the pattern, stopped them.
    # 601318.SH crosses only on the later soft index session, inside the window.
    # 000008.SZ has no cross; its daily close breaks the entry stage low.
    index_bars = _index_with_soft_session(dates, signal + _BLOCKED_CROSS_OFFSET)
    return MarketDataset(
        instruments=instruments,
        index_symbol="000001.SH",
        index_bars=index_bars,
        index_intraday=build_split_session_intraday(index_bars, lift=0.004),
        average_price=None,
        warnings=[],
    )


def _copied(built: BuiltSeries) -> list[DailyBar]:
    return [bar.model_copy() for bar in built.bars]


def _recent_new_low_bars(n: int, start: date) -> list[DailyBar]:
    """Qualifying path whose last session prints a fresh N-day low.

    The close stays inside the bottom zone and the volume spike is unchanged,
    so the only failed entry check on that session is ``recent_new_low``.
    """
    built = build_qualifying_daily(n=n, signal_index=n - 1, start=start)
    stage = built.stage_low
    bars = _copied(built)
    bars[built.signal_index] = bars[built.signal_index].model_copy(
        update={
            "low": stage * 0.999,
            "open": stage * 1.096,
            "close": stage * 1.097,
            "high": stage * 1.098,
        }
    )
    return bars


def _outside_zone_bars(n: int, start: date) -> list[DailyBar]:
    """Qualifying path whose last session is a volume-up day above the zone.

    Volume stays at the spike. The close sits strictly above
    ``stage_low * 1.10``, so entry fails ``bottom_zone`` only.
    """
    built = build_qualifying_daily(n=n, signal_index=n - 1, start=start)
    bars = _copied(built)
    bar = bars[built.signal_index]
    close = built.stage_low * 1.10 + 0.05
    bars[built.signal_index] = bar.model_copy(update={"close": close, "high": max(bar.high, close)})
    return bars


def _stage_break_bars(built: BuiltSeries) -> list[DailyBar]:
    """Same entry as the happy path, then a later close strictly under the stage low."""
    bars = _copied(built)
    exit_index = built.signal_index + _STAGE_BREAK_OFFSET
    stage = built.stage_low
    close = stage * 0.98
    bars[exit_index] = bars[exit_index].model_copy(
        update={
            "open": stage * 0.995,
            "high": max(stage * 0.997, stage * 0.995, close),
            "low": min(stage * 0.90, close),
            "close": close,
        }
    )
    return bars


def _index_with_soft_session(dates: list[date], soft_index: int) -> list[DailyBar]:
    """Uptrend 上证综指, with one later session pulled strictly below its MA.

    The happy-path cross session and the final session are left on the uptrend
    so both stay 好. Only ``soft_index`` is not 好. The MA length is the
    default ``regime_ma_period``.
    """
    bars = build_trend_daily(dates, start_price=3500, drift=0.002)
    return _pull_close_below_prior_mean(bars, soft_index, RuleParams().regime_ma_period)


def _pull_close_below_prior_mean(bars: list[DailyBar], index: int, period: int) -> list[DailyBar]:
    """Set one close strictly below the MA that includes that close.

    好 includes an exact touch (``close >= MA``), so the close has to sit
    under the mean of the previous ``period - 1`` closes.
    """
    if period < 2 or index < period - 1:
        raise ValueError("soft session needs a full MA window behind it")
    previous = [bars[cursor].close for cursor in range(index - (period - 1), index)]
    ceiling = sum(previous) / len(previous)
    close = ceiling * 0.97
    open_ = close * 1.002
    high = max(open_, close) * 1.001
    low = min(open_, close) * 0.999
    copied = [bar.model_copy() for bar in bars]
    copied[index] = copied[index].model_copy(update={"open": open_, "high": high, "low": low, "close": close})
    return copied


__all__ = [
    "HAPPY_BUY_SYMBOLS",
    "OUTSIDE_ZONE_SYMBOL",
    "RECENT_NEW_LOW_SYMBOL",
    "STAGE_LOW_EXIT_SYMBOL",
    "SUPPRESSED_BUY_SYMBOL",
    "TURNOVER_REJECT_SYMBOL",
    "SampleProvider",
    "build_sample_dataset",
]
