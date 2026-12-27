"""INSTRUMENT-001 (0.2.17): point-in-time registry of listings/filters.

Snapshots of public exchangeInfo are appended over time; diffs between
snapshots surface listings, disappearances (delistings), TRADING
halts/resumptions and filter changes. Nothing is inferred beyond what
two snapshots actually show.
"""
import asyncio
from decimal import Decimal
from types import SimpleNamespace

import pytest
from httpx import ASGITransport, AsyncClient

from backend.app import main as main_module
from backend.app.instruments import (
    InstrumentRegistryStore,
    diff_snapshots,
    parse_exchange_info,
)
from backend.app.main import app
from backend.app.selfcheck import build_selfcheck

AUTH = {"x-session-token": "test-secret"}
T1 = 1_700_000_000_000
T2 = T1 + 86_400_000


def _entry(symbol, status="TRADING", tick="0.01", step="0.001", min_qty="0.001", min_notional="5"):
    return {
        "symbol": symbol, "status": status, "quoteAsset": "USDT",
        "filters": [
            {"filterType": "PRICE_FILTER", "tickSize": tick},
            {"filterType": "LOT_SIZE", "stepSize": step, "minQty": min_qty},
            {"filterType": "MIN_NOTIONAL", "minNotional": min_notional},
            {"filterType": "ICEBERG_PARTS", "limit": "10"},
        ],
    }


def _payload(*entries):
    return {"timezone": "UTC", "symbols": list(entries)}


# --- parsing --------------------------------------------------------------

def test_parse_exchange_info_extracts_status_and_filters():
    records = parse_exchange_info(_payload(
        _entry("BTCUSDT"), _entry("LUNCUSDT", status="BREAK")))
    assert [r["symbol"] for r in records] == ["BTCUSDT", "LUNCUSDT"]
    btc = records[0]
    assert btc["status"] == "TRADING" and btc["quote_asset"] == "USDT"
    assert btc["tick_size"] == "0.01" and btc["step_size"] == "0.001"
    assert btc["min_qty"] == "0.001" and btc["min_notional"] == "5"


def test_parse_exchange_info_tolerates_missing_filters_and_garbage():
    records = parse_exchange_info({"symbols": [
        {"symbol": "ETHUSDT"},                      # no status/filters at all
        {"status": "TRADING"},                      # no symbol -> skipped
        "not-a-dict",                               # skipped
        {"symbol": "SOLUSDT", "filters": "nope"},   # broken filters -> Nones
    ]})
    assert [r["symbol"] for r in records] == ["ETHUSDT", "SOLUSDT"]
    assert records[0]["status"] is None and records[0]["tick_size"] is None
    assert parse_exchange_info(None) == []
    assert parse_exchange_info({}) == []


# --- diffing --------------------------------------------------------------

def test_diff_snapshots_classifies_every_change_kind():
    prev = {r["symbol"]: r for r in parse_exchange_info(_payload(
        _entry("BTCUSDT"), _entry("OLDUSDT"), _entry("HALTUSDT"),
        _entry("BACKUSDT", status="BREAK")))}
    curr = {r["symbol"]: r for r in parse_exchange_info(_payload(
        _entry("BTCUSDT", tick="0.05"),                    # filter change
        _entry("HALTUSDT", status="HALT"),                 # halted
        _entry("BACKUSDT"),                                 # resumed (TRADING)
        _entry("NEWUSDT"),                                  # listed
    ))}                                                     # OLDUSDT removed
    diff = diff_snapshots(prev, curr)
    assert diff["listed"] == ["NEWUSDT"]
    assert diff["removed"] == ["OLDUSDT"]
    assert diff["halted"] == ["HALTUSDT"]
    assert diff["resumed"] == ["BACKUSDT"]
    assert diff["filter_changes"] == [
        {"symbol": "BTCUSDT", "field": "tick_size", "old": "0.01", "new": "0.05"}]
    assert diff["counts"] == {"listed": 1, "removed": 1, "halted": 1,
                              "resumed": 1, "filter_changes": 1}


def test_diff_snapshots_identical_maps_is_empty():
    snap = {r["symbol"]: r for r in parse_exchange_info(_payload(_entry("BTCUSDT")))}
    diff = diff_snapshots(snap, dict(snap))
    assert diff["counts"] == {"listed": 0, "removed": 0, "halted": 0,
                              "resumed": 0, "filter_changes": 0}


# --- store / point-in-time --------------------------------------------------

def test_store_point_in_time_queries(tmp_path):
    store = InstrumentRegistryStore(tmp_path / "instruments.jsonl")
    store.record_snapshot(parse_exchange_info(_payload(
        _entry("BTCUSDT", tick="0.01"), _entry("ETHUSDT"))), T1)
    store.record_snapshot(parse_exchange_info(_payload(
        _entry("BTCUSDT", tick="0.05"), _entry("ETHUSDT"))), T2)

    assert store.latest_as_of("BTCUSDT", T1)["tick_size"] == "0.01"   # as of then
    assert store.latest_as_of("BTCUSDT", T2)["tick_size"] == "0.05"   # as of now
    assert store.latest_as_of("BTCUSDT")["tick_size"] == "0.05"
    assert store.first_seen("BTCUSDT")["recorded_at_ms"] == T1
    assert store.latest_as_of("NOPEUSDT") is None
    history = store.history("BTCUSDT")
    assert [r["recorded_at_ms"] for r in history] == [T2, T1]

    ts, snap = store.latest_snapshot()
    assert ts == T2 and snap["BTCUSDT"]["tick_size"] == "0.05"
    status = store.status()
    assert status["symbols_known"] == 2 and status["records"] == 4
    assert status["snapshots"] == 2 and status["invalid_lines"] == 0
    assert status["last_recorded_at_ms"] == T2


