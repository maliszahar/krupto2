"""Limited, local Spot paper-wallet policy over the append-only ledger.

This foundation supports an explicit simulated opening balance only. It cannot
connect to an exchange, accept real deposits, withdraw funds, or place orders.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from threading import RLock
from uuid import uuid4

from .ledger import AccountType, Ledger, LedgerError, Posting


OPENING_KEY = "paper-wallet:spot:opening:v1"
OPENING_KIND = "PAPER_OPENING"


class WalletError(ValueError):
    """A paper-wallet action violates the wallet's narrow business policy."""


@dataclass(frozen=True, slots=True)
class SpotWalletSnapshot:
    initialized: bool
    quote_asset: str
    cash: Decimal
    reserved: Decimal
    available: Decimal


class SpotPaperWallet:
    """Single-asset startup wallet; trading and all other journal kinds are absent."""

    def __init__(self, ledger: Ledger, backup_directory: str | Path) -> None:
        if ledger.database_path is None:
            raise WalletError("Paper wallet потребує persistent SQLite Ledger, не :memory:.")
        self._ledger = ledger
        self._backup_directory = Path(backup_directory).expanduser().resolve()
        self._lock = RLock()

    def _create_snapshot(self, *, after_write: bool = False) -> Path:
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        backup_path = self._backup_directory / f"spot-paper-{timestamp}-{uuid4().hex}.sqlite3"
        try:
            return self._ledger.backup(backup_path)
        except Exception as exc:
            if after_write:
                raise WalletError(f"Баланс уже записано, але snapshot не створено: {exc}") from exc
            raise WalletError(f"Не вдалося створити snapshot; зміни не записано: {exc}") from exc

    def initialize(self, virtual_usdt: Decimal) -> SpotWalletSnapshot:
        if not isinstance(virtual_usdt, Decimal) or not virtual_usdt.is_finite() or virtual_usdt <= 0:
            raise WalletError("Початковий paper-баланс має бути додатним скінченним Decimal.")
        with self._lock:
            entries = self._ledger.entries()
            opening_exists = any(entry.idempotency_key == OPENING_KEY for entry in entries)
            if entries and (len(entries) != 1 or not opening_exists or entries[0].kind != OPENING_KIND):
                raise WalletError("Журнал уже містить записи поза початковою операцією paper-гаманця.")
            if not opening_exists:
                self._create_snapshot()
            try:
                self._ledger.post(
                    OPENING_KEY,
                    OPENING_KIND,
                    [
                        Posting("ASSET:SPOT:CASH", AccountType.ASSET, "USDT", debit=virtual_usdt),
                        Posting("EQUITY:OPENING", AccountType.EQUITY, "USDT", credit=virtual_usdt),
                    ],
                    memo="Початковий віртуальний баланс Spot paper wallet",
                )
            except LedgerError as exc:
                raise WalletError(str(exc)) from exc
            if not opening_exists:
                self._create_snapshot(after_write=True)
            return self.snapshot()

    def snapshot(self) -> SpotWalletSnapshot:
        with self._lock:
            entries = self._ledger.entries()
            opening_exists = any(entry.idempotency_key == OPENING_KEY for entry in entries)
            if entries and (len(entries) != 1 or not opening_exists or entries[0].kind != OPENING_KIND):
                raise WalletError("Журнал містить невідомі записи; wallet snapshot заблоковано.")
            audit = self._ledger.audit()
            if not audit.balanced:
                raise WalletError("Перевірку цілісності paper-журналу не пройдено.")
            cash = self._ledger.balance("ASSET:SPOT:CASH", "USDT")
            reserved = self._ledger.balance("ASSET:SPOT:RESERVED", "USDT")
            if cash < 0 or reserved < 0:
                raise WalletError("Баланс cash/reserved не може бути від'ємним.")
            # CASH and RESERVED are separate ledger asset accounts. A reserve transfer
            # has already removed funds from CASH, so subtracting RESERVED again
            # would double-count the hold and can incorrectly reject valid balances.
            available = cash
            return SpotWalletSnapshot(opening_exists, "USDT", cash, reserved, available)
