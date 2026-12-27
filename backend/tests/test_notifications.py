"""NOTIFY-001 (0.6.0): notifications ring — levels, anti-spam dedup, trade wiring.

Executions notify through _trade_payload (replays excluded), firm blocks
notify once per dedup window, and the frontend polls GET /api/notifications.
"""
import asyncio
from decimal import Decimal

import pytest
from httpx import ASGITransport, AsyncClient

from backend.app import main as main_module
from backend.app.main import app
from backend.app.notifications import STORE, NotificationStore

AUTH = {"x-session-token": "test-secret"}


def test_store_dedup_window_and_listing():
    store = NotificationStore()
    first = store.emit("warn", "cycle", "Блок", "деталь", dedup_key="k1",
                       dedup_window_s=60.0, now=1000.0)
    assert first is not None and first["id"] == 1 and first["level"] == "warn"
    suppressed = store.emit("warn", "cycle", "Блок", "деталь", dedup_key="k1",
                            dedup_window_s=60.0, now=1030.0)
    assert suppressed is None
    later = store.emit("warn", "cycle", "Блок", "деталь", dedup_key="k1",
                       dedup_window_s=60.0, now=1061.0)
    assert later is not None and later["id"] == 2
    listing = store.list_after(after_id=1)
    assert [item["id"] for item in listing["items"]] == [2]
    assert listing["latest_id"] == 2
    assert store.list_after(after_id=2)["items"] == []


def test_store_ring_cap_and_level_validation():
    store = NotificationStore(max_items=3)
    for index in range(5):
        store.emit("info", "system", f"n{index}")
    listing = store.list_after()
    assert [item["id"] for item in listing["items"]] == [3, 4, 5]
    assert listing["latest_id"] == 5
    with pytest.raises(ValueError):
        store.emit("loud", "system", "nope")


@pytest.fixture()
def notify_client(tmp_path, monkeypatch):
    monkeypatch.setenv("SESSION_TOKEN", "test-secret")
    monkeypatch.setenv("CRYPTO_AI_SCALPER_DATA_DIR", str(tmp_path / "user-data"))
    monkeypatch.setattr(main_module, "_wallet", None)
    monkeypatch.setattr(main_module, "_risk_store", None)
    monkeypatch.setattr(main_module, "_limit_store", None)
    STORE.clear()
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
    STORE.clear()
    monkeypatch.setattr(main_module, "_wallet", None)
    monkeypatch.setattr(main_module, "_risk_store", None)
    monkeypatch.setattr(main_module, "_limit_store", None)


def _init(amount="10000"):
    return ("POST", "/api/wallet/initialize", {"headers": AUTH, "json": {"amount_usdt": amount}})


def _buy(key="buy-1", amount="1000"):
    return ("POST", "/api/wallet/trades/buy", {"headers": AUTH, "json": {
        "symbol": "BTCUSDT", "amount_usdt": amount, "idempotency_key": key}})


def _notifications(after_id=0):
    return ("GET", f"/api/notifications?after_id={after_id}", {"headers": AUTH})


def test_successful_buy_notifies_once_even_on_replay(notify_client):
    _state, run = notify_client
    _i, bought, replayed, listing = run([_init(), _buy(), _buy(), _notifications()])
    assert bought.status_code == 200, bought.text
    assert replayed.status_code == 200, replayed.text
    items = listing.json()["items"]
    assert len(items) == 1
    item = items[0]
    assert item["level"] == "success" and item["category"] == "trade"
    assert item["title"] == "Куплено BTCUSDT"
    assert "комісія" in item["detail"]


def test_failed_buy_notifies_error_once_per_key(notify_client):
    _state, run = notify_client
    _init_done, first, second, listing = run([
        _init(), _buy(key="too-big", amount="99999"), _buy(key="too-big", amount="99999"),
        _notifications(),
    ])
    assert first.status_code >= 400 and second.status_code >= 400
    errors = [i for i in listing.json()["items"] if i["level"] == "error"]
    assert len(errors) == 1
    assert errors[0]["category"] == "trade"
    assert errors[0]["title"] == "Угоду не виконано"


def test_limit_fill_notifies_with_limit_category(notify_client):
    state, run = notify_client
    _i, placed = run([_init(), ("POST", "/api/wallet/limit-orders", {"headers": AUTH, "json": {
        "symbol": "BTCUSDT", "side": "BUY", "limit_price": "99000", "amount_usdt": "1000"}})])
    assert placed.json()["status"] == "PLACED"
    state["ask"] = "98500"
    state["bid"] = "98400"
    _evaluated, listing = run([
        ("POST", "/api/wallet/limit-orders/evaluate", {"headers": AUTH}),
        _notifications(),
    ])
    limit_items = [i for i in listing.json()["items"] if i["category"] == "limit"]
    assert len(limit_items) == 1
    assert limit_items[0]["level"] == "success"
    assert limit_items[0]["title"] == "Куплено BTCUSDT"


def test_test_endpoint_and_after_id_cursor(notify_client):
    _state, run = notify_client
    tested, listing = run([
        ("POST", "/api/notifications/test", {"headers": AUTH}),
        _notifications(),
    ])
    assert tested.status_code == 200, tested.text
    item = tested.json()
    assert item["level"] == "info" and item["category"] == "system"
    assert listing.json()["items"] == [item]
    empty, = run([_notifications(after_id=item["id"])])
    assert empty.json()["items"] == []
    assert empty.json()["latest_id"] == item["id"]
    assert Decimal("1") > 0  # sanity no-op to keep Decimal import honest
