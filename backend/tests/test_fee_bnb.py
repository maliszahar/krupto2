"""FEE-001 (0.7.0): комісія в BNB у paper-гаманці.

Очікування — фіксовані числа з документованих формул: знижкова ставка
(1 - bnb_discount) * taker, конвертація за явною ціною BNB; за нестачі BNB
движок відкочує комісію в базовий актив за повною ставкою, а базис купівлі
зменшується на еквівалент комісії (щоб AUD-04 не подвоїв її в чистому
результаті). Це симуляційні припущення, не тарифи Binance.
"""
import asyncio
from decimal import Decimal, ROUND_DOWN

import pytest
from httpx import ASGITransport, AsyncClient

from backend.app import main as main_module
from backend.app.fee_engine import FeeAsset, FeePolicy
from backend.app.fee_settings import FeeSettingsError, FeeSettingsStore
from backend.app.ledger import Ledger
from backend.app.main import app
from backend.app.wallet import SpotPaperWallet, WalletError

POLICY = FeePolicy(Decimal("0.001"), Decimal("0.001"), Decimal("0.25"),
                   "conditional test fixture", "2026-12-23")
D = Decimal
BNB_KW = dict(fee_asset=FeeAsset.BNB, bnb_quote_price=D("600"),
              bnb_price_source="test fixture ticker", bnb_price_as_of="2026-12-23")


def _wallet(tmp_path, opening="10000"):
    ledger = Ledger(tmp_path / "fee.sqlite3")
    wallet = SpotPaperWallet(ledger, tmp_path / "backups")
    wallet.initialize(D(opening))
    return wallet


def _seed_bnb(wallet, amount="1000", price="600", key="seed-bnb"):
    """Купити BNB за USDT-комісію; повертає (кількість BNB, ноціональ, комісія)."""
    result = wallet.buy_market("BNBUSDT", D(amount), D(price), POLICY, key)
    return result.quantity, result.gross_notional_usdt, result.fee_usdt


def _position(wallet, symbol):
    for position in wallet.snapshot().positions:
        if position.symbol == symbol:
            return position
    raise AssertionError(f"позиції {symbol} немає")


def test_buy_fee_in_bnb_discounts_and_debits_bnb_position(tmp_path):
    wallet = _wallet(tmp_path)
    bnb_qty, seed_notional, seed_fee = _seed_bnb(wallet)
    # 1000/1.001 = 999.000999...; /600 = 1.66500166... -> 1.66500166 (8dp down)
    assert bnb_qty == D("1.66500166")
    assert seed_notional == D("999.000996")
    # FEE-002 (0.8.0): комісія квантується до 8dp ROUND_DOWN (0.999000996 -> 0.99900099).
    assert seed_fee == D("0.99900099")

    result = wallet.buy_market("BTCUSDT", D("1000"), D("100000"), POLICY, "buy-bnb", **BNB_KW)

    # Уся сума — в ноціональ; комісія зі знижкою 25%: 1000*0.001*0.75 = 0.75 USDT-экв.
    assert result.fee_asset == "BNB"
    assert result.quantity == D("0.01")
    assert result.gross_notional_usdt == D("1000")
    assert result.fee_usdt == D("0.75")
    assert result.fee_bnb == D("0.00125")  # 0.75 / 600
    assert result.fee_rate == D("0.00075")
    assert result.cash_change_usdt == D("-1000")

    snapshot = wallet.snapshot()
    assert snapshot.cash == D("8000.00000301")
    # BNB-склад зменшився рівно на комісію; імпульс USDT не торкнувся комісії.
    assert _position(wallet, "BNBUSDT").quantity == D("1.66375166")
    btc = _position(wallet, "BTCUSDT")
    assert btc.quantity == D("0.01")
    assert btc.cost_usdt == D("1000")
    # Звітні комісії: USDT-еквівалент BNB-комісії додано до USDT-витрат.
    assert snapshot.trading_fees_paid_usdt == D("1.74900099")
    assert snapshot.bnb_fees_paid == D("0.00125")


