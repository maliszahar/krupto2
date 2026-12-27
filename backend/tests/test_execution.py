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
        order.transition(OrderState.RECEIVED)  # self-loop / backwards jump not allowed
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

    async def fake_depth(symbol, limit=20):
        return state.get("depth")

    monkeypatch.setattr(main_module.service, "depth", fake_depth)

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


# --- EXEC-002: book walk, partial fills, safe remainder cancel -------------

def test_plan_parse_edges():
    from backend.app.execution import parse_depth_levels, plan_book_walk
    levels = parse_depth_levels(
        [["100", "2"], ["bad", "1"], ["0", "5"], ["100", "-1"], "junk", ["101"]])
    assert levels == [(Decimal("100"), Decimal("2"))]
    empty = plan_book_walk([], want_quantity=Decimal("1"))
    assert empty["filled_quantity"] == 0 and empty["avg_price"] is None
    assert empty["fully_filled"] is False
    with pytest.raises(ValueError):
        plan_book_walk(levels)
    with pytest.raises(ValueError):
        plan_book_walk(levels, want_notional=Decimal("1"), want_quantity=Decimal("1"))


def test_book_walk_full_buy_pays_impact(execution_client):
    state, call = execution_client
    state["depth"] = {
        "asks": [["100000", "0.004"], ["100200", "0.01"]],
        "bids": [["99900", "0.01"]],
    }
    _c, bought, report = call([_init(), _buy(key="ord-w1"), _orders()])
    assert bought.status_code == 200
    execution = bought.json()["execution"]
    assert execution["mode"] == "book-walk" and execution["partial"] is False
    assert execution["levels_used"] == 2
    assert float(execution["impact_bps"]) > 10  # walked into the worse level
    record = _by_key(report.json())["ord-w1"]
    assert record["state"] == "FILLED" and record["execution_mode"] == "book-walk"
    assert record["filled_quantity"] and float(record["impact_bps"]) > 10
    assert [h["state"] for h in record["history"]] == ["RECEIVED", "RISK_CHECKED", "FILLED"]


def test_book_walk_partial_buy_cancels_remainder_safely(execution_client):
    state, call = execution_client
    state["depth"] = {"asks": [["100000", "0.001"]], "bids": [["99900", "0.01"]]}
    _c, bought, report = call([_init(), _buy(key="ord-w2"), _orders()])
    assert bought.status_code == 200
    execution = bought.json()["execution"]
    assert execution["mode"] == "book-walk" and execution["partial"] is True
    record = _by_key(report.json())["ord-w2"]
    assert record["state"] == "CANCELLED"  # remainder cancelled, fill kept
    assert Decimal(record["filled_quantity"]) == Decimal("0.001")
    assert [h["state"] for h in record["history"]] == [
        "RECEIVED", "RISK_CHECKED", "PARTIALLY_FILLED", "CANCELLED"]
    assert "скасовано безпечно" in record["history"][-1]["reason"]
    (status,) = call([("GET", "/api/wallet/status", {"headers": AUTH})])
    # only the filled 100 USDT (+0.1 fee) left the account; remainder stayed
    assert Decimal(status.json()["cash_usdt"]) == Decimal("9899.9")
    assert Decimal(status.json()["positions"][0]["quantity"]) == Decimal("0.001")


def test_book_walk_partial_sell_keeps_remainder_position(execution_client):
    state, call = execution_client
    _c, _b = call([_init(), _buy(key="ord-w3")])  # no depth yet: fallback full fill
    (status,) = call([("GET", "/api/wallet/status", {"headers": AUTH})])
    full_qty = status.json()["positions"][0]["quantity"]
    state["depth"] = {"asks": [], "bids": [["99900", "0.004"]]}
    _s, report = call([
        ("POST", "/api/wallet/trades/sell", {"headers": AUTH, "json": {
            "symbol": "BTCUSDT", "quantity": full_qty, "idempotency_key": "ord-w4"}}),
        _orders(),
    ])
    assert _s.status_code == 200
    record = _by_key(report.json())["ord-w4"]
    assert record["state"] == "CANCELLED"
    assert record["filled_quantity"] == "0.004"
    assert [h["state"] for h in record["history"]] == [
        "RECEIVED", "PARTIALLY_FILLED", "CANCELLED"]
    (after,) = call([("GET", "/api/wallet/status", {"headers": AUTH})])
    remaining = Decimal(full_qty) - Decimal("0.004")
    assert Decimal(after.json()["positions"][0]["quantity"]) == remaining


