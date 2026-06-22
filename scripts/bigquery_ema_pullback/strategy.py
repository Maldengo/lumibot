"""Causal 15-minute EMA-pullback features and partial-TP LumiBot strategy."""

import math

import numpy as np
import pandas as pd

from lumibot.entities import Asset, Order
from lumibot.strategies.strategy import Strategy
from lumibot.tools.position_reconciler import PositionHistory
from lumibot.tools.signal_fill_tracker import SignalFillTracker

EMA_SHORT = 21
EMA_LONG = 89
PULLBACK_TOLERANCE = 0.005


def timestamp_bars_at_completion(bars: pd.DataFrame, bar_minutes: int = 15) -> pd.DataFrame:
    """Move bar-start timestamps to the instant when that bar is complete."""
    completed = bars.copy()
    completed.index = completed.index + pd.Timedelta(minutes=bar_minutes)
    return completed


def seeded_ema(values: pd.Series, period: int) -> pd.Series:
    """Return an EMA with the same SMA seed used by the source strategy."""
    result = np.full(len(values), np.nan, dtype=float)
    raw = values.to_numpy(dtype=float)
    if len(raw) < period:
        return pd.Series(result, index=values.index, dtype=float)

    result[period - 1] = raw[:period].mean()
    alpha = 2.0 / (period + 1)
    for index in range(period, len(raw)):
        result[index] = raw[index] * alpha + result[index - 1] * (1.0 - alpha)
    return pd.Series(result, index=values.index, dtype=float)


def build_causal_features(bars: pd.DataFrame) -> pd.DataFrame:
    """Build 15-minute EMA features using only the current and earlier bars.

    A long entry requires bullish EMA alignment, an upward-moving EMA89, price
    above EMA89, and the completed bar's low to touch the EMA21 tolerance band.
    There are intentionally no daily-resampled inputs.
    """
    required = {"open", "high", "low", "close", "volume"}
    missing = required.difference(bars.columns)
    if missing:
        raise ValueError(f"Missing OHLCV columns: {sorted(missing)}")
    if not isinstance(bars.index, pd.DatetimeIndex):
        raise ValueError("bars must have a DatetimeIndex")
    if bars.index.tz is None:
        raise ValueError("bars index must be timezone-aware")
    if bars.index.has_duplicates:
        raise ValueError("bars index contains duplicate timestamps")

    features = bars.sort_index().copy()
    features["ema21"] = seeded_ema(features["close"], EMA_SHORT)
    features["ema89"] = seeded_ema(features["close"], EMA_LONG)
    features["ema89_trending_up"] = features["ema89"] > features["ema89"].shift(1)
    features["entry_signal"] = (
        features["ema89_trending_up"]
        & (features["ema21"] > features["ema89"])
        & (features["close"] > features["ema89"])
        & (features["low"] <= features["ema21"] * (1.0 + PULLBACK_TOLERANCE))
    )
    features["bar_number"] = np.arange(len(features), dtype=int)
    return features


def determine_exit_action(
    row: pd.Series,
    *,
    entry_price: float,
    partial_tp_hit: bool,
    bars_held: int,
    take_profit_pct: float,
    runner_take_profit_pct: float,
    stop_loss_pct: float,
    max_bars: int,
) -> tuple[str, float] | None:
    """Return the completed-bar exit action, with risk exits taking priority."""
    stop_price = entry_price * (1.0 - stop_loss_pct / 100.0)
    tp1_price = entry_price * (1.0 + take_profit_pct / 100.0)
    tp2_price = entry_price * (1.0 + runner_take_profit_pct / 100.0)
    high = float(row["high"])
    if float(row["low"]) <= stop_price:
        return "stop_loss", stop_price
    if not partial_tp_hit and (high >= tp1_price or math.isclose(high, tp1_price)):
        return "partial_tp", tp1_price
    if partial_tp_hit and (high >= tp2_price or math.isclose(high, tp2_price)):
        return "runner_tp", tp2_price
    if not bool(row["ema89_trending_up"]):
        return "trend_end", float(row["close"])
    if bars_held >= max_bars:
        return "max_hold", float(row["close"])
    return None


