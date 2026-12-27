"""Independent ledger golden vectors: expected balances are fixed here, not computed from ledger code."""
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal, localcontext
from fractions import Fraction
import sqlite3

import pytest

from backend.app.ledger import AccountType, IdempotencyConflict, Ledger, LedgerError, Posting


def opening_entry(key: str = "seed:spot:001") -> list[Posting]:
    return [
        Posting("ASSET:SPOT:CASH", AccountType.ASSET, "USDT", debit=Decimal("1000.00")),
        Posting("EQUITY:OPENING", AccountType.EQUITY, "USDT", credit=Decimal("1000.00")),
    ]


def test_head_token_changes_with_every_post(tmp_path):
    # DIAG-001r (0.2.88): токен голови журналу = (кількість, max id);
    # стабільний без нових записів та при ідемпотентному повторі.
    ledger = Ledger(tmp_path / "head-token.sqlite3")
    empty = ledger.head_token()
    assert empty == (0, 0)
    assert ledger.head_token() == empty
    ledger.post("seed:spot:001", "OPENING", opening_entry())
    after_first = ledger.head_token()
    assert after_first[0] == 1 and after_first[1] > empty[1]
    ledger.post("seed:spot:001", "OPENING", opening_entry())  # replay: без нового запису
    assert ledger.head_token() == after_first
    ledger.post("reserve:001", "INTERNAL_TRANSFER", [
        Posting("ASSET:SPOT:RESERVED", AccountType.ASSET, "USDT", debit=Decimal("0.10000001")),
        Posting("ASSET:SPOT:CASH", AccountType.ASSET, "USDT", credit=Decimal("0.10000001")),
    ])
    after_second = ledger.head_token()
    assert after_second[0] == 2 and after_second[1] > after_first[1]
    ledger.close()


def test_golden_opening_and_internal_reservation_preserve_exact_balances(tmp_path):
    ledger = Ledger(tmp_path / "paper-ledger.sqlite3")
    ledger.post("seed:spot:001", "OPENING", opening_entry())
    ledger.post("reserve:001", "INTERNAL_TRANSFER", [
        Posting("ASSET:SPOT:RESERVED", AccountType.ASSET, "USDT", debit=Decimal("0.10000001")),
        Posting("ASSET:SPOT:CASH", AccountType.ASSET, "USDT", credit=Decimal("0.10000001")),
    ])

    # Golden values are independently specified in this test.
    assert ledger.balance("ASSET:SPOT:CASH", "USDT") == Decimal("999.89999999")
    assert ledger.balance("ASSET:SPOT:RESERVED", "USDT") == Decimal("0.10000001")
    assert ledger.balance("EQUITY:OPENING", "USDT") == Decimal("1000.00")
    assert ledger.balance("ASSET:SPOT:CASH", "USDT") + ledger.balance("ASSET:SPOT:RESERVED", "USDT") == Decimal("1000.00000000")
    assert ledger.audit().balanced is True
    ledger.close()


def test_posting_is_idempotent_and_conflicting_reuse_is_rejected(tmp_path):
    ledger = Ledger(tmp_path / "idempotency.sqlite3")
    entry = ledger.post("seed:spot:001", "OPENING", opening_entry())
    duplicate = ledger.post("seed:spot:001", "OPENING", opening_entry())
    assert duplicate.entry_id == entry.entry_id
    assert len(ledger.entries()) == 1
    assert ledger.balance("ASSET:SPOT:CASH", "USDT") == Decimal("1000.00")

    changed = [
        Posting("ASSET:SPOT:CASH", AccountType.ASSET, "USDT", debit=Decimal("999")),
        Posting("EQUITY:OPENING", AccountType.EQUITY, "USDT", credit=Decimal("999")),
    ]
    with pytest.raises(IdempotencyConflict):
        ledger.post("seed:spot:001", "OPENING", changed)
    assert len(ledger.entries()) == 1
    ledger.close()


