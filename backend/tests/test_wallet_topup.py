"""WALLET-001 (0.2.56): ідемпотентне поповнення paper-гаманця (top-up).

Поповнення — звичайний журнальний запис PAPER_TOPUP (CASH debit /
EQUITY:TOPUP credit): баланс незмінно виводиться з Ledger, повтор за
ключем не подвоює суму, а той самий ключ з іншою сумою — чесний конфлікт.
"""
import asyncio
from decimal import Decimal

import pytest
from httpx import ASGITransport, AsyncClient

from backend.app import main as main_module
from backend.app.fee_engine import FeePolicy
from backend.app.ledger import Ledger
from backend.app.main import app
from backend.app.wallet import SpotPaperWallet, WalletError

POLICY = FeePolicy(Decimal("0.001"), Decimal("0.001"), Decimal("0.25"),
                   "conditional test fixture", "2026-12-23")
D = Decimal


def _wallet(tmp_path, opening="10000", initialize=True):
    ledger = Ledger(tmp_path / "topup.sqlite3")
    wallet = SpotPaperWallet(ledger, tmp_path / "backups")
    if initialize:
        wallet.initialize(D(opening))
    return ledger, wallet


def test_topup_increases_cash_and_journal_total(tmp_path):
    ledger, wallet = _wallet(tmp_path)
    snapshot = wallet.top_up(D("2500"), "topup-1")
    assert snapshot.cash == D("12500")
    assert snapshot.topups_total_usdt == D("2500")
    assert ledger.balance("EQUITY:TOPUP", "USDT") == D("2500")
    kinds = [e.kind for e in ledger.entries()]
    assert kinds == ["PAPER_OPENING", "PAPER_TOPUP"]


def test_topup_replay_same_key_same_amount_is_noop(tmp_path):
    _, wallet = _wallet(tmp_path)
    wallet.top_up(D("2500"), "topup-1")
    again = wallet.top_up(D("2500"), "topup-1")
    assert again.cash == D("12500")
    assert again.topups_total_usdt == D("2500")


def test_topup_same_key_different_amount_conflicts(tmp_path):
    _, wallet = _wallet(tmp_path)
    wallet.top_up(D("2500"), "topup-1")
    with pytest.raises(WalletError):
        wallet.top_up(D("3000"), "topup-1")
    assert wallet.snapshot().cash == D("12500")


def test_topups_accumulate_and_trades_still_work(tmp_path):
    _, wallet = _wallet(tmp_path)
    wallet.top_up(D("2500"), "topup-1")
    wallet.top_up(D("500"), "topup-2")
    snapshot = wallet.snapshot()
    assert snapshot.cash == D("13000")
    assert snapshot.topups_total_usdt == D("3000")
    # Журнал із PAPER_TOPUP лишається відомим: snapshot/trades працюють.
    result = wallet.buy_market("BTCUSDT", D("1000"), D("100000"), POLICY, "buy-1")
    assert result.cash_change_usdt == D("-999.999")
    assert wallet.snapshot().cash == D("12000.001")
    assert wallet.snapshot().topups_total_usdt == D("3000")


def test_topup_requires_initialized_wallet_and_valid_inputs(tmp_path):
    _, wallet = _wallet(tmp_path, initialize=False)
    with pytest.raises(WalletError):
        wallet.top_up(D("100"), "topup-early")

    _, wallet = _wallet(tmp_path)
    with pytest.raises(WalletError):
        wallet.top_up(D("0"), "topup-zero")
    with pytest.raises(WalletError):
        wallet.top_up(D("-5"), "topup-neg")
    with pytest.raises(WalletError):
        wallet.top_up(100.0, "topup-float")  # float — не Decimal
    with pytest.raises(WalletError):
        wallet.top_up(D("100"), "   ")
    assert wallet.snapshot().cash == D("10000")


@pytest.fixture()
def topup_client(tmp_path, monkeypatch):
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


def test_topup_api_happy_path_replay_and_validation(topup_client):
    early, created, topped, replay, conflict, bad_amount = topup_client([
        ("POST", "/api/wallet/topup", {"headers": AUTH, "json": {"amount_usdt": "500", "idempotency_key": "t1"}}),
        ("POST", "/api/wallet/initialize", {"headers": AUTH, "json": {"amount_usdt": "1000"}}),
        ("POST", "/api/wallet/topup", {"headers": AUTH, "json": {"amount_usdt": "500", "idempotency_key": "t1"}}),
        ("POST", "/api/wallet/topup", {"headers": AUTH, "json": {"amount_usdt": "500", "idempotency_key": "t1"}}),
        ("POST", "/api/wallet/topup", {"headers": AUTH, "json": {"amount_usdt": "700", "idempotency_key": "t1"}}),
        ("POST", "/api/wallet/topup", {"headers": AUTH, "json": {"amount_usdt": "abc", "idempotency_key": "t2"}}),
    ])
    assert early.status_code == 409  # рахунок ще не створено
    assert created.status_code == 200
    assert topped.status_code == 200
    assert topped.json()["cash_usdt"] == "1500"
    assert topped.json()["topups_total_usdt"] == "500"
    assert replay.status_code == 200
    assert replay.json()["cash_usdt"] == "1500"  # повтор не подвоїв
    assert conflict.status_code == 409
    assert bad_amount.status_code == 422


def test_topup_requires_session_token(topup_client):
    (response,) = topup_client([
        ("POST", "/api/wallet/topup", {"json": {"amount_usdt": "500", "idempotency_key": "t1"}}),
    ])
    assert response.status_code == 401