class EmaPullbackPartialTpStrategy(Strategy):
    """Long-only 15-minute EMA pullback with fixed TP1 and TP2 exits."""

    parameters = {
        "ticker": "QQQ",
        "features": None,
        "market_timezone": "America/New_York",
        "take_profit_pct": 5.0,
        "runner_take_profit_pct": 10.0,
        "partial_take_profit_fraction": 0.5,
        "stop_loss_pct": 3.0,
        "max_bars": 200,
        "cooldown_bars": 5,
        "allocation": 0.95,
    }

    def initialize(self):
        self.sleeptime = "15M"
        self.asset = Asset(self.parameters["ticker"], asset_type=Asset.AssetType.STOCK)
        self.vars.features = self.parameters["features"]
        self.vars.market_timezone = self.parameters["market_timezone"]
        self.vars.entry_bar = None
        self.vars.entry_price = None
        self.vars.last_exit_bar = -int(self.parameters["cooldown_bars"])
        self.vars.entry_pending = False
        self.vars.partial_exit_pending = False
        self.vars.exit_pending = False
        self.vars.partial_tp_hit = False
        self.vars.signal_fill_tracker = SignalFillTracker()
        self.vars.position_history = PositionHistory()

    def _current_row(self) -> pd.Series | None:
        current = pd.Timestamp(self.get_datetime())
        if current.tzinfo is not None:
            current = current.tz_convert(self.vars.market_timezone).tz_localize(None)
        features = self.vars.features
        if current not in features.index:
            return None
        return features.loc[current]

    def _has_active_orders(self) -> bool:
        return any(order.is_active() for order in self.get_orders())

    def _add_chart_data(self, row: pd.Series):
        current = self.get_datetime()
        self.add_ohlc(
            self.asset.symbol,
            open=float(row["open"]),
            high=float(row["high"]),
            low=float(row["low"]),
            close=float(row["close"]),
            dt=current,
            asset=self.asset,
        )
        if pd.notna(row["ema21"]):
            self.add_line("EMA21", float(row["ema21"]), color="royalblue", width=2, dt=current, asset=self.asset)
        if pd.notna(row["ema89"]):
            self.add_line("EMA89", float(row["ema89"]), color="darkorange", width=2, dt=current, asset=self.asset)

    def _submit_full_exit(self, row: pd.Series, reason: str, marker_value: float):
        if self.vars.exit_pending:
            return
        self.vars.exit_pending = True
        self.add_marker(
            reason,
            float(marker_value),
            color="red",
            symbol="triangle-down",
            size=10,
            detail_text=reason,
            asset=self.asset,
        )
        signal_time = str(self.get_datetime())
        self.vars.signal_fill_tracker.record_exit_signal(
            int(row["bar_number"]), signal_time, reason.lower().replace(" ", "_")
        )
        self.vars.signal_fill_tracker.record_submission(int(row["bar_number"]), "sell")
        self.sell_all(cancel_open_orders=True)

    def _manage_position(self, row: pd.Series, bar_number: int):
        if self.vars.entry_price is None or self.vars.partial_exit_pending or self.vars.exit_pending:
            return

        bars_held = 0 if self.vars.entry_bar is None else bar_number - self.vars.entry_bar
        action = determine_exit_action(
            row,
            entry_price=float(self.vars.entry_price),
            partial_tp_hit=bool(self.vars.partial_tp_hit),
            bars_held=bars_held,
            take_profit_pct=float(self.parameters["take_profit_pct"]),
            runner_take_profit_pct=float(self.parameters["runner_take_profit_pct"]),
            stop_loss_pct=float(self.parameters["stop_loss_pct"]),
            max_bars=int(self.parameters["max_bars"]),
        )
        if action is None:
            return
        action_name, trigger_price = action

        if action_name == "partial_tp":
            self.vars.partial_tp_hit = True
            self.vars.partial_exit_pending = True
            self.add_marker(
                "TP1 half",
                trigger_price,
                color="green",
                symbol="star",
                size=11,
                detail_text=f"Close {float(self.parameters['partial_take_profit_fraction']):.0%} at TP1",
                asset=self.asset,
            )
            signal_time = str(self.get_datetime())
            self.vars.signal_fill_tracker.record_exit_signal(bar_number, signal_time, "partial_tp")
            self.vars.signal_fill_tracker.record_submission(bar_number, "sell")
            order = self.close_position(self.asset, fraction=float(self.parameters["partial_take_profit_fraction"]))
            if order is None:
                self.vars.partial_exit_pending = False
                self.vars.partial_tp_hit = False
            return

        labels = {
            "stop_loss": "Stop loss",
            "runner_tp": "TP2 runner",
            "trend_end": "EMA89 trend ended",
            "max_hold": "Maximum hold",
        }
        self._submit_full_exit(row, labels[action_name], trigger_price)

    def on_trading_iteration(self):
        row = self._current_row()
        if row is None:
            return

        self._add_chart_data(row)
        bar_number = int(row["bar_number"])
        position = self.get_position(self.asset)
        if position is not None and float(position.quantity) != 0.0:
            self._manage_position(row, bar_number)
            return

        if self.vars.exit_pending:
            self.vars.exit_pending = False
            self.vars.last_exit_bar = bar_number
        if self.vars.entry_pending or self._has_active_orders():
            return
        if bar_number - self.vars.last_exit_bar < int(self.parameters["cooldown_bars"]):
            return
        if not bool(row["entry_signal"]):
            return

        reference_price = float(row["close"])
        quantity = math.floor(float(self.cash) * float(self.parameters["allocation"]) / reference_price)
        if quantity < 1:
            return

        self.add_marker(
            "Entry signal",
            reference_price,
            color="green",
            symbol="triangle-up",
            size=10,
            detail_text="EMA21 pullback while EMA21 > EMA89 and EMA89 is rising",
            asset=self.asset,
        )
        order = self.create_order(self.asset, quantity, Order.OrderSide.BUY, order_type=Order.OrderType.MARKET)
        self.vars.entry_pending = True
        signal_time = str(self.get_datetime())
        self.vars.signal_fill_tracker.record_entry_signal(bar_number, signal_time)
        self.vars.signal_fill_tracker.record_submission(bar_number, "buy")
        self.submit_order(order)

    def on_filled_order(self, position, order, price, quantity, multiplier):
        row = self._current_row()
        current_bar = int(row["bar_number"]) if row is not None else None
        if order.is_buy_order():
            self.vars.entry_pending = False
            self.vars.entry_bar = current_bar
            self.vars.entry_price = float(price)
            self.vars.partial_tp_hit = False
            self.vars.partial_exit_pending = False
            self.vars.exit_pending = False
            self.add_marker(
                "Buy fill",
                float(price),
                color="green",
                symbol="arrow-up",
                size=9,
                detail_text="Entry filled",
                asset=self.asset,
            )
            fill_bar = current_bar if current_bar is not None else -1
            self.vars.signal_fill_tracker.record_fill(
                fill_bar, str(self.get_datetime()), float(price), float(quantity), order.identifier
            )
            self.vars.position_history.start_position(
                bar=fill_bar, price=float(price), quantity=float(quantity)
            )
            return

        if order.is_sell_order():
            self.vars.partial_exit_pending = False
            remaining_quantity = float(getattr(position, "quantity", 0) or 0)
            self.add_marker(
                "Sell fill",
                float(price),
                color="red",
                symbol="arrow-down",
                size=9,
                detail_text="Exit filled",
                asset=self.asset,
            )
            fill_bar = current_bar if current_bar is not None else -1
            self.vars.signal_fill_tracker.record_fill(
                fill_bar, str(self.get_datetime()), float(price), float(quantity), order.identifier
            )
            active = self.vars.position_history.active
            if active is not None:
                if remaining_quantity == 0.0:
                    active.record_final_exit(float(quantity), "final")
                    self.vars.position_history.close_position("final")
                else:
                    active.record_partial_exit(float(quantity))
            if remaining_quantity == 0.0:
                self.vars.entry_bar = None
                self.vars.entry_price = None
                self.vars.partial_tp_hit = False
                self.vars.exit_pending = False
                if current_bar is not None:
                    self.vars.last_exit_bar = current_bar

    def on_canceled_order(self, order):
        if order.is_buy_order():
            self.vars.entry_pending = False
        elif order.is_sell_order():
            self.vars.partial_exit_pending = False
            self.vars.exit_pending = False


# Backward-compatible import for any local command that used the kickoff name.
AggressiveEmaPullbackStrategy = EmaPullbackPartialTpStrategy
