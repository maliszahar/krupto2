"""0.5.0: paper limit orders — resting orders, maker fills at the limit price.

Placement validates funds; evaluation fills only on a fresh-quote cross,
at exactly the limit price with the MAKER fee, under the same buy lock /
recovery gate / risk gate as market buys. Firm blocks reject honestly;
transient outages leave the order standing.
"""
import asyncio
from datetime import datetime, timezone
from decimal import Decimal

import pytest
from fastapi import HTTPException
from httpx import ASGITransport, AsyncClient

from backend.app import main as main_module
from backend.app.fee_engine import FeePolicy
from backend.app.limit_orders import LimitOrderStore
from backend.app.main import app

AUTH = {"x-session-token": "test-secret"}


@pytest.fixture()
def limit_client(tmp_path, monkeypatch):
    monkeypatch.setenv("SESSION_TOKEN", "test-secret")
    monkeypatch.setenv("CRYPTO_AI_SCALPER_DATA_DIR", str(tmp_path / "user-data"))
    monkeypatch.setattr(main_module, "_wallet", None)
    monkeypatch.setattr(main_module, "_risk_store", None)
    monkeypatch.setattr(main_module, "_limit_store", None)
    state = {"bid": "99900", "ask": "100000"}

    async def fake_ticker(symbol):
        return {"symbol": symbol, "status": "TIME_UNVERIFIED",
                "local_receive_age_seconds": 0.0,
                "bid": state["bid"], "ask": state["ask"],
                "quote_volume_24h": "50000000"}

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
    monkeypatch.setattr(main_module, "_limit_store", None)


def _init(amount="10000"):
    return ("POST", "/api/wallet/initialize", {"headers": AUTH, "json": {"amount_usdt": amount}})


def _place(**body):
    return ("POST", "/api/wallet/limit-orders", {"headers": AUTH, "json": body})


def _evaluate():
    return ("POST", "/api/wallet/limit-orders/evaluate", {"headers": AUTH})


def _list():
    return ("GET", "/api/wallet/limit-orders", {"headers": AUTH})


def _cancel(order_id):
    return ("POST", f"/api/wallet/limit-orders/{order_id}/cancel", {"headers": AUTH})


def _wallet_now():
    return ("GET", "/api/wallet/status", {"headers": AUTH})


def _buy_now():
    return ("POST", "/api/wallet/trades/buy", {"headers": AUTH, "json": {
        "symbol": "BTCUSDT", "amount_usdt": "1000", "idempotency_key": "seed-buy"}})


def test_buy_limit_rests_until_cross_then_fills_at_limit_price(limit_client):
    state, run = limit_client
    _, placed = run([_init(), _place(symbol="BTCUSDT", side="BUY", limit_price="99000",
                                   amount_usdt="1000")])
    assert placed.status_code == 201, placed.text
    order = placed.json()
    assert order["status"] == "PLACED"
    assert order["fill_price"] is None

    # Не перетнуло (ask 100000 > 99000) — гроші не рухаються.
    evaluated, wallet = run([_evaluate(), _wallet_now()])
    assert evaluated.json()["executed"] == []
    assert Decimal(wallet.json()["cash_usdt"]) == Decimal("10000")

    # Перетнуло: ask 98500 <= 99000 → виконання саме за лімітною ціною.
    state["ask"] = "98500"
    state["bid"] = "98400"
    evaluated, wallet = run([_evaluate(), _wallet_now()])
    payload = evaluated.json()
    assert len(payload["executed"]) == 1
    filled = payload["executed"][0]
    assert filled["order"]["status"] == "FILLED"
    assert filled["order"]["fill_price"] == "99000"
    assert filled["trade"]["price"] == "99000"
    # Кількість округлюється вниз до 8 знаків — копійка пилу лишається.
    assert abs(Decimal(wallet.json()["cash_usdt"]) - Decimal("9000")) < Decimal("0.01")
    positions = wallet.json()["positions"]
    assert len(positions) == 1 and positions[0]["symbol"] == "BTCUSDT"


def test_marketable_limit_fills_immediately_on_placement(limit_client):
    state, run = limit_client
    state["ask"] = "98500"
    state["bid"] = "98400"
    _, placed = run([_init(), _place(symbol="BTCUSDT", side="BUY", limit_price="99000",
                                   amount_usdt="500")])
    assert placed.status_code == 201, placed.text
    assert placed.json()["status"] == "FILLED"
    assert placed.json()["fill_price"] == "99000"


def test_placement_validation(limit_client):
    _state, run = limit_client
    _, too_much = run([_init(), _place(symbol="BTCUSDT", side="BUY", limit_price="99000",
                                     amount_usdt="99999")])
    assert too_much.status_code == 422
    sell_no_position, = run([_place(symbol="BTCUSDT", side="SELL", limit_price="99000",
                                    quantity="0.1")])
    assert sell_no_position.status_code == 422
    wrong_field, = run([_place(symbol="BTCUSDT", side="BUY", limit_price="99000",
                               quantity="0.1")])
    assert wrong_field.status_code == 422
    bad_side, = run([_place(symbol="BTCUSDT", side="HOLD", limit_price="99000",
                            amount_usdt="100")])
    assert bad_side.status_code == 422
    bad_symbol, = run([_place(symbol="BTCUSD", side="BUY", limit_price="99000",
                              amount_usdt="100")])
    assert bad_symbol.status_code == 400


