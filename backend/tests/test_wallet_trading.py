"""Manual paper Market buy/sell (Stage 05 step 2) with independent expectations.

Expected balances below are fixed numbers worked out from the documented
formulas (spend includes the fee; average-cost basis release), not copied
from wallet internals. Fee policy: conditional taker rate 0.1%, fee in USDT -
a simulation assumption, not a Binance tariff claim.
"""
from decimal import Decimal

import pytest

from backend.app.fee_engine import FeePolicy
from backend.app.ledger import Ledger
from backend.app.wallet import SpotPaperWallet, WalletError

POLICY = FeePolicy(Decimal("0.001"), Decimal("0.001"), Decimal("0"), "conditional test fixture", "2026-12-23")
D = Decimal


def _wallet(tmp_path, opening="10000"):
    ledger = Ledger(tmp_path / f"trade-{opening}.sqlite3")
    wallet = SpotPaperWallet(ledger, tmp_path / "backups")
    wallet.initialize(D(opening))
    return ledger, wallet


def test_trade_history_is_memoized_until_ledger_changes(tmp_path):
    # DIAG-001r (0.2.88): display-шлях історії угод кешується за токеном
    # голови журналу; нова угода токен змінює — історія завжди свіжа.
    _ledger, wallet = _wallet(tmp_path)
    wallet.buy_market("BTCUSDT", D("1000"), D("100000"), POLICY, "memo-buy")
    first = wallet.trade_history()
    assert len(first) == 1
    assert wallet.trade_history() is first
    wallet.sell_market("BTCUSDT", D("0.00499"), D("110000"), POLICY, "memo-sell")
    refreshed = wallet.trade_history()
    assert len(refreshed) == 2
    assert refreshed[0].idempotency_key == "memo-sell"
    assert refreshed[0].side == "SELL"


def test_buy_spends_amount_including_fee_and_records_position(tmp_path):
    ledger, wallet = _wallet(tmp_path)
    result = wallet.buy_market("BTCUSDT", D("1000"), D("100000"), POLICY, "buy-1")

    # 1000 / 1.001 = 999.000999... -> qty 0.00999000 (8dp down); notional 999, fee 0.999.
    assert result.quantity == D("0.00999")
    assert result.gross_notional_usdt == D("999")
    assert result.fee_usdt == D("0.999")
    assert result.cash_change_usdt == D("-999.999")
    assert result.replayed is False

    snapshot = wallet.snapshot()
    assert snapshot.cash == D("9000.001")
    assert snapshot.trading_fees_paid_usdt == D("0.999")
    assert len(snapshot.positions) == 1
    position = snapshot.positions[0]
    assert position.symbol == "BTCUSDT"
    assert position.quantity == D("0.00999")
    assert position.cost_usdt == D("999")
    assert position.average_cost_usdt == D("100000")
    assert ledger.balance("ASSET:SPOT:BTCUSDT", "BTCUSDT") == D("0.00999")
    assert ledger.balance("SETTLEMENT:SPOT:BTCUSDT", "BTCUSDT") == D("0.00999")
    assert ledger.audit().balanced is True
    ledger.close()


