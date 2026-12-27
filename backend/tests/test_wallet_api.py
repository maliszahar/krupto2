"""Virtual Spot paper-wallet API (Stage 05 step 1): opening balance only.

No real funds, no Binance account access: the wallet lives in a local
persistent ledger under a temporary data directory in these tests.
"""
import asyncio
from decimal import Decimal

import pytest
from httpx import ASGITransport, AsyncClient

from backend.app import main as main_module
from backend.app.main import app


@pytest.fixture()
def wallet_client(tmp_path, monkeypatch):
    monkeypatch.setenv("SESSION_TOKEN", "test-secret")
    monkeypatch.setenv("CRYPTO_AI_SCALPER_DATA_DIR", str(tmp_path / "user-data"))
    monkeypatch.setattr(main_module, "_wallet", None)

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


AUTH = {"x-session-token": "test-secret"}


def test_wallet_requires_session_token(wallet_client):
    (response,) = wallet_client([("GET", "/api/wallet/status", {})])
    assert response.status_code == 401


def test_wallet_starts_uninitialized_and_initialize_is_idempotent(wallet_client):
    before, created, repeated, after, conflict = wallet_client([
        ("GET", "/api/wallet/status", {"headers": AUTH}),
        ("POST", "/api/wallet/initialize", {"headers": AUTH, "json": {"amount_usdt": "1000"}}),
        ("POST", "/api/wallet/initialize", {"headers": AUTH, "json": {"amount_usdt": "1000"}}),
        ("GET", "/api/wallet/status", {"headers": AUTH}),
        ("POST", "/api/wallet/initialize", {"headers": AUTH, "json": {"amount_usdt": "500"}}),
    ])
    assert before.status_code == 200
    assert before.json()["initialized"] is False
    assert before.json()["cash_usdt"] == "0"
    assert before.json()["mode"] == "PAPER_ONLY"

    assert created.status_code == 200
    assert created.json()["initialized"] is True
    assert Decimal(created.json()["cash_usdt"]) == Decimal("1000")
    assert Decimal(created.json()["available_usdt"]) == Decimal("1000")
    assert Decimal(created.json()["reserved_usdt"]) == Decimal("0")

    # Same amount again: idempotent, balance unchanged (single opening entry).
    assert repeated.status_code == 200
    assert Decimal(repeated.json()["cash_usdt"]) == Decimal("1000")
    assert Decimal(after.json()["cash_usdt"]) == Decimal("1000")

    # Different amount after opening: conflict, never a silent second credit.
    assert conflict.status_code == 409


@pytest.mark.parametrize("amount", ["", "abc", "-5", "0", "0.00", "1e3", "10,5", "  "])
def test_wallet_initialize_rejects_invalid_amounts(wallet_client, amount):
    (response,) = wallet_client([
        ("POST", "/api/wallet/initialize", {"headers": AUTH, "json": {"amount_usdt": amount}}),
    ])
    assert response.status_code == 422
    (status,) = wallet_client([("GET", "/api/wallet/status", {"headers": AUTH})])
    assert status.json()["initialized"] is False


def test_wallet_balance_persists_across_reopen(wallet_client, tmp_path, monkeypatch):
    (created,) = wallet_client([
        ("POST", "/api/wallet/initialize", {"headers": AUTH, "json": {"amount_usdt": "250.50"}}),
    ])
    assert created.status_code == 200

    # Simulate an app restart: drop the cached wallet object, keep the files.
    monkeypatch.setattr(main_module, "_wallet", None)
    (status,) = wallet_client([("GET", "/api/wallet/status", {"headers": AUTH})])
    assert status.json()["initialized"] is True
    assert Decimal(status.json()["cash_usdt"]) == Decimal("250.50")

    data_files = list((tmp_path / "user-data").rglob("*.sqlite3"))
    assert data_files, "persistent ledger and/or snapshots must exist under the data directory"
