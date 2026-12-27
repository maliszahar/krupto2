"""FEE-002/FEE-003 (0.8.0): біржове округлення комісій і без подвійного списання.

Модель: движок рахує комісію математично точно; гаманець списує суми,
квантовані ROUND_DOWN до 8 знаків активу (як біржа до точності активу),
а USDT-еквівалент похідний від фактично списаної монети. Залишок < 1e-8
лишається платнику. Вектори FEE-003 перевіряють ledger-баланси напряму:
кожна комісія списується рівно один раз економічно (подвійне валютне
відображення BASE у EXPENSE:FEES не подвоює звітну USDT-суму).
"""
from decimal import Decimal

from backend.app.fee_engine import FeeAsset, FeePolicy
from backend.app.ledger import Ledger
from backend.app.wallet import SpotPaperWallet

POLICY = FeePolicy(Decimal("0.001"), Decimal("0.001"), Decimal("0.25"),
                   "conditional test fixture", "2026-12-23")
D = Decimal


def _wallet(tmp_path, opening="10000"):
    ledger = Ledger(tmp_path / "rounding.sqlite3")
    wallet = SpotPaperWallet(ledger, tmp_path / "backups")
    wallet.initialize(D(opening))
    return ledger, wallet


def _position(wallet, symbol):
    for position in wallet.snapshot().positions:
        if position.symbol == symbol:
            return position
    raise AssertionError(f"позиції {symbol} немає")


def _seed_bnb(wallet, amount="1000", key="seed-bnb"):
    return wallet.buy_market("BNBUSDT", D(amount), D("600"), POLICY, key)


def test_usdt_fee_quantized_down_to_asset_precision(tmp_path):
    ledger, wallet = _wallet(tmp_path)
    # Точна комісія сіду: 999.000996 * 0.001 = 0.999000996 (>8dp) -> журнал: 0.99900099.
    result = wallet.buy_market("BNBUSDT", D("1000"), D("600"), POLICY, "seed-bnb")
    assert result.fee_usdt == D("0.99900099")
    assert result.cash_change_usdt == D("-999.99999699")
    assert ledger.balance("EXPENSE:FEES", "USDT") == D("0.99900099")
    assert wallet.snapshot().cash == D("9000.00000301")


def test_bnb_fee_quantized_and_equivalent_follows_debited_coin(tmp_path):
    ledger, wallet = _wallet(tmp_path)
    _seed_bnb(wallet, amount="5000")  # ~8.325 BNB із запасом готівки на купівлю
    bnb_before = _position(wallet, "BNBUSDT").quantity

    result = wallet.buy_market(
        "BTCUSDT", D("1000"), D("100000"), POLICY, "buy-bnb-601",
        fee_asset=FeeAsset.BNB, bnb_quote_price=D("601"),
        bnb_price_source="fixture", bnb_price_as_of="2026-12-23")

    # Точна BNB-комісія 0.75/601 = 0.001247920133... -> квантована вниз 0.00124792;
    # еквівалент = 0.00124792*601 = 0.74999992 (а не номінальні 0.75 движка).
    assert result.fee_asset == "BNB"
    assert result.fee_bnb == D("0.00124792")
    assert result.fee_usdt == D("0.74999992")
    assert _position(wallet, "BNBUSDT").quantity == bnb_before - D("0.00124792")
    assert ledger.balance("ASSET:SPOT:BNBUSDT", "BNBUSDT") == bnb_before - D("0.00124792")


def test_base_fallback_fee_quantized_and_basis_reduced(tmp_path):
    _, wallet = _wallet(tmp_path)
    _seed_bnb(wallet, amount="10")  # ~0.01665 BNB << потрібних ~0.0749 за ціни 10

    result = wallet.buy_market(
        "BTCUSDT", D("999"), D("33333"), POLICY, "buy-base-q",
        fee_asset=FeeAsset.BNB, bnb_quote_price=D("10"),
        bnb_price_source="fixture", bnb_price_as_of="2026-12-23")

    # qty 0.02997029; точна fee_base 0.00002997029 -> квантована 0.00002997;
    # еквівалент 0.00002997*33333 = 0.99899001; базис = ноціональ - еквівалент.
    assert result.fee_asset == "BASE"
    assert result.fee_base == D("0.00002997")
    assert result.fee_usdt == D("0.99899001")
    assert result.quantity == D("0.02994032")
    btc = _position(wallet, "BTCUSDT")
    assert btc.quantity == D("0.02994032")
    assert btc.cost_usdt == D("998.00068656")


