"""Stage 07 step 3 (DATA-003) API: build + status over seeded Parquet."""
import asyncio
import time
from datetime import datetime, timezone

import pytest
from httpx import ASGITransport, AsyncClient

from backend.app import main as main_module
from backend.app.main import app

AUTH = {"x-session-token": "test-secret"}
STEP = 60_000
NOW_MS = int(time.time() * 1000)
BASE = (NOW_MS // STEP) * STEP - 20 * STEP
RECEIVED = datetime.fromtimestamp((BASE + 25 * STEP) / 1000, tz=timezone.utc)


def _raw_candle(open_time: int, close: str = "100") -> dict:
    return {
        "open_time_ms": open_time,
        "close_time_ms": open_time + STEP - 1,
        "open": "99", "high": "105", "low": "95", "close": close, "volume": "10",
    }


@pytest.fixture()
def dataset_client(tmp_path, monkeypatch):
    monkeypatch.setenv("SESSION_TOKEN", "test-secret")
    monkeypatch.setenv("CRYPTO_AI_SCALPER_DATA_DIR", str(tmp_path / "user-data"))
    monkeypatch.setattr(main_module, "_history_store", None)
    monkeypatch.setattr(main_module, "_parquet_store", None)
    monkeypatch.setattr(main_module, "_dataset_store", None)

    class _FixtureUniverseService:
        async def universe(self):
            return {"symbols": ["BTCUSDT", "ETHUSDT"], "count": 2,
                    "featured": ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT"],
                    "source": "FALLBACK_FEATURED_5", "discovered_at": None, "error": "fixture"}

    monkeypatch.setattr(app.state, "market_service", _FixtureUniverseService(), raising=False)

    async def run(actions):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            results = []
            for method, route, kwargs in actions:
                results.append(await client.request(method, route, **kwargs))
            return results

    yield lambda actions: asyncio.run(run(actions))
    monkeypatch.setattr(main_module, "_history_store", None)
    monkeypatch.setattr(main_module, "_parquet_store", None)
    monkeypatch.setattr(main_module, "_dataset_store", None)


def _seed_and_export(symbol="BTCUSDT"):
    store = main_module._get_history_store()
    store.append_candles(symbol, "1m",
                         [_raw_candle(BASE + i * STEP, close=str(100 + i)) for i in range(3)],
                         received_at=RECEIVED)
    main_module._get_parquet_store().export(symbol, "1m")


def _build(symbol="BTCUSDT", interval="1m", as_of=None, headers=AUTH):
    body = {"symbol": symbol, "interval": interval}
    if as_of is not None:
        body["as_of"] = as_of
    return ("POST", "/api/history/dataset", {"headers": headers, "json": body})


def test_dataset_status_empty_and_auth(dataset_client):
    no_token, empty = dataset_client([
        ("GET", "/api/history/dataset/status", {}),
        ("GET", "/api/history/dataset/status", {"headers": AUTH}),
    ])
    assert no_token.status_code == 401
    assert empty.status_code == 200, empty.text
    assert empty.json() == {"datasets": [], "count": 0}


def test_dataset_build_single_ok_then_status_lists_it(dataset_client):
    _seed_and_export()
    (report, status) = dataset_client([
        _build(),
        ("GET", "/api/history/dataset/status", {"headers": AUTH}),
    ])
    assert report.status_code == 200, report.text
    body = report.json()
    assert body["status"] == "OK"
    assert body["format"] == "stage07-data003-v1"
    assert body["total_rows"] == 3
    assert body["series"][0]["symbol"] == "BTCUSDT"
    assert status.status_code == 200
    listed = status.json()
    assert listed["count"] == 1
    assert listed["datasets"][0]["dataset_id"] == body["dataset_id"]


def test_dataset_build_all_marks_missing_series_as_skipped(dataset_client):
    # 0.2.33: ETHUSDT із універсу-фікстури без Parquet — це SKIPPED
    # (авто-виключення), а не ERROR: датасет цілий, помилок 0.
    _seed_and_export("BTCUSDT")
    (report,) = dataset_client([_build(symbol="ALL")])
    assert report.status_code == 200, report.text
    body = report.json()
    assert body["status"] == "OK"
    assert body["error_count"] == 0
    assert body["skipped_count"] == 1
    by_symbol = {s["symbol"]: s for s in body["series"]}
    assert by_symbol["BTCUSDT"]["status"] == "OK"
    assert by_symbol["ETHUSDT"]["status"] == "SKIPPED"


def test_dataset_build_validation_errors(dataset_client):
    bad_symbol, bad_interval, missing, bad_as_of = dataset_client([
        _build(symbol="PEPE"),
        _build(interval="30m"),
        _build(symbol="SOLUSDT"),
        _build(as_of="не-час"),
    ])
    assert bad_symbol.status_code == 400
    assert bad_interval.status_code == 422
    assert missing.status_code == 422
    assert "експортуйте" in missing.json()["detail"] or "відсутній" in missing.json()["detail"]
    assert bad_as_of.status_code == 422


def test_dataset_build_as_of_slice(dataset_client):
    _seed_and_export()
    as_of_iso = RECEIVED.isoformat()
    (report,) = dataset_client([_build(as_of=as_of_iso)])
    assert report.status_code == 200, report.text
    body = report.json()
    assert body["as_of_ms"] == int(RECEIVED.timestamp() * 1000)
    assert body["series"][0]["rows"] == 3
    assert body["series"][0]["excluded_after_as_of"] == 0