def test_partial_sell_releases_average_cost_and_full_sell_leaves_no_dust(tmp_path):
    ledger, wallet = _wallet(tmp_path)
    wallet.buy_market("BTCUSDT", D("1000"), D("100000"), POLICY, "buy-1")

    # Sell 0.00499 @ 110000: gross 548.9, fee 0.5489, net 548.3511.
    # Basis released: 999 * 0.00499/0.00999 = 499 exactly; realized gross = 49.9.
    sold = wallet.sell_market("BTCUSDT", D("0.00499"), D("110000"), POLICY, "sell-1")
    assert sold.gross_notional_usdt == D("548.9")
    assert sold.fee_usdt == D("0.5489")
    assert sold.cost_basis_released_usdt == D("499")
    assert sold.realized_gross_pnl_usdt == D("49.9")

    snapshot = wallet.snapshot()
    assert snapshot.cash == D("9548.3521")
    assert snapshot.trading_fees_paid_usdt == D("1.5479")
    assert snapshot.realized_gross_pnl_usdt == D("49.9")
    assert snapshot.positions[0].quantity == D("0.005")
    assert snapshot.positions[0].cost_usdt == D("500")

    # Sell the rest at a loss: gross 0.005*90000=450, fee 0.45, basis 500 -> -50 gross.
    rest = wallet.sell_market("BTCUSDT", D("0.005"), D("90000"), POLICY, "sell-2")
    assert rest.cost_basis_released_usdt == D("500")
    assert rest.realized_gross_pnl_usdt == D("-50")

    snapshot = wallet.snapshot()
    assert snapshot.positions == ()
    assert snapshot.cash == D("9997.9021")  # 9548.3521 + 449.55
    assert snapshot.realized_gross_pnl_usdt == D("-0.1")  # 49.9 - 50
    assert snapshot.trading_fees_paid_usdt == D("1.9979")
    # Cash reconciles: opening - fees - realized loss.
    assert snapshot.cash == D("10000") - snapshot.trading_fees_paid_usdt + snapshot.realized_gross_pnl_usdt
    assert ledger.balance("ASSET:COST:BTCUSDT", "USDT") == D("0")
    assert ledger.audit().balanced is True
    ledger.close()


def test_trade_replay_with_same_key_returns_original_execution(tmp_path):
    ledger, wallet = _wallet(tmp_path)
    first = wallet.buy_market("BTCUSDT", D("1000"), D("100000"), POLICY, "same-key")
    cash_after_first = wallet.snapshot().cash
    entries_after_first = len(ledger.entries())

    replayed = wallet.buy_market("BTCUSDT", D("1000"), D("200000"), POLICY, "same-key")
    assert replayed.replayed is True
    assert replayed.price == D("100000")  # original execution stands, new price ignored
    assert replayed.quantity == first.quantity
    assert wallet.snapshot().cash == cash_after_first
    assert len(ledger.entries()) == entries_after_first

    with pytest.raises(WalletError, match="іншої операції"):
        wallet.sell_market("BTCUSDT", D("0.001"), D("100000"), POLICY, "same-key")
    ledger.close()


def test_insufficient_funds_and_holdings_reject_without_journal_entries(tmp_path):
    ledger, wallet = _wallet(tmp_path, "500")
    opening_entries = len(ledger.entries())

    with pytest.raises(WalletError, match="Недостатньо віртуальних USDT"):
        wallet.buy_market("BTCUSDT", D("501"), D("100000"), POLICY, "too-big")
    with pytest.raises(WalletError, match="Недостатньо криптовалюти"):
        wallet.sell_market("ETHUSDT", D("1"), D("3000"), POLICY, "no-holding")

    assert len(ledger.entries()) == opening_entries
    assert wallet.snapshot().cash == D("500")
    assert ledger.audit().balanced is True
    ledger.close()


def test_trades_require_initialized_wallet_and_valid_inputs(tmp_path):
    ledger = Ledger(tmp_path / "uninitialized.sqlite3")
    wallet = SpotPaperWallet(ledger, tmp_path / "backups")
    with pytest.raises(WalletError, match="ще не створено"):
        wallet.buy_market("BTCUSDT", D("100"), D("100000"), POLICY, "early")

    wallet.initialize(D("1000"))
    # DOGEUSDT тепер валідна USDT-пара (універс Stage 07); невалідний формат відхиляється:
    with pytest.raises(WalletError, match="Непідтримуваний символ"):
        wallet.buy_market("DOGE", D("100"), D("1"), POLICY, "bad-symbol")
    with pytest.raises(WalletError, match="Непідтримуваний символ"):
        wallet.buy_market("USDTUSDT", D("100"), D("1"), POLICY, "bad-symbol-2")
    with pytest.raises(WalletError, match="ключ ідемпотентності"):
        wallet.buy_market("BTCUSDT", D("100"), D("100000"), POLICY, "bad key!")
    with pytest.raises(WalletError):
        wallet.buy_market("BTCUSDT", D("100"), 100000.0, POLICY, "float-price")  # type: ignore[arg-type]
    with pytest.raises(WalletError):
        wallet.sell_market("BTCUSDT", D("0"), D("100000"), POLICY, "zero-qty")
    assert len(ledger.entries()) == 1
    ledger.close()


