"""Stage 06 step 2 API: SL/TP placement, risk gate by stop distance, evaluation.

Fresh-ticker fakes only; no network. Buy at ask 100000, fresh bid 99900
unless a test moves the fixture.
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
def protective_client(tmp_path, monkeypatch):
    monkeypatch.setenv("SESSION_TOKEN", "test-secret")
    monkeypatch.setenv("CRYPTO_AI_SCALPER_DATA_DIR", str(tmp_path / "user-data"))
    monkeypatch.setattr(main_module, "_wallet", None)
    monkeypatch.setattr(main_module, "_risk_store", None)
    monkeypatch.setattr(main_module, "_protective_store", None)
    state = {"ticker": dict(FRESH)}

    async def fake_ticker(symbol):
        return {**state["ticker"], "symbol": symbol}

    monkeypatch.setattr(main_module.service, "ticker", fake_ticker)

    async def run(actions):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            results = []
            for method, route, kwargs in actions:
                results.append(await client.request(method, route, **kwargs))
            return results

    yield state, lambda actions: asyncio.run(run(actions))
    monkeypatch.setattr(main_module, "_wallet", None)
    monkeypatch.setattr(main_module, "_risk_store", None)
    monkeypatch.setattr(main_module, "_protective_store", None)


def _init(amount="10000"):
    return ("POST", "/api/wallet/initialize", {"headers": AUTH, "json": {"amount_usdt": amount}})


def _buy(amount="1000", key="buy-1", **extra):
    body = {"symbol": "BTCUSDT", "amount_usdt": amount, "idempotency_key": key}
    body.update(extra)
    return ("POST", "/api/wallet/trades/buy", {"headers": AUTH, "json": body})


def _place(symbol="BTCUSDT", **levels):
    body = {"symbol": symbol}
    body.update(levels)
    return ("POST", "/api/protective/orders", {"headers": AUTH, "json": body})


def _evaluate():
    return ("POST", "/api/protective/evaluate", {"headers": AUTH, "json": {}})


def _status():
    return ("GET", "/api/protective/status", {"headers": AUTH})


def test_place_and_status_monitoring(protective_client):
    _state, call = protective_client
    _created, _bought, placed, status = call([
        _init(),
        _buy(),
        _place(stop_loss_price="99500", take_profit_price="101000"),
        _status(),
    ])
    assert placed.status_code == 200, placed.text
    orders = status.json()["orders"]
    assert len(orders) == 1
    order = orders[0]
    assert order["symbol"] == "BTCUSDT"
    assert order["stop_loss_price"] == "99500"
    assert order["take_profit_price"] == "101000"
    assert order["fresh_bid"] == "99900"
    assert order["state"] == "MONITORING"
    assert Decimal(order["quantity"]) == Decimal("0.00999000")


def test_place_without_position_conflict_and_bad_levels(protective_client):
    _state, call = protective_client
    call([_init()])
    no_position, = call([_place(stop_loss_price="99500")])
    assert no_position.status_code == 409, no_position.text

    call([_buy()])
    above_market, below_target, no_levels = call([
        _place(stop_loss_price="100500"),      # SL above fresh bid 99900
        _place(take_profit_price="99000"),     # TP below fresh bid
        _place(),                              # neither level
    ])
    assert above_market.status_code == 422
    assert below_target.status_code == 422
    assert no_levels.status_code == 422


def test_stop_distance_risk_limit_blocks_placement(protective_client):
    _state, call = protective_client
    _created, _bought, blocked, ok = call([
        _init(),
        _buy(),  # qty 0.00999 at avg cost 100000, equity ~9999
        _place(stop_loss_price="90000"),   # risk 99.9 > 0.5% of ~9999 (~49.99)
        _place(stop_loss_price="99000"),   # risk 9.99 within limit
    ])
    assert blocked.status_code == 403, blocked.text
    assert "Ризик позиції" in blocked.json()["detail"]
    assert ok.status_code == 200, ok.text


def test_evaluate_triggers_stop_loss_and_closes_position(protective_client):
    state, call = protective_client
    call([_init(), _buy(), _place(stop_loss_price="99500", take_profit_price="101000")])
    # No trigger while bid stays between levels.
    (idle,) = call([_evaluate()])
    assert idle.json()["executed"] == []
    assert idle.json()["failed"] == []

    state["ticker"] = {**state["ticker"], "bid": "99400", "ask": "99500"}
    (evaluated,) = call([_evaluate()])
    assert evaluated.status_code == 200, evaluated.text
    body = evaluated.json()
    assert body["failed"] == []
    assert len(body["executed"]) == 1
    assert body["executed"][0]["trigger"] == "STOP_LOSS"
    assert Decimal(body["executed"][0]["trade"]["price"]) == Decimal("99400")
    assert Decimal(body["executed"][0]["trade"]["quantity"]) == Decimal("0.00999000")

    (status,) = call([("GET", "/api/wallet/status", {"headers": AUTH})])
    assert status.json()["positions"] == []
    (p_status,) = call([_status()])
    assert p_status.json()["orders"] == []


def test_evaluate_triggers_take_profit(protective_client):
    state, call = protective_client
    call([_init(), _buy(), _place(take_profit_price="101000")])
    state["ticker"] = {**state["ticker"], "bid": "101500", "ask": "101600"}
    (evaluated,) = call([_evaluate()])
    body = evaluated.json()
    assert body["executed"][0]["trigger"] == "TAKE_PROFIT"
    assert Decimal(body["executed"][0]["trade"]["price"]) == Decimal("101500")


def test_buy_with_stop_creates_order_and_risk_gate_blocks_far_stop(protective_client):
    _state, call = protective_client
    call([_init()])
    far_stop, bad_stop, bought = call([
        _buy(key="buy-far", stop_loss_price="90000"),   # est. risk 100 > 0.5% of 10000
        _buy(key="buy-bad", stop_loss_price="100000"),  # stop >= ask
        _buy(key="buy-good", stop_loss_price="99500", take_profit_price="102000"),
    ])
    assert far_stop.status_code == 403, far_stop.text
    assert "Ризик угоди" in far_stop.json()["detail"]
    # Повідомлення містить конкретні суми: ризик ~100 USDT проти ліміту 50.000 USDT (0.5% від 10000).
    assert "від капіталу (50" in far_stop.json()["detail"]
    assert bad_stop.status_code == 422, bad_stop.text
    assert bought.status_code == 200, bought.text

    (status,) = call([_status()])
    orders = status.json()["orders"]
    assert len(orders) == 1
    assert orders[0]["stop_loss_price"] == "99500"
    assert orders[0]["take_profit_price"] == "102000"


def test_manual_full_sell_cleans_order_and_evaluate_reports_gone(protective_client):
    _state, call = protective_client
    call([_init(), _buy(), _place(stop_loss_price="99500")])
    (sold,) = call([("POST", "/api/wallet/trades/sell", {"headers": AUTH, "json": {
        "symbol": "BTCUSDT", "quantity": "0.00999", "idempotency_key": "sell-all"}})])
    assert sold.status_code == 200, sold.text
    (p_status,) = call([_status()])
    assert p_status.json()["orders"] == []


def test_cancel_order(protective_client):
    _state, call = protective_client
    call([_init(), _buy(), _place(stop_loss_price="99500")])
    cancelled, again = call([
        ("POST", "/api/protective/cancel", {"headers": AUTH, "json": {"symbol": "BTCUSDT"}}),
        ("POST", "/api/protective/cancel", {"headers": AUTH, "json": {"symbol": "BTCUSDT"}}),
    ])
    assert cancelled.json()["removed"] is True
    assert again.json()["removed"] is False
    (p_status,) = call([_status()])
    assert p_status.json()["orders"] == []


def test_evaluate_with_stale_price_keeps_order_and_reports_failure(protective_client):
    state, call = protective_client
    call([_init(), _buy(), _place(stop_loss_price="99500")])
    state["ticker"] = {**state["ticker"], "status": "CACHED", "local_receive_age_seconds": 5.0}
    (evaluated,) = call([_evaluate()])
    body = evaluated.json()
    assert body["executed"] == []
    assert len(body["failed"]) == 1
    assert body["failed"][0]["symbol"] == "BTCUSDT"
    (p_status,) = call([_status()])
    assert p_status.json()["orders"][0]["state"] == "NO_FRESH_PRICE"


def test_background_tick_executes_stop_without_http_evaluate(protective_client):
    # AUD-01: фоновий backend-тік (той самий, що крутить lifespan-цикл)
    # виконує SL без жодного POST /evaluate і без відкритої сторінки гаманця.
    state, call = protective_client
    call([_init(), _buy(stop_loss_price="99000")])
    state["ticker"]["bid"] = "98000"  # свіжий Bid нижче стопа

    asyncio.run(main_module._protective_background_tick())

    (status,) = call([("GET", "/api/wallet/status", {"headers": AUTH})])
    assert status.status_code == 200, status.text
    assert status.json()["positions"] == []
    (prot,) = call([_status()])
    assert prot.json()["orders"] == []


def test_buy_rejects_stop_inside_the_spread(protective_client):
    # AUD-19: Bid 99900 < SL 99950 < Ask 100000 — тригер від Bid спрацював би
    # миттєво; купівля відхиляється валідацією від Bid.
    _state, call = protective_client
    call([_init()])
    (response,) = call([_buy(stop_loss_price="99950")])
    assert response.status_code == 422, response.text
    assert "Bid" in response.json()["detail"]


def test_buy_succeeds_with_warning_when_protective_store_fails(protective_client, monkeypatch):
    # AUD-22: купівля вже в журналі — падаючий upsert не перетворює її на 503.
    from backend.app.protective import ProtectiveError

    _state, call = protective_client

    class _FailingStore:
        def upsert(self, order):
            raise ProtectiveError("simulated store failure")

    monkeypatch.setattr(main_module, "_get_protective_store", lambda: _FailingStore())
    call([_init()])
    (response,) = call([_buy(stop_loss_price="99000")])
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["side"] == "BUY"
    assert "захисний ордер зберегти не вдалося" in body["protective_warning"]
