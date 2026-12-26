"""RES-001 (0.2.16): resource profiles, background gate, RAM guard.

Heavy jobs (parquet/dataset/baselines/backtests/history collection)
run behind a profile-sized gate with a RAM reserve; the interactive
path (prices, wallet, sells) never queues behind them.
"""
import asyncio
import threading
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from httpx import ASGITransport, AsyncClient

from backend.app import main as main_module
from backend.app.main import app
from backend.app.resources import (
    BackgroundGate,
    ResourceSettingsError,
    ResourceStore,
    detect_profile,
    ram_guard_allows,
    ram_reserve_gb,
    validate_profile,
)
from backend.app.selfcheck import build_selfcheck

AUTH = {"x-session-token": "test-secret"}


# --- pure core ------------------------------------------------------------

def test_detect_profile_tiers():
    assert detect_profile(16, 32) == "full"
    assert detect_profile(8, 16) == "full"
    assert detect_profile(8, 8) == "balanced"
    assert detect_profile(4, 32) == "balanced"
    assert detect_profile(4, 4) == "eco"
    assert detect_profile(2, 64) == "eco"
    assert detect_profile(0, 0) == "eco"


def test_validate_profile_rejects_unknown():
    assert validate_profile("eco") == "eco"
    for bad in ("turbo", "", None, 3, ["eco"]):
        with pytest.raises(ResourceSettingsError):
            validate_profile(bad)


def test_ram_reserve_is_percentage_of_total():
    assert ram_reserve_gb("eco", 32) == 8.0       # 25% of 32 GB
    assert ram_reserve_gb("balanced", 32) == 3.84  # 12%
    assert ram_reserve_gb("full", 32) == 1.6       # 5%
    assert ram_guard_allows("eco", 32, 9) is True
    assert ram_guard_allows("eco", 32, 7) is False
    assert ram_guard_allows("full", 32, 2) is True
    assert ram_guard_allows("full", 0, 0) is True  # unknown totals never block


def test_store_roundtrip_and_corrupt_fails_closed(tmp_path):
    store = ResourceStore(tmp_path / "resources.json")
    assert store.get_profile() is None  # auto
    assert store.set_profile("full") == "full"
    assert ResourceStore(tmp_path / "resources.json").get_profile() == "full"
    (tmp_path / "resources.json").write_text("{broken", encoding="utf-8")
    assert store.get_profile() == "eco"  # fail closed, most restrictive


def test_background_gate_caps_concurrency():
    gate = BackgroundGate(1)
    gate.acquire()
    done: list[int] = []
    waiter = threading.Thread(
        target=lambda: (gate.acquire(), done.append(1), gate.release()))
    waiter.start()
    waiter.join(timeout=0.3)
    assert waiter.is_alive() and done == [] and gate.active_count == 1
    gate.release()
    waiter.join(timeout=2)
    assert done == [1] and gate.active_count == 0


# --- RAM guard through _run_heavy -----------------------------------------

def _fake_memory(total_gb, available_gb):
    return lambda: SimpleNamespace(
        total=int(total_gb * 1024**3), available=int(available_gb * 1024**3))


