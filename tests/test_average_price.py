from datetime import date

from app.data.average_price import build_equal_weight
from app.domain.models import DailyBar, Instrument


def _bar(day: date, close: float, *, volume: float = 1.0, amount: float = 1.0) -> DailyBar:
    return DailyBar(
        trade_date=day,
        open=close,
        high=close,
        low=close,
        close=close,
        volume=volume,
        amount=amount,
    )


def test_average_is_the_mean_of_eligible_names_without_st_or_halts():
    day1 = date(2024, 1, 2)
    day2 = date(2024, 1, 3)
    names = [
        Instrument(
            symbol="000001.SZ",
            name="甲",
            daily=[_bar(day1, 10), _bar(day2, 12)],
        ),
        Instrument(
            symbol="600000.SH",
            name="乙",
            daily=[_bar(day1, 30), _bar(day2, 99, volume=0, amount=0)],
        ),
        Instrument(
            symbol="002003.SZ",
            name="*ST丙",
            daily=[_bar(day1, 1000), _bar(day2, 1000)],
        ),
        Instrument(
            symbol="000004.SZ",
            name="停牌",
            suspended=True,
            daily=[_bar(day1, 5), _bar(day2, 5)],
        ),
        Instrument(
            symbol="512480.SH",
            name="ETF",
            daily=[_bar(day1, 2), _bar(day2, 2)],
        ),
    ]
    series = build_equal_weight(names)
    by_day = {bar.trade_date: bar.close for bar in series.bars}
    assert by_day[day1] == 20
    assert by_day[day2] == 12
    assert series.sample_size_by_date[day1.isoformat()] == 2
    assert series.sample_size_by_date[day2.isoformat()] == 1