def test_non_featured_usdt_pair_trades_and_appears_in_snapshot(tmp_path):
    # Stage 07 universe: будь-яка USDT-пара торгується і з'являється в позиціях.
    ledger, wallet = _wallet(tmp_path)
    result = wallet.buy_market("PEPEUSDT", D("100"), D("0.00001"), POLICY, "pepe-buy")
    assert result.side == "BUY"
    snapshot = wallet.snapshot()
    symbols = [position.symbol for position in snapshot.positions]
    assert symbols == ["PEPEUSDT"]
    sold = wallet.sell_market("PEPEUSDT", result.quantity, D("0.000011"), POLICY, "pepe-sell")
    assert sold.side == "SELL"
    assert wallet.snapshot().positions == ()
    ledger.close()


def test_trade_history_newest_first_with_net_result_and_percent(tmp_path):
    # Історія для UI: кожна угода з журналу; продаж — ЄДИНИЙ чистий результат
    # (AUD-04): gross − комісія продажу − розподілена частка вхідної комісії.
    # Числа вручну: купівля 1000 @100000 → qty 0.00999, собівартість 999, комісія 0.999;
    # продаж 0.00499 @110000 → gross 548.9, комісія 0.5489, база 499,
    # розподілена вхідна комісія 0.999×499/999 = 0.499;
    # чистий = 49.9 − 0.5489 − 0.499 = 48.8521 (9.7802% від 499.499).
    ledger, wallet = _wallet(tmp_path)
    assert wallet.trade_history() == ()
    wallet.buy_market("BTCUSDT", D("1000"), D("100000"), POLICY, "hist-buy")
    wallet.sell_market("BTCUSDT", D("0.00499"), D("110000"), POLICY, "hist-sell")

    history = wallet.trade_history()
    assert [record.side for record in history] == ["SELL", "BUY"]  # найновіші першими
    sell = history[0]
    assert sell.symbol == "BTCUSDT"
    assert sell.price == D("110000")
    assert sell.quantity == D("0.00499")
    assert sell.fee_usdt == D("0.5489")
    assert sell.cost_basis_released_usdt == D("499")
    assert sell.realized_gross_pnl_usdt == D("49.9")
    assert sell.allocated_buy_fee_usdt == D("0.499")
    assert sell.realized_net_pnl_usdt == D("48.8521")
    assert abs(sell.realized_pnl_pct - D("9.7802")) < D("0.0001")
    assert sell.created_at
    buy = history[1]
    assert buy.realized_gross_pnl_usdt is None
    assert buy.realized_net_pnl_usdt is None
    assert buy.realized_pnl_pct is None
    ledger.close()


def test_trade_history_empty_for_uninitialized_wallet(tmp_path):
    ledger = Ledger(tmp_path / "fresh.sqlite3")
    wallet = SpotPaperWallet(ledger, tmp_path / "backups")
    assert wallet.trade_history() == ()
    ledger.close()