def test_run_heavy_blocked_by_ram_guard(monkeypatch, tmp_path):
    monkeypatch.setenv("CRYPTO_AI_SCALPER_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(main_module, "_resource_store", None)
    monkeypatch.setattr(main_module, "_resource_gate", None)
    # 1 GB free of 32 GB: even "full" (5% = 1.6 GB reserve) must refuse.
    monkeypatch.setattr(main_module.psutil, "virtual_memory", _fake_memory(32, 1))
    with pytest.raises(HTTPException) as caught:
        main_module._run_heavy(lambda: 42)
    assert caught.value.status_code == 409
    assert "RESOURCE_GUARD" in caught.value.detail


def test_run_heavy_runs_when_memory_healthy(monkeypatch, tmp_path):
    monkeypatch.setenv("CRYPTO_AI_SCALPER_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(main_module, "_resource_store", None)
    monkeypatch.setattr(main_module, "_resource_gate", None)
    monkeypatch.setattr(main_module.psutil, "virtual_memory", _fake_memory(32, 20))
    assert main_module._run_heavy(lambda x: x + 1, 41) == 42
    assert main_module._get_resource_gate().active_count == 0  # slot released


# --- API ------------------------------------------------------------------

@pytest.fixture()
def resources_client(tmp_path, monkeypatch):
    monkeypatch.setenv("SESSION_TOKEN", "test-secret")
    monkeypatch.setenv("CRYPTO_AI_SCALPER_DATA_DIR", str(tmp_path / "user-data"))
    monkeypatch.setattr(main_module, "_resource_store", None)
    monkeypatch.setattr(main_module, "_resource_gate", None)

    async def run(actions):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            results = []
            for method, route, kwargs in actions:
                results.append(await client.request(method, route, **kwargs))
            return results

    yield lambda actions: asyncio.run(run(actions))


def test_resources_endpoints_report_and_persist_profile(resources_client):
    call = resources_client
    status, saved, rejected, reread = call([
        ("GET", "/api/system/resources", {"headers": AUTH}),
        ("POST", "/api/system/resources/settings", {"headers": AUTH, "json": {"profile": "eco"}}),
        ("POST", "/api/system/resources/settings", {"headers": AUTH, "json": {"profile": "turbo"}}),
        ("GET", "/api/system/resources", {"headers": AUTH}),
    ])
    assert status.status_code == 200
    body = status.json()
    assert body["profile"] in ("eco", "balanced", "full")
    assert body["profile_source"] == "auto"          # nothing saved yet
    assert body["saved_profile"] is None
    assert body["suggested_profile"] in ("eco", "balanced", "full")
    assert set(body["profiles"]) == {"eco", "balanced", "full"}
    assert body["profiles"]["eco"]["background_workers"] == 1
    assert body["gpu_mode"] == "monitor-only"        # honest: CPU compute only
    assert body["background_tasks"]                   # named gated task classes

    assert saved.status_code == 200
    saved_body = saved.json()
    assert saved_body["profile"] == "eco" and saved_body["profile_source"] == "saved"
    assert saved_body["saved_profile"] == "eco"
    assert saved_body["background_workers"] == 1

    assert rejected.status_code == 422
    assert reread.json()["profile"] == "eco"         # persisted across requests


def test_resources_settings_rejects_malformed_bodies(resources_client):
    call = resources_client
    missing, wrong_type, extra = call([
        ("POST", "/api/system/resources/settings", {"headers": AUTH, "json": {}}),
        ("POST", "/api/system/resources/settings", {"headers": AUTH, "json": {"profile": 5}}),
        ("POST", "/api/system/resources/settings", {"headers": AUTH, "json": {"profile": "full", "x": 1}}),
    ])
    assert missing.status_code == 422
    assert wrong_type.status_code == 422
    assert extra.status_code == 422  # strict: unknown keys not silently ignored


# --- selfcheck row ----------------------------------------------------------

class _FakeClient:
    async def _get_server_time_ms(self, *, timeout_seconds=None):
        return (1_700_000_000_000, 0.0)


class _FakeMarket:
    def __init__(self):
        self.client = _FakeClient()
        self._connection = "CONNECTED"
        self._universe_cache = (("BTCUSDT",), 100.0, "2026-12-24T00:00:00+00:00")
        self._universe_error = None
        self._universe_fallback_at = None

    def status(self):
        return {"connection": "CONNECTED", "quotes_received": 1, "quotes_total": 1}


class _FakeWalletOk:
    def snapshot(self):
        from backend.app.wallet import SpotWalletSnapshot
        return SpotWalletSnapshot(initialized=True, quote_asset="USDT",
                                  cash=Decimal("9900"), reserved=Decimal("0"),
                                  positions=())


def _stores(tmp_path):
    from backend.app.history import HistoryStore
    from backend.app.parquet_store import ParquetStore
    history = HistoryStore(tmp_path)
    return history, ParquetStore(history, tmp_path)


def test_selfcheck_resources_row_warns_when_guard_would_block(tmp_path, monkeypatch):
    monkeypatch.setattr("backend.app.selfcheck.shutil.disk_usage",
                        lambda _p: SimpleNamespace(total=100 * 1024**3,
                                                   used=10 * 1024**3,
                                                   free=90 * 1024**3))
    history, parquet = _stores(tmp_path)

    async def run(state):
        return await build_selfcheck(
            market_service=_FakeMarket(), wallet=_FakeWalletOk(),
            history_store=history, parquet_store=parquet, data_dir=tmp_path,
            resources_state=state)

    blocked = asyncio.run(run({
        "profile": "eco", "label_uk": "Економний", "background_workers": 1,
        "ram_reserve_gb": 8.0, "ram_available_gb": 2.0, "blocked": True}))
    row = next(c for c in blocked["checks"] if c["id"] == "resources")
    assert row["status"] == "warn" and "RAM-guard" in row["detail"]

    healthy = asyncio.run(run({
        "profile": "full", "label_uk": "Повний", "background_workers": 4,
        "ram_reserve_gb": 1.6, "ram_available_gb": 20.0, "blocked": False}))
    row = next(c for c in healthy["checks"] if c["id"] == "resources")
    assert row["status"] == "ok" and "Повний" in row["detail"]
