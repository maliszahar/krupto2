"""Paper limit orders (0.5.0): standing BUY/SELL instructions at a price.

A limit order is a *waiting* instruction, stored next to the wallet data
(``limit_orders.json``, like ``protective.json``): a BUY rests until a
fresh ask crosses at or below its limit price, a SELL until a fresh bid
crosses at or above its limit. Fills execute through the normal wallet
path at exactly the limit price with the MAKER fee rate (the order rested
in the book; see wallet ``liquidity=``), under the same buy lock, recovery
gate and Stage 06 risk gate as market buys. Until evaluation runs, an
order never moves money by itself; the background loop evaluates every
30 s while orders stand, and placement evaluates immediately.

Placement validates funds (cash for BUY, holdings for SELL); execution
re-validates at fill time, so spending the reserved cash meanwhile leads
to an honest REJECTED with the wallet's reason, never to a negative
balance. The Ledger remains the only source of balances.
"""
from __future__ import annotations

import json
import os
import threading
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from uuid import uuid4

BUY = "BUY"
SELL = "SELL"
PLACED = "PLACED"
FILLED = "FILLED"
CANCELLED = "CANCELLED"
REJECTED = "REJECTED"
STATUSES = frozenset({PLACED, FILLED, CANCELLED, REJECTED})


class LimitOrderError(ValueError):
    """Limit-order store is corrupt or an order is invalid."""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass(frozen=True, slots=True)
class LimitOrder:
    id: str
    symbol: str
    side: str  # BUY | SELL
    limit_price: Decimal
    amount_usdt: Decimal | None  # BUY spend, fee included
    quantity: Decimal | None  # SELL base quantity
    status: str  # PLACED | FILLED | CANCELLED | REJECTED
    created_at: str  # ISO-8601 UTC
    updated_at: str  # ISO-8601 UTC
    fill_price: Decimal | None = None
    fill_quantity: Decimal | None = None
    fill_key: str | None = None
    reason: str = ""

    def __post_init__(self) -> None:
        if self.side not in (BUY, SELL):
            raise LimitOrderError(f"Некоректна сторона лімітного ордера: {self.side!r}.")
        if self.status not in STATUSES:
            raise LimitOrderError(f"Некоректний статус лімітного ордера: {self.status!r}.")
        if not self.limit_price.is_finite() or self.limit_price <= 0:
            raise LimitOrderError("Лімітна ціна має бути додатним скінченним числом.")
        amount = self.amount_usdt if self.side == BUY else self.quantity
        other = self.quantity if self.side == BUY else self.amount_usdt
        if amount is None or other is not None:
            raise LimitOrderError(
                "Купівля задається сумою amount_usdt, продаж — кількістю quantity.")
        if not amount.is_finite() or amount <= 0:
            raise LimitOrderError("Сума/кількість лімітного ордера має бути додатною.")

    def transitioned(self, status: str, *, reason: str = "",
                     fill_price: Decimal | None = None,
                     fill_quantity: Decimal | None = None,
                     fill_key: str | None = None) -> "LimitOrder":
        """Copy with a new status and fresh updated_at (store persists it)."""
        return replace(
            self, status=status, updated_at=_now_iso(), reason=reason,
            fill_price=fill_price if fill_price is not None else self.fill_price,
            fill_quantity=fill_quantity if fill_quantity is not None else self.fill_quantity,
            fill_key=fill_key if fill_key is not None else self.fill_key,
        )

    def crossed(self, bid: Decimal, ask: Decimal) -> bool:
        """True when fresh quotes cross the limit (boundaries count)."""
        if self.side == BUY:
            return ask <= self.limit_price
        return bid >= self.limit_price


def new_limit_order(symbol: str, side: str, limit_price: Decimal, *,
                    amount_usdt: Decimal | None = None,
                    quantity: Decimal | None = None) -> LimitOrder:
    now = _now_iso()
    return LimitOrder(
        id=uuid4().hex,
        symbol=symbol,
        side=side,
        limit_price=limit_price,
        amount_usdt=amount_usdt,
        quantity=quantity,
        status=PLACED,
        created_at=now,
        updated_at=now,
    )