def test_buy_bnb_fee_shortfall_falls_back_to_base_asset(tmp_path):
    wallet = _wallet(tmp_path)
    _seed_bnb(wallet, amount="10")  # ~0.01665 BNB — мало за ціни BNB=10
    bnb_before = _position(wallet, "BNBUSDT").quantity

    result = wallet.buy_market(
        "BTCUSDT", D("1000"), D("100000"), POLICY, "buy-fallback",
        fee_asset=FeeAsset.BNB, bnb_quote_price=D("10"),
        bnb_price_source="fixture", bnb_price_as_of="2026-12-23")

    # Потрібно 0.75/10 = 0.075 BNB > баланс -> комісія в BTC за ПОВНОЮ ставкою:
    # fee_base = 0.01*0.001 = 0.00001; отримано 0.00999; базис = 1000 - 1.0.
    assert result.fee_asset == "BASE"
    assert result.quantity == D("0.00999")
    assert result.fee_usdt == D("1")
    assert result.fee_bnb == D("0")
    assert result.cash_change_usdt == D("-1000")
    btc = _position(wallet, "BTCUSDT")
    assert btc.quantity == D("0.00999")
    assert btc.cost_usdt == D("999")
    assert _position(wallet, "BNBUSDT").quantity == bnb_before


def test_sell_fee_in_bnb_keeps_aud04_net_definition(tmp_path):
    wallet = _wallet(tmp_path)
    _seed_bnb(wallet)
    wallet.buy_market("BTCUSDT", D("1000"), D("100000"), POLICY, "buy-bnb", **BNB_KW)

    result = wallet.sell_market("BTCUSDT", D("0.01"), D("110000"), POLICY, "sell-bnb", **BNB_KW)

    # gross 1100; комісія 1100*0.00075 = 0.825 екв. (0.001375 BNB), готівка — повний брутто.
    assert result.fee_asset == "BNB"
    assert result.fee_usdt == D("0.825")
    assert result.fee_bnb == D("0.001375")
    assert result.cash_change_usdt == D("1100")
    assert result.realized_gross_pnl_usdt == D("100")
    # AUD-04: net = gross 100 - комісія продажу 0.825 - розподілена вхідна 0.75
    # (чистий результат живе в TradeRecord та snapshot, не в PaperTradeResult).
    sell_record = next(r for r in wallet.trade_history() if r.idempotency_key == "sell-bnb")
    assert sell_record.realized_net_pnl_usdt == D("98.425")

    snapshot = wallet.snapshot()
    assert snapshot.net_result_closed_usdt == D("98.425")
    assert snapshot.cash == D("9100.00000301")
    assert snapshot.bnb_fees_paid == D("0.002625")  # 0.00125 + 0.001375
    assert _position(wallet, "BNBUSDT").quantity == D("1.66500166") - D("0.002625")


def test_bnb_fee_replay_does_not_debit_twice(tmp_path):
    wallet = _wallet(tmp_path)
    _seed_bnb(wallet)
    first = wallet.buy_market("BTCUSDT", D("1000"), D("100000"), POLICY, "buy-bnb", **BNB_KW)
    bnb_after_first = _position(wallet, "BNBUSDT").quantity
    cash_after_first = wallet.snapshot().cash

    replay = wallet.buy_market("BTCUSDT", D("1000"), D("100000"), POLICY, "buy-bnb", **BNB_KW)
    assert replay.replayed is True
    assert replay.fee_asset == "BNB"
    assert replay.fee_bnb == first.fee_bnb
    assert _position(wallet, "BNBUSDT").quantity == bnb_after_first
    assert wallet.snapshot().cash == cash_after_first


def test_bnb_fee_requires_explicit_price_assumptions(tmp_path):
    wallet = _wallet(tmp_path)
    _seed_bnb(wallet)
    with pytest.raises(WalletError):
        wallet.buy_market("BTCUSDT", D("1000"), D("100000"), POLICY, "buy-bad",
                          fee_asset=FeeAsset.BNB)  # ціни/джерела немає


def test_sell_bnb_fee_shortfall_falls_back_to_base_and_snapshot_holds(tmp_path):
    wallet = _wallet(tmp_path)
    _seed_bnb(wallet, amount="10")  # ~0.01665 BNB
    wallet.buy_market("BTCUSDT", D("1000"), D("100000"), POLICY, "buy-usdt")
    bnb_before = _position(wallet, "BNBUSDT").quantity

    # За ціни BNB=10 потрібно ~0.0824 BNB > баланс -> комісія в BTC за повною ставкою.
    result = wallet.sell_market(
        "BTCUSDT", D("0.00999"), D("110000"), POLICY, "sell-fallback",
        fee_asset=FeeAsset.BNB, bnb_quote_price=D("10"),
        bnb_price_source="fixture", bnb_price_as_of="2026-12-23")

    assert result.fee_asset == "BASE"
    assert result.fee_base == D("0.00000999")  # 0.00999 * 0.001
    assert result.fee_usdt == D("1.0989")      # fee_base * 110000
    assert result.cash_change_usdt == D("1097.8011")  # 1098.9 - 1.0989
    # Snapshot не блокується: settlement зменшено на кількість мінус fee_base.
    snapshot = wallet.snapshot()
    assert _position(wallet, "BNBUSDT").quantity == bnb_before
    assert snapshot.net_result_closed_usdt == D("97.8021")  # 99.9 - 1.0989 - 0.999
    record = next(r for r in wallet.trade_history() if r.idempotency_key == "sell-fallback")
    assert record.fee_asset == "BASE" and record.fee_base == D("0.00000999")


