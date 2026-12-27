"""Limited, local Spot paper-wallet policy over the append-only ledger.

Supports an explicit simulated opening balance and manual paper Market
buy/sell executions at caller-supplied prices with caller-supplied fee
assumptions (Stage 05 step 2). It cannot connect to an exchange, accept real
deposits, withdraw funds, or place real orders: every trade is a balanced
ledger posting in virtual funds only.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from decimal import Decimal, ROUND_DOWN, ROUND_FLOOR, ROUND_HALF_UP, localcontext
from pathlib import Path
from threading import RLock
from uuid import uuid4

from .fee_engine import (FeeAsset, FeeCalculationError, FeePolicy, Fill, FillFee,
                           Liquidity, calculate_fill_fee)
from .ledger import AccountType, Ledger, LedgerError, Posting
from .market import is_usdt_pair


OPENING_KEY = "paper-wallet:spot:opening:v1"
OPENING_KIND = "PAPER_OPENING"
TRADE_BUY_KIND = "PAPER_BUY"
TRADE_SELL_KIND = "PAPER_SELL"
TOPUP_KIND = "PAPER_TOPUP"  # WALLET-001 (0.2.56): поповнення віртуального балансу
TRADE_KINDS = frozenset({TRADE_BUY_KIND, TRADE_SELL_KIND})
JOURNAL_KINDS = TRADE_KINDS | {TOPUP_KIND}
# Featured five (dashboard polling). Paper trades accept any USDT pair
# (Stage 07 universe expansion); positions are derived from the journal.
SUPPORTED_TRADE_SYMBOLS = ("BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT")
_CASH_ACCOUNT = "ASSET:SPOT:CASH"
_RESERVED_ACCOUNT = "ASSET:SPOT:RESERVED"
_FEES_ACCOUNT = "EXPENSE:FEES"
_REALIZED_INCOME_ACCOUNT = "INCOME:REALIZED_PNL"
_REALIZED_LOSS_ACCOUNT = "EXPENSE:REALIZED_LOSS"
_QUANTUM_8DP = Decimal("0.00000001")


def _quantized_fee_amounts(fee: FillFee, price: Decimal,
                           bnb_quote_price: Decimal | None) -> tuple[Decimal, Decimal, Decimal]:
    """FEE-002 (0.8.0): біржове округлення комісій до 8 знаків активу (ROUND_DOWN).

    Движок (`calculate_fill_fee`) рахує математично точно; журнал гаманця
    списує квантовані суми, як біржа: комісія в монеті округляється вниз до
    точності активу, а USDT-еквівалент похідний від фактично списаної
    монети (fee_bnb_q * ціна BNB / fee_base_q * ціна), тож AUD-04 бачить
    рівно те, що пішло з рахунків. Залишок < 1e-8 лишається у платника.
    Повертає (fee_equiv_usdt, fee_bnb, fee_base) уже квантовані.
    """
    fee_bnb_q = fee.fee_bnb.quantize(_QUANTUM_8DP, rounding=ROUND_DOWN)
    fee_base_q = fee.fee_base.quantize(_QUANTUM_8DP, rounding=ROUND_DOWN)
    if fee.fee_asset is FeeAsset.BNB:
        bnb_price = bnb_quote_price if bnb_quote_price is not None else Decimal("0")
        fee_equiv_q = (fee_bnb_q * bnb_price).quantize(_QUANTUM_8DP, rounding=ROUND_DOWN)
    elif fee.fee_asset is FeeAsset.BASE:
        fee_equiv_q = (fee_base_q * price).quantize(_QUANTUM_8DP, rounding=ROUND_DOWN)
    else:
        fee_equiv_q = fee.fee_quote_equivalent.quantize(_QUANTUM_8DP, rounding=ROUND_DOWN)
    return fee_equiv_q, fee_bnb_q, fee_base_q
# AUD-09: снепшоти не ростуть необмежено — тримаємо останні N копій журналу.
MAX_SNAPSHOTS = 20
SNAPSHOT_NAME_RE = re.compile(r"^spot-paper-\d{8}T\d{6}\d{6}Z-[0-9a-f]{32}\.sqlite3$")
_IDEMPOTENCY_KEY_RE = re.compile(r"^[A-Za-z0-9:_-]{1,128}$")


class WalletError(ValueError):
    """A paper-wallet action violates the wallet's narrow business policy."""


@dataclass(frozen=True, slots=True)
class PaperPosition:
    symbol: str
    quantity: Decimal
    cost_usdt: Decimal
    average_cost_usdt: Decimal | None


@dataclass(frozen=True, slots=True)
class PaperTradeResult:
    side: str  # "BUY" or "SELL"
    symbol: str
    price: Decimal
    quantity: Decimal
    gross_notional_usdt: Decimal
    fee_usdt: Decimal
    fee_rate: Decimal
    cash_change_usdt: Decimal  # negative for BUY (total debit), positive for SELL (net credit)
    cost_basis_released_usdt: Decimal | None
    realized_gross_pnl_usdt: Decimal | None
    idempotency_key: str
    replayed: bool = False
    # FEE-001 (0.7.0): ефективний актив комісії ("USDT" | "BNB" | "BASE");
    # fee_usdt — завжди USDT-еквівалент, fee_bnb — фактичне списання в BNB.
    fee_asset: str = "USDT"
    fee_bnb: Decimal = Decimal("0")
    fee_base: Decimal = Decimal("0")


@dataclass(frozen=True, slots=True)
class TradeRecord:
    """One executed paper trade from the journal, for the history UI.

    ``realized_net_pnl_usdt`` is THE net result definition used app-wide
    (AUD-04): gross realized result minus the sell fee minus this sell's
    allocated share of the entry (buy) fees; ``realized_pnl_pct`` is that
    net result in percent of released basis plus the allocated entry fee.
    Summing realized_net over sells equals the wallet's
    ``net_result_closed_usdt`` exactly.
    """

    side: str
    symbol: str
    price: Decimal
    quantity: Decimal
    gross_notional_usdt: Decimal
    fee_usdt: Decimal
    cash_change_usdt: Decimal
    cost_basis_released_usdt: Decimal | None
    realized_gross_pnl_usdt: Decimal | None
    realized_net_pnl_usdt: Decimal | None
    realized_pnl_pct: Decimal | None
    created_at: str
    idempotency_key: str
    allocated_buy_fee_usdt: Decimal | None = None
    fee_asset: str = "USDT"
    fee_bnb: Decimal = Decimal("0")
    fee_base: Decimal = Decimal("0")