def test_idempotency_treats_equivalent_decimal_scales_as_same_financial_payload(tmp_path):
    ledger = Ledger(tmp_path / "idempotent-scale.sqlite3")
    original = ledger.post("scale:key:001", "OPENING", [
        Posting("ASSET:SPOT:CASH", AccountType.ASSET, "USDT", debit=Decimal("1000")),
        Posting("EQUITY:OPENING", AccountType.EQUITY, "USDT", credit=Decimal("1000")),
    ])
    repeated = ledger.post("scale:key:001", "OPENING", [
        Posting("EQUITY:OPENING", AccountType.EQUITY, "USDT", credit=Decimal("1000.00")),
        Posting("ASSET:SPOT:CASH", AccountType.ASSET, "USDT", debit=Decimal("1000.00")),
    ])
    assert repeated.entry_id == original.entry_id
    assert len(ledger.entries()) == 1
    assert ledger.balance("ASSET:SPOT:CASH", "USDT") == Decimal("1000")
    assert ledger.audit().balanced
    ledger.close()


def test_idempotency_is_independent_of_posting_order_and_concurrent_duplicates(tmp_path):
    database = tmp_path / "concurrent.sqlite3"
    first = Ledger(database)
    second = Ledger(database)
    postings = opening_entry()
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(
            lambda item: item[0].post("seed:spot:001", "OPENING", item[1]),
            [(first, postings), (second, list(reversed(postings)))],
        ))
    assert results[0].entry_id == results[1].entry_id
    assert len(first.entries()) == 1
    assert first.balance("ASSET:SPOT:CASH", "USDT") == Decimal("1000.00")
    first.close()
    second.close()


def test_debit_credit_balance_is_checked_per_asset_for_multi_asset_entry(tmp_path):
    ledger = Ledger(tmp_path / "multi-asset.sqlite3")
    entry = ledger.post("seed:multi:001", "OPENING", [
        Posting("ASSET:SPOT:CASH", AccountType.ASSET, "BTC", debit=Decimal("0.12500000")),
        Posting("EQUITY:OPENING", AccountType.EQUITY, "BTC", credit=Decimal("0.12500000")),
        Posting("ASSET:SPOT:CASH", AccountType.ASSET, "USDT", debit=Decimal("250.75")),
        Posting("EQUITY:OPENING", AccountType.EQUITY, "USDT", credit=Decimal("250.75")),
    ])
    assert len(entry.postings) == 4
    assert ledger.balance("ASSET:SPOT:CASH", "BTC") == Decimal("0.12500000")
    assert ledger.balance("ASSET:SPOT:CASH", "USDT") == Decimal("250.75")
    ledger.close()


def test_unbalanced_or_malformed_entry_writes_nothing(tmp_path):
    ledger = Ledger(tmp_path / "atomic.sqlite3")
    invalid_entries = [
        [Posting("ASSET:SPOT:CASH", AccountType.ASSET, "USDT", debit=Decimal("10")),
         Posting("EQUITY:OPENING", AccountType.EQUITY, "USDT", credit=Decimal("9"))],
        [Posting("ASSET:SPOT:CASH", AccountType.ASSET, "USDT", debit=Decimal("10")),
         Posting("EQUITY:OPENING", AccountType.EQUITY, "BTC", credit=Decimal("10"))],
        [Posting("ASSET:SPOT:CASH", AccountType.ASSET, "USDT", debit=Decimal("0")),
         Posting("EQUITY:OPENING", AccountType.EQUITY, "USDT", credit=Decimal("0"))],
        [Posting("ASSET:SPOT:CASH", AccountType.ASSET, "USDT", debit=Decimal("-1")),
         Posting("EQUITY:OPENING", AccountType.EQUITY, "USDT", credit=Decimal("-1"))],
        [Posting("ASSET:SPOT:CASH", AccountType.ASSET, "USDT", debit=Decimal("NaN")),
         Posting("EQUITY:OPENING", AccountType.EQUITY, "USDT", credit=Decimal("NaN"))],
    ]
    for index, postings in enumerate(invalid_entries):
        with pytest.raises(LedgerError):
            ledger.post(f"invalid:{index}", "TEST", postings)
    assert ledger.entries() == []
    assert ledger.balances() == {}
    ledger.close()


def test_high_precision_decimal_is_preserved_without_float_or_context_rounding(tmp_path):
    amount = Decimal("123456789012345678901234567890.123456789012345678901234")
    ledger = Ledger(tmp_path / "precision.sqlite3")
    ledger.post("precision:001", "OPENING", [
        Posting("ASSET:SPOT:CASH", AccountType.ASSET, "USDT", debit=amount),
        Posting("EQUITY:OPENING", AccountType.EQUITY, "USDT", credit=amount),
    ])
    assert ledger.balance("ASSET:SPOT:CASH", "USDT") == amount
    assert ledger.entries()[0].postings[0].debit == amount
    ledger.close()