def test_sell_limit_fills_on_bid_cross(limit_client):
    state, run = limit_client
    _b, bought, placed = run([_init(), _buy_now(),
                          _place(symbol="BTCUSDT", side="SELL", limit_price="101000",
                                 quantity="0.005")])
    assert bought.status_code == 200, bought.text
    assert placed.json()["status"] == "PLACED"

    state["bid"] = "101500"
    state["ask"] = "101600"
    evaluated, wallet = run([_evaluate(), _wallet_now()])
    assert len(evaluated.json()["executed"]) == 1
    assert evaluated.json()["executed"][0]["trade"]["price"] == "101000"
    final_cash = Decimal(wallet.json()["cash_usdt"])
    assert final_cash > Decimal("9000")  # продаж поповнив готівку


def test_cancel_rules(limit_client):
    _state, run = limit_client
    _, placed = run([_init(), _place(symbol="BTCUSDT", side="BUY", limit_price="99000",
                                   amount_usdt="100")])
    order_id = placed.json()["id"]
    cancelled, again, missing = run([_cancel(order_id), _cancel(order_id),
                                     _cancel("deadbeef" * 4)])
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == "CANCELLED"
    assert again.status_code == 409
    assert missing.status_code == 404


def test_risk_gate_block_rejects_at_fill(limit_client, monkeypatch):
    state, run = limit_client

    async def blocked(*args, **kwargs):
        raise HTTPException(status_code=403,
                            detail="Модуль ризиків блокує новий вхід [MAX_POSITIONS]: ліміт.")

    monkeypatch.setattr(main_module, "_enforce_risk_gate", blocked)
    _, placed = run([_init(), _place(symbol="BTCUSDT", side="BUY", limit_price="99000",
                                   amount_usdt="1000")])
    order_id = placed.json()["id"]
    state["ask"] = "98500"
    state["bid"] = "98400"
    evaluated, listed = run([_evaluate(), _list()])
    payload = evaluated.json()
    assert payload["executed"] == []
    assert len(payload["rejected"]) == 1
    stored = next(o for o in listed.json()["orders"] if o["id"] == order_id)
    assert stored["status"] == "REJECTED"
    assert "MAX_POSITIONS" in stored["reason"]


def test_fill_time_insufficient_cash_rejects(limit_client):
    state, run = limit_client
    _, placed = run([_init(), _place(symbol="BTCUSDT", side="BUY", limit_price="99000",
                                   amount_usdt="9500")])
    assert placed.json()["status"] == "PLACED"
    # Готівку витрачено ринковою купівлею до виконання ліміту.
    bought, = run([("POST", "/api/wallet/trades/buy", {"headers": AUTH, "json": {
        "symbol": "BTCUSDT", "amount_usdt": "9000", "idempotency_key": "spend-now"}})])
    assert bought.status_code == 200, bought.text
    state["ask"] = "98500"
    state["bid"] = "98400"
    evaluated, listed = run([_evaluate(), _list()])
    assert evaluated.json()["executed"] == []
    stored = next(o for o in listed.json()["orders"] if o["id"] == placed.json()["id"])
    assert stored["status"] == "REJECTED"
    assert "Недостатньо віртуальних USDT" in stored["reason"]


def test_maker_fee_rate_applied_to_limit_fill(limit_client, monkeypatch):
    state, run = limit_client

    def distinct_policy():
        return FeePolicy(
            maker_rate=Decimal("0.0005"), taker_rate=Decimal("0.002"),
            bnb_discount=Decimal("0"),
            assumption_source="test distinct maker/taker",
            as_of=datetime.now(timezone.utc).date().isoformat(),
        )

    monkeypatch.setattr(main_module, "_simulation_fee_policy", distinct_policy)
    _, placed = run([_init(), _place(symbol="BTCUSDT", side="BUY", limit_price="99000",
                                   amount_usdt="1000")])
    assert placed.json()["status"] == "PLACED"
    state["ask"] = "98500"
    state["bid"] = "98400"
    evaluated, = run([_evaluate()])
    trade = evaluated.json()["executed"][0]["trade"]
    assert trade["fee_rate"] == "0.0005"  # maker, не taker 0.002


def test_limit_orders_survive_store_restart(limit_client, monkeypatch):
    _state, run = limit_client
    _, placed = run([_init(), _place(symbol="BTCUSDT", side="BUY", limit_price="99000",
                                   amount_usdt="100")])
    order_id = placed.json()["id"]
    monkeypatch.setattr(main_module, "_limit_store", None)  # ніби перезапуск
    listed, = run([_list()])
    assert [o["id"] for o in listed.json()["orders"]] == [order_id]


def test_corrupt_store_file_fails_loudly(tmp_path):
    path = tmp_path / "limit_orders.json"
    path.write_text("{broken", encoding="utf-8")
    with pytest.raises(Exception) as excinfo:
        LimitOrderStore(path).list_orders()
    assert "пошкоджено" in str(excinfo.value)