@dataclass(frozen=True, slots=True)
class SpotWalletSnapshot:
    initialized: bool
    quote_asset: str
    cash: Decimal
    reserved: Decimal
    available: Decimal
    positions: tuple[PaperPosition, ...] = ()
    trading_fees_paid_usdt: Decimal = Decimal("0")
    realized_gross_pnl_usdt: Decimal = Decimal("0")
    # AUD-04: єдине визначення чистого результату. net_result_closed =
    # gross − комісії продажів − розподілені вхідні комісії закритих частин;
    # buy_fees_open — ще не розподілені вхідні комісії відкритих позицій
    # (їхня сума з net_result_closed дає старе «gross − усі комісії»).
    net_result_closed_usdt: Decimal = Decimal("0")
    buy_fees_open_usdt: Decimal = Decimal("0")
    # FEE-001 (0.7.0): скільки BNB списано на комісії (USDT-еквівалент уже
    # сидить у trading_fees_paid_usdt через memo угод, див. snapshot()).
    bnb_fees_paid: Decimal = Decimal("0")
    topups_total_usdt: Decimal = Decimal("0")  # WALLET-001 (0.2.56)


class SpotPaperWallet:
    """Single-asset startup wallet; trading and all other journal kinds are absent."""

    def __init__(self, ledger: Ledger, backup_directory: str | Path) -> None:
        if ledger.database_path is None:
            raise WalletError("Paper wallet потребує persistent SQLite Ledger, не :memory:.")
        self._ledger = ledger
        self._backup_directory = Path(backup_directory).expanduser().resolve()
        self._lock = RLock()
        self.last_snapshot_error: str | None = None
        # DIAG-001r (0.2.88): display-only мемо історії угод за токеном
        # голови журналу (торгові шляхи його не використовують).
        self._trade_history_cache: tuple | None = None

    def _create_snapshot(self, *, after_write: bool = False) -> Path | None:
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        backup_path = self._backup_directory / f"spot-paper-{timestamp}-{uuid4().hex}.sqlite3"
        try:
            created = self._ledger.backup(backup_path)
        except Exception as exc:
            if after_write:
                # AUD-22: запис уже в журналі — не перетворювати успішну угоду
                # на помилку; фіксуємо для діагностики, угода лишається валідною.
                self.last_snapshot_error = f"snapshot після запису не створено: {exc}"
                return None
            raise WalletError(f"Не вдалося створити snapshot; зміни не записано: {exc}") from exc
        self.last_snapshot_error = None
        self._prune_snapshots()
        return created

    def _prune_snapshots(self) -> None:
        """AUD-09: лишаємо останні MAX_SNAPSHOTS снепшотів (за часом у назві)."""
        try:
            files = sorted(self._backup_directory.glob("spot-paper-*.sqlite3"))
            for stale in files[:-MAX_SNAPSHOTS] if len(files) > MAX_SNAPSHOTS else []:
                try:
                    stale.unlink(missing_ok=True)
                except OSError:
                    pass  # ротація — best effort; журнал не чіпаємо
        except OSError:
            pass

    @staticmethod
    def _require_known_journal(entries) -> bool:
        """Return whether the opening entry exists; block unknown journal shapes."""
        opening = [entry for entry in entries if entry.idempotency_key == OPENING_KEY]
        if not entries:
            return False
        if len(opening) != 1 or opening[0].kind != OPENING_KIND or entries[0].idempotency_key != OPENING_KEY:
            raise WalletError("Журнал містить невідомі записи; wallet snapshot заблоковано.")
        for entry in entries[1:]:
            if entry.kind not in JOURNAL_KINDS:
                raise WalletError("Журнал містить невідомі записи; wallet snapshot заблоковано.")
        return True

    def initialize(self, virtual_usdt: Decimal) -> SpotWalletSnapshot:
        if not isinstance(virtual_usdt, Decimal) or not virtual_usdt.is_finite() or virtual_usdt <= 0:
            raise WalletError("Початковий paper-баланс має бути додатним скінченним Decimal.")
        with self._lock:
            entries = self._ledger.entries()
            opening_exists = any(entry.idempotency_key == OPENING_KEY for entry in entries)
            if entries and not (len(entries) == 1 and opening_exists and entries[0].kind == OPENING_KIND):
                if opening_exists:
                    raise WalletError(
                        "Журнал уже містить записи після початкової операції paper-гаманця; "
                        "повторна ініціалізація заборонена."
                    )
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

    def top_up(self, amount_usdt: Decimal, idempotency_key: str) -> SpotWalletSnapshot:
        """WALLET-001 (0.2.56): поповнити віртуальний USDT-баланс того самого журналу.

        Ідемпотентно за ключем: повтор із тією самою сумою повертає поточний
        snapshot без другого списання; той самий ключ з іншою сумою — чесний
        конфлікт. Проводка дзеркальна початковій: CASH debit / EQUITY:TOPUP
        credit, журнал лишається збалансованим.
        """
        amount = self._require_positive_decimal(amount_usdt, "Сума поповнення")
        if not isinstance(idempotency_key, str) or not idempotency_key.strip():
            raise WalletError("Поповнення потребує ідемпотентного ключа.")
        key_text = idempotency_key.strip()
        entry_key = f"paper-topup:{key_text}"
        with self._lock:
            entries = self._ledger.entries()
            if not self._require_known_journal(entries):
                raise WalletError("Віртуальний рахунок ще не створено; спочатку задайте початковий баланс.")
            existing = next((e for e in entries if e.idempotency_key == entry_key), None)
            if existing is not None:
                try:
                    previous = Decimal(str(json.loads(existing.memo).get("amount") or "0"))
                except (TypeError, ValueError, ArithmeticError):
                    previous = None
                if previous != amount:
                    raise WalletError(
                        "Ключ цього поповнення вже використано з іншою сумою; "
                        "повтор не застосовано, щоб не подвоїти баланс мовчки.")
                return self.snapshot()
            self._create_snapshot()
            memo = json.dumps({"amount": format(amount, "f"), "key": key_text},
                              separators=(",", ":"), sort_keys=True)
            try:
                self._ledger.post(
                    entry_key, TOPUP_KIND,
                    [
                        Posting(_CASH_ACCOUNT, AccountType.ASSET, "USDT", debit=amount),
                        Posting("EQUITY:TOPUP", AccountType.EQUITY, "USDT", credit=amount),
                    ],
                    memo=memo,
                )
            except LedgerError as exc:
                raise WalletError(str(exc)) from exc
            return self.snapshot()

    def reset(self, idempotency_key: str) -> SpotWalletSnapshot:
        """WALLET-001 (0.2.57): скинути гаманець — архів журналу, свіжий порожній.

        Поточний журнал закривається, перейменовується в архів
        `paper-ledger.reset-<ts>-<id>.sqlite3` поруч (і лишається на диску;
        резервні копії з `_create_snapshot` теж зберігаються) і на тому
        самому шляху створюється порожній Ledger: гаманець неініціалізований,
        початковий баланс задається заново через `initialize`. Повторне
        скидання вже порожнього гаманця — no-op із тим самим результатом
        (станова ідемпотентність), тому ключ тут лише журнално-особистий
        маркер виклику, а не запис у новому журналі. Усе під тим самим
        локом, що й угоди: жодна угода не може торкнутися журналу в момент
        заміни файлу.
        """
        if not isinstance(idempotency_key, str) or not idempotency_key.strip():
            raise WalletError("Скидання гаманця потребує ідемпотентного ключа.")
        with self._lock:
            entries = self._ledger.entries()
            if not entries:
                return self.snapshot()
            self._require_known_journal(entries)
            db_path = self._ledger.database_path
            if db_path is None:
                raise WalletError("Скидання можливе лише для persistent журналу гаманця.")
            self._create_snapshot()
            timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
            archive_path = db_path.with_name(
                f"{db_path.stem}.reset-{timestamp}-{uuid4().hex[:8]}{db_path.suffix}")
            old_ledger = self._ledger
            old_ledger.close()
            moved: list[tuple[Path, Path]] = []
            try:
                for suffix in ("", "-wal", "-shm"):
                    source = Path(str(db_path) + suffix)
                    if source.exists():
                        target = Path(str(archive_path) + suffix)
                        source.rename(target)
                        moved.append((source, target))
                self._ledger = Ledger(db_path)
            except (OSError, LedgerError) as exc:
                for source, target in reversed(moved):
                    try:
                        target.rename(source)
                    except OSError:
                        pass
                try:
                    self._ledger = Ledger(db_path)
                except LedgerError:
                    pass  # архів на диску цілий; гаманець лишиться закритим
                raise WalletError(
                    f"Не вдалося архівувати журнал гаманця ({exc}); "
                    f"архівна копія: {archive_path}. Гаманець не скинуто.") from exc
            return self.snapshot()

    def _positions_from_balances(self, balances, base_fees_by_symbol=None,
                                 bnb_fees_paid: Decimal = Decimal("0")) -> tuple[PaperPosition, ...]:
        positions: list[PaperPosition] = []
        # Symbols come from the journal itself (ASSET:SPOT:<SYM> /
        # ASSET:COST:<SYM> accounts), not a hardcoded list — any USDT pair
        # that was ever traded is reconciled, orphans included.
        symbols = sorted({
            account.rsplit(":", 1)[-1]
            for account, _asset in balances
            if account.startswith(("ASSET:SPOT:", "ASSET:COST:"))
            and account not in (_CASH_ACCOUNT, _RESERVED_ACCOUNT)
        })
        for symbol in symbols:
            quantity = balances.get((f"ASSET:SPOT:{symbol}", symbol), Decimal("0"))
            cost = balances.get((f"ASSET:COST:{symbol}", "USDT"), Decimal("0"))
            settlement = balances.get((f"SETTLEMENT:SPOT:{symbol}", symbol), Decimal("0"))
            if quantity < 0 or cost < 0:
                raise WalletError("Баланс позиції не може бути від'ємним.")
            # FEE-001 (0.7.0): розрахунковий рахунок віддзеркалює ВАЛОВУ
            # кількість угод; комісії в базовому активі та BNB-списання
            # зменшують spot-баланс повз нього. Інваріант: settlement ==
            # quantity + базові комісії символу (+ BNB-комісії для BNBusdt).
            expected_settlement = quantity + (base_fees_by_symbol or {}).get(symbol, Decimal("0"))
            if symbol == "BNBUSDT":
                expected_settlement += bnb_fees_paid
            if settlement != expected_settlement:
                raise WalletError("Журнал позиції не сходиться з розрахунковим рахунком; snapshot заблоковано.")
            if quantity == 0:
                if cost != 0:
                    raise WalletError("Журнал позиції не сходиться: кількість нульова, а собівартість ненульова.")
                continue
            with localcontext() as context:
                context.prec = 50
                average_cost = cost / quantity
            positions.append(PaperPosition(symbol, quantity, cost, average_cost))
        return tuple(positions)

    def snapshot(self) -> SpotWalletSnapshot:
        with self._lock:
            entries = self._ledger.entries()
            opening_exists = self._require_known_journal(entries)
            audit = self._ledger.audit()
            if not audit.balanced:
                raise WalletError("Перевірку цілісності paper-журналу не пройдено.")
            balances = self._ledger.balances()
            cash = balances.get((_CASH_ACCOUNT, "USDT"), Decimal("0"))
            reserved = balances.get((_RESERVED_ACCOUNT, "USDT"), Decimal("0"))
            if cash < 0 or reserved < 0:
                raise WalletError("Баланс cash/reserved не може бути від'ємним.")
            fees_paid = balances.get((_FEES_ACCOUNT, "USDT"), Decimal("0"))
            # FEE-001 (0.7.0): комісії в BNB/базовому активі лежать в інших
            # валютах EXPENSE:FEES; USDT-еквівалент для звітності та суми для
            # інваріанта позицій беремо з memo угод (fee там завжди еквівалент,
            # fee_base/fee_bnb — фактичні списання в тих валютах).
            bnb_fees_paid = Decimal("0")
            bnb_fees_equiv_usdt = Decimal("0")
            base_fees_by_symbol: dict[str, Decimal] = {}
            for entry in entries:
                if entry.kind not in (TRADE_BUY_KIND, TRADE_SELL_KIND):
                    continue
                try:
                    memo = json.loads(entry.memo)
                except (TypeError, ValueError):
                    continue
                try:
                    if memo.get("fee_asset") == "BNB":
                        bnb_fees_paid += Decimal(str(memo.get("fee_bnb") or "0"))
                        bnb_fees_equiv_usdt += Decimal(str(memo.get("fee") or "0"))
                    elif memo.get("fee_asset") == "BASE":
                        sym = str(memo.get("symbol") or "")
                        if sym:
                            base_fees_by_symbol[sym] = (base_fees_by_symbol.get(sym, Decimal("0"))
                                                        + Decimal(str(memo.get("fee_base") or "0")))
                except (ArithmeticError, ValueError):
                    continue
            topups_total_usdt = Decimal("0")
            for entry in entries:
                if entry.kind != TOPUP_KIND:
                    continue
                try:
                    topups_total_usdt += Decimal(str(json.loads(entry.memo).get("amount") or "0"))
                except (TypeError, ValueError, ArithmeticError):
                    continue
            positions = self._positions_from_balances(balances, base_fees_by_symbol, bnb_fees_paid)
            realized_income = balances.get((_REALIZED_INCOME_ACCOUNT, "USDT"), Decimal("0"))
            realized_loss = balances.get((_REALIZED_LOSS_ACCOUNT, "USDT"), Decimal("0"))
            if fees_paid < 0 or realized_loss < 0:
                raise WalletError("Баланс витрат не може бути від'ємним.")
            # CASH and RESERVED are separate ledger asset accounts. A reserve transfer
            # has already removed funds from CASH, so subtracting RESERVED again
            # would double-count the hold and can incorrectly reject valid balances.
            available = cash
            with localcontext() as context:
                context.prec = 50
                realized_gross = realized_income - realized_loss
            allocated_buy_fees, open_buy_fees, sell_fees = self._buy_fee_allocation(entries)
            with localcontext() as context:
                context.prec = 50
                net_result_closed = realized_gross - sell_fees - allocated_buy_fees
            return SpotWalletSnapshot(
                opening_exists, "USDT", cash, reserved, available,
                positions=positions,
                trading_fees_paid_usdt=fees_paid + bnb_fees_equiv_usdt,
                realized_gross_pnl_usdt=realized_gross,
                net_result_closed_usdt=net_result_closed,
                buy_fees_open_usdt=open_buy_fees,
                bnb_fees_paid=bnb_fees_paid,
                topups_total_usdt=topups_total_usdt,
            )


    def list_snapshots(self) -> tuple[dict, ...]:
        """Journal backups available for restore (AUD-10), newest first."""
        with self._lock:
            items = []
            for path in sorted(self._backup_directory.glob("spot-paper-*.sqlite3"), reverse=True):
                if not SNAPSHOT_NAME_RE.fullmatch(path.name):
                    continue
                try:
                    size = path.stat().st_size
                except OSError:
                    continue
                items.append({"name": path.name, "bytes": size})
            return tuple(items)

    def restore_from_snapshot(self, name: str) -> dict:
        """Restore the journal from a verified snapshot (AUD-10).

        Order matters: (1) verify a throwaway copy (audit + known-journal
        snapshot validation), (2) safety-backup the CURRENT journal,
        (3) swap files and reopen. Any failure before the swap leaves the
        live journal untouched; the safety backup is always kept.
        """
        with self._lock:
            if not isinstance(name, str) or not SNAPSHOT_NAME_RE.fullmatch(name):
                raise WalletError("Некоректна назва резервної копії журналу.")
            source = (self._backup_directory / name).resolve()
            if source.parent != self._backup_directory or not source.is_file():
                raise WalletError("Резервну копію не знайдено.")
            db_path = self._ledger.database_path
            if db_path is None:
                raise WalletError("Відновлення можливе лише для постійного журналу.")
            verify_path = self._backup_directory / f".restore-verify-{uuid4().hex}.sqlite3"
            try:
                shutil.copyfile(source, verify_path)
                probe_ledger = Ledger(verify_path)
                try:
                    SpotPaperWallet(probe_ledger, self._backup_directory).snapshot()
                finally:
                    probe_ledger.close()
            except WalletError:
                raise
            except Exception as exc:
                raise WalletError(f"Резервна копія не пройшла перевірку цілісності: {exc}") from exc
            finally:
                for suffix in ("", "-wal", "-shm"):
                    Path(str(verify_path) + suffix).unlink(missing_ok=True)
            safety = self._create_snapshot()
            if safety is None:
                raise WalletError("Страхувальну копію поточного журналу не створено; відновлення зупинено.")
            self._ledger.close()
            try:
                for suffix in ("", "-wal", "-shm"):
                    Path(str(db_path) + suffix).unlink(missing_ok=True)
                shutil.copyfile(source, db_path)
            except OSError as exc:
                # Основний файл уже прибрано: підіймаємо страхувальну копію назад.
                try:
                    shutil.copyfile(safety, db_path)
                    self._ledger = Ledger(db_path)
                except Exception:
                    pass
                raise WalletError(
                    f"Відновлення не вдалося ({exc}); поточний журнал повернуто зі страхувальної копії {safety.name}."
                ) from exc
            self._ledger = Ledger(db_path)
            restored = self.snapshot()
            return {
                "restored_from": name,
                "safety_backup": safety.name,
                "initialized": restored.initialized,
                "cash_usdt": format(restored.cash, "f"),
                "positions": len(restored.positions),
            }

    # --- Ручні paper Market угоди (Stage 05 крок 2) ---
    # Проводки журналу балансуються окремо по кожному активу (вимога Ledger):
    # USDT-частина проходить через cash/cost/expenses/income, кількість монети —
    # через ASSET:SPOT:<SYM> із дзеркальним SETTLEMENT:SPOT:<SYM> (LIABILITY),
    # чий баланс завжди дорівнює поточній кількості. Комісія цієї версії
    # списується в USDT (QUOTE); BNB-комісія — окремий наступний підкрок.

    @staticmethod
    def _validate_trade_inputs(symbol, price, idempotency_key) -> tuple[str, Decimal, str]:
        if not is_usdt_pair(symbol):
            raise WalletError(
                f"Непідтримуваний символ для paper-угод: {symbol!r}. "
                "Потрібна USDT-пара у форматі BTCUSDT."
            )
        if not isinstance(price, Decimal) or not price.is_finite() or price <= 0:
            raise WalletError("Ціна виконання має бути додатним скінченним Decimal.")
        if not isinstance(idempotency_key, str) or not _IDEMPOTENCY_KEY_RE.fullmatch(idempotency_key):
            raise WalletError("Некоректний ключ ідемпотентності угоди.")
        return symbol, price, idempotency_key

    # RA-08 (0.2.50): venue-фільтри інструмента (stepSize/minQty/
    # minNotional з реєстру exchangeInfo). Гаманець лишається чистим
    # ledger-ом: фільтри передає викликач; без них — колишня 8dp-семантика,
    # а execution payload чесно маркує venue_filters_applied=false.
    @staticmethod
    def _validate_venue_filter(value, label: str) -> Decimal | None:
        if value is None:
            return None
        if not isinstance(value, Decimal) or not value.is_finite() or value <= 0:
            raise WalletError(f"Некоректне значення фільтра інструмента ({label}).")
        return value

    @staticmethod
    def _floor_to_step(quantity: Decimal, step: Decimal) -> Decimal:
        return (quantity / step).to_integral_value(rounding=ROUND_FLOOR) * step

    def _check_venue_minimums(self, symbol: str, quantity: Decimal, price: Decimal,
                              min_qty: Decimal | None, min_notional: Decimal | None) -> None:
        if min_qty is not None and quantity < min_qty:
            raise WalletError(
                f"Кількість ({format(quantity, 'f')} {symbol}) менша за біржовий "
                f"мінімум minQty={format(min_qty, 'f')} (venue-фільтри).")
        if min_notional is not None and quantity * price < min_notional:
            raise WalletError(
                f"Ноціональна сума менша за біржовий мінімум "
                f"minNotional={format(min_notional, 'f')} USDT (venue-фільтри); "
                "збільште суму операції.")

    @staticmethod
    def _require_positive_decimal(value, label: str) -> Decimal:
        if not isinstance(value, Decimal) or not value.is_finite() or value <= 0:
            raise WalletError(f"{label} має бути додатним скінченним Decimal.")
        return value

    @staticmethod
    def _parse_trade_memo(memo_text: str) -> PaperTradeResult:
        memo = json.loads(memo_text)
        return PaperTradeResult(
            side=memo["side"], symbol=memo["symbol"], price=Decimal(memo["price"]),
            quantity=Decimal(memo["quantity"]), gross_notional_usdt=Decimal(memo["gross"]),
            fee_usdt=Decimal(memo["fee"]), fee_rate=Decimal(memo["fee_rate"]),
            cash_change_usdt=Decimal(memo["cash_change"]),
            cost_basis_released_usdt=Decimal(memo["basis"]) if memo["basis"] is not None else None,
            realized_gross_pnl_usdt=Decimal(memo["realized"]) if memo["realized"] is not None else None,
            idempotency_key=memo["key"], replayed=False,
            fee_asset=str(memo.get("fee_asset") or "USDT"),
            fee_bnb=Decimal(str(memo.get("fee_bnb") or "0")),
            fee_base=Decimal(str(memo.get("fee_base") or "0")),
        )

    def _replay_trade(self, trade_key: str, expected_kind: str, *,
                      symbol: str | None = None, amount: Decimal | None = None,
                      quantity: Decimal | None = None) -> PaperTradeResult | None:
        """Idempotent replay with a request fingerprint (RA-07, 0.2.50).

        Same key + same parameters -> the original trade, replayed.
        Same key + different symbol/amount/quantity -> WalletError
        (409 on the API): the client must never receive a silent
        "success" for a different operation than the one requested.
        Price is deliberately NOT part of the fingerprint: a retry
        after a timeout legitimately re-quotes at a fresh price, while
        symbol and amount are what the caller actually asked for.
        Legacy memos without ``request_amount`` (pre-0.2.50 buys) verify
        by symbol only — their exact amount cannot be reconstructed
        from the rounded fill. Sells verify by the memo quantity,
        which always equals the requested quantity.
        """
        for entry in self._ledger.entries():
            if entry.idempotency_key != trade_key:
                continue
            if entry.kind != expected_kind:
                raise WalletError("Ключ ідемпотентності вже використано для іншої операції.")
            try:
                result = self._parse_trade_memo(entry.memo)
                raw_memo = json.loads(entry.memo)
            except (KeyError, TypeError, ValueError, ArithmeticError) as exc:
                raise WalletError("Запис попередньої угоди пошкоджено; повторне виконання заблоковано.") from exc
            mismatch = symbol is not None and raw_memo.get("symbol") != symbol
            if not mismatch and amount is not None and isinstance(raw_memo.get("request_amount"), str):
                try:
                    mismatch = Decimal(raw_memo["request_amount"]) != amount
                except (ArithmeticError, ValueError):
                    mismatch = True
            if not mismatch and quantity is not None:
                try:
                    mismatch = Decimal(raw_memo.get("quantity", "")) != quantity
                except (ArithmeticError, ValueError, TypeError):
                    mismatch = True
            if mismatch:
                raise WalletError(
                    "Ключ ідемпотентності вже використано з іншими параметрами операції "
                    "(інший символ або сума). Повторіть запит із новим ключем.")
            return replace(result, replayed=True)
        return None

    @staticmethod
    def _net_realized(result: PaperTradeResult,
                      allocated_buy_fee: Decimal | None = None) -> tuple[Decimal | None, Decimal | None]:
        """AUD-04 single net definition: gross − sell fee − allocated buy fee."""
        basis = result.cost_basis_released_usdt
        gross = result.realized_gross_pnl_usdt
        if gross is None or basis is None or basis <= 0:
            return None, None
        allocated = allocated_buy_fee or Decimal("0")
        net = gross - result.fee_usdt - allocated
        with localcontext() as context:
            context.prec = 50
            pct = net / (basis + allocated) * Decimal("100")
        return net, pct

    def _buy_fee_allocation(self, entries) -> tuple[Decimal, Decimal, Decimal]:
        """(розподілені вхідні комісії, нерозподілені, комісії продажів) по журналу.

        Вхідні комісії розподіляються пропорційно проданій кількості
        (той самий середньозважений принцип, що й собівартість): частка
        продажу = buy_fees × sold_after / bought_total; при повному
        закритті залишок округлення добирається до повної суми.
        """
        state: dict[str, dict[str, Decimal]] = {}
        sell_fees_total = Decimal("0")
        with localcontext() as context:
            context.prec = 50
            for entry in entries:
                if entry.kind not in TRADE_KINDS:
                    continue
                try:
                    result = self._parse_trade_memo(entry.memo)
                except (KeyError, TypeError, ValueError, ArithmeticError) as exc:
                    raise WalletError("Запис попередньої угоди пошкоджено; розподіл комісій заблоковано.") from exc
                slot = state.setdefault(result.symbol, {
                    "bought": Decimal("0"), "buy_fees": Decimal("0"),
                    "sold": Decimal("0"), "allocated": Decimal("0"),
                })
                if result.side == "BUY":
                    slot["bought"] += result.quantity
                    slot["buy_fees"] += result.fee_usdt
                else:
                    sell_fees_total += result.fee_usdt
                    sold_after = slot["sold"] + result.quantity
                    if slot["bought"] > 0:
                        if sold_after >= slot["bought"]:
                            slot["allocated"] = slot["buy_fees"]  # добір залишку
                        else:
                            slot["allocated"] = slot["buy_fees"] * sold_after / slot["bought"]
                    slot["sold"] = sold_after
            allocated_total = sum((s["allocated"] for s in state.values()), Decimal("0"))
            open_total = sum((s["buy_fees"] - s["allocated"] for s in state.values()), Decimal("0"))
        return allocated_total, open_total, sell_fees_total

    def ledger_head_token(self) -> tuple[int, int]:
        """DIAG-001r (0.2.88): токен голови леджера для display-кешів."""
        with self._lock:
            return self._ledger.head_token()

    def trade_history(self) -> tuple[TradeRecord, ...]:
        """All executed paper trades from the journal, newest first.

        Read-only: reconstructs each trade from its stored memo (the same
        parser as idempotent replay) and attaches the journal timestamp.
        An uninitialized/empty journal yields an empty tuple.
        """
        with self._lock:
            # DIAG-001r: повторні виклики без нових записів віддають кеш
            # (токен змінюється кожним post'ом — історія завжди свіжа
            # після угод; snapshot()/торгівля кеш не чіпають).
            token = self._ledger.head_token()
            if self._trade_history_cache is not None \
                    and self._trade_history_cache[0] == token:
                return self._trade_history_cache[1]
            entries = self._ledger.entries()
            if not entries:
                self._trade_history_cache = (token, ())
                return ()
            self._require_known_journal(entries)
            records: list[TradeRecord] = []
            # AUD-04: розподіл вхідних комісій у хронологічному порядку.
            buy_state: dict[str, dict[str, Decimal]] = {}
            with localcontext() as context:
                context.prec = 50
                for entry in entries[1:]:
                    try:
                        result = self._parse_trade_memo(entry.memo)
                    except (KeyError, TypeError, ValueError, ArithmeticError) as exc:
                        raise WalletError("Запис попередньої угоди пошкоджено; історію заблоковано.") from exc
                    allocated_now: Decimal | None = None
                    slot = buy_state.setdefault(result.symbol, {
                        "bought": Decimal("0"), "buy_fees": Decimal("0"),
                        "sold": Decimal("0"), "allocated": Decimal("0"),
                    })
                    if result.side == "BUY":
                        slot["bought"] += result.quantity
                        slot["buy_fees"] += result.fee_usdt
                    else:
                        sold_after = slot["sold"] + result.quantity
                        if slot["bought"] > 0:
                            target = (slot["buy_fees"] if sold_after >= slot["bought"]
                                      else slot["buy_fees"] * sold_after / slot["bought"])
                            allocated_now = target - slot["allocated"]
                            slot["allocated"] = target
                        slot["sold"] = sold_after
                    net, pct = self._net_realized(result, allocated_now)
                    records.append(TradeRecord(
                        side=result.side, symbol=result.symbol, price=result.price,
                        quantity=result.quantity, gross_notional_usdt=result.gross_notional_usdt,
                        fee_usdt=result.fee_usdt, cash_change_usdt=result.cash_change_usdt,
                        cost_basis_released_usdt=result.cost_basis_released_usdt,
                        realized_gross_pnl_usdt=result.realized_gross_pnl_usdt,
                        realized_net_pnl_usdt=net, realized_pnl_pct=pct,
                        created_at=entry.created_at, idempotency_key=result.idempotency_key,
                        allocated_buy_fee_usdt=allocated_now,
                        fee_asset=result.fee_asset, fee_bnb=result.fee_bnb,
                        fee_base=result.fee_base,
                    ))
            result = tuple(reversed(records))
            self._trade_history_cache = (token, result)
            return result

    def lookup_trade(self, trade_key: str, expected_kind: str) -> PaperTradeResult | None:
        """Read-only replay lookup (Stage 06: risk gate must not block a replay).

        An idempotent replay of an already-executed trade is not a new
        entry, so the risk gate checks this before blocking anything.
        A key used for the other side still raises WalletError here.
        """
        if expected_kind not in TRADE_KINDS:
            raise WalletError(f"Невідомий вид операції: {expected_kind!r}.")
        with self._lock:
            # Ledger keys carry the wallet's "paper-trade:" prefix (see buy/sell).
            return self._replay_trade(f"paper-trade:{trade_key}", expected_kind)

    @staticmethod
    def _trade_memo(result: PaperTradeResult, request_amount: Decimal | None = None) -> str:
        memo = {
            "v": 1, "side": result.side, "symbol": result.symbol,
            "price": format(result.price, "f"), "quantity": format(result.quantity, "f"),
            "gross": format(result.gross_notional_usdt, "f"), "fee": format(result.fee_usdt, "f"),
            "fee_rate": format(result.fee_rate, "f"), "cash_change": format(result.cash_change_usdt, "f"),
            "basis": format(result.cost_basis_released_usdt, "f") if result.cost_basis_released_usdt is not None else None,
            "realized": format(result.realized_gross_pnl_usdt, "f") if result.realized_gross_pnl_usdt is not None else None,
            "key": result.idempotency_key,
            "fee_asset": result.fee_asset, "fee_bnb": format(result.fee_bnb, "f"),
            "fee_base": format(result.fee_base, "f"),
        }
        if request_amount is not None:
            # RA-07: відбиток запитуваної суми (без ціни) для звірки replay.
            memo["request_amount"] = format(request_amount, "f")
        return json.dumps(memo, separators=(",", ":"), sort_keys=True)

    def _post_trade(self, kind: str, trade_key: str, postings, result: PaperTradeResult,
                    request_amount: Decimal | None = None) -> PaperTradeResult:
        self._create_snapshot()
        try:
            self._ledger.post(trade_key, kind, postings,
                              memo=self._trade_memo(result, request_amount))
        except LedgerError as exc:
            raise WalletError(str(exc)) from exc
        self._create_snapshot(after_write=True)
        return result

    def buy_market(self, symbol: str, amount_usdt: Decimal, price: Decimal,
                   fee_policy: FeePolicy, idempotency_key: str,
                   request_amount_usdt: Decimal | None = None,
                   quantity_step: Decimal | None = None,
                   min_qty: Decimal | None = None,
                   min_notional: Decimal | None = None,
                   liquidity: Liquidity = Liquidity.TAKER,
                   fee_asset: FeeAsset = FeeAsset.QUOTE,
                   bnb_quote_price: Decimal | None = None,
                   bnb_price_source: str | None = None,
                   bnb_price_as_of: str | None = None) -> PaperTradeResult:
        """Spend up to ``amount_usdt`` (fee included) at an explicit ask price.

        ``request_amount_usdt`` (RA-07): the caller-level amount the
        idempotency fingerprint is checked against. Defaults to
        ``amount_usdt``; the API layer passes the originally requested
        sum because the effective spend can differ after a partial
        book-walk fill, and a retry must still replay honestly.
        """
        symbol, price, idempotency_key = self._validate_trade_inputs(symbol, price, idempotency_key)
        amount_usdt = self._require_positive_decimal(amount_usdt, "Сума купівлі")
        fingerprint = (self._require_positive_decimal(request_amount_usdt, "Сума запиту купівлі")
                       if request_amount_usdt is not None else amount_usdt)
        quantity_step = self._validate_venue_filter(quantity_step, "stepSize")
        min_qty = self._validate_venue_filter(min_qty, "minQty")
        min_notional = self._validate_venue_filter(min_notional, "minNotional")
        trade_key = f"paper-trade:{idempotency_key}"
        with self._lock:
            replayed = self._replay_trade(trade_key, TRADE_BUY_KIND,
                                          symbol=symbol, amount=fingerprint)
            if replayed is not None:
                return replayed
            entries = self._ledger.entries()
            if not self._require_known_journal(entries):
                raise WalletError("Віртуальний рахунок ще не створено; спочатку задайте початковий баланс.")
            cash = self._ledger.balance(_CASH_ACCOUNT, "USDT")
            if amount_usdt > cash:
                raise WalletError("Недостатньо віртуальних USDT на рахунку для цієї купівлі.")
            rate = fee_policy.rate_for(liquidity)
            with localcontext() as context:
                context.prec = 50
                # FEE-001 (0.7.0): за комісії в BNB уся сума йде в ноціональ;
                # движок за браку BNB відкотить комісію в базовий актив.
                target_notional = (amount_usdt if fee_asset is FeeAsset.BNB
                                   else amount_usdt / (Decimal("1") + rate))
                quantity = (target_notional / price).quantize(_QUANTUM_8DP, rounding=ROUND_DOWN)
            if quantity_step is not None:
                # RA-08: кількість кратна біржовому кроку (ROUND_DOWN —
                # списуємо не більше, ніж просили).
                quantity = self._floor_to_step(quantity, quantity_step)
            if quantity <= 0:
                raise WalletError("Сума купівлі надто мала для цієї ціни.")
            self._check_venue_minimums(symbol, quantity, price, min_qty, min_notional)
            bnb_balance = (self._ledger.balance("ASSET:SPOT:BNBUSDT", "BNBUSDT")
                           if fee_asset is FeeAsset.BNB else None)
            try:
                fill = Fill(quantity, price, liquidity, fee_asset=fee_asset,
                            bnb_quote_price=bnb_quote_price,
                            bnb_price_source=bnb_price_source,
                            bnb_price_as_of=bnb_price_as_of,
                            bnb_balance=bnb_balance)
                fee = calculate_fill_fee(fill, fee_policy)
            except FeeCalculationError as exc:
                raise WalletError(str(exc)) from exc
            notional = fee.quote_notional
            effective = fee.fee_asset
            fee_equiv_q, fee_bnb_q, fee_base_q = _quantized_fee_amounts(
                fee, price, bnb_quote_price)
            if effective is FeeAsset.BNB:
                received, basis_usdt, total = quantity, notional, notional
            elif effective is FeeAsset.BASE:
                received = quantity - fee_base_q
                if received <= 0:
                    raise WalletError("Комісія в базовому активі перевищує кількість купівлі.")
                # Базис — чиста ціна отриманої кількості; комісія рахується
                # окремо (AUD-04), щоб не подвоїти її в чистому результаті.
                basis_usdt = notional - fee_equiv_q
                total = notional
            else:
                received, basis_usdt = quantity, notional
                total = notional + fee_equiv_q
            if total > cash:  # defensive: quantization can only lower the debit
                raise WalletError("Недостатньо віртуальних USDT на рахунку для цієї купівлі.")
            postings = [
                Posting(f"ASSET:COST:{symbol}", AccountType.ASSET, "USDT", debit=basis_usdt),
                Posting(f"ASSET:SPOT:{symbol}", AccountType.ASSET, symbol, debit=received),
                Posting(f"SETTLEMENT:SPOT:{symbol}", AccountType.LIABILITY, symbol, credit=quantity),
                Posting(_CASH_ACCOUNT, AccountType.ASSET, "USDT", credit=total),
            ]
            if effective is FeeAsset.BASE and fee_base_q > 0:
                # Подвійне відображення валютами: fee_base — монетою, еквівалент —
                # USDT-витратою (snapshot trading_fees_paid читає саме її);
                # кожен валютний блок Ledger лишається збалансованим окремо.
                # FEE-003: це ОДНА економічна комісія в двох валютних ключах,
                # звітність USDT рахує її рівно один раз (див. тести).
                postings.insert(1, Posting(_FEES_ACCOUNT, AccountType.EXPENSE, symbol,
                                           debit=fee_base_q))
                postings.append(Posting(_FEES_ACCOUNT, AccountType.EXPENSE, "USDT",
                                        debit=fee_equiv_q))
            elif effective is FeeAsset.BNB and fee_bnb_q > 0:
                # NB: холдинг BNB у цьому журналі рахується у валютному токені
                # пари "BNBUSDT" (як і будь-який базовий актив) — проводки
                # комісії мусять бути в тій самій валюті, щоб Ledger збалансувався.
                postings.insert(1, Posting(_FEES_ACCOUNT, AccountType.EXPENSE, "BNBUSDT",
                                           debit=fee_bnb_q))
                postings.append(Posting("ASSET:SPOT:BNBUSDT", AccountType.ASSET, "BNBUSDT",
                                        credit=fee_bnb_q))
            elif fee_equiv_q > 0:
                postings.insert(1, Posting(_FEES_ACCOUNT, AccountType.EXPENSE, "USDT", debit=fee_equiv_q))
            result = PaperTradeResult(
                side="BUY", symbol=symbol, price=price, quantity=received,
                gross_notional_usdt=notional, fee_usdt=fee_equiv_q,
                fee_rate=fee.applied_rate, cash_change_usdt=-total,
                cost_basis_released_usdt=None, realized_gross_pnl_usdt=None,
                idempotency_key=idempotency_key,
                fee_asset=("BNB" if effective is FeeAsset.BNB
                           else "BASE" if effective is FeeAsset.BASE else "USDT"),
                fee_bnb=fee_bnb_q, fee_base=fee_base_q,
            )
            return self._post_trade(TRADE_BUY_KIND, trade_key, postings, result,
                                    request_amount=fingerprint)

    def sell_market(self, symbol: str, quantity: Decimal, price: Decimal,
                    fee_policy: FeePolicy, idempotency_key: str,
                    quantity_step: Decimal | None = None,
                    min_qty: Decimal | None = None,
                    min_notional: Decimal | None = None,
                    liquidity: Liquidity = Liquidity.TAKER,
                    fee_asset: FeeAsset = FeeAsset.QUOTE,
                    bnb_quote_price: Decimal | None = None,
                    bnb_price_source: str | None = None,
                    bnb_price_as_of: str | None = None) -> PaperTradeResult:
        """Sell an exact held ``quantity`` at an explicit bid price."""
        symbol, price, idempotency_key = self._validate_trade_inputs(symbol, price, idempotency_key)
        quantity = self._require_positive_decimal(quantity, "Кількість для продажу")
        quantity_step = self._validate_venue_filter(quantity_step, "stepSize")
        min_qty = self._validate_venue_filter(min_qty, "minQty")
        min_notional = self._validate_venue_filter(min_notional, "minNotional")
        if quantity_step is not None:
            # RA-08: продаж квантується до кроку ДО replay-звірки, щоб
            # відбиток (memo quantity) збігався з фактично проданим.
            # Некратний залишок лишається пилом позиції — як на біржі.
            quantity = self._floor_to_step(quantity, quantity_step)
            if quantity <= 0:
                raise WalletError("Кількість продажу надто мала для кроку інструмента (venue-фільтри).")
        trade_key = f"paper-trade:{idempotency_key}"
        with self._lock:
            replayed = self._replay_trade(trade_key, TRADE_SELL_KIND,
                                          symbol=symbol, quantity=quantity)
            if replayed is not None:
                return replayed
            # Мінімуми — після replay: повтор тієї самої операції повертає
            # оригінал, навіть якщо ціна з рушила ноціональ нижче порогу.
            self._check_venue_minimums(symbol, quantity, price, min_qty, min_notional)
            entries = self._ledger.entries()
            if not self._require_known_journal(entries):
                raise WalletError("Віртуальний рахунок ще не створено; спочатку задайте початковий баланс.")
            holdings = self._ledger.balance(f"ASSET:SPOT:{symbol}", symbol)
            if quantity > holdings:
                raise WalletError("Недостатньо криптовалюти цієї монети на рахунку для продажу.")
            cost_total = self._ledger.balance(f"ASSET:COST:{symbol}", "USDT")
            bnb_balance = None
            if fee_asset is FeeAsset.BNB:
                # Для самої BNB-монети комісія списується після продажу:
                # доступний для неї запас — залишок після кількості угоди.
                bnb_balance = (max(holdings - quantity, Decimal("0")) if symbol == "BNBUSDT"
                               else self._ledger.balance("ASSET:SPOT:BNBUSDT", "BNBUSDT"))
            try:
                fill = Fill(quantity, price, liquidity, fee_asset=fee_asset,
                            bnb_quote_price=bnb_quote_price,
                            bnb_price_source=bnb_price_source,
                            bnb_price_as_of=bnb_price_as_of,
                            bnb_balance=bnb_balance)
                fee = calculate_fill_fee(fill, fee_policy)
            except FeeCalculationError as exc:
                raise WalletError(str(exc)) from exc
            gross = fee.quote_notional
            effective = fee.fee_asset
            fee_usdt, fee_bnb_q, fee_base_q = _quantized_fee_amounts(
                fee, price, bnb_quote_price)
            if quantity == holdings:
                basis = cost_total  # release everything: no rounding dust remains
            else:
                with localcontext() as context:
                    context.prec = 50
                    basis = (cost_total * quantity / holdings).quantize(_QUANTUM_8DP, rounding=ROUND_HALF_UP)
                if basis > cost_total:
                    basis = cost_total
            with localcontext() as context:
                context.prec = 50
                realized_gross = gross - basis
            # FEE-001 (0.7.0): за комісії в BNB готівка отримує повний брутто,
            # комісія сходить окремим списанням BNB; USDT-еквівалент і далі в
            # fee_usdt (чистий результат AUD-04 — та сама економіка).
            net_cash = gross if effective is FeeAsset.BNB else gross - fee_usdt
            postings = []
            if net_cash > 0:
                postings.append(Posting(_CASH_ACCOUNT, AccountType.ASSET, "USDT", debit=net_cash))
            if effective is FeeAsset.BNB and fee_bnb_q > 0:
                postings.append(Posting(_FEES_ACCOUNT, AccountType.EXPENSE, "BNBUSDT", debit=fee_bnb_q))
                postings.append(Posting("ASSET:SPOT:BNBUSDT", AccountType.ASSET, "BNBUSDT",
                                        credit=fee_bnb_q))
            elif fee_usdt > 0:
                postings.append(Posting(_FEES_ACCOUNT, AccountType.EXPENSE, "USDT", debit=fee_usdt))
                if effective is FeeAsset.BASE and fee_base_q > 0:
                    postings.append(Posting(_FEES_ACCOUNT, AccountType.EXPENSE, symbol,
                                            debit=fee_base_q))
            if basis > 0:
                postings.append(Posting(f"ASSET:COST:{symbol}", AccountType.ASSET, "USDT", credit=basis))
            if realized_gross > 0:
                postings.append(Posting(_REALIZED_INCOME_ACCOUNT, AccountType.INCOME, "USDT", credit=realized_gross))
            elif realized_gross < 0:
                postings.append(Posting(_REALIZED_LOSS_ACCOUNT, AccountType.EXPENSE, "USDT", debit=-realized_gross))
            postings.append(Posting(f"ASSET:SPOT:{symbol}", AccountType.ASSET, symbol, credit=quantity))
            settle_release = (quantity - fee_base_q if effective is FeeAsset.BASE
                                else quantity)
            postings.append(Posting(f"SETTLEMENT:SPOT:{symbol}", AccountType.LIABILITY, symbol, debit=settle_release))
            if len(postings) < 2:
                raise WalletError("Не вдалося сформувати проводки продажу.")
            result = PaperTradeResult(
                side="SELL", symbol=symbol, price=price, quantity=quantity,
                gross_notional_usdt=gross, fee_usdt=fee_usdt, fee_rate=fee.applied_rate,
                cash_change_usdt=net_cash, cost_basis_released_usdt=basis,
                realized_gross_pnl_usdt=realized_gross, idempotency_key=idempotency_key,
                fee_asset=("BNB" if effective is FeeAsset.BNB
                           else "BASE" if effective is FeeAsset.BASE else "USDT"),
                fee_bnb=fee_bnb_q, fee_base=fee_base_q,
            )
            return self._post_trade(TRADE_SELL_KIND, trade_key, postings, result)


