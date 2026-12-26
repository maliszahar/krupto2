"""WALLET-002 (0.2.18): Spot/Futures/BNB/experiment isolation.

Each scope owns a separate ledger file; initializing Futures, the BNB
reserve or Experiments must never move the main Spot paper balance.
Spot stays the only tradable scope (FUTURES-001 is DEFERRED).
"""
import asyncio
from decimal import Decimal
from types import SimpleNamespace

import pytest
from httpx import ASGITransport, AsyncClient

from backend.app import main as main_module
from backend.app.environments import (
    ENVIRONMENT_SPECS,
    BnbReserve,
    EnvironmentError,
    assert_isolated,
    environment_paths,
    validate_amount,
    validate_environment_name,
)
from backend.app.ledger import Ledger
from backend.app.main import app
from backend.app.selfcheck import build_selfcheck
from backend.app.wallet import SpotPaperWallet

AUTH = {"x-session-token": "test-secret"}


# --- pure core --------------------------------------------------------------

def test_environment_paths_are_distinct_files(tmp_path):
    paths = environment_paths(tmp_path)
    assert set(paths) == {"spot", "futures", "experiment", "bnb"}
    assert assert_isolated(paths) is True
    assert paths["spot"].name == "paper-ledger.sqlite3"
    # deliberately colliding map is detected
    colliding = dict(paths)
    colliding["futures"] = colliding["spot"]
    assert assert_isolated(colliding) is False


def test_validate_environment_and_amount():
    assert validate_environment_name("futures") == "futures"
    for bad in ("margin", "", None, 5):
        with pytest.raises(EnvironmentError):
            validate_environment_name(bad)
    assert validate_amount("2.5", unit="BNB") == Decimal("2.5")
    for bad in ("abc", "-5", "0", "", "  ", 5, 2.5, True, None):
        with pytest.raises(EnvironmentError):
            validate_amount(bad)


def test_bnb_reserve_is_isolated_and_single_opening(tmp_path):
    reserve = BnbReserve(Ledger(tmp_path / "bnb-ledger.sqlite3"))
    assert reserve.snapshot()["initialized"] is False
    snap = reserve.initialize(Decimal("2.5"))
    assert snap["initialized"] is True and snap["balance"] == Decimal("2.5")
    assert snap["balanced"] is True
    with pytest.raises(EnvironmentError):
        reserve.initialize(Decimal("1"))  # second opening forbidden


def test_futures_wallet_init_never_touches_spot(tmp_path):
    spot = SpotPaperWallet(Ledger(tmp_path / "paper-ledger.sqlite3"), tmp_path / "snapshots")
    futures = SpotPaperWallet(Ledger(tmp_path / "futures-ledger.sqlite3"), tmp_path / "snapshots-futures")
    spot.initialize(Decimal("10000"))
    before = spot.snapshot()
    futures.initialize(Decimal("500"))
    after = spot.snapshot()
    assert after.cash == before.cash == Decimal("10000")
    assert futures.snapshot().cash == Decimal("500")
    assert futures.snapshot().positions == ()


# --- API --------------------------------------------------------------------

@pytest.fixture()
def env_client(tmp_path, monkeypatch):
    monkeypatch.setenv("SESSION_TOKEN", "test-secret")
    monkeypatch.setenv("CRYPTO_AI_SCALPER_DATA_DIR", str(tmp_path / "user-data"))
    monkeypatch.setattr(main_module, "_wallet", None)
    monkeypatch.setattr(main_module, "_env_wallets", {})
    monkeypatch.setattr(main_module, "_bnb_reserve", None)

    async def run(actions):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            results = []
            for method, route, kwargs in actions:
                results.append(await client.request(method, route, **kwargs))
            return results

    yield lambda actions: asyncio.run(run(actions))
    monkeypatch.setattr(main_module, "_wallet", None)
    monkeypatch.setattr(main_module, "_env_wallets", {})
    monkeypatch.setattr(main_module, "_bnb_reserve", None)


def _by_name(report):
    return {env["name"]: env for env in report["environments"]}


