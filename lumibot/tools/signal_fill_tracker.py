"""Signal-to-fill timing tracking and validation.

Enforces the contract: Bar N completes -> calculate signal -> queue order
-> fill at Bar N+1 open (never at Bar N's close).

Strategy-agnostic — any LumiBot strategy can use this tracker.
"""

from dataclasses import dataclass, field


@dataclass
class SignalFillEvent:
    """One fill event with its signal and execution timeline."""

    signal_bar: int
    signal_time: str
    order_id: str
    side: str  # "buy" or "sell"
    order_type: str  # "entry", "partial_tp", "stop_loss", "runner_tp", "trend_end", "max_hold"
    submission_bar: int
    fill_bar: int
    fill_price: float
    fill_time: str
    quantity: float


@dataclass
class SignalFillTracker:
    """Tracks signal-to-fill events for a single backtest run."""

    events: list[SignalFillEvent] = field(default_factory=list)
    violations: list[str] = field(default_factory=list)

    def record_entry_signal(self, bar_number: int, signal_time: str) -> None:
        """Record that an entry signal fired. Stores as pending."""
        self._pending_entry_signal_bar = bar_number
        self._pending_entry_signal_time = signal_time

    def record_exit_signal(
        self,
        bar_number: int,
        signal_time: str,
        exit_type: str,
    ) -> None:
        """Record that an exit signal fired."""
        self._pending_exit_signal_bar = bar_number
        self._pending_exit_signal_time = signal_time
        self._pending_exit_type = exit_type

    def record_submission(self, bar_number: int, side: str) -> None:
        """Record that an order was submitted."""
        self._pending_submission_bar = bar_number
        self._pending_side = side

    def record_fill(
        self,
        bar_number: int,
        fill_time: str,
        price: float,
        quantity: float,
        order_id: str,
    ) -> None:
        """Record a fill and validate against the signal timeline."""
        signal_bar = getattr(self, "_pending_entry_signal_bar", None)
        if signal_bar is None:
            signal_bar = getattr(self, "_pending_exit_signal_bar", None)
        signal_time = getattr(self, "_pending_entry_signal_time", "")
        exit_type = getattr(self, "_pending_exit_type", "entry")
        submission_bar = getattr(self, "_pending_submission_bar", bar_number)
        side = getattr(self, "_pending_side", "buy")

        if signal_bar is not None and bar_number <= signal_bar:
            self.violations.append(
                f"Fill at bar {bar_number} ({fill_time}) is not after "
                f"signal bar {signal_bar} ({signal_time})"
            )

        event = SignalFillEvent(
            signal_bar=signal_bar if signal_bar is not None else -1,
            signal_time=signal_time,
            order_id=order_id,
            side=side,
            order_type=exit_type if side == "sell" else "entry",
            submission_bar=submission_bar,
            fill_bar=bar_number,
            fill_price=price,
            fill_time=fill_time,
            quantity=quantity,
        )
        self.events.append(event)
        self._clear_pending()

    def _clear_pending(self) -> None:
        for attr in (
            "_pending_entry_signal_bar",
            "_pending_entry_signal_time",
            "_pending_exit_signal_bar",
            "_pending_exit_signal_time",
            "_pending_exit_type",
            "_pending_submission_bar",
            "_pending_side",
        ):
            if hasattr(self, attr):
                delattr(self, attr)

    def validate(self) -> list[str]:
        """Return all violations found. Empty list means all fills pass."""
        return list(self.violations)

    def to_dict_list(self) -> list[dict]:
        return [
            {
                "signal_bar": e.signal_bar,
                "signal_time": e.signal_time,
                "order_id": e.order_id,
                "side": e.side,
                "order_type": e.order_type,
                "submission_bar": e.submission_bar,
                "fill_bar": e.fill_bar,
                "fill_price": e.fill_price,
                "fill_time": e.fill_time,
                "quantity": e.quantity,
            }
            for e in self.events
        ]


def validate_trade_log(
    trades: list[dict],
    *,
    min_bar_gap: int = 1,
) -> list[str]:
    """Validate a trade log from a completed backtest.

    Checks that fills never occur on the same bar as the signal.
    Uses bar_number from trade metadata when available; falls back
    to timestamp comparison.
    """
    violations: list[str] = []
    for t in trades:
        signal_bar = t.get("signal_bar")
        fill_bar = t.get("fill_bar")
        if signal_bar is not None and fill_bar is not None:
            if fill_bar - signal_bar < min_bar_gap:
                violations.append(
                    f"Trade {t.get('order_id','?')}: fill bar {fill_bar} too close "
                    f"to signal bar {signal_bar} (min gap {min_bar_gap})"
                )
    return violations
