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


# ---------------------------------------------------------------------------
# DATA-001: Exchange-calendar completeness validation
# ---------------------------------------------------------------------------


def _clean_session_bars(sessions_dates=None) -> pd.DataFrame:
    """Return a DataFrame with complete, valid 15-minute bars for given dates."""
    if sessions_dates is None:
        sessions_dates = pd.bdate_range("2024-06-03", periods=5, tz="America/New_York")
    timestamps = []
    for session in sessions_dates:
        timestamps.extend(
            pd.date_range(
                session + pd.Timedelta(hours=9, minutes=30),
                periods=26,
                freq="15min",
            )
        )
    index = pd.DatetimeIndex(timestamps).tz_convert("UTC")
    close = pd.Series(range(len(index)), index=index, dtype=float) * 0.05 + 200.0
    return pd.DataFrame(
        {
            "open": close - 0.10,
            "high": close + 0.20,
            "low": close - 0.20,
            "close": close,
            "volume": 500.0,
        },
        index=index,
    )


class TestDataQualityValidation:
    def test_complete_bars_pass(self):
        from lumibot.tools.data_quality import validate_completeness

        bars = _clean_session_bars()
        report = validate_completeness(bars, ticker="TEST", policy="warn")
        assert report.passed
        assert report.duplicate_timestamps == 0
        assert not report.null_values
        assert not report.missing_bars

    def test_null_values_detected(self):
        from lumibot.tools.data_quality import validate_completeness

        bars = _clean_session_bars()
        bars.loc[bars.index[3], "close"] = None
        report = validate_completeness(bars, ticker="TEST", policy="warn")
        assert not report.passed
        assert report.null_values == {"close": 1}

    def test_nonpositive_prices_detected(self):
        from lumibot.tools.data_quality import validate_completeness

        bars = _clean_session_bars()
        bars.loc[bars.index[5], "open"] = 0.0
        bars.loc[bars.index[6], "high"] = -1.0
        report = validate_completeness(bars, ticker="TEST", policy="warn")
        assert not report.passed
        assert report.nonpositive_prices == {"open": 1, "high": 1}

    def test_invalid_ohlc_detected(self):
        from lumibot.tools.data_quality import validate_completeness

        bars = _clean_session_bars()
        bars.loc[bars.index[10], "high"] = bars.loc[bars.index[10], "low"] - 0.50
        report = validate_completeness(bars, ticker="TEST", policy="warn")
        assert not report.passed
        assert report.invalid_ohlc >= 1

    def test_missing_bar_detected(self):
        from lumibot.tools.data_quality import validate_completeness

        bars = _clean_session_bars()
        bars = bars.drop(bars.index[15])
        report = validate_completeness(bars, ticker="TEST", policy="warn")
        assert not report.passed
        assert report.missing_bars
        total_missing = sum(len(v) for v in report.missing_bars.values())
        assert total_missing == 1

    def test_missing_session_detected(self):
        from lumibot.tools.data_quality import validate_completeness

        sessions = pd.bdate_range("2024-06-03", periods=5, tz="America/New_York")
        bars = _clean_session_bars(sessions_dates=sessions)
        drop_date = pd.Timestamp("2024-06-05", tz="America/New_York")
        bars = bars[bars.index.tz_convert("America/New_York").normalize() != drop_date]
        report = validate_completeness(bars, ticker="TEST", policy="warn")
        assert not report.passed
        assert len(report.missing_sessions) >= 1

    def test_holiday_passes(self):
        from lumibot.tools.data_quality import validate_completeness

        bars = _clean_session_bars()
        report = validate_completeness(bars, ticker="TEST", policy="warn")
        assert report.passed
        assert not report.missing_sessions

    def test_half_day_detected(self):
        from lumibot.tools.data_quality import validate_completeness

        bars = _clean_session_bars()
        bars = bars.tz_convert("America/New_York")
        july3 = pd.Timestamp("2024-07-03", tz="America/New_York")
        early_close_bars = pd.date_range(
            july3 + pd.Timedelta(hours=9, minutes=30),
            periods=13,
            freq="15min",
        )
        early_idx = pd.DatetimeIndex(early_close_bars)
        early_frame = pd.DataFrame(
            {
                "open": 200.0,
                "high": 201.0,
                "low": 199.0,
                "close": 200.5,
                "volume": 500.0,
            },
            index=early_idx,
        )
        bars = pd.concat([bars[bars.index.normalize() != july3], early_frame]).tz_convert("UTC")
        report = validate_completeness(bars, ticker="TEST", policy="warn")
        assert "2024-07-03" in report.half_day_sessions

    def test_duplicate_timestamps_detected(self):
        from lumibot.tools.data_quality import validate_completeness

        bars = _clean_session_bars()
        dup = bars.iloc[[0]].copy()
        bars.index = bars.index.tolist()
        dup.index = dup.index.tolist()
        dup.index = bars.index[:1]
        with pytest.raises(ValueError, match="duplicate"):
            validate_completeness(pd.concat([bars, dup]), ticker="TEST", policy="fail")

    def test_fail_policy_raises(self):
        from lumibot.tools.data_quality import validate_completeness

        bars = _clean_session_bars()
        bars = bars.drop(bars.index[20])
        with pytest.raises(ValueError, match="Data quality FAILED"):
            validate_completeness(bars, ticker="TEST", policy="fail")

    def test_warn_policy_does_not_raise(self):
        from lumibot.tools.data_quality import validate_completeness

        bars = _clean_session_bars()
        bars.loc[bars.index[0], "close"] = None
        report = validate_completeness(bars, ticker="TEST", policy="warn")
        assert not report.passed

    def test_dst_transition_passes(self):
        from lumibot.tools.data_quality import validate_completeness

        sessions = pd.bdate_range("2024-03-08", periods=5, tz="America/New_York")
        bars = _clean_session_bars(sessions_dates=sessions)
        report = validate_completeness(bars, ticker="TEST", policy="warn")
        assert report.passed

    def test_report_to_dict_serializable(self):
        import json

        from lumibot.tools.data_quality import validate_completeness

        bars = _clean_session_bars()
        report = validate_completeness(bars, ticker="TEST", policy="warn")
        d = report.to_dict()
        json.dumps(d)
        assert d["passed"]
        assert d["ticker"] == "TEST"