def test_no_depth_falls_back_to_top_price_honestly(execution_client):
    _state, call = execution_client
    _c, bought, report = call([_init(), _buy(key="ord-w5"), _orders()])
    assert bought.status_code == 200
    assert bought.json()["execution"]["mode"] == "top-price-fallback"
    assert bought.json()["execution"]["impact_bps"] == "0.00"
    assert _by_key(report.json())["ord-w5"]["state"] == "FILLED"


def test_protective_cancel_second_time_is_safe_noop(execution_client):
    _state, call = execution_client
    _c, _b, first, second = call([
        _init(),
        _buy(key="ord-w6", stop_loss_price="99000"),
        ("POST", "/api/protective/cancel", {"headers": AUTH, "json": {"symbol": "BTCUSDT"}}),
        ("POST", "/api/protective/cancel", {"headers": AUTH, "json": {"symbol": "BTCUSDT"}}),
    ])
    assert first.json()["removed"] is True
    assert second.status_code == 200 and second.json()["removed"] is False


def test_buy_replans_under_lock_with_fresh_book(execution_client, monkeypatch):
    # RA-05 (0.2.50): первинний план бачить стару книгу (avg = топ), гейт
    # займає час — до виконання книга гіршає. У ledger має лягти СВІЖA
    # середня ціна з перепланування під локом, а не застаріла первинна.
    _state, call = execution_client
    calls = {"depth": 0}

    async def flipping_depth(symbol, limit=20):
        calls["depth"] += 1
        if calls["depth"] == 1:
            return {"asks": [["100000", "1"]], "bids": []}  # застаріла книга
        return {"asks": [["101000", "1"]], "bids": []}       # свіжа книга

    monkeypatch.setattr(main_module.service, "depth", flipping_depth)
    _c, bought = call([_init(), _buy(key="ra05-buy")])
    assert bought.status_code == 200, bought.text
    payload = bought.json()
    assert payload["price"] == "101000.00000000"
    assert payload["execution"]["avg_price"] == "101000.00000000"
    assert calls["depth"] >= 2  # первинний план + переплан під локом


def test_stop_risk_gate_uses_planned_avg_price(execution_client):
    # RA-06 (0.2.50): amount=10000, топ=100, стоп=99, книга дає avg=101.
    # Топ-оцінка ризику була б 100; чесна — qty×(101−99) ≈ 197.8.
    # Капітал 30000 → ліміт 0.5% = 150: гейт має заблокувати (403).
    state, call = execution_client
    state["ticker"] = {**FRESH, "bid": "99.5", "ask": "100"}
    state["depth"] = {"asks": [["101", "1000"]], "bids": [["99.5", "1000"]]}
    (init_result,) = call([("POST", "/api/wallet/initialize",
                            {"headers": AUTH, "json": {"amount_usdt": "30000"}})])
    assert init_result.status_code == 200, init_result.text
    (result,) = call([_buy(key="ra06-buy", amount_usdt="10000", stop_loss_price="99")])
    assert result.status_code == 403, result.text
    assert "RISK_PER_TRADE" in result.text
    (status,) = call([("GET", "/api/wallet/status", {"headers": AUTH})])
    assert status.json()["positions"] == []  # купівлю не виконано


class _StubVenueRegistry:
    def __init__(self, **filters):
        self._filters = filters

    def latest_as_of(self, symbol, ts_ms=None):
        return {"symbol": symbol, **self._filters}


def test_buy_without_registry_sync_marks_filters_not_applied(execution_client):
    # RA-08 (0.2.50): реєстр не синхронізовано -> виконання без фільтрів,
    # payload чесно каже venue_filters_applied=false (колишні 8dp).
    _state, call = execution_client
    _c, bought = call([_init(), _buy(key="ra08-none")])
    assert bought.status_code == 200, bought.text
    assert bought.json()["execution"]["venue_filters_applied"] is False


