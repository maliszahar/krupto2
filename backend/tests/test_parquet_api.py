"""Stage 07 step 2 API: Parquet status/export over a seeded JSONL history."""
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
BASE = (NOW_MS // STEP) * STEP - 10 * STEP
RECEIVED = datetime.fromtimestamp((BASE + 12 * STEP) / 1000, tz=timezone.utc)


def _raw_candle(open_time: int, close: str = "100") -> dict:
    return {
        "open_time_ms": open_time,
        "close_time_ms": open_time + STEP - 1,
        "open": "99", "high": "105", "low": "95", "close": close, "volume": "10",
    }


@pytest.fixture()
def parquet_client(tmp_path, monkeypatch):
    monkeypatch.setenv("SESSION_TOKEN", "test-secret")
    monkeypatch.setenv("CRYPTO_AI_SCALPER_DATA_DIR", str(tmp_path / "user-data"))
    monkeypatch.setattr(main_module, "_history_store", None)
    class _FixtureUniverseService:
        async def universe(self):
            return {"symbols": ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT"],
                    "count": 5, "featured": ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT"],
                    "source": "FALLBACK_FEATURED_5", "discovered_at": None, "error": "test fixture"}

    monkeypatch.setattr(app.state, "market_service", _FixtureUniverseService(), raising=False)
    monkeypatch.setattr(main_module, "_parquet_store", None)
    monkeypatch.setattr(main_module, "_dataset_store", None)

    async def run(actions):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            results = []
            for method, route, kwargs in actions:
                results.append(await client.request(method, route, **kwargs))
            return results

    yield lambda actions: asyncio.run(run(actions))
    monkeypatch.setattr(main_module, "_history_store", None)
    monkeypatch.setattr(main_module, "_parquet_store", None)


def _export(symbol="BTCUSDT", interval="1m"):
    return ("POST", "/api/history/parquet", {"headers": AUTH, "json": {"symbol": symbol, "interval": interval}})


def _seed_btc():
    main_module._get_history_store().append_candles(
        "BTCUSDT", "1m",
        [_raw_candle(BASE + i * STEP, close=str(100 + i)) for i in range(3)],
        received_at=RECEIVED,
    )


def test_parquet_status_empty_is_honest(parquet_client):
    (response,) = parquet_client([("GET", "/api/history/parquet/status", {"headers": AUTH})])
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["total_rows"] == 0
    assert body["files"] == 0
    assert body["all_checksums_ok"] is True
    assert len(body["entries"]) == 25  # 5 featured монет × 5 інтервалів


def test_export_single_and_all_skips_empty(parquet_client):
    _seed_btc()
    (single, status_after, all_report) = parquet_client([
        _export(),
        ("GET", "/api/history/parquet/status", {"headers": AUTH}),
        _export(symbol="ALL"),
    ])
    assert single.status_code == 200, single.text
    result = single.json()["results"][0]
    assert result["symbol"] == "BTCUSDT" and result["rows"] == 3

    body = status_after.json()
    entry = next(item for item in body["entries"]
                 if item["symbol"] == "BTCUSDT" and item["interval"] == "1m")
    assert entry["rows"] == 3
    assert entry["checksum_ok"] is True
    assert entry["stale"] is False

    # ALL: BTC експортується, решта основних монет без свічок — у skipped, не failed.
    report = all_report.json()
    assert [item["symbol"] for item in report["results"]] == ["BTCUSDT"]
    assert {item["symbol"] for item in report["skipped"]} == {"ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT"}
    assert report["failed"] == []


def test_export_validation_auth_and_empty(parquet_client):
    no_token, bad_symbol, bad_interval, empty_symbol = parquet_client([
        ("POST", "/api/history/parquet", {"json": {"symbol": "BTCUSDT", "interval": "1m"}}),
        _export(symbol="BTC"),
        _export(interval="30m"),
        _export(symbol="DOGEUSDT"),
    ])
    assert no_token.status_code == 401
    assert bad_symbol.status_code == 400
    assert bad_interval.status_code == 422
    # Валідна пара, але без збережених свічок — чесна 422, а не порожній файл.
    assert empty_symbol.status_code == 422


def test_selfcheck_endpoint_shape_and_auth(parquet_client, monkeypatch):
    # 0.1.36: самоперевірка — лише за токеном; пінг Binance замінено фейком виклику.
    from backend.app import main as main_module

    async def _fake_ping(*, timeout_seconds=None):
        return (1_700_000_000_000, 0.0)

    monkeypatch.setattr(main_module.service.client, "_get_server_time_ms", _fake_ping)
    no_token, report = parquet_client([
        ("GET", "/api/system/selfcheck", {}),
        ("GET", "/api/system/selfcheck", {"headers": AUTH}),
    ])
    assert no_token.status_code == 401
    assert report.status_code == 200, report.text
    body = report.json()
    assert body["status"] in ("ok", "warn", "error")
    ids = {check["id"] for check in body["checks"]}
    assert {"binance", "universe", "prices", "history", "parquet", "wallet", "disk", "dataset"} <= ids
    for check in body["checks"]:
        assert check["status"] in ("ok", "warn", "error")
        assert check["title"] and check["detail"]
        if check["status"] != "ok":
            assert check["advice"]  # кожна проблема каже, що робити