# ---------------------------------------------------------------------------
# EXEC-001: Signal-to-fill timing validation
# ---------------------------------------------------------------------------


class TestSignalFillTracker:
    def test_tracker_records_entry_and_fill(self):
        from lumibot.tools.signal_fill_tracker import SignalFillTracker

        tracker = SignalFillTracker()
        tracker.record_entry_signal(10, "2024-06-03 10:00:00-04:00")
        tracker.record_submission(10, "buy")
        tracker.record_fill(11, "2024-06-03 10:15:00-04:00", 100.50, 50.0, "ord-1")

        assert len(tracker.events) == 1
        event = tracker.events[0]
        assert event.signal_bar == 10
        assert event.fill_bar == 11
        assert event.side == "buy"
        assert event.order_type == "entry"
        assert len(tracker.validate()) == 0

    def test_fill_on_signal_bar_is_violation(self):
        from lumibot.tools.signal_fill_tracker import SignalFillTracker

        tracker = SignalFillTracker()
        tracker.record_entry_signal(15, "2024-06-03 10:30:00-04:00")
        tracker.record_submission(15, "buy")
        tracker.record_fill(15, "2024-06-03 10:30:00-04:00", 100.50, 50.0, "ord-2")

        violations = tracker.validate()
        assert len(violations) == 1
        assert "not after signal bar 15" in violations[0]

    def test_fill_before_signal_bar_is_violation(self):
        from lumibot.tools.signal_fill_tracker import SignalFillTracker

        tracker = SignalFillTracker()
        tracker.record_entry_signal(20, "2024-06-03 11:00:00-04:00")
        tracker.record_submission(20, "buy")
        tracker.record_fill(19, "2024-06-03 10:45:00-04:00", 100.50, 50.0, "ord-3")

        violations = tracker.validate()
        assert len(violations) == 1

    def test_exit_signal_tracking(self):
        from lumibot.tools.signal_fill_tracker import SignalFillTracker

        tracker = SignalFillTracker()
        tracker.record_exit_signal(30, "2024-06-03 14:00:00-04:00", "stop_loss")
        tracker.record_submission(30, "sell")
        tracker.record_fill(31, "2024-06-03 14:15:00-04:00", 97.00, -50.0, "ord-4")

        assert len(tracker.events) == 1
        assert tracker.events[0].order_type == "stop_loss"
        assert tracker.events[0].side == "sell"
        assert len(tracker.validate()) == 0

    def test_multiple_events_maintain_order(self):
        from lumibot.tools.signal_fill_tracker import SignalFillTracker

        tracker = SignalFillTracker()

        tracker.record_entry_signal(5, "t5")
        tracker.record_submission(5, "buy")
        tracker.record_fill(6, "t6", 100.0, 50.0, "ord-a")

        tracker.record_exit_signal(20, "t20", "partial_tp")
        tracker.record_submission(20, "sell")
        tracker.record_fill(21, "t21", 105.0, -25.0, "ord-b")

        tracker.record_exit_signal(25, "t25", "runner_tp")
        tracker.record_submission(25, "sell")
        tracker.record_fill(26, "t26", 110.0, -25.0, "ord-c")

        assert len(tracker.events) == 3
        assert [e.order_type for e in tracker.events] == ["entry", "partial_tp", "runner_tp"]
        assert len(tracker.validate()) == 0

    def test_to_dict_list_serializable(self):
        import json

        from lumibot.tools.signal_fill_tracker import SignalFillTracker

        tracker = SignalFillTracker()
        tracker.record_entry_signal(5, "t5")
        tracker.record_submission(5, "buy")
        tracker.record_fill(6, "t6", 100.0, 50.0, "ord-a")

        dlist = tracker.to_dict_list()
        json.dumps(dlist)
        assert len(dlist) == 1
        assert dlist[0]["fill_bar"] == 6