def test_net_result_closed_reconciles_with_trade_history(tmp_path):
    # AUD-04: сума чистих результатів продажів == net_result_closed гаманця;
    # незакрита частина вхідної комісії — окремо buy_fees_open.
    ledger, wallet = _wallet(tmp_path)
    wallet.buy_market("BTCUSDT", D("1000"), D("100000"), POLICY, "rec-buy")
    wallet.sell_market("BTCUSDT", D("0.00499"), D("110000"), POLICY, "rec-sell-1")

    snapshot = wallet.snapshot()
    history_net = sum(
        (r.realized_net_pnl_usdt for r in wallet.trade_history() if r.realized_net_pnl_usdt is not None),
        D("0"),
    )
    assert snapshot.net_result_closed_usdt == history_net == D("48.8521")
    assert snapshot.buy_fees_open_usdt == D("0.5")  # 0.999 − 0.499 ще не розподілено

    # Повне закриття: весь розподіл завершено, розбіжності немає.
    wallet.sell_market("BTCUSDT", D("0.005"), D("110000"), POLICY, "rec-sell-2")
    snapshot = wallet.snapshot()
    history_net = sum(
        (r.realized_net_pnl_usdt for r in wallet.trade_history() if r.realized_net_pnl_usdt is not None),
        D("0"),
    )
    assert snapshot.buy_fees_open_usdt == D("0")
    assert snapshot.net_result_closed_usdt == history_net
    # І збігається зі старою «gross − усі комісії» тепер, коли позицій відкритих немає.
    assert snapshot.net_result_closed_usdt == (
        snapshot.realized_gross_pnl_usdt - snapshot.trading_fees_paid_usdt
    )
    ledger.close()


def test_snapshots_are_rotated_to_the_cap(tmp_path):
    # AUD-09: кількість снепшотів не росте безмежно.
    from backend.app.wallet import MAX_SNAPSHOTS

    ledger, wallet = _wallet(tmp_path)
    for i in range(15):
        wallet.buy_market("BTCUSDT", D("10"), D("100000"), POLICY, f"rot-buy-{i}")
    files = list((tmp_path / "backups").glob("spot-paper-*.sqlite3"))
    assert 0 < len(files) <= MAX_SNAPSHOTS
    assert ledger.audit().balanced is True
    ledger.close()


def test_after_write_snapshot_failure_does_not_fail_the_trade(tmp_path, monkeypatch):
    # AUD-22: падіння снепшота ПІСЛЯ запису не скасовує виконану угоду.
    ledger, wallet = _wallet(tmp_path)
    original_backup = ledger.backup
    calls = {"n": 0}

    def flaky_backup(target):
        calls["n"] += 1
        if calls["n"] == 2:  # перший (before) проходить, другий (after) падає
            raise OSError("simulated disk failure")
        return original_backup(target)

    monkeypatch.setattr(ledger, "backup", flaky_backup)
    result = wallet.buy_market("BTCUSDT", D("100"), D("100000"), POLICY, "snap-buy")
    assert result.side == "BUY"
    assert wallet.last_snapshot_error is not None
    assert wallet.snapshot().positions  # угода в журналі є
    ledger.close()


def test_restore_from_snapshot_rewinds_journal_safely(tmp_path):
    # AUD-10: відновлення до копії після першої купівлі; страхувальна копія існує.
    ledger, wallet = _wallet(tmp_path)
    wallet.buy_market("BTCUSDT", D("1000"), D("100000"), POLICY, "restore-buy-1")
    after_first = wallet.list_snapshots()[0]["name"]  # список — від найновішої
    cash_after_first = wallet.snapshot().cash
    wallet.buy_market("BTCUSDT", D("1000"), D("100000"), POLICY, "restore-buy-2")

    result = wallet.restore_from_snapshot(after_first)
    assert result["restored_from"] == after_first
    assert (tmp_path / "backups" / result["safety_backup"]).exists()
    snapshot = wallet.snapshot()
    assert snapshot.cash == cash_after_first
    assert len(snapshot.positions) == 1
    # Wallet перевідкрив Ledger усередині restore; перевіряємо новим підключенням нижче через snapshot.
    ledger.close()


def test_restore_rejects_bad_name_and_tampered_copy(tmp_path):
    ledger, wallet = _wallet(tmp_path)
    wallet.buy_market("BTCUSDT", D("100"), D("100000"), POLICY, "restore-x")
    cash_before = wallet.snapshot().cash

    with pytest.raises(WalletError, match="Некоректна назва"):
        wallet.restore_from_snapshot("../evil.sqlite3")

    good = wallet.list_snapshots()[0]["name"]
    target = tmp_path / "backups" / good
    data = bytearray(target.read_bytes())
    for offset in range(4096, 4396):
        data[offset] ^= 0xFF  # псуємо дані другої сторінки (перші — вільний простір/хедер)
    target.write_bytes(bytes(data))
    with pytest.raises(WalletError, match="цілісності|не вдалося|SQLite"):
        wallet.restore_from_snapshot(good)
    assert wallet.snapshot().cash == cash_before  # журнал недоторканий
    ledger.close()


