"""Formal order state machine (EXEC-001, 0.2.19).

Paper trade execution used to be implicit: a buy either happened or
raised, with no first-class lifecycle. This module formalizes it:

    RECEIVED ──► RISK_CHECKED ──► FILLED
       │              │  └──────► PARTIALLY_FILLED ──► FILLED / CANCELLED
       │              └───────────► REJECTED
       └─────────────────────────► FILLED (sells: never risk-gated)
       └──────► REJECTED / CANCELLED

Rules enforced here (not by convention):
- transitions only along ALLOWED_TRANSITIONS; anything else raises
  InvalidTransitionError — impossible jumps (FILLED -> REJECTED,
  RECEIVED -> PARTIALLY_FILLED, any move out of a terminal state)
  cannot be recorded even by buggy callers;
- FILLED / REJECTED / CANCELLED are terminal;
- PARTIALLY_FILLED is a real state (filled remainder may still fill
  or be cancelled) — its production filling behavior lands in
  EXEC-002; EXEC-001 formalizes the state so it cannot be faked later.

Protective (SL/TP) orders have their own small lifecycle, also
enforced here: PLACED -> TRIGGERED / CANCELLED / DROPPED (all
terminal). A fresh upsert for a symbol starts a NEW incarnation at
PLACED (tracked per symbol in main.py).

Every transition is appended to the order history with a timestamp
and a reason, so /api/wallet/orders can show exactly how each order
lived — including WHY it was rejected (gate codes like
[RECONCILIATION_REQUIRED] or [RISK_GATE] are preserved verbatim).
"""
from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum

EXECUTION_VERSION = "execution-v1"


class OrderState(str, Enum):
    RECEIVED = "RECEIVED"
    RISK_CHECKED = "RISK_CHECKED"
    PARTIALLY_FILLED = "PARTIALLY_FILLED"
    FILLED = "FILLED"
    REJECTED = "REJECTED"
    CANCELLED = "CANCELLED"


ORDER_TERMINAL_STATES = frozenset({
    OrderState.FILLED, OrderState.REJECTED, OrderState.CANCELLED,
})

ALLOWED_TRANSITIONS: dict[OrderState, frozenset[OrderState]] = {
    OrderState.RECEIVED: frozenset({
        OrderState.RISK_CHECKED, OrderState.FILLED,
        OrderState.REJECTED, OrderState.CANCELLED,
    }),
    OrderState.RISK_CHECKED: frozenset({
        OrderState.FILLED, OrderState.PARTIALLY_FILLED,
        OrderState.REJECTED, OrderState.CANCELLED,
    }),
    OrderState.PARTIALLY_FILLED: frozenset({
        OrderState.FILLED, OrderState.CANCELLED, OrderState.REJECTED,
    }),
    OrderState.FILLED: frozenset(),
    OrderState.REJECTED: frozenset(),
    OrderState.CANCELLED: frozenset(),
}


class ProtectiveState(str, Enum):
    PLACED = "PLACED"
    TRIGGERED = "TRIGGERED"
    CANCELLED = "CANCELLED"
    DROPPED = "DROPPED"


PROTECTIVE_TERMINAL_STATES = frozenset({
    ProtectiveState.TRIGGERED, ProtectiveState.CANCELLED, ProtectiveState.DROPPED,
})

PROTECTIVE_TRANSITIONS: dict[ProtectiveState, frozenset[ProtectiveState]] = {
    ProtectiveState.PLACED: frozenset({
        ProtectiveState.TRIGGERED, ProtectiveState.CANCELLED, ProtectiveState.DROPPED,
    }),
    ProtectiveState.TRIGGERED: frozenset(),
    ProtectiveState.CANCELLED: frozenset(),
    ProtectiveState.DROPPED: frozenset(),
}


class InvalidTransitionError(ValueError):
    """A state transition the formal machine forbids was attempted."""


def validate_transition(allowed: dict, current, new) -> None:
    """Raise InvalidTransitionError unless current -> new is allowed."""
    targets = allowed.get(current, frozenset())
    if new not in targets:
        raise InvalidTransitionError(
            f"Неможливий перехід стану: {current} -> {new}. "
            f"Дозволені переходи з {current}: "
            + (", ".join(sorted(str(s) for s in targets)) or "немає (термінальний стан)")
            + ".")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class Order:
    """One execution attempt with an enforced, recorded lifecycle."""

    def __init__(self, *, key: str, symbol: str, side: str,
                 amount: str | None = None) -> None:
        self.key = key
        self.symbol = symbol
        self.side = side
        self.amount = amount
        self.state = OrderState.RECEIVED
        self.history: list[dict[str, str]] = [
            {"state": OrderState.RECEIVED.value, "at": _now_iso(), "reason": ""}]
        self.reject_reason: str | None = None

    @property
    def is_terminal(self) -> bool:
        return self.state in ORDER_TERMINAL_STATES

    def transition(self, new_state: OrderState, reason: str = "") -> None:
        validate_transition(ALLOWED_TRANSITIONS, self.state, new_state)
        self.state = new_state
        if new_state is OrderState.REJECTED and reason:
            self.reject_reason = reason[:500]
        self.history.append(
            {"state": new_state.value, "at": _now_iso(), "reason": reason[:500]})

    def to_payload(self) -> dict:
        return {
            "key": self.key,
            "symbol": self.symbol,
            "side": self.side,
            "amount": self.amount,
            "state": self.state.value,
            "terminal": self.is_terminal,
            "reject_reason": self.reject_reason,
            "history": list(self.history),
        }