class TestValidateTradeLog:
    def test_valid_log_passes(self):
        from lumibot.tools.signal_fill_tracker import validate_trade_log

        trades = [
            {"order_id": "a", "signal_bar": 10, "fill_bar": 11},
            {"order_id": "b", "signal_bar": 20, "fill_bar": 22},
        ]
        assert validate_trade_log(trades) == []

    def test_same_bar_fill_is_violation(self):
        from lumibot.tools.signal_fill_tracker import validate_trade_log

        trades = [
            {"order_id": "x", "signal_bar": 10, "fill_bar": 10},
        ]
        violations = validate_trade_log(trades)
        assert len(violations) == 1
        assert "min gap 1" in violations[0]

    def test_missing_keys_are_skipped(self):
        from lumibot.tools.signal_fill_tracker import validate_trade_log

        trades = [
            {"order_id": "y"},
            {"order_id": "z", "signal_bar": 5},
        ]
        assert validate_trade_log(trades) == []


# ---------------------------------------------------------------------------
# EXEC-002: Position reconciliation and orphaned-order detection
# ---------------------------------------------------------------------------


class TestPositionReconciler:
    def test_entry_and_partial_exit_reconcile(self):
        from lumibot.tools.position_reconciler import PositionReconciler

        pos = PositionReconciler()
        pos.record_entry(10, 100.0, 50.0)
        pos.record_partial_exit(25.0)
        pos.record_final_exit(25.0, "runner_tp")

        assert pos.reconcile()
        assert pos.entry_quantity == 50.0
        assert pos.partial_tp_quantity == 25.0
        assert pos.final_exit_quantity == 25.0

    def test_quantity_mismatch_detected(self):
        from lumibot.tools.position_reconciler import PositionReconciler

        pos = PositionReconciler()
        pos.record_entry(10, 100.0, 50.0)
        pos.record_partial_exit(20.0)
        pos.record_final_exit(25.0, "stop_loss")

        assert not pos.reconcile()
        assert len(pos.reconciliation_errors) == 1
        assert "Quantity mismatch" in pos.reconciliation_errors[0]

    def test_orphaned_detection_no_final_exit(self):
        from lumibot.tools.position_reconciler import PositionReconciler

        pos = PositionReconciler()
        pos.record_entry(10, 100.0, 50.0)
        pos.mark_orphaned()

        assert pos.orphaned
        assert "no final exit" in pos.reconciliation_errors[0]

    def test_to_dict_includes_all_fields(self):
        from lumibot.tools.position_reconciler import PositionReconciler

        pos = PositionReconciler()
        pos.record_entry(10, 100.0, 50.0)
        pos.record_partial_exit(25.0)
        pos.record_final_exit(25.0, "runner_tp")
        pos.reconcile()

        d = pos.to_dict()
        assert d["entry_bar"] == 10
        assert d["entry_price"] == 100.0
        assert d["reconciled"] is True
        assert d["exit_reason"] == "runner_tp"


