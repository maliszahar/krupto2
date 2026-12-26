"""0.2.21: Parquet auto-refresh — stale exports heal in background.

User complaint 2026-12-26: the stale-Parquet warning «завжди висить
червоним». The background loop now re-exports only stale series once the
history grew >=1000 rows past the last export (same threshold as the
selfcheck warn), under the resource gate. Manual export stays available.
"""
import asyncio
import time

import pytest
from httpx import ASGITransport, AsyncClient

from backend.app import main as main_module
from backend.app.main import app

AUTH = {"x-session-token": "test-secret"}


def _entry(symbol: str, interval: str, stale: bool, rows_behind: int) -> dict:
    return {"symbol": symbol, "interval": interval, "stale": stale,
            "rows_behind": rows_behind}


def _status(entries: list[dict]) -> dict:
    return {
        "entries": entries,
        "stale_files": sum(1 for e in entries if e["stale"]),
        "stale_rows_behind": sum(e["rows_behind"] for e in entries),
        "all_checksums_ok": True,
        "files": 3,
        "total_rows": 3000,
    }


class _FakeParquetStore:
    def __init__(self, status: dict, fail: bool = False):
        self._status = status
        self.fail = fail
        self.calls: list[tuple[list[str], str]] = []

    def status(self) -> dict:
        if self.fail == "status":
            raise RuntimeError("manifest unreadable")
        return self._status

    def export_many(self, symbols, interval: str) -> dict:
        self.calls.append((list(symbols), interval))
        if self.fail:
            raise RuntimeError("disk full")
        return {"interval": interval,
                "results": [{"symbol": s} for s in symbols],
                "failed": [], "skipped": []}


@pytest.fixture()
def auto_state(monkeypatch):
    saved = dict(main_module._parquet_auto_state)
    main_module._parquet_auto_state.update(
        # RA-14: відносний до monotonic час — тест не залежить від аптайму хоста.
        {"last_attempt_at": time.monotonic() - 1000.0, "last_export_at_ms": None,
         "last_files": 0, "last_error": None})
    monkeypatch.setattr(main_module, "_run_heavy",
                        lambda fn, *a, **k: fn(*a, **k))
    yield main_module._parquet_auto_state
    main_module._parquet_auto_state.update(saved)


def _install_store(monkeypatch, store: _FakeParquetStore) -> None:
    monkeypatch.setattr(main_module, "_get_parquet_store", lambda: store)


def test_targets_group_stale_series_by_interval():
    status = _status([
        _entry("BTCUSDT", "1m", True, 900),
        _entry("ETHUSDT", "1m", True, 735),
        _entry("BNBUSDT", "1m", False, 0),
        _entry("SOLUSDT", "5m", True, 0),  # stale прикметник без відставання — ігнор
    ])
    assert main_module._parquet_auto_targets(status) == {
        "1m": ["BTCUSDT", "ETHUSDT"]}


def test_due_threshold_and_attempt_gap():
    stale = _status([_entry("BTCUSDT", "1m", True, 1635)])  # як у скріншоті юзера
    fresh = _status([_entry("BTCUSDT", "1m", True, 999)])
    assert main_module._parquet_auto_due(stale, now_s=1000.0, last_attempt_s=0.0)
    assert not main_module._parquet_auto_due(fresh, now_s=1000.0, last_attempt_s=0.0)
    # Щойно намагалися — повторна спроба зарано (мін. інтервал між спробами).
    assert not main_module._parquet_auto_due(stale, now_s=1001.0, last_attempt_s=1000.0)
    assert not main_module._parquet_auto_due(None, now_s=1000.0, last_attempt_s=0.0)
    assert not main_module._parquet_auto_due(_status([]), now_s=1000.0, last_attempt_s=0.0)


def test_maybe_auto_exports_only_stale_and_records_state(monkeypatch, auto_state):
    store = _FakeParquetStore(_status([
        _entry("BTCUSDT", "1m", True, 900),
        _entry("ETHUSDT", "1m", True, 735),
        _entry("BNBUSDT", "1m", False, 0),
    ]))
    _install_store(monkeypatch, store)
    exported = asyncio.run(main_module._maybe_auto_export_parquet())
    assert exported == 2
    assert store.calls == [(["BTCUSDT", "ETHUSDT"], "1m")]
    assert auto_state["last_files"] == 2
    assert auto_state["last_export_at_ms"] is not None
    assert auto_state["last_error"] is None
    # Одразу вдруге: мінімальний інтервал між спробами блокує повтор.
    assert asyncio.run(main_module._maybe_auto_export_parquet()) == 0
    assert len(store.calls) == 1


def test_maybe_skips_below_threshold(monkeypatch, auto_state):
    store = _FakeParquetStore(_status([_entry("BTCUSDT", "1m", True, 12)]))
    _install_store(monkeypatch, store)
    assert asyncio.run(main_module._maybe_auto_export_parquet()) == 0
    assert store.calls == []


def test_maybe_survives_store_errors(monkeypatch, auto_state):
    broken_status = _FakeParquetStore({}, fail="status")
    _install_store(monkeypatch, broken_status)
    assert asyncio.run(main_module._maybe_auto_export_parquet()) == 0

    disk_full = _FakeParquetStore(
        _status([_entry("BTCUSDT", "1m", True, 5000)]), fail=True)
    _install_store(monkeypatch, disk_full)
    assert asyncio.run(main_module._maybe_auto_export_parquet()) == 0
    assert "disk full" in (auto_state["last_error"] or "")


@pytest.fixture()
def parquet_status_client(tmp_path, monkeypatch):
    monkeypatch.setenv("SESSION_TOKEN", "test-secret")
    monkeypatch.setenv("CRYPTO_AI_SCALPER_DATA_DIR", str(tmp_path / "user-data"))
    monkeypatch.setattr(main_module, "_history_store", None)
    monkeypatch.setattr(main_module, "_parquet_store", None)

    async def run():
        async with AsyncClient(transport=ASGITransport(app=app),
                               base_url="http://test") as client:
            return await client.get("/api/history/parquet/status", headers=AUTH)

    yield lambda: asyncio.run(run())
    monkeypatch.setattr(main_module, "_history_store", None)
    monkeypatch.setattr(main_module, "_parquet_store", None)


def test_status_endpoint_reports_auto_refresh_state(parquet_status_client, auto_state):
    response = parquet_status_client()
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["auto_refresh"]["last_export_at_ms"] is None
    assert body["auto_refresh"]["last_files"] == 0
    assert body["auto_refresh"]["last_error"] is None
