"""Paper buy/sell API: execution only at a fresh Binance price (Stage 05 step 2).

The market service is faked with fixed bid/ask fixtures; no network is used.
Prices are marked TIME_UNVERIFIED status only when the fake 'just received'
them, mirroring the real MarketService fresh-fetch contract.
"""
import asyncio
from decimal import Decimal

import pytest
from httpx import ASGITransport, AsyncClient

from backend.app import main as main_module
from backend.app.main import app

AUTH = {"x-session-token": "test-secret"}
FRESH = {
    "symbol": "BTCUSDT", "status": "TIME_UNVERIFIED", "local_receive_age_seconds": 0.0,
    "bid": "99900", "ask": "100000", "quote_volume_24h": "50000000",
}


@pytest.fixture()
def trading_client(tmp_path, monkeypatch):
    monkeypatch.setenv("SESSION_TOKEN", "test-secret")
    monkeypatch.setenv("CRYPTO_AI_SCALPER_DATA_DIR", str(tmp_path / "user-data"))
    monkeypatch.setattr(main_module, "_wallet", None)
    state = {"ticker": dict(FRESH)}

    async def fake_ticker(symbol):
        return dict(state["ticker"])

    monkeypatch.setattr(main_module.service, "ticker", fake_ticker)

    async def run(actions):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            results = []
            for method, route, kwargs in actions:
                results.append(await client.request(method, route, **kwargs))
            return results

    yield state, lambda actions: asyncio.run(run(actions))
    monkeypatch.setattr(main_module, "_wallet", None)


def _init(amount="10000"):
    return ("POST", "/api/wallet/initialize", {"headers": AUTH, "json": {"amount_usdt": amount}})


def test_buy_and_sell_at_fresh_prices_update_wallet(trading_client):
    _state, call = trading_client
    _created, bought, status_after_buy, sold, status_after_sell = call([
        _init(),
        ("POST", "/api/wallet/trades/buy", {"headers": AUTH, "json": {
            "symbol": "BTCUSDT", "amount_usdt": "1000", "idempotency_key": "buy-1"}}),
        ("GET", "/api/wallet/status", {"headers": AUTH}),
        ("POST", "/api/wallet/trades/sell", {"headers": AUTH, "json": {
            "symbol": "BTCUSDT", "quantity": "0.005", "idempotency_key": "sell-1"}}),
        ("GET", "/api/wallet/status", {"headers": AUTH}),
    ])
    # Buy at ask 100000 with the §17 conditional taker rate 0.1% (fee in USDT).
    assert bought.status_code == 200, bought.text
    body = bought.json()
    assert body["side"] == "BUY" and body["price"] == "100000"
    assert Decimal(body["quantity"]) == Decimal("0.00999")
    assert Decimal(body["fee_usdt"]) == Decimal("0.999")
    assert body["replayed"] is False

    positions = status_after_buy.json()["positions"]
    assert positions[0]["symbol"] == "BTCUSDT"
    assert Decimal(positions[0]["quantity"]) == Decimal("0.00999")

    # Sell 0.005 at bid 99900: gross 499.5, fee 0.4995, basis 500 -> realized -0.5.
    assert sold.status_code == 200, sold.text
    sold_body = sold.json()
    assert sold_body["price"] == "99900"
    assert Decimal(sold_body["realized_gross_pnl_usdt"]) == Decimal("-0.5")

    final = status_after_sell.json()
    assert Decimal(final["cash_usdt"]) == Decimal("9000.001") + Decimal("499.0005")
    assert Decimal(final["realized_gross_pnl_usdt"]) == Decimal("-0.5")
    assert Decimal(final["trading_fees_paid_usdt"]) == Decimal("1.4985")
    # AUD-04: net = закриті частини (gross − комісія продажу − розподілена вхідна).
    assert Decimal(final["net_trading_result_usdt"]) == Decimal("-1.4995")
    assert Decimal(final["net_result_closed_usdt"]) == Decimal("-1.4995")
    assert Decimal(final["buy_fees_open_usdt"]) == Decimal("0.499")
    assert final["fee_assumptions"]["taker_rate"] == "0.001"
    assert "не перевірені тарифи Binance" in final["fee_assumptions"]["note"]


def test_stale_cached_price_rejects_trade_without_entries(trading_client):
    state, call = trading_client
    call([_init()])
    state["ticker"] = {**state["ticker"], "status": "CACHED", "local_receive_age_seconds": 3.0}
    (response,) = call([
        ("POST", "/api/wallet/trades/buy", {"headers": AUTH, "json": {
            "symbol": "BTCUSDT", "amount_usdt": "100", "idempotency_key": "stale-1"}}),
    ])
    assert response.status_code == 503
    (_status,) = call([("GET", "/api/wallet/status", {"headers": AUTH})])
    assert _status.json()["positions"] == []
    assert Decimal(_status.json()["cash_usdt"]) == Decimal("10000")


