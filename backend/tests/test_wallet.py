from decimal import Decimal
from types import SimpleNamespace

import pytest

from backend.app.ledger import Ledger, LedgerError
from backend.app.wallet import SpotPaperWallet, WalletError


def test_spot_paper_wallet_starts_empty_and_accepts_one_explicit_virtual_balance(tmp_path):
    ledger = Ledger(tmp_path / "paper.sqlite3")
    wallet = SpotPaperWallet(ledger, tmp_path / "backups")
    assert wallet.snapshot().initialized is False
    assert wallet.snapshot().available == Decimal("0")

    opened = wallet.initialize(Decimal("2500.12500001"))
    assert opened.initialized is True
    assert opened.quote_asset == "USDT"
    assert opened.cash == Decimal("2500.12500001")
    assert opened.reserved == Decimal("0")
    assert opened.available == Decimal("2500.12500001")
    assert len(ledger.entries()) == 1
    assert ledger.audit().balanced is True
    backups = sorted((tmp_path / "backups").glob("spot-paper-*.sqlite3"))
    assert len(backups) == 2
    before_write = Ledger(backups[0])
    assert before_write.entries() == []  # Pre-write snapshot is the recoverable prior state.
    before_write.close()
    after_write = Ledger(backups[1])
    assert len(after_write.entries()) == 1
    assert after_write.balance("ASSET:SPOT:CASH", "USDT") == Decimal("2500.12500001")
    after_write.close()
    with pytest.raises(LedgerError, match="перезапис заборонений"):
        ledger.backup(backups[0])
    ledger.close()

    reopened_ledger = Ledger(tmp_path / "paper.sqlite3")
    reopened_wallet = SpotPaperWallet(reopened_ledger, tmp_path / "backups")
    assert reopened_wallet.snapshot().available == Decimal("2500.12500001")
    reopened_ledger.close()


def test_wallet_initialization_is_idempotent_and_does_not_allow_reset_or_top_up(tmp_path):
    ledger = Ledger(tmp_path / "idempotent-paper.sqlite3")
    wallet = SpotPaperWallet(ledger, tmp_path / "backups")
    first = wallet.initialize(Decimal("100"))
    repeated = wallet.initialize(Decimal("100"))
    assert repeated == first
    assert len(ledger.entries()) == 1
    assert len(list((tmp_path / "backups").glob("spot-paper-*.sqlite3"))) == 2
    with pytest.raises(WalletError):
        wallet.initialize(Decimal("200"))
    assert wallet.snapshot().cash == Decimal("100")
    assert len(ledger.entries()) == 1
    ledger.close()


@pytest.mark.parametrize("amount", [Decimal("0"), Decimal("-1"), Decimal("NaN"), 100, "100"])
def test_wallet_rejects_invalid_or_non_decimal_opening_amounts(tmp_path, amount):
    ledger = Ledger(tmp_path / "invalid-paper.sqlite3")
    wallet = SpotPaperWallet(ledger, tmp_path / "backups")
    with pytest.raises(WalletError):
        wallet.initialize(amount)
    assert ledger.entries() == []
    ledger.close()


def test_wallet_refuses_unrecognized_preexisting_journal_entries(tmp_path):
    from backend.app.ledger import AccountType, Posting

    ledger = Ledger(tmp_path / "foreign-journal.sqlite3")
    ledger.post("other:001", "UNRELATED", [
        Posting("ASSET:SPOT:CASH", AccountType.ASSET, "USDT", debit=Decimal("5")),
        Posting("EQUITY:OPENING", AccountType.EQUITY, "USDT", credit=Decimal("5")),
    ])
    wallet = SpotPaperWallet(ledger, tmp_path / "backups")
    with pytest.raises(WalletError, match="поза початковою"):
        wallet.initialize(Decimal("10"))
    ledger.close()


@pytest.mark.parametrize(
    ("cash", "reserved", "expected_available"),
    [
        ("1000", "0", "1000"),
        ("900", "100", "900"),
        ("400", "600", "400"),
        ("0", "1000", "0"),
    ],
)
def test_separate_reserved_account_is_not_subtracted_from_available_cash(
    tmp_path, cash, reserved, expected_available,
):
    class SeparateAccountsLedger:
        database_path = tmp_path / "separate-accounts.sqlite3"

        def entries(self):
            return [SimpleNamespace(idempotency_key="paper-wallet:spot:opening:v1", kind="PAPER_OPENING")]

        def audit(self):
            return SimpleNamespace(balanced=True)

        def balance(self, account, asset):
            assert asset == "USDT"
            return Decimal(cash) if account == "ASSET:SPOT:CASH" else Decimal(reserved)

        def balances(self):
            return {
                ("ASSET:SPOT:CASH", "USDT"): Decimal(cash),
                ("ASSET:SPOT:RESERVED", "USDT"): Decimal(reserved),
            }

    wallet = SpotPaperWallet(SeparateAccountsLedger(), tmp_path / "backups")
    snapshot = wallet.snapshot()
    assert snapshot.cash == Decimal(cash)
    assert snapshot.reserved == Decimal(reserved)
    assert snapshot.available == Decimal(expected_available)