def test_idempotency_key_reuse_with_different_params_is_conflict(tmp_path):
    # RA-07 (0.2.50): той самий ключ з іншими символом/сумою — не тихий
    # чужий успіх, а WalletError (409 на API); баланс не рухається.
    ledger, wallet = _wallet(tmp_path)
    original = wallet.buy_market("BTCUSDT", D("1000"), D("100000"), POLICY, "bench-buy-1")
    cash_after_buy = wallet.snapshot().cash

    with pytest.raises(WalletError, match="іншими параметрами"):
        wallet.buy_market("ETHUSDT", D("9999"), D("2000"), POLICY, "bench-buy-1")
    with pytest.raises(WalletError, match="іншими параметрами"):
        wallet.buy_market("BTCUSDT", D("2000"), D("100000"), POLICY, "bench-buy-1")
    assert wallet.snapshot().cash == cash_after_buy

    # Той самий ключ + ті самі параметри (інша свіжа ціна) — законний replay.
    replayed = wallet.buy_market("BTCUSDT", D("1000"), D("110000"), POLICY, "bench-buy-1")
    assert replayed.replayed is True
    assert replayed.price == original.price
    assert replayed.quantity == original.quantity
    assert wallet.snapshot().cash == cash_after_buy

    # Продаж: інша кількість тим самим ключем — теж конфлікт, не replay.
    wallet.sell_market("BTCUSDT", D("0.00499"), D("110000"), POLICY, "bench-sell-1")
    cash_after_sell = wallet.snapshot().cash
    with pytest.raises(WalletError, match="іншими параметрами"):
        wallet.sell_market("BTCUSDT", D("0.005"), D("110000"), POLICY, "bench-sell-1")
    replayed_sell = wallet.sell_market("BTCUSDT", D("0.00499"), D("120000"), POLICY, "bench-sell-1")
    assert replayed_sell.replayed is True
    assert wallet.snapshot().cash == cash_after_sell
    ledger.close()


def test_venue_filters_quantize_and_enforce_minimums(tmp_path):
    # RA-08 (0.2.50): stepSize квантує кількість вниз до кратного;
    # minQty/minNotional нижче порогу — відмова з чесною причиною.
    ledger, wallet = _wallet(tmp_path)
    result = wallet.buy_market("BTCUSDT", D("1000"), D("100000"), POLICY, "venue-1",
                               quantity_step=D("0.001"))
    # сира кількість 0.00999000 -> до кроку 0.001: 0.009 (еталон аудитора)
    assert result.quantity == D("0.009")
    assert result.quantity % D("0.001") == 0

    with pytest.raises(WalletError, match="minNotional"):
        wallet.buy_market("BTCUSDT", D("5"), D("100000"), POLICY, "venue-2",
                          min_notional=D("10"))
    with pytest.raises(WalletError, match="minQty"):
        wallet.buy_market("BTCUSDT", D("1000"), D("100000"), POLICY, "venue-3",
                          min_qty=D("0.01"))
    ledger.close()


def test_venue_step_sell_leaves_dust(tmp_path):
    # RA-08: продаж квантується до кроку; некратний залишок — пил позиції.
    ledger, wallet = _wallet(tmp_path)
    bought = wallet.buy_market("BTCUSDT", D("1000"), D("100000"), POLICY, "venue-sell-1")
    sold = wallet.sell_market("BTCUSDT", bought.quantity, D("110000"), POLICY, "venue-sell-2",
                              quantity_step=D("0.001"))
    assert sold.quantity == D("0.009")  # 0.00999 -> кратно 0.001 вниз
    assert wallet.snapshot().positions[0].quantity == D("0.00099")
    ledger.close()
