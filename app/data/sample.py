"""Bundled synthetic market so the API runs with no network and no credentials.

The prices are not real A-share history. They exist so a workbench can list a
pool, open alerts, and edit parameters. Symbols that should be excluded (STAR,
Beijing, ST, suspended, illiquid, an ETF that is not on the allow-list) are
included on purpose.
"""

from __future__ import annotations

from app.data.synthetic import (
    build_golden_cross_intraday,
    build_qualifying_daily,
    build_trend_daily,
)
from app.domain.models import Instrument, MarketDataset, RuleParams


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
    cross_date = dates[qualified.signal_index + 1]
    warmup = [dates[qualified.signal_index - 1], dates[qualified.signal_index]]
    intraday = build_golden_cross_intraday(warmup_dates=warmup, cross_date=cross_date, base_price=10.0)

    def qualifying(symbol: str, name: str, **kwargs) -> Instrument:
        series = build_qualifying_daily(**kwargs) if kwargs else qualified
        daily = [bar.model_copy() for bar in series.bars]
        return Instrument(symbol=symbol, name=name, daily=daily, intraday=[bar.model_copy() for bar in intraday])

    # The qualifying names trend down, so a handful of them would pull the
    # equal-weight average out of 偏多 and hide the buy alerts. These extra
    # rising A-shares keep the sample average 偏多. They do not enter the pool.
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
    instruments = [
        qualifying("000001.SZ", "样例主线"),
        qualifying("300001.SZ", "样例创业板"),
        qualifying("512480.SH", "样例半导体ETF"),
        qualifying("000002.SZ", "样例量能不足", spike_volume=1_200_000),
        qualifying("600000.SH", "样例成交额不足", amount=10_000_000),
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
    # The three names that can enter share one intraday path. Excluded names
    # keep the same bars so tests can prove the filter, not the pattern, stopped them.
    # 159001 and the weak names also carry the cross; they must still not buy
    # because they never enter the pool.
    return MarketDataset(
        instruments=instruments,
        index_symbol="000300.SH",
        index_bars=build_trend_daily(dates, start_price=3500, drift=0.002),
        average_price=None,
        warnings=[],
    )


__all__ = ["SampleProvider", "build_sample_dataset"]