@pytest.mark.parametrize(("amount_text", "precision"), [
    ("100000000000000000000.00000001", 28),
    ("100000000000000000000.00000009", 28),
    ("12345678901.123456789012345678", 28),
    ("1234.56789012", 8),
])
def test_normal_balance_never_rounds_signed_values_in_ambient_decimal_context(amount_text, precision):
    amount = Decimal(amount_text)
    with localcontext() as context:
        context.prec = precision
        ledger = Ledger(":memory:")
        ledger.post("open:exact:001", "OPENING", [
            Posting("ASSET:CASH", AccountType.ASSET, "USDT", debit=amount),
            Posting("EQUITY:OPENING", AccountType.EQUITY, "USDT", credit=amount),
        ])
        ledger.post("move:exact:001", "INTERNAL_TRANSFER", [
            Posting("ASSET:RESERVED", AccountType.ASSET, "USDT", debit=amount),
            Posting("ASSET:CASH", AccountType.ASSET, "USDT", credit=amount),
        ])
        ledger.post("debit:exact:001", "INTERNAL_TRANSFER", [
            Posting("EQUITY:OPENING", AccountType.EQUITY, "USDT", debit=amount),
            Posting("LIABILITY:OFFSET", AccountType.LIABILITY, "USDT", credit=amount),
        ])
        assert Fraction(ledger.balance("ASSET:CASH", "USDT")) == Fraction(0)
        assert Fraction(ledger.balance("ASSET:RESERVED", "USDT")) == Fraction(amount)
        assert Fraction(ledger.balance("EQUITY:OPENING", "USDT")) == Fraction(0)
        assert Fraction(ledger.balance("LIABILITY:OFFSET", "USDT")) == Fraction(amount)
        assert ledger.audit().balanced
        ledger.close()


def test_insert_or_replace_cannot_rewrite_journal_headers_or_account_types(tmp_path):
    database = tmp_path / "replace-immutable.sqlite3"
    ledger = Ledger(database)
    entry = ledger.post("deposit:001", "OPENING", opening_entry())
    raw = sqlite3.connect(database)
    raw.execute("PRAGMA recursive_triggers = OFF")

    with pytest.raises(sqlite3.IntegrityError, match="journal entries are immutable"):
        raw.execute(
            "INSERT OR REPLACE INTO journal_entries "
            "(entry_id, idempotency_key, kind, memo, created_at, fingerprint) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (entry.entry_id, "tampered", entry.kind, entry.memo, "2000-01-01", "tampered"),
        )
    with pytest.raises(sqlite3.IntegrityError, match="journal entries are immutable"):
        raw.execute(
            "INSERT OR REPLACE INTO journal_entries "
            "(entry_id, idempotency_key, kind, memo, created_at, fingerprint) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (entry.entry_id + 1, entry.idempotency_key, entry.kind, entry.memo, "2000-01-01", entry.entry_id),
        )
    with pytest.raises(sqlite3.IntegrityError, match="ledger accounts are immutable"):
        raw.execute(
            "INSERT OR REPLACE INTO ledger_accounts(account_code, account_type) VALUES (?, ?)",
            ("ASSET:SPOT:CASH", "LIABILITY"),
        )
    raw.close()

    assert len(ledger.entries()) == 1
    assert ledger.balance("ASSET:SPOT:CASH", "USDT") == Decimal("1000.00")
    assert ledger.audit().balanced
    ledger.close()


def test_rebuild_repairs_projection_and_reopen_recovers_from_immutable_journal(tmp_path):
    database = tmp_path / "recover.sqlite3"
    ledger = Ledger(database)
    ledger.post("seed:spot:001", "OPENING", opening_entry())
    ledger.post("reserve:001", "INTERNAL_TRANSFER", [
        Posting("ASSET:SPOT:RESERVED", AccountType.ASSET, "USDT", debit=Decimal("25.125")),
        Posting("ASSET:SPOT:CASH", AccountType.ASSET, "USDT", credit=Decimal("25.125")),
    ])
    ledger._connection.execute("UPDATE balance_projection SET amount = '999999' WHERE account_code = 'ASSET:SPOT:CASH'")
    assert ledger.audit().balanced is False
    repaired = ledger.rebuild_balances()
    assert repaired[("ASSET:SPOT:CASH", "USDT")] == Decimal("974.875")
    assert ledger.audit().balanced is True
    ledger.close()

    recovered = Ledger(database)
    assert recovered.balance("ASSET:SPOT:CASH", "USDT") == Decimal("974.875")
    assert recovered.balance("ASSET:SPOT:RESERVED", "USDT") == Decimal("25.125")
    assert recovered.audit().balanced is True
    recovered.close()


