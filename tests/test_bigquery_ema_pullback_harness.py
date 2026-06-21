import pandas as pd
import pytest

from scripts.bigquery_ema_pullback.strategy import (
    build_causal_features,
    determine_exit_action,
    seeded_ema,
    timestamp_bars_at_completion,
)


def _bars(trading_days: int = 125) -> pd.DataFrame:
    sessions = pd.bdate_range("2024-01-02", periods=trading_days, tz="America/New_York")
    timestamps = []
    for session in sessions:
        timestamps.extend(pd.date_range(session + pd.Timedelta(hours=9, minutes=30), periods=26, freq="15min"))
    index = pd.DatetimeIndex(timestamps).tz_convert("UTC")
    close = pd.Series(range(len(index)), index=index, dtype=float) * 0.03 + 100.0
    return pd.DataFrame(
        {
            "open": close - 0.05,
            "high": close + 0.10,
            "low": close - 0.10,
            "close": close,
            "volume": 1_000.0,
        },
        index=index,
    )


def test_seeded_ema_uses_sma_seed():
    values = pd.Series([1.0, 2.0, 3.0, 4.0])
    result = seeded_ema(values, 3)

    assert pd.isna(result.iloc[0])
    assert pd.isna(result.iloc[1])
    assert result.iloc[2] == 2.0
    assert result.iloc[3] == 3.0


def test_bar_start_is_shifted_to_completed_bar_time():
    bars = _bars(trading_days=1)
    completed = timestamp_bars_at_completion(bars)

    assert completed.index[0] == bars.index[0] + pd.Timedelta(minutes=15)
    assert completed.index[-1] == bars.index[-1] + pd.Timedelta(minutes=15)
    pd.testing.assert_series_equal(completed["close"].reset_index(drop=True), bars["close"].reset_index(drop=True))


def test_causal_features_are_prefix_invariant():
    bars = _bars()
    split = len(bars) - 13

    prefix = build_causal_features(bars.iloc[:split])
    full = build_causal_features(bars)

    columns = ["ema21", "ema89", "ema89_trending_up", "entry_signal"]
    pd.testing.assert_frame_equal(prefix[columns], full.iloc[:split][columns])


def test_features_use_only_15_minute_ema_columns():
    features = build_causal_features(_bars(trading_days=5))

    assert {"ema21", "ema89", "ema89_trending_up", "entry_signal"}.issubset(features.columns)
    assert not any("daily" in column or "license" in column for column in features.columns)


@pytest.mark.parametrize(
    ("partial_tp_hit", "high", "low", "trend_up", "bars_held", "expected"),
    [
        (False, 105.0, 99.0, True, 10, "partial_tp"),
        (True, 110.0, 99.0, True, 20, "runner_tp"),
        (False, 106.0, 97.0, True, 10, "stop_loss"),
        (False, 101.0, 99.0, False, 10, "trend_end"),
        (False, 101.0, 99.0, True, 200, "max_hold"),
    ],
)
def test_partial_tp_exit_state_machine(partial_tp_hit, high, low, trend_up, bars_held, expected):
    row = pd.Series({"high": high, "low": low, "close": 100.0, "ema89_trending_up": trend_up})

    action = determine_exit_action(
        row,
        entry_price=100.0,
        partial_tp_hit=partial_tp_hit,
        bars_held=bars_held,
        take_profit_pct=5.0,
        runner_take_profit_pct=10.0,
        stop_loss_pct=3.0,
        max_bars=200,
    )

    assert action is not None
    assert action[0] == expected
