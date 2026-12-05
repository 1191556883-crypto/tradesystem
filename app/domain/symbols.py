"""Canonical A-share symbols and board classification.

Internal symbols look like ``000001.SZ`` or ``512480.SH``. The exchange suffix
is required once a code is stored; parsers accept a bare 6-digit code.
"""

from __future__ import annotations

# Indexes are not stocks. Bare ``000001`` passed to ``canonical_symbol`` is
# Ping An Bank (``000001.SZ``). The same digits passed to
# ``canonical_index_symbol`` are the Shanghai Composite (``000001.SH``).
_INDEX_EXCHANGE = {
    "000001": "SH",  # 上证综指. Regime benchmark. Not the stock 000001.SZ.
    "000300": "SH",  # 沪深300. Accepted as an index code, not the regime benchmark.
    "000905": "SH",  # 中证500
    "000852": "SH",  # 中证1000
    "000016": "SH",  # 上证50
    "000985": "SH",  # 中证全指 (cap-weighted; not the equal-weight proxy)
    "399001": "SZ",  # 深证成指
    "399006": "SZ",  # 创业板指
    "399673": "SZ",
}


def infer_exchange(code: str) -> str:
    """Exchange for a 6-digit stock or ETF code."""
    if code.startswith(("8", "4", "92")):
        return "BJ"
    if code.startswith(("5", "6", "9")):
        return "SH"
    if code.startswith(("0", "1", "2", "3")):
        return "SZ"
    return "SH"


def canonical_symbol(raw: str) -> str:
    """Normalize user input to ``CODE.EXCHANGE``."""
    text = raw.strip().upper().replace(" ", "")
    if not text:
        raise ValueError("Symbol is empty")
    if text.startswith(("SH", "SZ", "BJ")) and len(text) > 2 and text[2].isdigit():
        exchange = text[:2]
        code = text[2:]
        if not code.isdigit():
            raise ValueError(f"Unrecognized symbol: {raw}")
        return f"{code.zfill(6)}.{exchange}"
    if "." in text:
        code, exchange = text.split(".", 1)
        if not code.isdigit() or exchange not in {"SH", "SZ", "BJ"}:
            raise ValueError(f"Unrecognized symbol: {raw}")
        return f"{code.zfill(6)}.{exchange}"
    if not text.isdigit():
        raise ValueError(f"Unrecognized symbol: {raw}")
    code = text.zfill(6)
    return f"{code}.{infer_exchange(code)}"


def canonical_index_symbol(raw: str) -> str:
    """Normalize an index code. Bare ``000001`` becomes ``000001.SH`` (上证综指)."""
    text = raw.strip().upper().replace(" ", "")
    if not text:
        raise ValueError("Index symbol is empty")
    if "." in text:
        return canonical_symbol(text)
    if text.startswith(("SH", "SZ", "BJ")) and len(text) > 2 and text[2].isdigit():
        return canonical_symbol(text)
    if text.isdigit():
        code = text.zfill(6)
        if code in _INDEX_EXCHANGE:
            return f"{code}.{_INDEX_EXCHANGE[code]}"
    raise ValueError(
        "Index symbol needs an exchange suffix, for example 000001.SH"
    )


def split_symbol(symbol: str) -> tuple[str, str]:
    code, exchange = symbol.split(".", 1)
    return code, exchange


def is_star_code(code: str) -> bool:
    """科创板 STAR Market: 688xxx and 689xxx."""
    return code.startswith(("688", "689"))


def is_bse_code(code: str) -> bool:
    """北交所 Beijing Stock Exchange.

    Historical codes are 8xxxxx and 43xxxx. The 920xxx segment is the current
    Beijing listing range and is excluded with them.
    """
    return code.startswith(("8", "43", "92"))


def is_eligible_ashare_code(code: str) -> bool:
    """Shanghai/Shenzhen main board and ChiNext. STAR and Beijing are out."""
    if is_star_code(code) or is_bse_code(code):
        return False
    if code.startswith("60"):
        return True
    if code.startswith(("000", "001", "002", "003")):
        return True
    if code.startswith(("300", "301")):
        return True
    return False