def test_store_counts_damaged_lines_and_keeps_good_ones(tmp_path):
    path = tmp_path / "instruments.jsonl"
    store = InstrumentRegistryStore(path)
    store.record_snapshot(parse_exchange_info(_payload(_entry("BTCUSDT"))), T1)
    with path.open("a", encoding="utf-8") as handle:
        handle.write("{broken json\n")
        handle.write('{"no_symbol": true}\n')
    status = store.status()
    assert status["invalid_lines"] == 2 and status["records"] == 1
    assert store.latest_as_of("BTCUSDT")["status"] == "TRADING"


# --- API ------------------------------------------------------------------

@pytest.fixture()
def instruments_client(tmp_path, monkeypatch):
    monkeypatch.setenv("SESSION_TOKEN", "test-secret")
    monkeypatch.setenv("CRYPTO_AI_SCALPER_DATA_DIR", str(tmp_path / "user-data"))
    monkeypatch.setattr(main_module, "_instrument_registry", None)
    state = {"payload": _payload(_entry("BTCUSDT"), _entry("ETHUSDT"))}

    async def fake_exchange_info():
        return state["payload"]

    monkeypatch.setattr(main_module.service, "exchange_info", fake_exchange_info)

    async def run(actions):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            results = []
            for method, route, kwargs in actions:
                results.append(await client.request(method, route, **kwargs))
            return results

    yield state, (lambda actions: asyncio.run(run(actions)))


def test_sync_status_and_point_in_time_endpoints(instruments_client):
    state, call = instruments_client
    empty_status, first_sync = call([
        ("GET", "/api/system/instruments/status", {"headers": AUTH}),
        ("POST", "/api/system/instruments/sync", {"headers": AUTH, "json": {}}),
    ])
    assert empty_status.json()["records"] == 0
    assert empty_status.json()["symbols_known"] == 0
    assert first_sync.status_code == 200
    body = first_sync.json()
    assert body["symbols"] == 2 and body["written"] == 2
    assert body["previous_snapshot_at_ms"] is None
    assert body["diff"]["counts"]["listed"] == 2  # first snapshot: everything is new

    # second sync: BTC tick changed, ETH vanished, SOL listed
    state["payload"] = _payload(_entry("BTCUSDT", tick="0.05"), _entry("SOLUSDT"))
    _second_sync, status_after, info, missing, malformed = call([
        ("POST", "/api/system/instruments/sync", {"headers": AUTH, "json": {}}),
        ("GET", "/api/system/instruments/status", {"headers": AUTH}),
        ("GET", "/api/system/instruments/BTCUSDT", {"headers": AUTH}),
        ("GET", "/api/system/instruments/NOPEUSDT", {"headers": AUTH}),
        ("GET", "/api/system/instruments/BTC", {"headers": AUTH}),
    ])
    diff_counts = _second_sync.json()["diff"]["counts"]
    assert diff_counts == {"listed": 1, "removed": 1, "halted": 0,
                           "resumed": 0, "filter_changes": 1}
    assert status_after.json()["symbols_known"] == 3
    assert status_after.json()["snapshots"] == 2
    assert info.status_code == 200
    info_body = info.json()
    assert info_body["latest"]["tick_size"] == "0.05"
    assert info_body["first_seen"]["tick_size"] == "0.01"
    assert len(info_body["history"]) == 2
    assert missing.status_code == 404
    assert malformed.status_code == 422


def test_sync_with_empty_binance_payload_is_honest_503(instruments_client, monkeypatch):
    state, call = instruments_client
    state["payload"] = {"symbols": []}
    (response,) = call([
        ("POST", "/api/system/instruments/sync", {"headers": AUTH, "json": {}})])
    assert response.status_code == 503
    assert "порожній" in response.json()["detail"]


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


def test_selfcheck_instruments_row(tmp_path, monkeypatch):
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
            data_dir=tmp_path, instruments_state=state)

    empty = asyncio.run(run({"records": 0, "symbols_known": 0,
                             "snapshots": 0, "invalid_lines": 0}))
    row = next(c for c in empty["checks"] if c["id"] == "instruments")
    assert row["status"] == "warn" and "порожній" in row["detail"]

    known = asyncio.run(run({"records": 1200, "symbols_known": 600,
                             "snapshots": 2, "invalid_lines": 0}))
    row = next(c for c in known["checks"] if c["id"] == "instruments")
    assert row["status"] == "ok" and "600" in row["detail"]


def test_instruments_auto_sync_due_rules():
    # 0.2.71: порожній реєстр або снапшот віком >= доби -> потрібен автосинк;
    # свіжий снапшот -> ні; битий timestamp -> так (чесна повторна спроба).
    due = main_module._instruments_sync_due
    assert due({}, T2)
    assert due({"records": 0, "last_recorded_at_ms": None}, T2)
    assert due({"records": 10, "last_recorded_at_ms": T1}, T2)  # рівно доба
    assert not due({"records": 10, "last_recorded_at_ms": T2}, T2 + 1000)
    assert due({"records": 10, "last_recorded_at_ms": "x"}, T2)
