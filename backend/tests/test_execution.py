"""EXEC-001 (0.2.19): formal order states, impossible transitions blocked.

Every execution attempt becomes an Order: RECEIVED -> RISK_CHECKED ->
FILLED (buys), RECEIVED -> FILLED (sells), or REJECTED with the gate
reason. The pure machine raises on any transition outside its map;
the API records outcomes without ever breaking the trade itself.
Protective orders: PLACED -> TRIGGERED / CANCELLED / DROPPED.
"""
import asyncio
from decimal import Decimal

import pytest
from httpx import ASGITransport, AsyncClient

from backend.app import main as main_module
from backend.app.execution import (
    ALLOWED_TRANSITIONS,
    InvalidTransitionError,
    Order,
    OrderState,
    ProtectiveState,
    validate_transition,
)
from backend.app.main import app
from backend.app.protective import new_order

AUTH = {"x-session-token": "test-secret"}
FRESH = {
    "status": "TIME_UNVERIFIED", "local_receive_age_seconds": 0.0,
    "bid": "99900", "ask": "100000", "quote_volume_24h": "50000000",
}


# --- pure machine ---------------------------------------------------------

def test_buy_lifecycle_and_history():
    order = Order(key="k1", symbol="BTCUSDT", side="BUY", amount="1000")
    assert order.state is OrderState.RECEIVED
    order.transition(OrderState.RISK_CHECKED)
    order.transition(OrderState.FILLED)
    assert order.is_terminal
    assert [h["state"] for h in order.history] == ["RECEIVED", "RISK_CHECKED", "FILLED"]


def test_sell_shortcut_and_rejection_paths():
    sell = Order(key="k2", symbol="BTCUSDT", side="SELL")
    sell.transition(OrderState.FILLED)  # sells are never risk-gated
    assert sell.is_terminal

    rejected = Order(key="k3", symbol="BTCUSDT", side="BUY")
    rejected.transition(OrderState.REJECTED, "[RECONCILIATION_REQUIRED] blocked")
    assert rejected.reject_reason.startswith("[RECONCILIATION_REQUIRED]")
    assert rejected.is_terminal


def test_impossible_transitions_are_blocked():
    order = Order(key="k4", symbol="BTCUSDT", side="BUY")
    with pytest.raises(InvalidTransitionError):
        order.transition(OrderState.PARTIALLY_FILLED)  # must pass risk check first
    order.transition(OrderState.FILLED)
    with pytest.raises(InvalidTransitionError):
        order.transition(OrderState.REJECTED)          # terminal stays terminal
    with pytest.raises(InvalidTransitionError):
        order.transition(OrderState.RECEIVED)
    assert order.state is OrderState.FILLED  # unchanged by failed attempts


def test_partial_fill_state_exists_but_needs_risk_check():
    order = Order(key="k5", symbol="BTCUSDT", side="BUY")
    order.transition(OrderState.RISK_CHECKED)
    order.transition(OrderState.PARTIALLY_FILLED)
    order.transition(OrderState.CANCELLED)  # remainder cancelled (EXEC-002 territory)
    assert order.is_terminal


def test_protective_machine():
    validate_transition(
        {ProtectiveState.PLACED: frozenset({ProtectiveState.TRIGGERED})},
        ProtectiveState.PLACED, ProtectiveState.TRIGGERED)
    with pytest.raises(InvalidTransitionError):
        validate_transition(
            {ProtectiveState.TRIGGERED: frozenset()},
            ProtectiveState.TRIGGERED, ProtectiveState.PLACED)
    # every declared map entry is self-consistent
    for current, targets in ALLOWED_TRANSITIONS.items():
        for target in targets:
            assert target in ALLOWED_TRANSITIONS


# --- API ------------------------------------------------------------------

@pytest.fixture()
def execution_client(tmp_path, monkeypatch):
    monkeypatch.setenv("SESSION_TOKEN", "test-secret")
    monkeypatch.setenv("CRYPTO_AI_SCALPER_DATA_DIR", str(tmp_path / "user-data"))
    for name in ("_wallet", "_risk_store", "_protective_store", "_recovery_state"):
        monkeypatch.setattr(main_module, name, None)
    monkeypatch.setattr(main_module, "_orders", {})
    monkeypatch.setattr(main_module, "_protective_states", {})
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


def _init():
    return ("POST", "/api/wallet/initialize", {"headers": AUTH, "json": {"amount_usdt": "10000"}})


def _buy(key="ord-buy-1", **extra):
    body = {"symbol": "BTCUSDT", "amount_usdt": "1000", "idempotency_key": key}
    body.update(extra)
    return ("POST", "/api/wallet/trades/buy", {"headers": AUTH, "json": body})


def _orders():
    return ("GET", "/api/wallet/orders", {"headers": AUTH})


def _by_key(report):
    return {order["key"]: order for order in report["orders"]}