def test_bnb_buy_charges_no_usdt_fee_anywhere(tmp_path):
    """FEE-003: BNB-купівля не списує ані копійки USDT-комісії."""
    ledger, wallet = _wallet(tmp_path)
    _seed_bnb(wallet)
    fees_usdt_before = ledger.balance("EXPENSE:FEES", "USDT")
    cash_before = wallet.snapshot().cash
    paid_before = wallet.snapshot().trading_fees_paid_usdt

    result = wallet.buy_market(
        "BTCUSDT", D("1000"), D("100000"), POLICY, "buy-bnb",
        fee_asset=FeeAsset.BNB, bnb_quote_price=D("600"),
        bnb_price_source="fixture", bnb_price_as_of="2026-12-23")

    assert result.cash_change_usdt == D("-1000")  # рівно ноціональ, без USDT-комісії
    assert wallet.snapshot().cash == cash_before - D("1000")
    assert ledger.balance("EXPENSE:FEES", "USDT") == fees_usdt_before  # USDT-витрата не зросла
    # Звітний еквівалент зріс рівно один раз (memo), не через USDT-проводку.
    assert wallet.snapshot().trading_fees_paid_usdt - paid_before == result.fee_usdt


def test_bnb_sell_credits_full_gross_and_debits_bnb_once(tmp_path):
    """FEE-003: продаж із BNB-комісією — готівка повним брутто, BNB списано один раз."""
    ledger, wallet = _wallet(tmp_path)
    _seed_bnb(wallet)
    wallet.buy_market("BTCUSDT", D("1000"), D("100000"), POLICY, "buy-usdt")
    cash_before = wallet.snapshot().cash
    bnb_before = _position(wallet, "BNBUSDT").quantity
    paid_before = wallet.snapshot().trading_fees_paid_usdt

    result = wallet.sell_market(
        "BTCUSDT", D("0.00999"), D("110000"), POLICY, "sell-bnb",
        fee_asset=FeeAsset.BNB, bnb_quote_price=D("600"),
        bnb_price_source="fixture", bnb_price_as_of="2026-12-23")

    # gross 1098.9; точна знижкова комісія 0.824175 USDT-экв. -> BNB 0.001373625 -> q8 0.00137362;
    # еквівалент списаної монети: 0.00137362*600 = 0.82417200.
    assert result.fee_asset == "BNB"
    assert result.fee_bnb == D("0.00137362")
    assert result.fee_usdt == D("0.824172")
    assert result.cash_change_usdt == D("1098.9")
    assert wallet.snapshot().cash == cash_before + D("1098.9")
    assert _position(wallet, "BNBUSDT").quantity == bnb_before - D("0.00137362")
    assert wallet.snapshot().trading_fees_paid_usdt - paid_before == D("0.824172")


def test_base_fallback_counts_fee_once_in_usdt_reporting(tmp_path):
    """FEE-003: BASE-відкат — одна економічна комісія.

    Комісія проведена двома валютними ключами EXPENSE:FEES — монетою (символ) та еквівалентом (USDT)
    для балансу валютних блоків, але trading_fees_paid_usdt зростає рівно на
    еквівалент один раз, а готівка зменшується рівно на ноціональ один раз.
    """
    ledger, wallet = _wallet(tmp_path)
    _seed_bnb(wallet, amount="10")
    fees_usdt_before = ledger.balance("EXPENSE:FEES", "USDT")
    paid_before = wallet.snapshot().trading_fees_paid_usdt
    cash_before = wallet.snapshot().cash

    result = wallet.buy_market(
        "BTCUSDT", D("999"), D("33333"), POLICY, "buy-base-once",
        fee_asset=FeeAsset.BNB, bnb_quote_price=D("10"),
        bnb_price_source="fixture", bnb_price_as_of="2026-12-23")

    assert result.fee_asset == "BASE"
    assert wallet.snapshot().cash == cash_before - result.gross_notional_usdt
    assert ledger.balance("EXPENSE:FEES", "USDT") - fees_usdt_before == D("0.99899001")
    assert wallet.snapshot().trading_fees_paid_usdt - paid_before == D("0.99899001")
    assert ledger.balance("EXPENSE:FEES", "BTCUSDT") == D("0.00002997")


def test_usdt_buy_fee_charged_once(tmp_path):
    """FEE-003 базова лінія: USDT-купівля списує комісію рівно один раз."""
    ledger, wallet = _wallet(tmp_path)
    result = wallet.buy_market("BTCUSDT", D("1000"), D("100000"), POLICY, "buy-usdt")
    assert result.fee_usdt == D("0.999")
    assert result.cash_change_usdt == D("-999.999")
    assert ledger.balance("EXPENSE:FEES", "USDT") == D("0.999")
    assert wallet.snapshot().trading_fees_paid_usdt == D("0.999")