APP_DATA_DIRECTORY_NAME = "Crypto AI Scalper Pro 2 Z"
DATA_DIR_ENV = "CRYPTO_AI_SCALPER_DATA_DIR"


def default_data_dir() -> Path:
    """User-data directory outside the installation folder (spec section 09)."""
    override = os.getenv(DATA_DIR_ENV, "").strip()
    if override:
        return Path(override).expanduser()
    if sys.platform.startswith("win"):
        local_app_data = os.getenv("LOCALAPPDATA", "").strip()
        base = Path(local_app_data) if local_app_data else Path.home() / "AppData" / "Local"
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        xdg = os.getenv("XDG_DATA_HOME", "").strip()
        base = Path(xdg).expanduser() if xdg else Path.home() / ".local" / "share"
    return base / APP_DATA_DIRECTORY_NAME


def open_spot_paper_wallet(data_dir: str | Path | None = None) -> SpotPaperWallet:
    """Open (creating if needed) the persistent paper-wallet ledger in user data."""
    root = Path(data_dir).expanduser() if data_dir is not None else default_data_dir()
    snapshot_directory = root / "snapshots"
    snapshot_directory.mkdir(parents=True, exist_ok=True)
    return SpotPaperWallet(Ledger(root / "paper-ledger.sqlite3"), snapshot_directory)
