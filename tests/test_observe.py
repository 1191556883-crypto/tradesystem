import pytest

from app.data.synthetic import build_qualifying_daily
from app.domain.models import RuleParams
from app.domain.observe import evaluate_observe_entry


def _bars():
    built = build_qualifying_daily()
    return built, [bar.model_copy(deep=True) for bar in built.bars]


def test_exact_ten_percent_is_inside_the_bottom_zone():
    built, bars = _bars()
    params = RuleParams()
    evaluation = evaluate_observe_entry(bars, params, end=built.signal_index)
    assert evaluation.qualified, evaluation.failed
    stage = evaluation.stage_low
    assert stage == pytest.approx(built.stage_low)
    close = bars[built.signal_index].close
    assert close == pytest.approx(stage * (1 + params.bottom_zone_ratio))
    assert evaluation.checks["bottom_zone"] is True
    assert "bottom_zone" not in evaluation.failed


def test_above_ten_percent_is_outside_the_bottom_zone():
    built, bars = _bars()
    stage = built.stage_low
    signal = bars[built.signal_index]
    bars[built.signal_index] = signal.model_copy(
        update={"close": stage * 1.10 + 0.05, "high": max(signal.high, stage * 1.10 + 0.05)}
    )
    evaluation = evaluate_observe_entry(bars, RuleParams(), end=built.signal_index)
    assert not evaluation.qualified
    assert evaluation.failed == ["bottom_zone"]


def test_recent_new_low_blocks_entry_even_when_volume_rsi_and_bias_pass():
    """Hard rule: a fresh N-day low on any of the last 3 sessions blocks entry."""
    built, bars = _bars()
    stage = built.stage_low
    signal = bars[built.signal_index]
    # Undercut the stage low by a hair, and keep the close inside the tightened
    # zone and above the previous close so RSI, volume, and BIAS still pass.
    bars[built.signal_index] = signal.model_copy(
        update={
            "low": stage * 0.999,
            "open": stage * 1.096,
            "close": stage * 1.097,
            "high": stage * 1.098,
        }
    )
    evaluation = evaluate_observe_entry(bars, RuleParams(), end=built.signal_index)
    assert not evaluation.qualified
    assert evaluation.failed == ["recent_new_low"]
    assert evaluation.checks["volume_down_volume"] is True
    assert evaluation.checks["volume_down_yin"] is True
    assert evaluation.checks["bias_divergence"] is True
    assert evaluation.checks["rsi_below_threshold"] is True
    assert evaluation.checks["rsi_rising"] is True
    assert evaluation.checks["bottom_zone"] is True


def test_every_condition_is_required():
    built, bars = _bars()
    params = RuleParams()
    passing = evaluate_observe_entry(bars, params, end=built.signal_index)
    assert passing.qualified

    cases = {
        "volume_down_not_yin": _not_yin(built, bars),
        "volume_down_volume": _quiet_climax(built, bars),
        "volume_down_not_new_low": _no_price_low(built, bars),
        "bias_divergence": _bias_also_breaks(built, bars),
        "bottom_zone": _leave_zone(built, bars),
        "bottom_day_volume": _quiet_bottom_day(built, bars),
        "recent_new_low": _fresh_low(built, bars),
        "rsi_level": bars,
        "rsi_rising": _rsi_rolls_over(built, bars),
    }
    for code, mutated in cases.items():
        used = params.with_updates(rsi_threshold=passing.indicators["rsi"]) if code == "rsi_level" else params
        evaluation = evaluate_observe_entry(mutated, used, end=built.signal_index)
        assert not evaluation.qualified, code
        assert code in evaluation.failed, (code, evaluation.failed)


def test_lookbacks_are_configurable_and_shared():
    built, bars = _bars()
    blocked = RuleParams().with_updates(no_new_low_days=20)
    evaluation = evaluate_observe_entry(bars, blocked, end=built.signal_index)
    assert not evaluation.qualified
    assert "recent_new_low" in evaluation.failed
    tight_zone = RuleParams().with_updates(bottom_zone_ratio=0.01)
    zoned = evaluate_observe_entry(bars, tight_zone, end=built.signal_index)
    assert zoned.failed == ["bottom_zone"]


def _not_yin(built, bars):
    copied = [bar.model_copy(deep=True) for bar in bars]
    bar = copied[built.volume_down_index]
    copied[built.volume_down_index] = bar.model_copy(update={"close": bar.open + 0.01, "high": max(bar.high, bar.open + 0.01)})
    return copied


def _quiet_climax(built, bars):
    copied = [bar.model_copy(deep=True) for bar in bars]
    bar = copied[built.volume_down_index]
    copied[built.volume_down_index] = bar.model_copy(update={"volume": 1_000_000})
    return copied


def _no_price_low(built, bars):
    copied = [bar.model_copy(deep=True) for bar in bars]
    wick = copied[built.volume_down_index].low
    for index in range(built.volume_down_index - 20, built.volume_down_index):
        bar = copied[index]
        copied[index] = bar.model_copy(update={"low": wick})
    return copied


def _bias_also_breaks(built, bars):
    copied = [bar.model_copy(deep=True) for bar in bars]
    bar = copied[built.volume_down_index]
    copied[built.volume_down_index] = bar.model_copy(
        update={"close": bar.low, "open": bar.low * 1.01, "high": bar.low * 1.01}
    )
    return copied


def _leave_zone(built, bars):
    copied = [bar.model_copy(deep=True) for bar in bars]
    bar = copied[built.signal_index]
    copied[built.signal_index] = bar.model_copy(
        update={"close": built.stage_low * 1.10 + 0.05, "high": max(bar.high, built.stage_low * 1.10 + 0.05)}
    )
    return copied


def _quiet_bottom_day(built, bars):
    copied = [bar.model_copy(deep=True) for bar in bars]
    bar = copied[built.signal_index - 1]
    copied[built.signal_index - 1] = bar.model_copy(update={"volume": 1_000_000})
    return copied


def _fresh_low(built, bars):
    copied = [bar.model_copy(deep=True) for bar in bars]
    stage = built.stage_low
    copied[built.signal_index] = copied[built.signal_index].model_copy(
        update={"low": stage * 0.999, "open": stage * 1.096, "close": stage * 1.097, "high": stage * 1.098}
    )
    return copied


def _rsi_rolls_over(built, bars):
    copied = [bar.model_copy(deep=True) for bar in bars]
    previous = copied[built.signal_index - 1].close
    bar = copied[built.signal_index]
    copied[built.signal_index] = bar.model_copy(update={"close": previous * 0.999, "open": min(bar.open, previous * 0.999)})
    return copied