def test_buy_fill_records_full_lifecycle(execution_client):
    _state, call = execution_client
    _created, bought, report = call([_init(), _buy(), _orders()])
    assert bought.status_code == 200
    orders = _by_key(report.json())
    record = orders["ord-buy-1"]
    assert record["state"] == "FILLED" and record["terminal"] is True
    assert [h["state"] for h in record["history"]] == ["RECEIVED", "RISK_CHECKED", "FILLED"]
    assert report.json()["protective"] == []


def test_recovery_blocked_buy_is_rejected_with_reason(execution_client):
    _state, call = execution_client
    call([_init(), _buy(key="ord-b1")])
    # orphan protective order -> recovery BLOCKED (same setup as REC-001 tests)
    main_module._get_protective_store().upsert(
        new_order("ETHUSDT", Decimal("1950"), Decimal("2100"), Decimal("2000")))
    main_module._run_reconciliation()
    blocked, report = call([_buy(key="ord-b2"), _orders()])
    assert blocked.status_code == 409
    record = _by_key(report.json())["ord-b2"]
    assert record["state"] == "REJECTED"
    assert "[RECONCILIATION_REQUIRED]" in (record["reject_reason"] or "")
    assert [h["state"] for h in record["history"]] == ["RECEIVED", "REJECTED"]


def test_sell_lifecycle_and_replay_stays_single_filled_order(execution_client):
    _state, call = execution_client
    _c, _b1, _b2, _s, report = call([
        _init(),
        _buy(key="ord-r1"),
        _buy(key="ord-r1"),  # idempotent replay: wallet returns the same trade
        ("POST", "/api/wallet/trades/sell", {"headers": AUTH, "json": {
            "symbol": "BTCUSDT", "quantity": "0.005", "idempotency_key": "ord-s1"}}),
        _orders(),
    ])
    orders = _by_key(report.json())
    assert orders["ord-r1"]["state"] == "FILLED"
    assert [h["state"] for h in orders["ord-r1"]["history"]] == [
        "RECEIVED", "RISK_CHECKED", "FILLED"]  # replay adds no phantom transitions
    sell = orders["ord-s1"]
    assert sell["state"] == "FILLED"
    assert [h["state"] for h in sell["history"]] == ["RECEIVED", "FILLED"]


def test_protective_lifecycle_place_trigger_cancel(execution_client):
    state, call = execution_client
    _c, bought, placed_report = call([
        _init(),
        _buy(key="ord-p1", stop_loss_price="99000"),
        _orders(),
    ])
    assert bought.status_code == 200
    protective = {p["symbol"]: p["state"] for p in placed_report.json()["protective"]}
    assert protective["BTCUSDT"] == "PLACED"

    # price falls through the stop -> evaluate triggers a formal SELL order
    state["ticker"] = {**FRESH, "bid": "98000", "ask": "98100"}
    evaluated, after_trigger = call([
        ("POST", "/api/protective/evaluate", {"headers": AUTH, "json": {}}),
        _orders(),
    ])
    assert evaluated.status_code == 200
    assert len(evaluated.json()["executed"]) == 1
    orders = _by_key(after_trigger.json())
    trigger_orders = [o for o in orders.values()
                      if o["side"] == "SELL" and o["key"].startswith("protective-")]
    assert len(trigger_orders) == 1
    assert trigger_orders[0]["state"] == "FILLED"
    assert "trigger=" in (trigger_orders[0]["history"][-1]["reason"] or "")
    protective = {p["symbol"]: p["state"] for p in after_trigger.json()["protective"]}
    assert protective["BTCUSDT"] == "TRIGGERED"


def test_protective_cancel_and_drop_states(execution_client):
    _state, call = execution_client
    _c, _b, _placed, cancelled, after_cancel = call([
        _init(),
        _buy(key="ord-p2", stop_loss_price="99000"),
        _orders(),
        ("POST", "/api/protective/cancel", {"headers": AUTH, "json": {"symbol": "BTCUSDT"}}),
        _orders(),
    ])
    assert cancelled.json()["removed"] is True
    protective = {p["symbol"]: p["state"] for p in after_cancel.json()["protective"]}
    assert protective["BTCUSDT"] == "CANCELLED"

    # re-place, then sell everything manually -> protective DROPPED
    _b2, _placed2 = call([
        _buy(key="ord-p3", stop_loss_price="99000"),
        _orders(),
    ])
    (status,) = call([("GET", "/api/wallet/status", {"headers": AUTH})])
    quantity = status.json()["positions"][0]["quantity"]
    _s, after_drop = call([
        ("POST", "/api/wallet/trades/sell", {"headers": AUTH, "json": {
            "symbol": "BTCUSDT", "quantity": quantity, "idempotency_key": "ord-s2"}}),
        _orders(),
    ])
    assert _s.status_code == 200
    protective = {p["symbol"]: p["state"] for p in after_drop.json()["protective"]}
    assert protective["BTCUSDT"] == "DROPPED"
