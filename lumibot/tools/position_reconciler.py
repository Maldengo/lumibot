"""Position reconciliation and orphaned-order detection.

Tracks entry quantity and verifies that partial + final exit quantities
sum to the entry quantity, within floating-point tolerance.

Strategy-agnostic — any LumiBot strategy with partial exits can use this.
"""

from dataclasses import dataclass, field


@dataclass
class PositionReconciler:
    """Tracks one position lifecycle for quantity reconciliation."""

    entry_bar: int | None = None
    entry_price: float | None = None
    entry_quantity: float = 0.0
    partial_tp_quantity: float = 0.0
    final_exit_quantity: float = 0.0
    exit_reason: str = ""
    orphaned: bool = False
    reconciliation_errors: list[str] = field(default_factory=list)

    def record_entry(self, bar: int, price: float, quantity: float) -> None:
        self.entry_bar = bar
        self.entry_price = price
        self.entry_quantity = quantity
        self.partial_tp_quantity = 0.0
        self.final_exit_quantity = 0.0
        self.exit_reason = ""
        self.orphaned = False
        self.reconciliation_errors = []

    def record_partial_exit(self, quantity: float) -> None:
        self.partial_tp_quantity += abs(quantity)

    def record_final_exit(self, quantity: float, reason: str) -> None:
        self.final_exit_quantity += abs(quantity)
        self.exit_reason = reason

    def reconcile(self, tolerance: float = 1e-8) -> bool:
        """Check that partial + final quantities equal entry quantity."""
        total_exit = self.partial_tp_quantity + self.final_exit_quantity
        if abs(total_exit - self.entry_quantity) > tolerance:
            self.reconciliation_errors.append(
                f"Quantity mismatch: entry={self.entry_quantity}, "
                f"partial_tp={self.partial_tp_quantity}, "
                f"final_exit={self.final_exit_quantity}, "
                f"total_exit={total_exit}"
            )
            return False
        return True

    def mark_orphaned(self) -> None:
        """Mark this position as having orphaned orders (no final exit)."""
        if self.final_exit_quantity == 0.0 and self.entry_quantity > 0:
            self.orphaned = True
            self.reconciliation_errors.append("Position has no final exit")

    def to_dict(self) -> dict:
        return {
            "entry_bar": self.entry_bar,
            "entry_price": self.entry_price,
            "entry_quantity": self.entry_quantity,
            "partial_tp_quantity": self.partial_tp_quantity,
            "final_exit_quantity": self.final_exit_quantity,
            "exit_reason": self.exit_reason,
            "orphaned": self.orphaned,
            "reconciled": not bool(self.reconciliation_errors),
            "errors": self.reconciliation_errors,
        }


@dataclass
class PositionHistory:
    """Tracks all position lifecycles in a single backtest run."""

    positions: list[PositionReconciler] = field(default_factory=list)
    _active: PositionReconciler | None = None

    @property
    def active(self) -> PositionReconciler | None:
        return self._active

    def start_position(self, bar: int, price: float, quantity: float) -> PositionReconciler:
        if self._active is not None:
            self._active.mark_orphaned()
            self.positions.append(self._active)
        self._active = PositionReconciler()
        self._active.record_entry(bar, price, quantity)
        return self._active

    def close_position(self, reason: str = "final") -> PositionReconciler | None:
        if self._active is None:
            return None
        self._active.reconcile()
        if self._active.final_exit_quantity == 0.0:
            self._active.mark_orphaned()
        self.positions.append(self._active)
        closed = self._active
        self._active = None
        return closed

    def all_reconciled(self) -> bool:
        return all(p.reconcile() for p in self.positions)

    def orphaned_positions(self) -> list[PositionReconciler]:
        return [p for p in self.positions if p.orphaned]

    def to_dict_list(self) -> list[dict]:
        result = [p.to_dict() for p in self.positions]
        if self._active is not None:
            self._active.mark_orphaned()
            result.append(self._active.to_dict())
        return result
