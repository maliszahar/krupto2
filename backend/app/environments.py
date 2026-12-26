"""Wallet environment isolation (WALLET-002, 0.2.18).

Four money scopes live in this paper-only app — Spot, Futures, the
BNB fee reserve and experiment sandboxes. They must never contaminate
each other: an experiment (or a futures simulation, or a BNB reserve
top-up) must not be able to move the main Spot paper balance, and
vice versa. This module is the registry of those scopes:

- each scope owns a SEPARATE ledger file (``assert_isolated`` proves
  the resolved paths are all distinct);
- Spot is the only tradable scope today (existing wallet path);
- Futures is an isolated sim ledger only — FUTURES-001 stays
  DEFERRED, no trade endpoints are wired to it;
- Experiments get their own sandbox ledger, likewise trade-free via
  API for now, so experiments cannot pollute the manual paper wallet;
- the BNB reserve is a raw Ledger balance in asset ``BNB`` (its own
  file, its own opening entry) — spot fees are still charged in USDT
  exactly as before; no silent USDT<->BNB conversion is invented.

Initialization of a non-Spot scope writes ONLY that scope's ledger;
the test suite proves the Spot balance is untouched by it.
"""
from __future__ import annotations

import threading
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from .ledger import AccountType, Ledger, Posting

ENVIRONMENTS_VERSION = "environments-v1"

# name -> spec. ``driver`` selects the backing store implementation.
ENVIRONMENT_SPECS: dict[str, dict[str, Any]] = {
    "spot": {
        "label_uk": "Spot (основний paper-гаманець)",
        "ledger_file": "paper-ledger.sqlite3",
        "unit": "USDT",
        "tradable": True,
        "driver": "spot_wallet",
        "note_uk": "Єдиний торговий контур: ручні угоди та paper-цикл ідуть сюди.",
    },
    "futures": {
        "label_uk": "Futures (симулятор)",
        "ledger_file": "futures-ledger.sqlite3",
        "unit": "USDT",
        "tradable": False,
        "driver": "spot_wallet",
        "note_uk": ("Окремий журнал у резерві: FUTURES-001 відкладено, "
                    "угодові маршрути сюди ще не підключено."),
    },
    "experiment": {
        "label_uk": "Експерименти (пісочниця)",
        "ledger_file": "experiment-ledger.sqlite3",
        "unit": "USDT",
        "tradable": False,
        "driver": "spot_wallet",
        "note_uk": ("Ізольований контур для експериментів: ініціалізація не "
                    "чіпає основний Spot-баланс."),
    },
    "bnb": {
        "label_uk": "BNB-резерв комісій",
        "ledger_file": "bnb-ledger.sqlite3",
        "unit": "BNB",
        "tradable": False,
        "driver": "bnb_reserve",
        "note_uk": ("Кількість BNB в окремому журналі. Комісії Spot досі "
                    "списуються в USDT; конверсії USDT↔BNB немає."),
    },
}

BNB_OPENING_KEY = "bnb-reserve:opening:v1"
BNB_OPENING_KIND = "BNB_RESERVE_OPENING"
BNB_RESERVE_ACCOUNT = "ASSET:BNB:RESERVE"
BNB_EQUITY_ACCOUNT = "EQUITY:BNB:OPENING"


class EnvironmentError(ValueError):
    """Unknown environment, bad amount, or conflicting initialization."""


def validate_environment_name(raw: Any) -> str:
    if not isinstance(raw, str) or raw not in ENVIRONMENT_SPECS:
        raise EnvironmentError(
            "Середовище має бути одним із: " + ", ".join(sorted(ENVIRONMENT_SPECS)) + ".")
    return raw


def validate_amount(raw: Any, *, unit: str = "USDT") -> Decimal:
    """Parse a positive finite amount from a string (strict, no floats)."""
    if isinstance(raw, bool) or not isinstance(raw, str):
        raise EnvironmentError(f"Сума має бути числом у {unit}, наприклад 1000 або 2.5.")
    text = raw.strip()
    if not text or len(text) > 40:
        raise EnvironmentError(f"Сума має бути числом у {unit}, наприклад 1000 або 2.5.")
    try:
        amount = Decimal(text)
    except InvalidOperation as exc:
        raise EnvironmentError(f"Сума має бути числом у {unit}, наприклад 1000 або 2.5.") from exc
    if not amount.is_finite() or amount <= 0:
        raise EnvironmentError(f"Сума має бути додатною скінченною кількістю в {unit}.")
    return amount


def environment_paths(data_dir: str | Path) -> dict[str, Path]:
    root = Path(data_dir).expanduser().resolve()
    return {name: root / spec["ledger_file"]
            for name, spec in ENVIRONMENT_SPECS.items()}


def assert_isolated(paths: dict[str, Path]) -> bool:
    """True when every environment owns a distinct resolved ledger file."""
    resolved = [path.expanduser().resolve() for path in paths.values()]
    return len(set(resolved)) == len(resolved)


class BnbReserve:
    """Isolated BNB reserve balance on its own raw Ledger (asset BNB)."""

    def __init__(self, ledger: Ledger) -> None:
        self._ledger = ledger
        self._lock = threading.RLock()

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            entries = self._ledger.entries()
            balance = self._ledger.balance(BNB_RESERVE_ACCOUNT, "BNB")
            audit = self._ledger.audit()
        return {
            "initialized": bool(entries),
            "balance": balance,
            "entries": len(entries),
            "balanced": bool(audit.balanced),
        }

    def initialize(self, amount_bnb: Decimal) -> dict[str, Any]:
        if not isinstance(amount_bnb, Decimal) or not amount_bnb.is_finite() \
                or amount_bnb <= 0:
            raise EnvironmentError("Резерв BNB має бути додатною скінченною сумою.")
        with self._lock:
            if self._ledger.entries():
                raise EnvironmentError(
                    "BNB-резерв уже ініціалізовано; повторна ініціалізація заборонена.")
            try:
                self._ledger.post(
                    BNB_OPENING_KEY,
                    BNB_OPENING_KIND,
                    [
                        Posting(BNB_RESERVE_ACCOUNT, AccountType.ASSET, "BNB",
                                debit=amount_bnb),
                        Posting(BNB_EQUITY_ACCOUNT, AccountType.EQUITY, "BNB",
                                credit=amount_bnb),
                    ],
                    memo="Початковий резерв BNB (окремий журнал, WALLET-002)",
                )
            except Exception as exc:  # LedgerError etc. -> honest conflict
                raise EnvironmentError(str(exc)) from exc
            return self.snapshot()
