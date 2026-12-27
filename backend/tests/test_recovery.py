"""REC-001 (0.2.15): recovery reconciliation core + buy gate.

After a crash the paper wallet must not accept NEW entries until its
stores reconcile: wallet integrity audit passed, and every protective
order has a matching open position. Sells/protective exits stay open.
"""
import asyncio
from decimal import Decimal

import pytest
from httpx import ASGITransport, AsyncClient

from backend.app import main as main_module
from backend.app.main import app
from backend.app.protective import new_order
from backend.app.recovery import reconcile

AUTH = {"x-session-token": "test-secret"}
FRESH = {
    "symbol": "BTCUSDT", "status": "TIME_UNVERIFIED", "local_receive_age_seconds": 0.0,
    "bid": "99900", "ask": "100000", "quote_volume_24h": "50000000",
}
WHEN = "2026-12-23T00:00:00+00:00"


# --- pure decision core ---------------------------------------------------

def test_reconcile_clean_stores_pass():
    verdict = reconcile(checked_at=WHEN, position_symbols={"BTCUSDT"},
                        protective_symbols=["BTCUSDT"])
    assert verdict["status"] == "OK" and verdict["blocked"] is False
    assert verdict["issues"] == []
    assert verdict["positions_count"] == 1 and verdict["protective_orders_count"] == 1


def test_reconcile_wallet_error_blocks():
    verdict = reconcile(checked_at=WHEN, wallet_error="WalletError: unbalanced")
    assert verdict["blocked"] is True and verdict["status"] == "BLOCKED"
    assert "цілісності" in verdict["issues"][0]


def test_reconcile_orphan_protective_blocks():
    verdict = reconcile(checked_at=WHEN, position_symbols={"BTCUSDT"},
                        protective_symbols=["BTCUSDT", "ETHUSDT"])
    assert verdict["blocked"] is True
    assert any("ETHUSDT" in issue for issue in verdict["issues"])


def test_reconcile_unreadable_protective_store_warns_but_does_not_block():
    # AUD-22 philosophy: protective-store failures warn, never fail a buy.
    verdict = reconcile(checked_at=WHEN, protective_error="ProtectiveError: boom")
    assert verdict["blocked"] is False
    assert any("захисні ордери" in warning for warning in verdict["warnings"])


def test_reconcile_damaged_lines_warn_but_do_not_block():
    verdict = reconcile(checked_at=WHEN, journal_invalid_lines=3,
                        prediction_log_invalid_lines=1)
    assert verdict["blocked"] is False
    assert len(verdict["warnings"]) == 2


# --- API gate -------------------------------------------------------------

@pytest.fixture()
def recovery_client(tmp_path, monkeypatch):
    monkeypatch.setenv("SESSION_TOKEN", "test-secret")
    monkeypatch.setenv("CRYPTO_AI_SCALPER_DATA_DIR", str(tmp_path / "user-data"))
    for name in ("_wallet", "_protective_store", "_prediction_journal",
                 "_prediction_log", "_recovery_state"):
        if hasattr(main_module, name):
            monkeypatch.setattr(main_module, name, None)

    async def fake_ticker(symbol):
        return dict(FRESH)

    monkeypatch.setattr(main_module.service, "ticker", fake_ticker)

    async def run(actions):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            results = []
            for method, route, kwargs in actions:
                results.append(await client.request(method, route, **kwargs))
            return results

    yield lambda actions: asyncio.run(run(actions))


def _init():
    return ("POST", "/api/wallet/initialize", {"headers": AUTH, "json": {"amount_usdt": "10000"}})


def _buy(key="buy-1"):
    return ("POST", "/api/wallet/trades/buy", {"headers": AUTH, "json": {
        "symbol": "BTCUSDT", "amount_usdt": "1000", "idempotency_key": key}})


def _sell(key="sell-1"):
    return ("POST", "/api/wallet/trades/sell", {"headers": AUTH, "json": {
        "symbol": "BTCUSDT", "quantity": "0.005", "idempotency_key": key}})


def test_orphan_protective_blocks_buys_but_not_sells(recovery_client):
    call = recovery_client
    _created, bought = call([_init(), _buy()])
    assert bought.status_code == 200

    # orphan protective order appears (e.g. position record lost in a crash)
    store = main_module._get_protective_store()
    store.upsert(new_order("ETHUSDT", Decimal("1950"), Decimal("2100"), Decimal("2000")))

    verdict = main_module._run_reconciliation()
    assert verdict["blocked"] is True
    assert any("ETHUSDT" in issue for issue in verdict["issues"])

    blocked_buy, sold = call([_buy("buy-2"), _sell()])
    assert blocked_buy.status_code == 409
    assert "RECONCILIATION_REQUIRED" in blocked_buy.json()["detail"]
    assert sold.status_code == 200  # sells are never gated by recovery

    # remove the orphan -> clean verdict -> buys flow again
    store.remove("ETHUSDT")
    _again, bought2 = call([
        ("POST", "/api/recovery/reconcile", {"headers": AUTH, "json": {}}),
        _buy("buy-3"),
    ])
    assert bought2.status_code == 200


def test_recovery_status_and_reconcile_endpoints(recovery_client):
    call = recovery_client
    created, status, reconciled = call([
        _init(),
        ("GET", "/api/recovery/status", {"headers": AUTH}),
        ("POST", "/api/recovery/reconcile", {"headers": AUTH, "json": {}}),
    ])
    assert created.status_code == 200
    assert status.status_code == 200
    body = status.json()
    assert body["status"] == "OK" and body["blocked"] is False
    assert body["positions_count"] == 0 and body["protective_orders_count"] == 0
    assert reconciled.status_code == 200 and reconciled.json()["blocked"] is False
    assert reconciled.json()["checked_at"]
