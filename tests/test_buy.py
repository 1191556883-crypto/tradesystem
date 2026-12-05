from datetime import date

from app.data.synthetic import build_golden_cross_intraday
from app.domain.buy import buy_crosses_for_spell, golden_cross_indexes
from app.domain.calendar import weekday_dates
from app.domain.models import RuleParams
from tests.helpers import make_member


def test_golden_cross_uses_15_minute_bar_periods_not_days():
    dates = weekday_dates(date(2024, 1, 2), 5)
    bars = build_golden_cross_intraday(warmup_dates=dates[:2], cross_date=dates[2], base_price=10)
    closes = [bar.close for bar in bars]
    hits = golden_cross_indexes(closes, fast=5, slow=20)
    assert len(hits) == 1
    # 5 and 20 trading days would be 80 and 320 fifteen-minute bars. That
    # average cannot even be computed on this short series, so it must not fire.
    assert golden_cross_indexes(closes, fast=5 * 16, slow=20 * 16) == []
    params = RuleParams()
    member = make_member(entered_on=dates[1], last_active_on=dates[4])
    assert buy_crosses_for_spell(member, bars, params)
    # Entering on the cross day itself is too late: the daily close is the
    # entry timestamp, and that session's 15-minute bars are already done.
    late = make_member(entered_on=dates[2], last_active_on=dates[4])
    assert buy_crosses_for_spell(late, bars, params) == []


def test_symbol_without_a_spell_is_not_evaluated_here():
    # The buy function only accepts a spell. An empty membership list is the
    # scanner's job; this locks the window helper used for that decision.
    dates = weekday_dates(date(2024, 1, 2), 4)
    bars = build_golden_cross_intraday(warmup_dates=dates[:2], cross_date=dates[2])
    assert golden_cross_indexes([bar.close for bar in bars], 5, 20)
    outsider_window_end = dates[0]
    member = make_member(entered_on=outsider_window_end, last_active_on=outsider_window_end)
    assert buy_crosses_for_spell(member, bars, RuleParams()) == []
