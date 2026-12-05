from datetime import date

from app.domain.models import DailyBar, Instrument, RuleParams
from app.domain.symbols import canonical_index_symbol, canonical_symbol, is_bse_code, is_eligible_ashare_code, is_star_code
from app.domain.universe import classify_instrument, is_st_name, liquidity_status, passes_liquidity
from app.data.synthetic import build_qualifying_daily


def _instrument(symbol: str, name: str, bars: list[DailyBar] | None = None, suspended: bool = False) -> Instrument:
    return Instrument(symbol=symbol, name=name, suspended=suspended, daily=bars or [])


def test_board_classification():
    assert is_star_code("688001") and is_star_code("689001")
    assert is_bse_code("830799") and is_bse_code("430001") and is_bse_code("920001")
    assert is_eligible_ashare_code("600000")
    assert is_eligible_ashare_code("000001")
    assert is_eligible_ashare_code("300001")
    assert is_eligible_ashare_code("301001")
    assert not is_eligible_ashare_code("688001")
    assert not is_eligible_ashare_code("830799")
    assert not is_eligible_ashare_code("920001")
    assert canonical_symbol("000001") == "000001.SZ"
    assert canonical_symbol("sh600000") == "600000.SH"
    assert canonical_index_symbol("000001") == "000001.SH"
    assert canonical_index_symbol("000001.SH") == "000001.SH"
    assert canonical_index_symbol("000300") == "000300.SH"


def test_st_names():
    assert is_st_name("*ST样例")
    assert is_st_name("ST样例")
    assert is_st_name("S*ST样例")
    assert is_st_name("SST样例")
    assert not is_st_name("样例主线")


def test_filters_before_rules():
    params = RuleParams()
    bars = build_qualifying_daily().bars
    assert classify_instrument(_instrument("000001.SZ", "样例", bars), params).reason == "stock"
    assert classify_instrument(_instrument("300001.SZ", "创业板", bars), params).include
    assert classify_instrument(_instrument("688001.SH", "科创", bars), params).reason == "star"
    assert classify_instrument(_instrument("689009.SH", "科创", bars), params).reason == "star"
    assert classify_instrument(_instrument("830799.BJ", "北交", bars), params).reason == "bse"
    assert classify_instrument(_instrument("920001.BJ", "北交", bars), params).reason == "bse"
    assert classify_instrument(_instrument("002003.SZ", "*ST样例", bars), params).reason == "st"
    assert classify_instrument(_instrument("000004.SZ", "停牌", bars, suspended=True), params).reason == "suspended"
    halted = [bar.model_copy(update={"volume": 0, "amount": 0}) for bar in bars]
    assert classify_instrument(_instrument("000004.SZ", "零成交", halted), params).reason == "suspended"
    assert classify_instrument(_instrument("512480.SH", "半导体ETF", bars), params).reason == "etf"
    assert classify_instrument(_instrument("159001.SZ", "名单外ETF", bars), params).reason == "not_in_universe"
    narrowed = params.with_updates(tech_etfs=["159001.SZ"])
    assert classify_instrument(_instrument("159001.SZ", "名单内ETF", bars), narrowed).include
    assert not classify_instrument(_instrument("512480.SH", "被移出", bars), narrowed).include


def test_liquidity_boundary_and_missing_amount():
    params = RuleParams()
    built = build_qualifying_daily()
    end = built.signal_index
    exact = [bar.model_copy(update={"amount": 50_000_000}) for bar in built.bars]
    below = [bar.model_copy(update={"amount": 49_999_999}) for bar in built.bars]
    missing = [bar.model_copy(update={"amount": None}) for bar in built.bars]
    assert passes_liquidity(exact, end, params)
    assert liquidity_status(below, end, params) == "below"
    assert liquidity_status(missing, end, params) == "missing"
    assert not passes_liquidity(below, end, params)
    # The threshold itself moves with parameters.
    loose = params.with_updates(min_avg_turnover=10_000_000)
    cheap = [bar.model_copy(update={"amount": 10_000_000}) for bar in built.bars]
    assert passes_liquidity(cheap, end, loose)
    assert not passes_liquidity(cheap, end, params)


def test_symbol_dates_are_dates():
    assert build_qualifying_daily().bars[0].trade_date == date(2024, 1, 2)
