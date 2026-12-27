"""Append-only, Decimal-only double-entry journal for virtual accounting.

This module has no exchange/network client and cannot place real orders. It is a
Stage 03 accounting foundation; fee calculation, orders, and wallet workflows
belong to later stages.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, localcontext
from enum import Enum
from pathlib import Path
from typing import Iterable


MAX_POSTINGS = 1000
MAX_AMOUNT_DIGITS = 60
MAX_AMOUNT_SCALE = 30
MAX_AMOUNT_ADJUSTED = MAX_AMOUNT_DIGITS - 1
MAX_KEY_LENGTH = 128
MAX_MEMO_LENGTH = 500
ACCOUNT_RE = re.compile(r"^[A-Z][A-Z0-9:_-]{0,63}$")
ASSET_RE = re.compile(r"^[A-Z0-9]{2,20}$")
CODE_RE = re.compile(r"^[A-Z][A-Z0-9:_-]{0,63}$")


class LedgerError(ValueError):
    """An entry violates the ledger contract or journal integrity rules."""


class IdempotencyConflict(LedgerError):
    """A previously-used idempotency key was reused for different contents."""


class AccountType(str, Enum):
    ASSET = "ASSET"
    LIABILITY = "LIABILITY"
    EQUITY = "EQUITY"
    INCOME = "INCOME"
    EXPENSE = "EXPENSE"


@dataclass(frozen=True, slots=True)
class Posting:
    account_code: str
    account_type: AccountType
    asset: str
    debit: Decimal = Decimal("0")
    credit: Decimal = Decimal("0")


@dataclass(frozen=True, slots=True)
class LedgerEntry:
    entry_id: int
    idempotency_key: str
    kind: str
    memo: str
    created_at: str
    postings: tuple[Posting, ...]


@dataclass(frozen=True, slots=True)
class LedgerAudit:
    balanced: bool
    journal_entries: int
    journal_postings: int
    discrepancies: tuple[str, ...]


def _decimal_text(value: Decimal) -> str:
    if not value.is_finite():
        raise LedgerError("Сума має бути скінченним Decimal числом.")
    return format(value, "f")


def _decimal_amount(value: object, *, field: str) -> Decimal:
    if not isinstance(value, Decimal):
        raise LedgerError(f"{field}: приймається лише Decimal; float і рядки заборонені.")
    if not value.is_finite():
        raise LedgerError(f"{field}: NaN та нескінченність заборонені.")
    if value < 0:
        raise LedgerError(f"{field}: дебет і кредит задаються невід'ємними сумами.")
    parts = value.as_tuple()
    if len(parts.digits) > MAX_AMOUNT_DIGITS or parts.exponent < -MAX_AMOUNT_SCALE:
        raise LedgerError(f"{field}: перевищено точність або масштаб суми.")
    if value != 0 and value.adjusted() > MAX_AMOUNT_ADJUSTED:
        raise LedgerError(f"{field}: сума перевищує підтримуваний діапазон.")
    return value


def _exact_sum(values: Iterable[Decimal]) -> Decimal:
    supplied = tuple(values)
    nonzero = tuple(value for value in supplied if value != 0)
    if not nonzero:
        return Decimal("0")
    minimum_exponent = min(value.as_tuple().exponent for value in nonzero)
    maximum_adjusted = max(value.adjusted() for value in nonzero)
    carry_digits = len(str(len(nonzero))) + 1
    with localcontext() as context:
        context.prec = max(1, maximum_adjusted - minimum_exponent + carry_digits)
        return sum(supplied, Decimal("0"))


def _normal_balance(account_type: AccountType, debit: Decimal, credit: Decimal) -> Decimal:
    # Unary minus applies the ambient Decimal context and can round values before
    # _exact_sum gets control. copy_negate() is exact and context-independent.
    if account_type in (AccountType.ASSET, AccountType.EXPENSE):
        return _exact_sum((debit, credit.copy_negate()))
    return _exact_sum((credit, debit.copy_negate()))


def _validate_code(value: str, pattern: re.Pattern[str], label: str) -> str:
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise LedgerError(f"Некоректний код {label}.")
    return value


def _normalize_postings(postings: Iterable[Posting]) -> tuple[Posting, ...]:
    try:
        supplied = tuple(postings)
    except TypeError as exc:
        raise LedgerError("Проводки мають бути послідовністю.") from exc
    if len(supplied) < 2 or len(supplied) > MAX_POSTINGS:
        raise LedgerError(f"Запис має містити від 2 до {MAX_POSTINGS} проводок.")

    normalized: list[Posting] = []
    seen: set[tuple[str, str]] = set()
    totals: dict[str, tuple[list[Decimal], list[Decimal]]] = {}
    for index, posting in enumerate(supplied):
        if not isinstance(posting, Posting):
            raise LedgerError(f"Проводка #{index + 1} має неправильний тип.")
        account = _validate_code(posting.account_code, ACCOUNT_RE, "рахунку")
        asset = _validate_code(posting.asset, ASSET_RE, "активу")
        try:
            account_type = AccountType(posting.account_type)
        except (TypeError, ValueError) as exc:
            raise LedgerError(f"Проводка #{index + 1}: невідомий тип рахунку.") from exc
        debit = _decimal_amount(posting.debit, field=f"проводка #{index + 1} debit")
        credit = _decimal_amount(posting.credit, field=f"проводка #{index + 1} credit")
        if (debit > 0) == (credit > 0):
            raise LedgerError(f"Проводка #{index + 1}: має бути рівно один додатний дебет або кредит.")
        pair = (account, asset)
        if pair in seen:
            raise LedgerError("duplicate account/asset: зведіть повторні проводки в один рядок.")
        seen.add(pair)
        asset_debits, asset_credits = totals.setdefault(asset, ([], []))
        asset_debits.append(debit)
        asset_credits.append(credit)
        normalized.append(Posting(account, account_type, asset, debit, credit))

    for asset, (debits, credits) in totals.items():
        if _exact_sum(debits) != _exact_sum(credits):
            raise LedgerError(f"Незбалансований запис для активу {asset}: дебети мають дорівнювати кредитам окремо для кожного активу.")
    return tuple(normalized)


def _fingerprint(kind: str, memo: str, postings: tuple[Posting, ...]) -> str:
    canonical_postings = sorted(
        (
            posting.account_code,
            posting.account_type.value,
            posting.asset,
            _decimal_text(posting.debit),
            _decimal_text(posting.credit),
        )
        for posting in postings
    )
    canonical = json.dumps(
        {"kind": kind, "memo": memo, "postings": canonical_postings},
        ensure_ascii=True,
        separators=(",", ":"),
        sort_keys=True,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _same_financial_payload(
    stored: LedgerEntry,
    kind: str,
    memo: str,
    postings: tuple[Posting, ...],
) -> bool:
    """Compare payloads numerically so Decimal scale doesn't change idempotency."""
    if stored.kind != kind or stored.memo != memo:
        return False
    stored_values = {
        (posting.account_code, posting.asset): (
            posting.account_type.value,
            posting.debit,
            posting.credit,
        )
        for posting in stored.postings
    }
    new_values = {
        (posting.account_code, posting.asset): (
            posting.account_type.value,
            posting.debit,
            posting.credit,
        )
        for posting in postings
    }
    return stored_values == new_values


