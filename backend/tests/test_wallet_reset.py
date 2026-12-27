"""WALLET-001 (0.2.57): скидання віртуального гаманця з архівом журналу.

Скидання закриває поточний Ledger, перейменовує його файл в архів поруч
(нічого не видаляє) і створює порожній журнал за тим самим шляхом:
гаманець неініціалізований, далі — штатний initialize. Повторне скидання
порожнього гаманця — no-op. API блокує скидання за активних ордерів і
увімкненого циклу та без явного confirm=true.
"""
import asyncio
from decimal import Decimal

import pytest
from httpx import ASGITransport, AsyncClient

from backend.app import main as main_module
from backend.app.fee_engine import FeePolicy
from backend.app.ledger import Ledger
from backend.app.main import app
from backend.app.protective import new_order
from backend.app.risk import RiskStore
from backend.app.wallet import SpotPaperWallet, WalletError

POLICY = FeePolicy(Decimal("0.001"), Decimal("0.001"), Decimal("0.25"),
                   "conditional test fixture", "2026-12-23")
D = Decimal


def _wallet(tmp_path, opening="10000"):
    ledger = Ledger(tmp_path / "paper-ledger.sqlite3")
    wallet = SpotPaperWallet(ledger, tmp_path / "backups")
    wallet.initialize(D(opening))
    return ledger, wallet


def test_reset_archives_journal_and_returns_uninitialized_wallet(tmp_path):
    ledger, wallet = _wallet(tmp_path)
    wallet.top_up(D("500"), "topup-1")
    wallet.buy_market("BTCUSDT", D("1000"), D("100000"), POLICY, "buy-1")

    snapshot = wallet.reset("reset-1")

    assert snapshot.initialized is False
    assert snapshot.cash == D("0")
    assert snapshot.positions == ()
    assert snapshot.topups_total_usdt == D("0")
    archives = list(tmp_path.glob("paper-ledger.reset-*.sqlite3"))
    assert len(archives) == 1
    # Архів — справжній попередній журнал: відкривається й містить записи.
    archived = Ledger(archives[0])
    kinds = [e.kind for e in archived.entries()]
    assert kinds[0] == "PAPER_OPENING"
    assert "PAPER_TOPUP" in kinds and "PAPER_BUY" in kinds
    archived.close()
    # Новий журнал за старим шляхом порожній і гаманець ним користується.
    assert Ledger(tmp_path / "paper-ledger.sqlite3").entries() == []


def test_reset_then_reinitialize_and_trade(tmp_path):
    _, wallet = _wallet(tmp_path)
    wallet.buy_market("BTCUSDT", D("1000"), D("100000"), POLICY, "buy-old")
    wallet.reset("reset-1")

    wallet.initialize(D("2000"))
    result = wallet.buy_market("BTCUSDT", D("1000"), D("100000"), POLICY, "buy-new")
    assert result.cash_change_usdt == D("-999.999")
    assert wallet.snapshot().cash == D("1000.001")


def test_reset_on_empty_wallet_is_noop_and_validates_key(tmp_path):
    ledger = Ledger(tmp_path / "paper-ledger.sqlite3")
    wallet = SpotPaperWallet(ledger, tmp_path / "backups")
    snapshot = wallet.reset("reset-empty")
    assert snapshot.initialized is False
    assert list(tmp_path.glob("paper-ledger.reset-*.sqlite3")) == []
    with pytest.raises(WalletError):
        wallet.reset("   ")
    with pytest.raises(WalletError):
        wallet.reset(None)  # type: ignore[arg-type]


def test_second_reset_after_first_is_noop(tmp_path):
    _, wallet = _wallet(tmp_path)
    wallet.reset("reset-1")
    again = wallet.reset("reset-2")
    assert again.initialized is False
    assert len(list(tmp_path.glob("paper-ledger.reset-*.sqlite3"))) == 1


