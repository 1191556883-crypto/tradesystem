from app.data.akshare_provider import _select_symbols
from app.data.frames import rows_to_daily
from app.domain.models import RuleParams


def test_rows_keep_amount_missing_instead_of_estimating_it():
    bars = rows_to_daily(
        [
            {
                "日期": "2024-01-02",
                "开盘": 10,
                "收盘": 11,
                "最高": 11.2,
                "最低": 9.8,
                "成交量": 1000,
            }
        ]
    )
    assert len(bars) == 1
    assert bars[0].amount is None
    assert bars[0].close == 11


def test_symbol_selection_applies_board_st_halt_and_keeps_etfs():
    params = RuleParams()
    rows = [
        {"代码": "000001", "名称": "平安银行", "成交额": 90_000_000, "成交量": 10},
        {"代码": "300001", "名称": "创业板", "成交额": 80_000_000, "成交量": 10},
        {"代码": "688001", "名称": "科创", "成交额": 500_000_000, "成交量": 10},
        {"代码": "830799", "名称": "北交", "成交额": 500_000_000, "成交量": 10},
        {"代码": "920001", "名称": "北交新", "成交额": 500_000_000, "成交量": 10},
        {"代码": "002003", "名称": "*ST测试", "成交额": 500_000_000, "成交量": 10},
        {"代码": "000004", "名称": "停牌", "成交额": 0, "成交量": 0},
        {"代码": "600000", "名称": "浦发银行", "成交额": 10_000_000, "成交量": 5},
    ]
    chosen = _select_symbols(rows, params, st_codes={"000009"}, halted={"600001"}, max_symbols=2)
    symbols = [item[0] for item in chosen]
    assert symbols[0] == "000001.SZ"
    assert symbols[1] == "300001.SZ"
    assert "600000.SH" not in symbols  # outside the fetch cap
    assert "688001.SH" not in symbols
    assert "830799.BJ" not in symbols
    assert "920001.BJ" not in symbols
    assert "002003.SZ" not in symbols
    assert "000004.SZ" not in symbols
    assert "512480.SH" in symbols
    assert len([item for item in symbols if item.endswith(".SH") or item.endswith(".SZ")]) == 2 + len(params.tech_etfs)