def test_buy_applies_venue_filters_when_registry_knows_symbol(execution_client, monkeypatch):
    # RA-08: фільтри відомі (step 0.001, minNotional 5) — кількість
    # виконання кратна кроку, payload маркує фільтри застосованими.
    _state, call = execution_client
    stub = _StubVenueRegistry(step_size="0.001", min_qty="0.00001", min_notional="5")
    monkeypatch.setattr(main_module, "_get_instrument_registry", lambda: stub)
    _c, bought = call([_init(), _buy(key="ra08-buy")])
    assert bought.status_code == 200, bought.text
    payload = bought.json()
    assert payload["execution"]["venue_filters_applied"] is True
    assert Decimal(payload["quantity"]) % Decimal("0.001") == 0


def test_buy_below_min_notional_rejected_when_filters_known(execution_client, monkeypatch):
    # RA-08: сума нижча за біржовий minNotional — відмова з причиною, не угода.
    _state, call = execution_client
    stub = _StubVenueRegistry(step_size="0.00001", min_qty="0.00001", min_notional="50")
    monkeypatch.setattr(main_module, "_get_instrument_registry", lambda: stub)
    _c, bought = call([_init(), _buy(key="ra08-small", amount_usdt="10")])
    assert bought.status_code == 409, bought.text
    assert "minNotional" in bought.text


def test_protective_stop_refused_on_unverified_equity(execution_client, monkeypatch):
    # RA-12 (0.2.51): капітал за собівартістю (COST) не дає ставити
    # захисний стоп — той самий fail-closed EQUITY_UNVERIFIED, що й у входів.
    _state, call = execution_client
    _c, bought = call([_init(), _buy(key="ra12-buy")])
    assert bought.status_code == 200, bought.text

    async def cost_equity(snapshot):
        return Decimal("10000"), "COST"

    monkeypatch.setattr(main_module, "_current_equity", cost_equity)
    (result,) = call([("POST", "/api/protective/orders",
                       {"headers": AUTH, "json": {"symbol": "BTCUSDT",
                                                   "stop_loss_price": "99000"}})])
    assert result.status_code == 403, result.text
    assert "EQUITY_UNVERIFIED" in result.text


def test_order_states_survive_restart_via_disk(execution_client, monkeypatch):
    # RA-17 (0.2.51): реєстр станів більше не лише в памʼяті — після
    # "перезапуску" (порожній _orders) FILLED-угода відновлюється з диска
    # разом із історією переходів.
    _state, call = execution_client
    _created, bought, _report = call([_init(), _buy(key="ord-persist-1"), _orders()])
    assert bought.status_code == 200, bought.text

    monkeypatch.setattr(main_module, "_orders", {})  # == рестарт процесу
    (report,) = call([_orders()])
    record = _by_key(report.json())["ord-persist-1"]
    assert record["state"] == "FILLED"
    assert [h["state"] for h in record["history"]] == ["RECEIVED", "RISK_CHECKED", "FILLED"]
    assert record["filled_quantity"]


def test_close_all_registers_order_states(execution_client):
    # RA-17 (0.2.51): CLOSE_ALL іде через _execute_sell — продажі
    # зʼявляються в реєстрі станів, а не лише в історії гаманця.
    _state, call = execution_client
    _created, bought, closed, report = call([
        _init(), _buy(key="ord-close-buy"),
        ("POST", "/api/risk/emergency", {"headers": AUTH, "json": {"action": "CLOSE_ALL"}}),
        _orders(),
    ])
    assert bought.status_code == 200, bought.text
    assert closed.status_code == 200, closed.text
    assert len(closed.json()["closed"]) == 1
    sell_key = closed.json()["closed"][0]["idempotency_key"]
    assert sell_key.startswith("close-all-")
    record = _by_key(report.json())[sell_key]
    assert record["side"] == "SELL" and record["state"] == "FILLED"