def test_history_records_carry_fee_asset_and_bnb_amount(tmp_path):
    wallet = _wallet(tmp_path)
    _seed_bnb(wallet)
    wallet.buy_market("BTCUSDT", D("1000"), D("100000"), POLICY, "buy-bnb", **BNB_KW)
    wallet.sell_market("BTCUSDT", D("0.01"), D("110000"), POLICY, "sell-bnb", **BNB_KW)

    records = {r.idempotency_key: r for r in wallet.trade_history()}
    buy = records["buy-bnb"]
    assert buy.fee_asset == "BNB" and buy.fee_bnb == D("0.00125")
    assert buy.fee_usdt == D("0.75")
    sell = records["sell-bnb"]
    assert sell.fee_asset == "BNB" and sell.fee_bnb == D("0.001375")
    # Стара USDT-купівля BNB лишається чесною USDT-комісією.
    assert records["seed-bnb"].fee_asset == "USDT"
    assert records["seed-bnb"].fee_bnb == D("0")


def test_old_memo_without_fee_fields_replays_as_usdt(tmp_path):
    """Memo угод до 0.7.0 не має fee_asset — replay має працювати як раніше."""
    wallet = _wallet(tmp_path)
    first = wallet.buy_market("BTCUSDT", D("1000"), D("100000"), POLICY, "legacy-buy")
    assert first.fee_asset == "USDT"
    replay = wallet.buy_market("BTCUSDT", D("1000"), D("100000"), POLICY, "legacy-buy")
    assert replay.replayed is True and replay.fee_asset == "USDT"


def test_fee_settings_store_defaults_persists_and_validates(tmp_path):
    path = tmp_path / "fee_settings.json"
    store = FeeSettingsStore(path)
    assert store.get_mode() == "USDT"
    store.set_mode("BNB")
    assert FeeSettingsStore(path).get_mode() == "BNB"
    with pytest.raises(FeeSettingsError):
        store.set_mode("EUR")
    path.write_text("{broken json", encoding="utf-8")
    with pytest.raises(FeeSettingsError):
        store.get_mode()


@pytest.fixture()
def fee_client(tmp_path, monkeypatch):
    monkeypatch.setenv("SESSION_TOKEN", "test-secret")
    monkeypatch.setenv("CRYPTO_AI_SCALPER_DATA_DIR", str(tmp_path / "user-data"))
    monkeypatch.setattr(main_module, "_wallet", None)
    monkeypatch.setattr(main_module, "_fee_settings_store_instance", None)

    async def run(actions):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            results = []
            for method, route, kwargs in actions:
                results.append(await client.request(method, route, **kwargs))
            return results

    def call(actions):
        return asyncio.run(run(actions))

    yield call
    monkeypatch.setattr(main_module, "_wallet", None)
    monkeypatch.setattr(main_module, "_fee_settings_store_instance", None)


AUTH = {"x-session-token": "test-secret"}


def test_fee_settings_api_roundtrip_and_validation(fee_client):
    got, set_bnb, bad, status = fee_client([
        ("GET", "/api/wallet/fee-settings", {"headers": AUTH}),
        ("POST", "/api/wallet/fee-settings", {"headers": AUTH, "json": {"mode": "BNB"}}),
        ("POST", "/api/wallet/fee-settings", {"headers": AUTH, "json": {"mode": "EUR"}}),
        ("GET", "/api/wallet/status", {"headers": AUTH}),
    ])
    assert got.status_code == 200
    assert got.json()["mode"] == "USDT"
    assert got.json()["supported"] == ["USDT", "BNB"]
    assert got.json()["bnb_discount"] == "0.25"
    assert set_bnb.status_code == 200 and set_bnb.json()["mode"] == "BNB"
    assert bad.status_code == 400
    assert status.status_code == 200
    assert status.json()["fee_payment_mode"] == "BNB"
    assert status.json()["bnb_fees_paid"] == "0"


def test_fee_settings_requires_session_token(fee_client):
    (response,) = fee_client([("GET", "/api/wallet/fee-settings", {})])
    assert response.status_code == 401
