import pytest

from app.domain.indicators import in_bottom_zone, rsi_wilder, sma


def test_sma_window():
    assert sma([1, 2, 3, 4, 5], 3) == [None, None, 2, 3, 4]


def test_rsi_wilder_known_path():
    # Three losses seed RSI at 0. The final up-close is a one-step Wilder update.
    closes = [10, 9, 8, 7, 6, 5, 6]
    values = rsi_wilder(closes, 3)
    assert values[3] == 0
    assert values[5] == 0
    assert values[6] == pytest.approx(100 / 3)


def test_bottom_zone_boundary_is_inclusive():
    assert in_bottom_zone(11.0, 10.0, 0.10)
    assert in_bottom_zone(10.0 * 1.10, 10.0, 0.10)
    assert not in_bottom_zone(11.01, 10.0, 0.10)
    assert not in_bottom_zone(11.05, 10.0, 0.10)
