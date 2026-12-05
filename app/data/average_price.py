"""Equal-weight A-share average price.

AkShare does not expose the exchange-published 两市平均股价 (the official
Shanghai + Shenzhen average price) as a historical series. The default proxy
is the equal-weight mean of closes of the A-share names loaded for the scan
after the board, ST, and suspension filters. ETFs are not included. Liquidity
is not required, so a quiet-but-eligible name still counts.

This is a liquid-or-loaded universe proxy, not the full listed universe, when
the data source only fetches a capped symbol list. Swap it by setting
``average_price_mode`` to ``symbol`` and pointing ``average_price_symbol`` at
any series the provider can load (for example 000985.SH, which is cap-weighted
CSI All Share and is not equal-weight).
"""

from __future__ import annotations

from collections import defaultdict

from app.domain.models import AveragePriceSeries, DailyBar, Instrument

EQUAL_WEIGHT_SOURCE = "equal_weight_proxy"
EQUAL_WEIGHT_DETAIL = (
    "Equal-weight mean of daily closes for loaded A-shares that pass the board, "
    "ST, and suspension filters. ETFs are excluded. This is not the exchange-published "
    "两市平均股价; use average_price_mode=symbol to supply a different series."
)


def build_equal_weight(instruments: list[Instrument]) -> AveragePriceSeries:
    buckets: dict[str, list[DailyBar]] = defaultdict(list)
    for instrument in instruments:
        for bar in instrument.daily:
            if bar.close is None:
                continue
            buckets[bar.trade_date.isoformat()].append(bar)
    bars: list[DailyBar] = []
    sample_sizes: dict[str, int] = {}
    for key in sorted(buckets):
        group = buckets[key]
        count = len(group)
        sample_sizes[key] = count
        bars.append(
            DailyBar(
                trade_date=group[0].trade_date,
                open=sum(item.open for item in group) / count,
                high=sum(item.high for item in group) / count,
                low=sum(item.low for item in group) / count,
                close=sum(item.close for item in group) / count,
                volume=sum(item.volume for item in group),
                amount=_sum_optional(item.amount for item in group),
            )
        )
    return AveragePriceSeries(
        source=EQUAL_WEIGHT_SOURCE,
        detail=EQUAL_WEIGHT_DETAIL,
        symbol=None,
        bars=bars,
        sample_size_by_date=sample_sizes,
    )


def _sum_optional(values) -> float | None:
    total = 0.0
    saw = False
    for value in values:
        if value is None:
            continue
        total += value
        saw = True
    return total if saw else None