def test_reopen_repairs_diverged_projection_before_reads_or_new_posts(tmp_path):
    database = tmp_path / "reconcile-on-open.sqlite3"
    ledger = Ledger(database)
    ledger.post("open:cash:001", "OPENING", opening_entry())
    ledger.post("reserve:cash:001", "INTERNAL_TRANSFER", [
        Posting("ASSET:SPOT:RESERVED", AccountType.ASSET, "USDT", debit=Decimal("100")),
        Posting("ASSET:SPOT:CASH", AccountType.ASSET, "USDT", credit=Decimal("100")),
    ])
    ledger._connection.execute(
        "UPDATE balance_projection SET amount = '999999' WHERE account_code = 'ASSET:SPOT:CASH'"
    )
    assert not ledger.audit().balanced
    ledger.close()

    recovered = Ledger(database)
    assert recovered.balance("ASSET:SPOT:CASH", "USDT") == Decimal("900")
    assert recovered.audit().balanced
    recovered.post("reserve:cash:002", "INTERNAL_TRANSFER", [
        Posting("ASSET:SPOT:RESERVED", AccountType.ASSET, "USDT", debit=Decimal("50")),
        Posting("ASSET:SPOT:CASH", AccountType.ASSET, "USDT", credit=Decimal("50")),
    ])
    assert recovered.balance("ASSET:SPOT:CASH", "USDT") == Decimal("850")
    assert recovered.balance("ASSET:SPOT:RESERVED", "USDT") == Decimal("150")
    assert recovered.audit().balanced
    recovered.close()


def test_reopen_repairs_non_decimal_projection_value_from_valid_journal(tmp_path):
    database = tmp_path / "reconcile-malformed-projection.sqlite3"
    ledger = Ledger(database)
    ledger.post("opening:malformed:001", "OPENING", opening_entry())
    ledger._connection.execute(
        "UPDATE balance_projection SET amount = 'not-a-decimal' WHERE account_code = 'ASSET:SPOT:CASH'"
    )
    ledger.close()

    recovered = Ledger(database)
    assert recovered.balance("ASSET:SPOT:CASH", "USDT") == Decimal("1000.00")
    assert recovered.audit().balanced
    recovered.close()


def test_account_type_mismatch_rolls_back_every_row(tmp_path):
    ledger = Ledger(tmp_path / "account-type.sqlite3")
    ledger.post("seed:spot:001", "OPENING", opening_entry())
    with pytest.raises(LedgerError, match="інший тип"):
        ledger.post("bad-account-type:001", "TEST", [
            Posting("ASSET:SPOT:CASH", AccountType.LIABILITY, "USDT", debit=Decimal("1")),
            Posting("EQUITY:OTHER", AccountType.EQUITY, "USDT", credit=Decimal("1")),
        ])
    assert len(ledger.entries()) == 1
    assert ledger.balance("EQUITY:OTHER", "USDT") == Decimal("0")
    ledger.close()


def test_orphan_posting_fails_audit_and_blocks_new_journal_posts(tmp_path):
    database = tmp_path / "orphan-posting.sqlite3"
    ledger = Ledger(database)
    ledger.post("opening:orphan:001", "OPENING", opening_entry())

    raw = sqlite3.connect(database)
    raw.execute("PRAGMA foreign_keys = OFF")
    raw.execute(
        "INSERT INTO journal_postings(entry_id, account_code, asset, debit, credit) "
        "VALUES (?, ?, ?, ?, ?)",
        (2, "ASSET:SPOT:CASH", "USDT", "1", "0"),
    )
    raw.commit()
    raw.close()

    result = ledger.audit()
    assert not result.balanced
    assert "Осиротіла проводка" in result.discrepancies[0]
    with pytest.raises(LedgerError, match="Осиротіла проводка"):
        ledger.post("valid:after-orphan:001", "TRANSFER", [
            Posting("ASSET:SPOT:RESERVED", AccountType.ASSET, "USDT", debit=Decimal("1")),
            Posting("ASSET:SPOT:CASH", AccountType.ASSET, "USDT", credit=Decimal("1")),
        ])
    assert len(ledger.entries()) == 1
    ledger.close()


