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
- PARTIALLY_FILLED is a real state (filled part is kept, remainder
  cancelled safely): buys reach it after RISK_CHECKED, sells directly
  from RECEIVED (they never pass a risk stage to discover it at).
  EXEC-002 (0.2.20) produces it by walking the visible order book.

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
from decimal import Decimal, InvalidOperation, localcontext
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
        OrderState.RISK_CHECKED, OrderState.PARTIALLY_FILLED,
        OrderState.FILLED, OrderState.REJECTED, OrderState.CANCELLED,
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
        # EXEC-002 (0.2.20): факти виконання за книгою (заповнює main.py).
        self.execution_mode: str | None = None
        self.filled_quantity: str | None = None
        self.filled_notional: str | None = None
        self.impact_bps: str | None = None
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
            "execution_mode": self.execution_mode,
            "filled_quantity": self.filled_quantity,
            "filled_notional": self.filled_notional,
            "impact_bps": self.impact_bps,
            "history": list(self.history),
        }


# --- EXEC-002 (0.2.20): виконання проходом по книзі (queue / impact) ---

def parse_depth_levels(raw) -> list[tuple[Decimal, Decimal]]:
    """Parse Binance depth rows [[price, qty], ...] tolerantly.

    Bad rows (non-numeric, non-positive) are skipped, never guessed;
    order is preserved (caller passes best-first Binance order).
    """
    levels: list[tuple[Decimal, Decimal]] = []
    if not isinstance(raw, list):
        return levels
    for row in raw:
        if not isinstance(row, (list, tuple)) or len(row) != 2:
            continue
        try:
            price = Decimal(str(row[0]))
            qty = Decimal(str(row[1]))
        except InvalidOperation:
            continue
        if not price.is_finite() or not qty.is_finite() or price <= 0 or qty <= 0:
            continue
        levels.append((price, qty))
    return levels


def plan_book_walk(levels: list[tuple[Decimal, Decimal]], *,
                   want_notional: Decimal | None = None,
                   want_quantity: Decimal | None = None) -> dict:
    """Deterministic queue walk over visible book levels.

    Levels are consumed best-first (price-time priority simulation):
    each level contributes its full visible quantity before the next
    worse price is touched — that walk IS the market impact here
    (average price degrades level by level). If the book runs out
    first, the remainder is unfilled (``fully_filled=False``) and the
    caller cancels it safely (PARTIALLY_FILLED -> CANCELLED).

    Exactly one of want_notional (buy budget, base notional excl. fee)
    or want_quantity (sell quantity) must be given.
    """
    if (want_notional is None) == (want_quantity is None):
        raise ValueError("plan_book_walk: рівно один із want_notional/want_quantity.")
    filled_qty = Decimal("0")
    filled_notional = Decimal("0")
    levels_used = 0
    with localcontext() as context:
        context.prec = 50
        for price, qty in levels:
            if want_notional is not None:
                remaining_notional = want_notional - filled_notional
                if remaining_notional <= 0:
                    break
                take_notional = min(remaining_notional, price * qty)
                take_qty = take_notional / price
            else:
                remaining_qty = want_quantity - filled_qty
                if remaining_qty <= 0:
                    break
                take_qty = min(remaining_qty, qty)
                take_notional = take_qty * price
            if take_qty <= 0:
                continue
            filled_qty += take_qty
            filled_notional += take_notional
            levels_used += 1
        if want_notional is not None:
            fully_filled = filled_notional >= want_notional
        else:
            fully_filled = filled_qty >= want_quantity
        avg_price = filled_notional / filled_qty if filled_qty > 0 else None
    return {
        "filled_quantity": filled_qty,
        "filled_notional": filled_notional,
        "avg_price": avg_price,
        "levels_used": levels_used,
        "fully_filled": fully_filled,
    }
