"""Protective stop-loss / take-profit orders for paper positions (Stage 06, step 2).

Storage is a small JSON file next to the wallet data dir (like risk.json);
the Ledger remains the only source of balances. An order is a *standing
instruction* for one open Spot position: when a fresh Binance bid crosses
the stop-loss (bid <= SL) or take-profit (bid >= TP), the API layer sells
the whole remaining position at that fresh bid through the normal wallet
path (fee engine, ledger postings, snapshots). Until evaluation runs, an
order never moves money by itself.

Trigger prices are validated against a fresh reference bid at placement
time (SL below the market, TP above it, for long paper positions). The
per-trade risk of a stop is `quantity * (average_cost - stop_loss)` and is
checked against the Stage 06 risk-per-trade limit by the API layer.
"""
from __future__ import annotations

import json
import os
import threading
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

STOP_LOSS = "STOP_LOSS"
TAKE_PROFIT = "TAKE_PROFIT"


class ProtectiveError(ValueError):
    """Protective-order store is corrupt or a level is invalid."""


@dataclass(frozen=True, slots=True)
class ProtectiveOrder:
    symbol: str
    stop_loss_price: Decimal | None
    take_profit_price: Decimal | None
    reference_price: Decimal  # fresh bid (or buy price) when the order was set
    created_at: str  # ISO-8601 UTC

    def __post_init__(self) -> None:
        if self.stop_loss_price is None and self.take_profit_price is None:
            raise ProtectiveError("Захисний ордер має містити щонайменше стоп-лос або тейк-профіт.")
        for label, value in (("Стоп-лос", self.stop_loss_price), ("Тейк-профіт", self.take_profit_price),
                             ("Опорна ціна", self.reference_price)):
            if value is not None and (not value.is_finite() or value <= 0):
                raise ProtectiveError(f"{label} має бути додатним скінченним Decimal.")

    def trigger_for(self, fresh_bid: Decimal) -> str | None:
        """Return STOP_LOSS/TAKE_PROFIT when a fresh bid crosses a level.

        Boundaries trigger: bid exactly at the stop (or at the target)
        counts as triggered. Stop-loss wins if data is inconsistent.
        """
        if self.stop_loss_price is not None and fresh_bid <= self.stop_loss_price:
            return STOP_LOSS
        if self.take_profit_price is not None and fresh_bid >= self.take_profit_price:
            return TAKE_PROFIT
        return None


def position_risk_usdt(quantity: Decimal, average_cost: Decimal, stop_loss_price: Decimal) -> Decimal:
    """Loss in USDT if the stop triggers: quantity x (average cost - stop)."""
    return quantity * (average_cost - stop_loss_price)


class ProtectiveStore:
    """One active protective order per symbol, persisted as JSON."""

    def __init__(self, path: str | Path) -> None:
        self._path = Path(path).expanduser()
        self._lock = threading.RLock()

    def _load_unlocked(self) -> dict[str, ProtectiveOrder]:
        if not self._path.exists():
            return {}
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
            orders: dict[str, ProtectiveOrder] = {}
            for item in raw["orders"]:
                stop = item.get("stop_loss_price")
                take = item.get("take_profit_price")
                order = ProtectiveOrder(
                    symbol=str(item["symbol"]),
                    stop_loss_price=Decimal(str(stop)) if stop is not None else None,
                    take_profit_price=Decimal(str(take)) if take is not None else None,
                    reference_price=Decimal(str(item["reference_price"])),
                    created_at=str(item["created_at"]),
                )
                orders[order.symbol] = order
            return orders
        except ProtectiveError:
            raise
        except (KeyError, TypeError, ValueError, InvalidOperation, OSError) as exc:
            raise ProtectiveError(
                "Файл захисних ордерів (protective.json) пошкоджено або має невідомий формат; "
                "ордери не скинуто мовчки. Виправте або видаліть protective.json вручну."
            ) from exc

    def _save_unlocked(self, orders: dict[str, ProtectiveOrder]) -> None:
        payload = {
            "v": 1,
            "orders": [
                {
                    "symbol": order.symbol,
                    "stop_loss_price": format(order.stop_loss_price, "f") if order.stop_loss_price is not None else None,
                    "take_profit_price": format(order.take_profit_price, "f") if order.take_profit_price is not None else None,
                    "reference_price": format(order.reference_price, "f"),
                    "created_at": order.created_at,
                }
                for order in sorted(orders.values(), key=lambda item: item.symbol)
            ],
        }
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self._path.with_suffix(".json.tmp")
        tmp_path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
        os.replace(tmp_path, self._path)

    def list_orders(self) -> tuple[ProtectiveOrder, ...]:
        with self._lock:
            orders = self._load_unlocked()
            return tuple(orders[symbol] for symbol in sorted(orders))

    def get(self, symbol: str) -> ProtectiveOrder | None:
        with self._lock:
            return self._load_unlocked().get(symbol)

    def upsert(self, order: ProtectiveOrder) -> ProtectiveOrder:
        """Set/replace the protective order for a symbol (idempotent by symbol)."""
        with self._lock:
            orders = self._load_unlocked()
            orders[order.symbol] = order
            self._save_unlocked(orders)
            return replace(order)

    def remove(self, symbol: str) -> bool:
        with self._lock:
            orders = self._load_unlocked()
            if symbol not in orders:
                return False
            del orders[symbol]
            self._save_unlocked(orders)
            return True


def new_order(symbol: str, stop_loss_price: Decimal | None, take_profit_price: Decimal | None,
              reference_price: Decimal) -> ProtectiveOrder:
    return ProtectiveOrder(
        symbol=symbol,
        stop_loss_price=stop_loss_price,
        take_profit_price=take_profit_price,
        reference_price=reference_price,
        created_at=datetime.now(timezone.utc).isoformat(),
    )