def test_journal_entries_and_postings_are_append_only(tmp_path):
    database = tmp_path / "immutable.sqlite3"
    ledger = Ledger(database)
    entry = ledger.post("seed:spot:001", "OPENING", opening_entry())
    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        ledger._connection.execute("UPDATE journal_entries SET memo = 'changed' WHERE entry_id = ?", (entry.entry_id,))
    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        ledger._connection.execute("DELETE FROM journal_postings WHERE entry_id = ?", (entry.entry_id,))

    raw = sqlite3.connect(database)
    raw.execute("PRAGMA foreign_keys = ON")
    raw.execute("INSERT INTO ledger_accounts(account_code, account_type) VALUES ('ASSET:ADDED', 'ASSET')")
    raw.execute("INSERT INTO ledger_accounts(account_code, account_type) VALUES ('EQUITY:ADDED', 'EQUITY')")
    with pytest.raises(sqlite3.IntegrityError, match="cannot be appended"):
        raw.execute(
            "INSERT INTO journal_postings(entry_id, account_code, asset, debit, credit) VALUES (?, ?, ?, ?, ?)",
            (entry.entry_id, "ASSET:ADDED", "USDT", "50", "0"),
        )
    raw.close()
    assert len(ledger.entries()[0].postings) == 2
    assert ledger.audit().balanced
    assert ledger.rebuild_balances() == ledger.balances()
    ledger.close()


def test_audit_uses_one_sqlite_snapshot_during_concurrent_commit(tmp_path):
    database = tmp_path / "audit-snapshot.sqlite3"
    first = Ledger(database)
    second = Ledger(database)
    first.post("opening:audit:001", "OPENING", opening_entry())
    original_balances = first.balances
    interleaved = False

    def commit_between_journal_and_projection_reads():
        nonlocal interleaved
        if not interleaved:
            interleaved = True
            second.post("transfer:audit:001", "INTERNAL_TRANSFER", [
                Posting("ASSET:SPOT:RESERVED", AccountType.ASSET, "USDT", debit=Decimal("25")),
                Posting("ASSET:SPOT:CASH", AccountType.ASSET, "USDT", credit=Decimal("25")),
            ])
        return original_balances()

    first.balances = commit_between_journal_and_projection_reads  # type: ignore[method-assign]
    snapshot = first.audit()
    assert snapshot.balanced
    assert snapshot.journal_entries == 1
    assert snapshot.journal_postings == 2
    assert first.audit().balanced
    assert first.audit().journal_entries == 2
    first.close()
    second.close()


def test_audit_turns_sqlite_schema_errors_into_unbalanced_result(tmp_path):
    database = tmp_path / "audit-sqlite-error.sqlite3"
    ledger = Ledger(database)
    raw = sqlite3.connect(database)
    raw.execute("DROP TABLE balance_projection")
    raw.commit()
    raw.close()

    result = ledger.audit()
    assert not result.balanced
    assert "balance_projection" in result.discrepancies[0]
    assert not ledger._connection.in_transaction
    ledger.close()


def test_balances_key_set_is_stable_across_rebuild(tmp_path):
    ledger = Ledger(tmp_path / "balances-keys.sqlite3")
    ledger.post("open:cash:001", "OPENING", [
        Posting("ASSET:CASH", AccountType.ASSET, "USDT", debit=Decimal("10")),
        Posting("EQUITY:OPEN", AccountType.EQUITY, "USDT", credit=Decimal("10")),
    ])
    ledger.post("close:cash:001", "TRANSFER", [
        Posting("EXPENSE:OUT", AccountType.EXPENSE, "USDT", debit=Decimal("10")),
        Posting("ASSET:CASH", AccountType.ASSET, "USDT", credit=Decimal("10")),
    ])
    before = ledger.balances()
    assert ("ASSET:CASH", "USDT") not in before
    assert ledger.balance("ASSET:CASH", "USDT") == Decimal("0")
    assert ledger.audit().balanced

    rebuilt = ledger.rebuild_balances()
    after = ledger.balances()
    assert set(after) == set(before)
    assert after == before == rebuilt
    assert ledger.audit().balanced
    ledger.close()