class Ledger:
    """SQLite-backed append-only paper ledger with a rebuildable projection.

    This is an accounting primitive, not a wallet or risk engine: it balances
    each journal entry but does not enforce sufficient funds or allowlisted kinds.
    """

    def __init__(self, database: str | Path) -> None:
        database_text = str(database)
        if not database_text:
            raise ValueError("Необхідно явно задати шлях до локальної бази ledger.")
        self._database_path: Path | None = None
        if database_text != ":memory:":
            database_path = Path(database_text).expanduser().resolve()
            database_path.parent.mkdir(parents=True, exist_ok=True)
            database_text = str(database_path)
            self._database_path = database_path
        self._lock = threading.RLock()
        self._closed = False
        self._connection = sqlite3.connect(database_text, timeout=10, isolation_level=None, check_same_thread=False)
        self._connection.row_factory = sqlite3.Row
        self._connection.execute("PRAGMA foreign_keys = ON")
        self._connection.execute("PRAGMA busy_timeout = 10000")
        if database_text != ":memory:":
            self._connection.execute("PRAGMA journal_mode = WAL")
            self._connection.execute("PRAGMA synchronous = FULL")
        self._initialize_schema()
        self._reconcile_projection()

    def _initialize_schema(self) -> None:
        self._connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS ledger_accounts (
                account_code TEXT PRIMARY KEY,
                account_type TEXT NOT NULL CHECK (account_type IN ('ASSET','LIABILITY','EQUITY','INCOME','EXPENSE'))
            );
            CREATE TABLE IF NOT EXISTS journal_entries (
                entry_id INTEGER PRIMARY KEY AUTOINCREMENT,
                idempotency_key TEXT NOT NULL UNIQUE,
                kind TEXT NOT NULL,
                memo TEXT NOT NULL,
                created_at TEXT NOT NULL,
                fingerprint TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS journal_postings (
                posting_id INTEGER PRIMARY KEY AUTOINCREMENT,
                entry_id INTEGER NOT NULL,
                account_code TEXT NOT NULL,
                asset TEXT NOT NULL,
                debit TEXT NOT NULL,
                credit TEXT NOT NULL,
                UNIQUE(entry_id, account_code, asset),
                FOREIGN KEY(entry_id) REFERENCES journal_entries(entry_id) DEFERRABLE INITIALLY DEFERRED,
                FOREIGN KEY(account_code) REFERENCES ledger_accounts(account_code)
            );
            CREATE TABLE IF NOT EXISTS balance_projection (
                account_code TEXT NOT NULL REFERENCES ledger_accounts(account_code),
                asset TEXT NOT NULL,
                amount TEXT NOT NULL,
                PRIMARY KEY(account_code, asset)
            );
            """
        )
        posting_schema = self._connection.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='journal_postings'"
        ).fetchone()
        schema_sql = str(posting_schema["sql"] if posting_schema else "").upper()
        if "DEFERRABLE INITIALLY DEFERRED" not in schema_sql:
            self._migrate_postings_to_deferred_foreign_key()
        self._connection.executescript(
            """
            CREATE TRIGGER IF NOT EXISTS journal_entries_no_insert_replace
            BEFORE INSERT ON journal_entries
            WHEN EXISTS (
                SELECT 1 FROM journal_entries
                WHERE entry_id = NEW.entry_id OR idempotency_key = NEW.idempotency_key
            )
            BEGIN SELECT RAISE(ABORT, 'journal entries are immutable'); END;
            CREATE TRIGGER IF NOT EXISTS journal_entries_no_update
            BEFORE UPDATE ON journal_entries BEGIN SELECT RAISE(ABORT, 'journal entries are immutable'); END;
            CREATE TRIGGER IF NOT EXISTS journal_entries_no_delete
            BEFORE DELETE ON journal_entries BEGIN SELECT RAISE(ABORT, 'journal entries are immutable'); END;
            CREATE TRIGGER IF NOT EXISTS journal_postings_no_insert_after_header
            BEFORE INSERT ON journal_postings
            WHEN EXISTS (SELECT 1 FROM journal_entries WHERE entry_id = NEW.entry_id)
            BEGIN SELECT RAISE(ABORT, 'postings cannot be appended to an already-inserted entry header'); END;
            CREATE TRIGGER IF NOT EXISTS journal_postings_no_update
            BEFORE UPDATE ON journal_postings BEGIN SELECT RAISE(ABORT, 'journal postings are immutable'); END;
            CREATE TRIGGER IF NOT EXISTS journal_postings_no_delete
            BEFORE DELETE ON journal_postings BEGIN SELECT RAISE(ABORT, 'journal postings are immutable'); END;
            CREATE TRIGGER IF NOT EXISTS ledger_accounts_no_insert_replace
            BEFORE INSERT ON ledger_accounts
            WHEN EXISTS (SELECT 1 FROM ledger_accounts WHERE account_code = NEW.account_code)
            BEGIN SELECT RAISE(ABORT, 'ledger accounts are immutable'); END;
            CREATE TRIGGER IF NOT EXISTS ledger_accounts_no_update
            BEFORE UPDATE ON ledger_accounts BEGIN SELECT RAISE(ABORT, 'ledger accounts are immutable'); END;
            CREATE TRIGGER IF NOT EXISTS ledger_accounts_no_delete
            BEFORE DELETE ON ledger_accounts BEGIN SELECT RAISE(ABORT, 'ledger accounts are immutable'); END;
            """
        )
        violations = self._connection.execute("PRAGMA foreign_key_check").fetchall()
        if violations:
            raise LedgerError(f"SQLite migration left foreign-key violations: {len(violations)}.")

    def _migrate_postings_to_deferred_foreign_key(self) -> None:
        """Rebuild the postings table without changing committed journal contents."""
        connection = self._connection
        connection.execute("PRAGMA foreign_keys = OFF")
        try:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "CREATE TABLE journal_postings_migration ("
                "posting_id INTEGER PRIMARY KEY AUTOINCREMENT, "
                "entry_id INTEGER NOT NULL, account_code TEXT NOT NULL, asset TEXT NOT NULL, "
                "debit TEXT NOT NULL, credit TEXT NOT NULL, "
                "UNIQUE(entry_id, account_code, asset), "
                "FOREIGN KEY(entry_id) REFERENCES journal_entries(entry_id) DEFERRABLE INITIALLY DEFERRED, "
                "FOREIGN KEY(account_code) REFERENCES ledger_accounts(account_code))"
            )
            connection.execute(
                "INSERT INTO journal_postings_migration(posting_id, entry_id, account_code, asset, debit, credit) "
                "SELECT posting_id, entry_id, account_code, asset, debit, credit FROM journal_postings"
            )
            connection.execute("DROP TABLE journal_postings")
            connection.execute("ALTER TABLE journal_postings_migration RENAME TO journal_postings")
            connection.execute("COMMIT")
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.execute("PRAGMA foreign_keys = ON")

    def _reconcile_projection(self) -> None:
        """Repair only the derived projection; fail open if journal integrity is bad."""
        connection = self._connection
        connection.execute("BEGIN IMMEDIATE")
        try:
            expected, _, _ = self._journal_projection()
            rows = connection.execute(
                "SELECT account_code, asset, amount FROM balance_projection"
            ).fetchall()
            current: dict[tuple[str, str], Decimal] = {}
            projection_invalid = False
            for row in rows:
                try:
                    amount = Decimal(row["amount"])
                except (InvalidOperation, TypeError, ValueError):
                    projection_invalid = True
                    break
                if not amount.is_finite():
                    projection_invalid = True
                    break
                if amount != 0:
                    current[(row["account_code"], row["asset"])] = amount
            if projection_invalid or current != expected:
                connection.execute("DELETE FROM balance_projection")
                for (account, asset), amount in expected.items():
                    connection.execute(
                        "INSERT INTO balance_projection(account_code, asset, amount) VALUES (?, ?, ?)",
                        (account, asset, _decimal_text(amount)),
                    )
            connection.execute("COMMIT")
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise

    @staticmethod
    def _normalize_metadata(idempotency_key: str, kind: str, memo: str) -> tuple[str, str, str]:
        if not isinstance(idempotency_key, str) or not idempotency_key.strip() or idempotency_key != idempotency_key.strip() or len(idempotency_key) > MAX_KEY_LENGTH:
            raise LedgerError("Idempotency key має бути непорожнім рядком без крайніх пробілів (до 128 символів).")
        normalized_kind = _validate_code(kind, CODE_RE, "типу запису")
        if not isinstance(memo, str) or len(memo) > MAX_MEMO_LENGTH:
            raise LedgerError("Опис запису має бути текстом до 500 символів.")
        return idempotency_key, normalized_kind, memo

    def post(self, idempotency_key: str, kind: str, postings: Iterable[Posting], *, memo: str = "") -> LedgerEntry:
        key, normalized_kind, normalized_memo = self._normalize_metadata(idempotency_key, kind, memo)
        normalized_postings = _normalize_postings(postings)
        fingerprint = _fingerprint(normalized_kind, normalized_memo, normalized_postings)
        with self._lock:
            self._ensure_open()
            connection = self._connection
            connection.execute("BEGIN IMMEDIATE")
            try:
                self._assert_no_orphan_postings()
                existing = connection.execute(
                    "SELECT entry_id, fingerprint FROM journal_entries WHERE idempotency_key = ?", (key,)
                ).fetchone()
                if existing:
                    existing_entry = self._entry(int(existing["entry_id"]))
                    stored_fingerprint = _fingerprint(
                        existing_entry.kind, existing_entry.memo, existing_entry.postings
                    )
                    if stored_fingerprint != existing["fingerprint"]:
                        raise LedgerError(
                            f"Fingerprint не відповідає незмінному запису #{existing_entry.entry_id}."
                        )
                    if not _same_financial_payload(existing_entry, normalized_kind, normalized_memo, normalized_postings):
                        raise IdempotencyConflict("Idempotency key уже використаний для іншого фінансового запису.")
                    connection.execute("COMMIT")
                    return existing_entry

                for posting in normalized_postings:
                    account_type = posting.account_type.value
                    saved_account = connection.execute(
                        "SELECT account_type FROM ledger_accounts WHERE account_code = ?", (posting.account_code,)
                    ).fetchone()
                    if saved_account is None:
                        connection.execute(
                            "INSERT INTO ledger_accounts(account_code, account_type) VALUES (?, ?)",
                            (posting.account_code, account_type),
                        )
                    elif saved_account["account_type"] != account_type:
                        raise LedgerError(f"Рахунок {posting.account_code} уже має інший тип.")

                entry_id_row = connection.execute(
                    "SELECT MAX(COALESCE((SELECT seq FROM sqlite_sequence WHERE name = 'journal_entries'), 0), "
                    "COALESCE((SELECT MAX(entry_id) FROM journal_entries), 0)) + 1 AS next_id"
                ).fetchone()
                entry_id = int(entry_id_row["next_id"])
                # Deferred FK lets us insert lines first. The BEFORE INSERT trigger
                # then rejects any attempt to append to an existing committed header.
                for posting in normalized_postings:
                    connection.execute(
                        "INSERT INTO journal_postings(entry_id, account_code, asset, debit, credit) VALUES (?, ?, ?, ?, ?)",
                        (entry_id, posting.account_code, posting.asset, _decimal_text(posting.debit), _decimal_text(posting.credit)),
                    )
                created_at = datetime.now(timezone.utc).isoformat(timespec="microseconds")
                connection.execute(
                    "INSERT INTO journal_entries(entry_id, idempotency_key, kind, memo, created_at, fingerprint) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (entry_id, key, normalized_kind, normalized_memo, created_at, fingerprint),
                )
                for posting in normalized_postings:
                    current_row = connection.execute(
                        "SELECT amount FROM balance_projection WHERE account_code = ? AND asset = ?",
                        (posting.account_code, posting.asset),
                    ).fetchone()
                    current = Decimal(current_row["amount"]) if current_row else Decimal("0")
                    updated = _exact_sum((current, _normal_balance(posting.account_type, posting.debit, posting.credit)))
                    if updated == 0:
                        connection.execute(
                            "DELETE FROM balance_projection WHERE account_code = ? AND asset = ?",
                            (posting.account_code, posting.asset),
                        )
                    else:
                        connection.execute(
                            "INSERT INTO balance_projection(account_code, asset, amount) VALUES (?, ?, ?) "
                            "ON CONFLICT(account_code, asset) DO UPDATE SET amount = excluded.amount",
                            (posting.account_code, posting.asset, _decimal_text(updated)),
                        )
                connection.execute("COMMIT")
                return self._entry(entry_id)
            except Exception:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise

    def _entry(self, entry_id: int) -> LedgerEntry:
        header = self._connection.execute(
            "SELECT entry_id, idempotency_key, kind, memo, created_at FROM journal_entries WHERE entry_id = ?",
            (entry_id,),
        ).fetchone()
        if header is None:
            raise LedgerError(f"Журнальний запис {entry_id} не знайдений.")
        rows = self._connection.execute(
            "SELECT p.account_code, a.account_type, p.asset, p.debit, p.credit "
            "FROM journal_postings p JOIN ledger_accounts a USING(account_code) "
            "WHERE p.entry_id = ? ORDER BY p.posting_id",
            (entry_id,),
        ).fetchall()
        postings = tuple(
            Posting(row["account_code"], AccountType(row["account_type"]), row["asset"], Decimal(row["debit"]), Decimal(row["credit"]))
            for row in rows
        )
        return LedgerEntry(int(header["entry_id"]), header["idempotency_key"], header["kind"], header["memo"], header["created_at"], postings)

    def entries(self) -> list[LedgerEntry]:
        # DIAG-001: раніше — 2N+1 запитів (_entry на кожен запис: заголовок +
        # проводки окремо); wallet.snapshot викликає це на кожен статусний
        # опитувальник, і на великому журналі це секунди під локом у то́му
        # потоці (fatal-3380: ledger._entry у стеку). Тепер два запити:
        # заголовки й усі проводки одним JOIN-проходом, групування в Python.
        with self._lock:
            self._ensure_open()
            headers = self._connection.execute(
                "SELECT entry_id, idempotency_key, kind, memo, created_at "
                "FROM journal_entries ORDER BY entry_id"
            ).fetchall()
            postings_by_entry: dict[int, list[Posting]] = {}
            for row in self._connection.execute(
                "SELECT p.entry_id, p.account_code, a.account_type, p.asset, p.debit, p.credit "
                "FROM journal_postings p JOIN ledger_accounts a USING(account_code) "
                "ORDER BY p.entry_id, p.posting_id"
            ):
                postings_by_entry.setdefault(int(row["entry_id"]), []).append(
                    Posting(row["account_code"], AccountType(row["account_type"]),
                            row["asset"], Decimal(row["debit"]), Decimal(row["credit"])))
            return [
                LedgerEntry(int(header["entry_id"]), header["idempotency_key"], header["kind"],
                            header["memo"], header["created_at"],
                            tuple(postings_by_entry.get(int(header["entry_id"]), ())))
                for header in headers
            ]

    @staticmethod
    def _normalize_lookup(account_code: str, asset: str) -> tuple[str, str]:
        return (_validate_code(account_code, ACCOUNT_RE, "рахунку"), _validate_code(asset, ASSET_RE, "активу"))

    def balance(self, account_code: str, asset: str) -> Decimal:
        account, normalized_asset = self._normalize_lookup(account_code, asset)
        with self._lock:
            self._ensure_open()
            row = self._connection.execute(
                "SELECT amount FROM balance_projection WHERE account_code = ? AND asset = ?", (account, normalized_asset)
            ).fetchone()
            return Decimal(row["amount"]) if row else Decimal("0")

    def balances(self) -> dict[tuple[str, str], Decimal]:
        """Return non-zero account/asset balances; use balance() for known zero pairs."""
        with self._lock:
            self._ensure_open()
            rows = self._connection.execute(
                "SELECT account_code, asset, amount FROM balance_projection ORDER BY account_code, asset"
            ).fetchall()
            return {(row["account_code"], row["asset"]): Decimal(row["amount"]) for row in rows}

    def head_token(self) -> tuple[int, int]:
        """DIAG-001r (0.2.88): дешевий токен стану журналу (count, max id).

        Два індексні агреґати замість повного проходу — display-кеші
        (статуси/історія угод) звіряють свіжість ним; кожен post змінює
        токен гарантовано."""
        with self._lock:
            self._ensure_open()
            row = self._connection.execute(
                "SELECT COUNT(*), COALESCE(MAX(entry_id), 0) FROM journal_entries"
            ).fetchone()
            return int(row[0]), int(row[1])

    def _assert_no_orphan_postings(self) -> None:
        orphan = self._connection.execute(
            "SELECT p.posting_id, p.entry_id FROM journal_postings p "
            "LEFT JOIN journal_entries e ON e.entry_id = p.entry_id "
            "WHERE e.entry_id IS NULL ORDER BY p.posting_id LIMIT 1"
        ).fetchone()
        if orphan is not None:
            raise LedgerError(
                f"Осиротіла проводка #{orphan['posting_id']} без journal header "
                f"(entry_id={orphan['entry_id']}); нові записи заблоковано."
            )

    def _journal_projection(self) -> tuple[dict[tuple[str, str], Decimal], int, int]:
        self._assert_no_orphan_postings()
        expected: dict[tuple[str, str], Decimal] = {}
        headers = self._connection.execute(
            "SELECT entry_id, kind, memo, fingerprint FROM journal_entries ORDER BY entry_id"
        ).fetchall()
        posting_count = 0
        for header in headers:
            rows = self._connection.execute(
                "SELECT p.account_code, a.account_type, p.asset, p.debit, p.credit "
                "FROM journal_postings p JOIN ledger_accounts a USING(account_code) "
                "WHERE p.entry_id = ? ORDER BY p.posting_id",
                (header["entry_id"],),
            ).fetchall()
            stored: list[Posting] = []
            try:
                for row in rows:
                    stored.append(Posting(
                        row["account_code"], AccountType(row["account_type"]), row["asset"],
                        Decimal(row["debit"]), Decimal(row["credit"]),
                    ))
                normalized = _normalize_postings(stored)
                if _fingerprint(header["kind"], header["memo"], normalized) != header["fingerprint"]:
                    raise LedgerError(f"Fingerprint не відповідає незмінному запису #{header['entry_id']}.")
            except (InvalidOperation, ValueError, TypeError) as exc:
                if isinstance(exc, LedgerError):
                    raise
                raise LedgerError(f"Пошкоджені проводки запису #{header['entry_id']}.") from exc
            posting_count += len(normalized)
            for posting in normalized:
                pair = (posting.account_code, posting.asset)
                change = _normal_balance(posting.account_type, posting.debit, posting.credit)
                expected[pair] = _exact_sum((expected.get(pair, Decimal("0")), change))
        return {key: value for key, value in expected.items() if value != 0}, len(headers), posting_count

    def rebuild_balances(self) -> dict[tuple[str, str], Decimal]:
        with self._lock:
            self._ensure_open()
            connection = self._connection
            connection.execute("BEGIN IMMEDIATE")
            try:
                rebuilt, _, _ = self._journal_projection()
                connection.execute("DELETE FROM balance_projection")
                for (account, asset), amount in rebuilt.items():
                    connection.execute(
                        "INSERT INTO balance_projection(account_code, asset, amount) VALUES (?, ?, ?)",
                        (account, asset, _decimal_text(amount)),
                    )
                connection.execute("COMMIT")
                return rebuilt
            except Exception:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise

    def audit(self) -> LedgerAudit:
        with self._lock:
            self._ensure_open()
            connection = self._connection
            owns_transaction = not connection.in_transaction
            try:
                if owns_transaction:
                    connection.execute("BEGIN")
                journal, entry_count, posting_count = self._journal_projection()
                projection = self.balances()
                discrepancies = tuple(
                    f"{account}/{asset}: journal={journal.get((account, asset), Decimal('0'))}, projection={projection.get((account, asset), Decimal('0'))}"
                    for account, asset in sorted(set(journal) | set(projection))
                    if journal.get((account, asset), Decimal("0")) != projection.get((account, asset), Decimal("0"))
                )
                if owns_transaction:
                    connection.execute("COMMIT")
                return LedgerAudit(not discrepancies, entry_count, posting_count, discrepancies)
            except (LedgerError, InvalidOperation, ValueError, TypeError, sqlite3.Error) as exc:
                if owns_transaction and connection.in_transaction:
                    connection.execute("ROLLBACK")
                return LedgerAudit(False, -1, -1, (str(exc),))

    @property
    def database_path(self) -> Path | None:
        return self._database_path

    def backup(self, destination: str | Path) -> Path:
        """Create a consistent SQLite snapshot without pruning existing backups."""
        target_path = Path(destination).expanduser().resolve()
        with self._lock:
            self._ensure_open()
            if self._database_path is None:
                raise LedgerError("In-memory Ledger не можна резервно копіювати як persistent wallet.")
            if target_path == self._database_path:
                raise LedgerError("Backup не може перезаписувати основну базу Ledger.")
            if target_path.exists():
                raise LedgerError("Файл backup уже існує; перезапис заборонений.")
            target_path.parent.mkdir(parents=True, exist_ok=True)
            temporary_path = target_path.with_name(f".{target_path.name}.{uuid.uuid4().hex}.partial")
            temporary_path.touch(exist_ok=False)
            backup_connection: sqlite3.Connection | None = None
            try:
                backup_connection = sqlite3.connect(str(temporary_path), timeout=10)
                self._connection.backup(backup_connection)
                integrity = backup_connection.execute("PRAGMA integrity_check").fetchone()
                if integrity is None or integrity[0] != "ok":
                    raise LedgerError("SQLite backup не пройшов integrity_check.")
                backup_connection.close()
                backup_connection = None
                # Hard-link publication is atomic and fails rather than replacing
                # an existing dated snapshot on both POSIX and Windows filesystems.
                target_path.hardlink_to(temporary_path)
                temporary_path.unlink()
                return target_path
            except Exception:
                if backup_connection is not None:
                    backup_connection.close()
                try:
                    temporary_path.unlink(missing_ok=True)
                except OSError:
                    pass
                raise

    def _ensure_open(self) -> None:
        if self._closed:
            raise LedgerError("Ledger вже закритий.")

    def close(self) -> None:
        with self._lock:
            if not self._closed:
                self._connection.close()
                self._closed = True

    def __enter__(self) -> Ledger:
        self._ensure_open()
        return self

    def __exit__(self, *_: object) -> None:
        self.close()