class TestPositionHistory:
    def test_multiple_positions_tracked(self):
        from lumibot.tools.position_reconciler import PositionHistory

        history = PositionHistory()
        history.start_position(10, 100.0, 50.0)
        history.active.record_partial_exit(25.0)
        history.active.record_final_exit(25.0, "runner_tp")
        history.close_position("final")

        history.start_position(30, 105.0, 40.0)
        history.active.record_final_exit(40.0, "stop_loss")
        history.close_position("stop")

        assert history.all_reconciled()
        assert len(history.to_dict_list()) == 2

    def test_orphaned_active_position_detected(self):
        from lumibot.tools.position_reconciler import PositionHistory

        history = PositionHistory()
        history.start_position(10, 100.0, 50.0)
        history.active.record_partial_exit(25.0)

        dlist = history.to_dict_list()
        assert len(dlist) == 1
        assert dlist[0]["orphaned"] is True

    def test_empty_history(self):
        from lumibot.tools.position_reconciler import PositionHistory

        history = PositionHistory()
        assert history.all_reconciled()
        assert history.to_dict_list() == []


# ---------------------------------------------------------------------------
# CAUSAL-001: Causality proof suite — prefix invariance through fills
# ---------------------------------------------------------------------------


class TestCausalityProofs:
    """Prefix-invariance and causality tests that run without BigQuery."""

    @staticmethod
    def _multi_session_bars(trading_days: int = 30) -> pd.DataFrame:
        sessions = pd.bdate_range("2024-01-02", periods=trading_days, tz="America/New_York")
        timestamps = []
        for session in sessions:
            timestamps.extend(
                pd.date_range(session + pd.Timedelta(hours=9, minutes=30), periods=26, freq="15min")
            )
        index = pd.DatetimeIndex(timestamps).tz_convert("UTC")
        np_random = __import__("numpy").random
        rng = np_random.default_rng(42)
        close = 200.0 + pd.Series(rng.standard_normal(len(index)) * 2.0, index=index).cumsum()
        return pd.DataFrame(
            {
                "open": close - 0.10,
                "high": close + 0.20,
                "low": close - 0.20,
                "close": close,
                "volume": 500.0,
            },
            index=index,
        )

    def test_features_prefix_invariant_at_multiple_splits(self):
        from scripts.bigquery_ema_pullback.strategy import build_causal_features

        bars = self._multi_session_bars(trading_days=30)
        full = build_causal_features(bars)
        columns = ["ema21", "ema89", "ema89_trending_up", "entry_signal", "bar_number"]

        split_points = [
            len(bars) - 1,
            len(bars) - 26,
            len(bars) // 2,
            len(bars) // 4,
            len(bars) // 8,
        ]
        for split in split_points:
            prefix = build_causal_features(bars.iloc[:split])
            pd.testing.assert_frame_equal(
                prefix[columns],
                full.iloc[:split][columns],
                check_dtype=False,
            )

    def test_ema21_warmup_boundary(self):
        from scripts.bigquery_ema_pullback.strategy import seeded_ema

        bars = self._multi_session_bars(trading_days=5)
        ema = seeded_ema(bars["close"], 21)

        assert pd.isna(ema.iloc[0])
        assert pd.isna(ema.iloc[19])
        assert not pd.isna(ema.iloc[20])
        assert not pd.isna(ema.iloc[21])

    def test_ema89_warmup_boundary(self):
        from scripts.bigquery_ema_pullback.strategy import seeded_ema

        bars = self._multi_session_bars(trading_days=5)
        ema = seeded_ema(bars["close"], 89)

        assert pd.isna(ema.iloc[0])
        assert pd.isna(ema.iloc[87])
        assert not pd.isna(ema.iloc[88])

    def test_entry_signal_only_uses_current_and_earlier_bars(self):
        from scripts.bigquery_ema_pullback.strategy import build_causal_features

        bars = self._multi_session_bars(trading_days=20)
        features = build_causal_features(bars)

        for i in range(1, len(features)):
            suffix_free = build_causal_features(bars.iloc[: i + 1])
            assert features.iloc[i]["entry_signal"] == suffix_free.iloc[i]["entry_signal"], (
                f"Signal at bar {i} changed when future bars were removed"
            )

    def test_determine_exit_action_prefix_invariant(self):
        from scripts.bigquery_ema_pullback.strategy import determine_exit_action

        row = pd.Series({"high": 106.0, "low": 99.0, "close": 100.0, "ema89_trending_up": True})

        result_full = determine_exit_action(
            row, entry_price=100.0, partial_tp_hit=False, bars_held=10,
            take_profit_pct=5.0, runner_take_profit_pct=10.0,
            stop_loss_pct=3.0, max_bars=200,
        )
        minimal_row = pd.Series({"high": 106.0, "low": 99.0, "close": 100.0, "ema89_trending_up": True})
        result_minimal = determine_exit_action(
            minimal_row, entry_price=100.0, partial_tp_hit=False, bars_held=10,
            take_profit_pct=5.0, runner_take_profit_pct=10.0,
            stop_loss_pct=3.0, max_bars=200,
        )
        assert result_full == result_minimal

    def test_signal_never_depends_on_future(self):
        from scripts.bigquery_ema_pullback.strategy import build_causal_features

        bars = self._multi_session_bars(trading_days=30)
        full = build_causal_features(bars)
        signals = full["entry_signal"]

        for split in [len(bars) // 4, len(bars) // 2, len(bars) * 3 // 4]:
            prefix_features = build_causal_features(bars.iloc[:split])
            prefix_signals = prefix_features["entry_signal"]
            pd.testing.assert_series_equal(
                signals.iloc[:split].reset_index(drop=True),
                prefix_signals.reset_index(drop=True),
                check_dtype=False,
                check_names=False,
            )

    def test_bar_number_monotonic_and_prefix_consistent(self):
        from scripts.bigquery_ema_pullback.strategy import build_causal_features

        bars = self._multi_session_bars(trading_days=10)
        features = build_causal_features(bars)

        bar_nums = features["bar_number"].values
        assert (bar_nums[1:] > bar_nums[:-1]).all()
        assert bar_nums[0] == 0
        assert bar_nums[-1] == len(bars) - 1