def test_accounting_ledger_does_not_enforce_wallet_business_policy(tmp_path):
    ledger = Ledger(tmp_path / "policy-boundary.sqlite3")
    ledger.post("open:asset:001", "OPENING", [
        Posting("ASSET:CASH", AccountType.ASSET, "USDT", debit=Decimal("100")),
        Posting("EQUITY:OPEN", AccountType.EQUITY, "USDT", credit=Decimal("100")),
    ])
    ledger.post("spend:asset:001", "ANY_FREE_FORM_CODE", [
        Posting("LIABILITY:EXT", AccountType.LIABILITY, "USDT", debit=Decimal("150")),
        Posting("ASSET:CASH", AccountType.ASSET, "USDT", credit=Decimal("150")),
    ])
    assert ledger.balance("ASSET:CASH", "USDT") == Decimal("-50")
    assert ledger.entries()[-1].kind == "ANY_FREE_FORM_CODE"
    assert ledger.audit().balanced
    with pytest.raises(LedgerError, match="Некоректний код типу запису"):
        ledger.post("invalid:kind:001", "lowercase", [
            Posting("ASSET:CASH", AccountType.ASSET, "USDT", debit=Decimal("1")),
            Posting("EQUITY:OPEN", AccountType.EQUITY, "USDT", credit=Decimal("1")),
        ])
    ledger.close()


def test_legacy_postings_schema_migrates_without_losing_committed_entries(tmp_path):
    database = tmp_path / "legacy-postings.sqlite3"
    ledger = Ledger(database)
    original = ledger.post("legacy:seed:001", "OPENING", opening_entry())
    ledger.close()

    raw = sqlite3.connect(database)
    raw.execute("PRAGMA foreign_keys = OFF")
    for trigger in (
        "journal_postings_no_insert_after_header",
        "journal_postings_no_update",
        "journal_postings_no_delete",
    ):
        raw.execute(f"DROP TRIGGER IF EXISTS {trigger}")
    raw.execute("ALTER TABLE journal_postings RENAME TO journal_postings_deferred")
    raw.execute(
        "CREATE TABLE journal_postings ("
        "posting_id INTEGER PRIMARY KEY AUTOINCREMENT, entry_id INTEGER NOT NULL REFERENCES journal_entries(entry_id), "
        "account_code TEXT NOT NULL REFERENCES ledger_accounts(account_code), asset TEXT NOT NULL, "
        "debit TEXT NOT NULL, credit TEXT NOT NULL, UNIQUE(entry_id, account_code, asset))"
    )
    raw.execute(
        "INSERT INTO journal_postings SELECT posting_id, entry_id, account_code, asset, debit, credit "
        "FROM journal_postings_deferred"
    )
    raw.execute("DROP TABLE journal_postings_deferred")
    raw.commit()
    raw.close()

    # Independently reproduce the legacy weakness first: ordinary SQL could
    # append a new account/asset line to the committed header without disabling FK.
    legacy = sqlite3.connect(database)
    legacy.execute("PRAGMA foreign_keys = ON")
    legacy.execute("INSERT INTO ledger_accounts(account_code, account_type) VALUES ('ASSET:INTRUDER', 'ASSET')")
    legacy.execute(
        "INSERT INTO journal_postings(entry_id, account_code, asset, debit, credit) VALUES (?, ?, ?, ?, ?)",
        (original.entry_id, "ASSET:INTRUDER", "USDT", "50", "0"),
    )
    assert legacy.execute(
        "SELECT COUNT(*) FROM journal_postings WHERE entry_id = ?", (original.entry_id,)
    ).fetchone()[0] == 3
    legacy.rollback()
    legacy.close()

    migrated = Ledger(database)
    assert migrated.entries()[0].entry_id == original.entry_id
    assert len(migrated.entries()[0].postings) == 2
    assert migrated.audit().balanced
    migrated.close()