def test_environments_listing_and_isolated_initialization(env_client):
    call = env_client
    listing, spot_init = call([
        ("GET", "/api/wallet/environments", {"headers": AUTH}),
        ("POST", "/api/wallet/initialize", {"headers": AUTH, "json": {"amount_usdt": "10000"}}),
    ])
    assert listing.status_code == 200
    body = listing.json()
    assert body["isolated"] is True
    assert body["active_trading_environment"] == "spot"
    envs = _by_name(body)
    assert set(envs) == {"spot", "futures", "experiment", "bnb"}
    assert envs["spot"]["tradable"] is True
    assert envs["futures"]["tradable"] is False
    assert envs["bnb"]["unit"] == "BNB" and envs["bnb"]["initialized"] is False
    assert spot_init.status_code == 200

    after_futures, status = call([
        ("POST", "/api/wallet/environments/futures/initialize",
         {"headers": AUTH, "json": {"amount": "500"}}),
        ("GET", "/api/wallet/status", {"headers": AUTH}),
    ])
    assert after_futures.status_code == 200
    envs = _by_name(after_futures.json())
    assert envs["futures"]["initialized"] is True and envs["futures"]["cash"] == "500"
    assert envs["spot"]["cash"] == "10000"  # untouched by futures init
    assert status.json()["cash_usdt"] == "10000"

    after_bnb, _again = call([
        ("POST", "/api/wallet/environments/bnb/initialize",
         {"headers": AUTH, "json": {"amount": "2.5"}}),
        ("POST", "/api/wallet/environments/bnb/initialize",
         {"headers": AUTH, "json": {"amount": "1"}}),
    ])
    envs = _by_name(after_bnb.json())
    assert envs["bnb"]["cash"] == "2.5" and envs["bnb"]["unit"] == "BNB"
    assert _again.status_code == 409  # second BNB opening forbidden


def test_environment_guards_reject_spot_unknown_and_bad_amounts(env_client):
    call = env_client
    spot_route, unknown, bad_amount, extra_key, double_futures = call([
        ("POST", "/api/wallet/environments/spot/initialize",
         {"headers": AUTH, "json": {"amount": "100"}}),
        ("POST", "/api/wallet/environments/margin/initialize",
         {"headers": AUTH, "json": {"amount": "100"}}),
        ("POST", "/api/wallet/environments/futures/initialize",
         {"headers": AUTH, "json": {"amount": "-5"}}),
        ("POST", "/api/wallet/environments/futures/initialize",
         {"headers": AUTH, "json": {"amount": "5", "extra": 1}}),
        ("POST", "/api/wallet/environments/experiment/initialize",
         {"headers": AUTH, "json": {"amount": "50"}}),
    ])
    assert spot_route.status_code == 409                      # spot has its own path
    assert "wallet/initialize" in spot_route.json()["detail"]
    assert unknown.status_code == 422
    assert bad_amount.status_code == 422
    assert extra_key.status_code == 422                       # strict body
    assert double_futures.status_code == 200                  # experiment scope works
    (again,) = call([
        ("POST", "/api/wallet/environments/experiment/initialize",
         {"headers": AUTH, "json": {"amount": "60"}})])
    assert again.status_code == 409                           # already initialized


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


def test_selfcheck_environments_row(tmp_path, monkeypatch):
    monkeypatch.setattr("backend.app.selfcheck.shutil.disk_usage",
                        lambda _p: SimpleNamespace(total=100 * 1024**3,
                                                   used=10 * 1024**3,
                                                   free=90 * 1024**3))
    from backend.app.history import HistoryStore
    from backend.app.parquet_store import ParquetStore
    history = HistoryStore(tmp_path)

    async def run(state):
        return await build_selfcheck(
            market_service=_FakeMarket(), wallet=_FakeWalletOk(),
            history_store=history, parquet_store=ParquetStore(history, tmp_path),
            data_dir=tmp_path, environments_state=state)

    ok = asyncio.run(run({"isolated": True}))
    row = next(c for c in ok["checks"] if c["id"] == "environments")
    assert row["status"] == "ok" and "окремі журнали" in row["detail"]

    broken = asyncio.run(run({"isolated": False}))
    row = next(c for c in broken["checks"] if c["id"] == "environments")
    assert row["status"] == "error"