def limit_order_payload(order: LimitOrder) -> dict:
    def fmt(value: Decimal | None) -> str | None:
        return format(value, "f") if value is not None else None

    return {
        "id": order.id,
        "symbol": order.symbol,
        "side": order.side,
        "limit_price": format(order.limit_price, "f"),
        "amount_usdt": fmt(order.amount_usdt),
        "quantity": fmt(order.quantity),
        "status": order.status,
        "created_at": order.created_at,
        "updated_at": order.updated_at,
        "fill_price": fmt(order.fill_price),
        "fill_quantity": fmt(order.fill_quantity),
        "fill_key": order.fill_key,
        "reason": order.reason,
        "mode": "PAPER_ONLY",
    }


class LimitOrderStore:
    """Persisted limit orders (all statuses kept for audit), JSON file."""

    def __init__(self, path: str | Path) -> None:
        self._path = Path(path).expanduser()
        self._lock = threading.RLock()

    def _load_unlocked(self) -> dict[str, LimitOrder]:
        if not self._path.exists():
            return {}
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
            orders: dict[str, LimitOrder] = {}
            for item in raw["orders"]:
                def dec(name: str) -> Decimal | None:
                    value = item.get(name)
                    return Decimal(str(value)) if value is not None else None

                order = LimitOrder(
                    id=str(item["id"]),
                    symbol=str(item["symbol"]),
                    side=str(item["side"]),
                    limit_price=Decimal(str(item["limit_price"])),
                    amount_usdt=dec("amount_usdt"),
                    quantity=dec("quantity"),
                    status=str(item["status"]),
                    created_at=str(item["created_at"]),
                    updated_at=str(item["updated_at"]),
                    fill_price=dec("fill_price"),
                    fill_quantity=dec("fill_quantity"),
                    fill_key=item.get("fill_key"),
                    reason=str(item.get("reason") or ""),
                )
                orders[order.id] = order
            return orders
        except LimitOrderError:
            raise
        except (KeyError, TypeError, ValueError, InvalidOperation, OSError) as exc:
            raise LimitOrderError(
                "Файл лімітних ордерів (limit_orders.json) пошкоджено або має невідомий "
                "формат; ордери не скинуто мовчки. Виправте або видаліть "
                "limit_orders.json вручну."
            ) from exc

    def _save_unlocked(self, orders: dict[str, LimitOrder]) -> None:
        payload = {
            "v": 1,
            "orders": [
                {
                    "id": order.id,
                    "symbol": order.symbol,
                    "side": order.side,
                    "limit_price": format(order.limit_price, "f"),
                    "amount_usdt": format(order.amount_usdt, "f") if order.amount_usdt is not None else None,
                    "quantity": format(order.quantity, "f") if order.quantity is not None else None,
                    "status": order.status,
                    "created_at": order.created_at,
                    "updated_at": order.updated_at,
                    "fill_price": format(order.fill_price, "f") if order.fill_price is not None else None,
                    "fill_quantity": format(order.fill_quantity, "f") if order.fill_quantity is not None else None,
                    "fill_key": order.fill_key,
                    "reason": order.reason,
                }
                for order in sorted(orders.values(), key=lambda item: item.created_at)
            ],
        }
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self._path.with_suffix(".json.tmp")
        tmp_path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
        os.replace(tmp_path, self._path)

    def create(self, order: LimitOrder) -> LimitOrder:
        with self._lock:
            orders = self._load_unlocked()
            if order.id in orders:
                raise LimitOrderError(f"Лімітний ордер {order.id} уже існує.")
            orders[order.id] = order
            self._save_unlocked(orders)
            return replace(order)

    def save(self, order: LimitOrder) -> LimitOrder:
        """Persist an updated order (status transition made by the caller)."""
        with self._lock:
            orders = self._load_unlocked()
            if order.id not in orders:
                raise LimitOrderError(f"Лімітний ордер {order.id} не знайдено у файлі.")
            orders[order.id] = order
            self._save_unlocked(orders)
            return replace(order)

    def get(self, order_id: str) -> LimitOrder | None:
        with self._lock:
            return self._load_unlocked().get(order_id)

    def list_orders(self) -> tuple[LimitOrder, ...]:
        with self._lock:
            orders = self._load_unlocked()
            return tuple(sorted(orders.values(), key=lambda item: item.created_at))
