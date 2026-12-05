from datetime import date, datetime

from app.domain.calendar import session_bar_ends, weekday_dates
from app.domain.pool import PoolBook, buy_window_contains
from tests.helpers import make_member


def test_pool_lasts_ten_trading_days_inclusive_then_expires():
    dates = weekday_dates(date(2024, 1, 2), 15)
    book = PoolBook(ttl_trading_days=10)
    book.enter(make_member(entered_on=dates[0], last_active_on=dates[9]))
    for day in dates[:10]:
        book.begin_session(day, dates)
        assert book.is_active("000001.SZ"), day
    book.begin_session(dates[10], dates)
    assert not book.is_active("000001.SZ")
    assert book.spells[0].status == "expired"
    assert book.spells[0].exit_reason == "ttl"


def test_close_equal_to_stage_low_stays_break_below_exits():
    dates = weekday_dates(date(2024, 1, 2), 8)
    book = PoolBook(ttl_trading_days=10)
    book.enter(make_member(entered_on=dates[0], last_active_on=dates[7], stage_low=10))
    book.apply_close("000001.SZ", dates[3], close=10)
    assert book.is_active("000001.SZ")
    book.apply_close("000001.SZ", dates[4], close=9.99)
    assert not book.is_active("000001.SZ")
    spell = book.spells[0]
    assert spell.status == "exited_stage_low"
    assert spell.exit_reason == "close_below_stage_low"
    assert spell.exited_on == dates[4]
    assert spell.exit_close == 9.99


def test_buy_window_follows_membership_not_a_later_cross():
    dates = weekday_dates(date(2024, 1, 2), 12)
    member = make_member(entered_on=dates[0], last_active_on=dates[9], stage_low=10)
    same_day_close = session_bar_ends(dates[0])[-1]
    next_open = session_bar_ends(dates[1])[0]
    last_day = session_bar_ends(dates[9])[-1]
    after = session_bar_ends(dates[10])[0]
    assert same_day_close == datetime.combine(dates[0], datetime.min.time().replace(hour=15))
    assert not buy_window_contains(member, same_day_close)
    assert buy_window_contains(member, next_open)
    assert buy_window_contains(member, last_day)
    assert not buy_window_contains(member, after)

    member.status = "exited_stage_low"
    member.exited_on = dates[4]
    member.exit_reason = "close_below_stage_low"
    assert buy_window_contains(member, session_bar_ends(dates[4])[0])
    assert not buy_window_contains(member, session_bar_ends(dates[5])[0])
