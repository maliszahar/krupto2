"""Stage 07 step 1 API: history status/backfill with a faked klines page source."""
import asyncio
import time

import pytest
from httpx import ASGITransport, AsyncClient

from backend.app import main as main_module
from backend.app.main import app
from backend.app.market import BinanceRateLimitError

AUTH = {"x-session-token": "test-secret"}
STEP = 60_000
NOW_MS = int(time.time() * 1000)
BASE = (NOW_MS // STEP) * STEP - 10 * STEP  # десять закритих хвилин тому, вирівняно


def _raw_candle(open_time: int, close: str = "100") -> dict:
    return {
        "open_time_ms": open_time,
        "close_time_ms": open_time + STEP - 1,
        "open": "99", "high": "101", "low": "98", "close": close, "volume": "10",
    }


@pytest.fixture()
def history_client(tmp_path, monkeypatch):
    monkeypatch.setenv("SESSION_TOKEN", "test-secret")
    monkeypatch.setenv("CRYPTO_AI_SCALPER_DATA_DIR", str(tmp_path / "user-data"))
    monkeypatch.setattr(main_module, "_history_store", None)
    state = {"pages": {}, "failing": set(), "starts": []}

    async def fake_fetch_page(symbol, interval, start_time_ms, limit=1000):
        state["starts"].append((symbol, start_time_ms))
        if symbol in state["failing"]:
            raise BinanceRateLimitError(7, 429)
        return [dict(candle) for candle in state["pages"].get(symbol, [])
                if candle["open_time_ms"] >= start_time_ms][:limit]

    monkeypatch.setattr(main_module.service, "fetch_history_page", fake_fetch_page)

    async def run(actions):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            results = []
            for method, route, kwargs in actions:
                results.append(await client.request(method, route, **kwargs))
            return results

    yield state, lambda actions: asyncio.run(run(actions))
    monkeypatch.setattr(main_module, "_history_store", None)


def _backfill(symbol="BTCUSDT", interval="1m"):
    return ("POST", "/api/history/backfill", {"headers": AUTH, "json": {"symbol": symbol, "interval": interval}})


def test_status_empty_store_is_honest(history_client):
    _state, call = history_client
    (response,) = call([("GET", "/api/history/status", {"headers": AUTH})])
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["total_candles"] == 0
    assert body["all_checksums_ok"] is True
    assert len(body["entries"]) == 25  # 5 featured монет × 5 інтервалів (1m/3m/5m/15m/1h)


def test_backfill_adds_closed_candles_and_resumes_from_watermark(history_client):
    state, call = history_client
    state["pages"]["BTCUSDT"] = [_raw_candle(BASE + i * STEP) for i in range(5)]

    (first,) = call([_backfill()])
    assert first.status_code == 200, first.text
    result = first.json()["results"][0]
    assert result["added"] == 5
    assert result["reached_latest"] is True
    assert result["last_open_time_ms"] == BASE + 4 * STEP

    (second,) = call([_backfill()])
    result2 = second.json()["results"][0]
    assert result2["added"] == 0
    assert result2["duplicates"] == 0
    # Другий добір стартує рівно з watermark + крок.
    assert (("BTCUSDT", BASE + 5 * STEP) in state["starts"]) or ("BTCUSDT", BASE + 5 * STEP) in state["starts"]

    (status,) = call([("GET", "/api/history/status", {"headers": AUTH})])
    entry = next(item for item in status.json()["entries"]
                 if item["symbol"] == "BTCUSDT" and item["interval"] == "1m")
    assert entry["candles"] == 5
    assert entry["checksum_ok"] is True
    assert entry["gaps_total"] == 0  # 5 поспільних хвилин без пропусків


def test_backfill_all_continues_past_rate_limited_symbol(history_client):
    state, call = history_client
    state["pages"]["BTCUSDT"] = [_raw_candle(BASE)]
    state["pages"]["SOLUSDT"] = [_raw_candle(BASE)]
    state["failing"] = {"ETHUSDT"}
    (response,) = call([_backfill(symbol="ALL")])
    assert response.status_code == 200, response.text
    body = response.json()
    assert {item["symbol"] for item in body["results"]} >= {"BTCUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT"}
    assert [item["symbol"] for item in body["failed"]] == ["ETHUSDT"]


def test_backfill_validation_and_auth(history_client):
    _state, call = history_client
    no_token, bad_symbol, bad_interval = call([
        ("POST", "/api/history/backfill", {"json": {"symbol": "BTCUSDT", "interval": "1m"}}),
        _backfill(symbol="DOGE"),
        _backfill(interval="30m"),
    ])
    assert no_token.status_code == 401
    assert bad_symbol.status_code == 400
    assert bad_interval.status_code == 422


def test_chart_candles_persist_closed_ones(history_client, monkeypatch):
    _state, call = history_client
    snapshot = {
        "candles": [
            {"time": (BASE + STEP) // 1000, "event_time_ms": BASE + STEP,
             "open": "99", "high": "101", "low": "98", "close": "100", "volume": "10",
             "closed": True},
            {"time": (BASE + 2 * STEP) // 1000, "event_time_ms": BASE + 2 * STEP,
             "open": "99", "high": "101", "low": "98", "close": "100", "volume": "10",
             "closed": False},
        ],
        "status": "OK",
    }

    async def fake_snapshot_client(symbol, interval, limit):
        return dict(snapshot)

    monkeypatch.setattr(main_module.service.client, "_get_candle_snapshot", fake_snapshot_client)
    (response,) = call([("GET", "/api/market/candles/BTCUSDT?interval=1m&limit=100", {"headers": AUTH})])
    assert response.status_code == 200, response.text
    (status,) = call([("GET", "/api/history/status", {"headers": AUTH})])
    entry = next(item for item in status.json()["entries"]
                 if item["symbol"] == "BTCUSDT" and item["interval"] == "1m")
    assert entry["candles"] == 1  # лише закрита свічка