def test_risk_reset_anchors_clears_state_keeps_config(tmp_path):
    store = RiskStore(tmp_path / "risk.json")
    store.initialize_anchors(D("10000"))
    state = store.reset_anchors()
    assert state.day_date is None
    assert state.day_start_adjusted_equity is None
    assert state.last_adjusted_equity is None
    assert state.adjusted_high_water_mark == D("0")
    assert state.external_net_total == D("0")
    # Після очищення initialize_anchors знову заякорює відкриття чисто.
    anchored = store.initialize_anchors(D("3000"))
    assert anchored.day_start_adjusted_equity == D("3000")
    assert anchored.adjusted_high_water_mark == D("3000")


@pytest.fixture()
def reset_client(tmp_path, monkeypatch):
    monkeypatch.setenv("SESSION_TOKEN", "test-secret")
    monkeypatch.setenv("CRYPTO_AI_SCALPER_DATA_DIR", str(tmp_path / "user-data"))
    monkeypatch.setattr(main_module, "_wallet", None)
    monkeypatch.setattr(main_module, "_fee_settings_store_instance", None)
    # Ізольовані стори навколишніх контурів (иначе сусідні тести/прогони течуть).
    monkeypatch.setattr(main_module, "_protective_store", None)
    monkeypatch.setattr(main_module, "_limit_store", None)
    monkeypatch.setattr(main_module, "_risk_store", None)
    monkeypatch.setattr(main_module, "_paper_cycle_store", None)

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
    monkeypatch.setattr(main_module, "_protective_store", None)


AUTH = {"x-session-token": "test-secret"}
RESET_BODY = {"confirm": True, "idempotency_key": "reset-api-1"}


def test_reset_api_requires_confirm_and_resets(reset_client):
    no_confirm, created, reset, again = reset_client([
        ("POST", "/api/wallet/reset", {"headers": AUTH, "json": {"confirm": False, "idempotency_key": "r0"}}),
        ("POST", "/api/wallet/initialize", {"headers": AUTH, "json": {"amount_usdt": "1000"}}),
        ("POST", "/api/wallet/reset", {"headers": AUTH, "json": RESET_BODY}),
        ("POST", "/api/wallet/reset", {"headers": AUTH, "json": RESET_BODY}),
    ])
    assert no_confirm.status_code == 422
    assert created.status_code == 200
    assert reset.status_code == 200
    assert reset.json()["initialized"] is False
    assert reset.json()["cash_usdt"] == "0"
    assert again.status_code == 200  # повтор на порожньому гаманці — no-op
    assert again.json()["initialized"] is False


def test_reset_api_blocked_by_protective_order(reset_client, tmp_path):
    (created,) = reset_client([
        ("POST", "/api/wallet/initialize", {"headers": AUTH, "json": {"amount_usdt": "1000"}}),
    ])
    assert created.status_code == 200
    store = main_module._get_protective_store()
    store.upsert(new_order("BTCUSDT", D("90000"), None, D("100000")))
    try:
        (blocked,) = reset_client([("POST", "/api/wallet/reset", {"headers": AUTH, "json": RESET_BODY})])
        assert blocked.status_code == 409
        assert "захисних" in blocked.json()["detail"]
    finally:
        store.remove("BTCUSDT")
    (reset,) = reset_client([("POST", "/api/wallet/reset", {"headers": AUTH, "json": RESET_BODY})])
    assert reset.status_code == 200


def test_reset_api_blocked_by_enabled_paper_cycle(reset_client, monkeypatch):
    (created,) = reset_client([
        ("POST", "/api/wallet/initialize", {"headers": AUTH, "json": {"amount_usdt": "1000"}}),
    ])
    assert created.status_code == 200
    monkeypatch.setattr(
        main_module, "_get_paper_cycle_store",
        lambda: type("Stub", (), {"get": staticmethod(lambda: ({"enabled": True}, {}))})())
    (blocked,) = reset_client([("POST", "/api/wallet/reset", {"headers": AUTH, "json": RESET_BODY})])
    assert blocked.status_code == 409
    assert "цикл" in blocked.json()["detail"]


def test_reset_requires_session_token(reset_client):
    (response,) = reset_client([("POST", "/api/wallet/reset", {"json": RESET_BODY})])
    assert response.status_code == 401