def test_decimal_integer_limit_round_trips_through_text_storage(tmp_path):
    database = tmp_path / "integer-limit.sqlite3"
    maximum = Decimal("9" * 60)
    ledger = Ledger(database)
    entry = ledger.post("maximum:integer:001", "OPENING", [
        Posting("ASSET:MAXIMUM", AccountType.ASSET, "USDT", debit=maximum),
        Posting("EQUITY:MAXIMUM", AccountType.EQUITY, "USDT", credit=maximum),
    ])
    assert len(str(ledger.balance("ASSET:MAXIMUM", "USDT"))) == 60
    assert ledger.audit().balanced
    assert ledger.rebuild_balances() == ledger.balances()
    ledger.close()

    reopened = Ledger(database)
    assert reopened.balance("ASSET:MAXIMUM", "USDT") == maximum
    assert len(reopened.entries()[0].postings) == 2
    assert reopened.audit().balanced
    reopened.close()


def test_decimal_integer_overflow_is_rejected_before_writing_any_entry(tmp_path):
    ledger = Ledger(tmp_path / "integer-overflow.sqlite3")
    too_large = Decimal("1e60")
    with pytest.raises(LedgerError, match="підтримуваний діапазон"):
        ledger.post("overflow:integer:001", "OPENING", [
            Posting("ASSET:TOO_LARGE", AccountType.ASSET, "USDT", debit=too_large),
            Posting("EQUITY:TOO_LARGE", AccountType.EQUITY, "USDT", credit=too_large),
        ])
    assert ledger.entries() == []
    assert ledger.audit().balanced
    ledger.close()


def test_float_inputs_are_rejected_instead_of_becoming_financial_values(tmp_path):
    ledger = Ledger(tmp_path / "no-float.sqlite3")
    with pytest.raises(LedgerError, match="лише Decimal"):
        ledger.post("float:001", "OPENING", [
            Posting("ASSET:SPOT:CASH", AccountType.ASSET, "USDT", debit=100.0),  # type: ignore[arg-type]
            Posting("EQUITY:OPENING", AccountType.EQUITY, "USDT", credit=100.0),  # type: ignore[arg-type]
        ])
    assert ledger.entries() == []
    ledger.close()


def test_same_account_asset_cannot_be_duplicated_and_balance_uses_normal_side(tmp_path):
    ledger = Ledger(tmp_path / "normal-side.sqlite3")
    ledger.post("opening:1", "OPENING", opening_entry())
    ledger.post("fee:1", "FEE", [
        Posting("EXPENSE:FEES", AccountType.EXPENSE, "USDT", debit=Decimal("0.25")),
        Posting("ASSET:SPOT:CASH", AccountType.ASSET, "USDT", credit=Decimal("0.25")),
    ])
    assert ledger.balance("EXPENSE:FEES", "USDT") == Decimal("0.25")
    assert ledger.balance("ASSET:SPOT:CASH", "USDT") == Decimal("999.75")
    with pytest.raises(LedgerError, match="duplicate account/asset"):
        ledger.post("duplicate:line", "TEST", [
            Posting("ASSET:SPOT:CASH", AccountType.ASSET, "USDT", debit=Decimal("1")),
            Posting("ASSET:SPOT:CASH", AccountType.ASSET, "USDT", credit=Decimal("1")),
        ])
    ledger.close()


def test_entries_matches_per_entry_reads_after_bulk_rewrite(tmp_path):
    # DIAG-001: entries() rewritten from 2N+1 queries (_entry per row) to
    # two bulk queries — must stay exactly equivalent (order, postings,
    # decimals, untouched header fields) to the per-entry reader.
    ledger = Ledger(tmp_path / "entries.sqlite3")
    ledger.post("seed:001", "OPENING", opening_entry())
    for index in range(5):
        ledger.post(f"transfer:{index}", "INTERNAL_TRANSFER", [
            Posting("ASSET:SPOT:RESERVED", AccountType.ASSET, "USDT", debit=Decimal("0.25")),
            Posting("ASSET:SPOT:CASH", AccountType.ASSET, "USDT", credit=Decimal("0.25")),
        ])
    bulk = ledger.entries()
    assert [entry.entry_id for entry in bulk] == sorted(entry.entry_id for entry in bulk)
    assert len(bulk) == 6
    for entry in bulk:
        assert entry == ledger._entry(entry.entry_id)
        assert entry.memo == "" or isinstance(entry.memo, str)
    assert bulk[0].idempotency_key == "seed:001"
    assert [p.account_code for p in bulk[0].postings] == ["ASSET:SPOT:CASH", "EQUITY:OPENING"]
    ledger.close()