def test_trade_validation_and_auth(trading_client):
    _state, call = trading_client
    no_token, bad_symbol, bad_amount, bad_key = call([
        ("POST", "/api/wallet/trades/buy", {"json": {
            "symbol": "BTCUSDT", "amount_usdt": "100", "idempotency_key": "k1"}}),
        ("POST", "/api/wallet/trades/buy", {"headers": AUTH, "json": {
            "symbol": "DOGE", "amount_usdt": "100", "idempotency_key": "k2"}}),
        ("POST", "/api/wallet/trades/sell", {"headers": AUTH, "json": {
            "symbol": "BTCUSDT", "quantity": "abc", "idempotency_key": "k3"}}),
        ("POST", "/api/wallet/trades/sell", {"headers": AUTH, "json": {
            "symbol": "BTCUSDT", "quantity": "0.1", "idempotency_key": "bad key"}}),
    ])
    assert no_token.status_code == 401
    assert bad_symbol.status_code == 400
    assert bad_amount.status_code == 422
    assert bad_key.status_code == 422


def test_buy_before_account_creation_is_conflict_not_500(trading_client):
    _state, call = trading_client
    (response,) = call([
        ("POST", "/api/wallet/trades/buy", {"headers": AUTH, "json": {
            "symbol": "BTCUSDT", "amount_usdt": "100", "idempotency_key": "early-1"}}),
    ])
    assert response.status_code == 409


def test_trade_history_endpoint_lists_trades_newest_first(trading_client):
    _state, call = trading_client
    unauthorized, _created, bought, _status, sold, history = call([
        ("GET", "/api/wallet/trades", {}),
        _init(),
        ("POST", "/api/wallet/trades/buy", {"headers": AUTH, "json": {
            "symbol": "BTCUSDT", "amount_usdt": "1000", "idempotency_key": "hist-buy"}}),
        ("GET", "/api/wallet/status", {"headers": AUTH}),
        ("POST", "/api/wallet/trades/sell", {"headers": AUTH, "json": {
            "symbol": "BTCUSDT", "quantity": "0.005", "idempotency_key": "hist-sell"}}),
        ("GET", "/api/wallet/trades", {"headers": AUTH}),
    ])
    assert unauthorized.status_code == 401
    assert bought.status_code == 200 and sold.status_code == 200
    assert history.status_code == 200, history.text
    body = history.json()
    assert body["mode"] == "PAPER_ONLY"
    assert body["count"] == 2
    sell, buy = body["trades"]
    assert sell["side"] == "SELL" and buy["side"] == "BUY"
    # Продаж за bid 99900 нижче середньої ціни купівлі 100000 → мінус і у USDT, і у %.
    assert Decimal(sell["realized_net_pnl_usdt"]) < 0
    assert Decimal(sell["realized_pnl_pct"]) < 0
    assert sell["created_at"]
    assert buy["realized_net_pnl_usdt"] is None
    assert buy["realized_pnl_pct"] is None


def test_wallet_snapshots_list_and_restore_roundtrip(trading_client):
    # AUD-10: список копій + відновлення до стану після першої купівлі.
    _state, call = trading_client
    call([
        _init(),
        ("POST", "/api/wallet/trades/buy", {"headers": AUTH, "json": {
            "symbol": "BTCUSDT", "amount_usdt": "1000", "idempotency_key": "snap-buy-1"}}),
    ])
    (listing,) = call([("GET", "/api/wallet/snapshots", {"headers": AUTH})])
    assert listing.status_code == 200, listing.text
    names = [item["name"] for item in listing.json()["snapshots"]]
    assert names
    newest_after_first_buy = names[0]

    (second_buy,) = call([("POST", "/api/wallet/trades/buy", {"headers": AUTH, "json": {
        "symbol": "BTCUSDT", "amount_usdt": "1000", "idempotency_key": "snap-buy-2"}})])
    assert second_buy.status_code == 200, second_buy.text

    bad, restored, status = call([
        ("POST", "/api/wallet/restore", {"headers": AUTH, "json": {"snapshot": "../evil.sqlite3"}}),
        ("POST", "/api/wallet/restore", {"headers": AUTH, "json": {"snapshot": newest_after_first_buy}}),
        ("GET", "/api/wallet/status", {"headers": AUTH}),
    ])
    assert bad.status_code == 422
    assert restored.status_code == 200, restored.text
    body = restored.json()
    assert body["restored_from"] == newest_after_first_buy
    assert body["safety_backup"]
    # Стан після першої купівлі, не другої.
    assert Decimal(status.json()["cash_usdt"]) == Decimal("9000.001")
    assert Decimal(status.json()["positions"][0]["quantity"]) == Decimal("0.00999")


def test_cached_ticker_rejection_names_status_and_cache_age(trading_client):
    # 0.1.98 (скріншоти 0.1.97): відмова виконання за кешованим ticker має
    # називати статус і вік кешу, а не лише загальне «немає свіжої ціни».
    state, call = trading_client
    state["ticker"] = {**state["ticker"], "status": "CACHED",
                       "local_receive_age_seconds": 7.5}
    created, blocked = call([
        _init(),
        ("POST", "/api/wallet/trades/buy", {"headers": AUTH, "json": {
            "symbol": "BTCUSDT", "amount_usdt": "100", "idempotency_key": "cached-buy"}}),
    ])
    assert created.status_code == 200
    assert blocked.status_code == 503
    detail = blocked.json()["detail"]
    assert "CACHED" in detail and "7.5" in detail
