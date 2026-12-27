"""Stage 07 step 1 API: history status/backfill with a faked klines page source."""
import asyncio
import time
from datetime import datetime, timezone

import pytest
import httpx
from httpx import ASGITransport, AsyncClient

from backend.app import main as main_module
from backend.app.main import app
from backend.app.market import BinanceAPIError, BinanceRateLimitError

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
    class _FixtureUniverseService:
        async def universe(self):
            return {"symbols": ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT"],
                    "count": 5, "featured": ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT"],
                    "source": "FALLBACK_FEATURED_5", "discovered_at": None, "error": "test fixture"}

    monkeypatch.setattr(app.state, "market_service", _FixtureUniverseService(), raising=False)
    state = {"pages": {}, "failing": set(), "starts": []}

    async def fake_fetch_page(symbol, interval, start_time_ms, limit=1000):
        state["starts"].append((symbol, start_time_ms))
        if symbol in state["failing"]:
            raise BinanceRateLimitError(7, 429)
        if symbol in state.get("invalid", set()):
            request = httpx.Request("GET", "http://test/api/v3/klines")
            raise httpx.HTTPStatusError(
                "400 Bad Request", request=request,
                response=httpx.Response(
                    400, request=request,
                    json={"code": -1121, "msg": "Invalid symbol."}))
        if symbol in state.get("bad_payload", set()):
            raise BinanceAPIError("Binance повернув некоректний набір свічок.")
        if symbol in state.get("flaky", set()):
            raise httpx.ConnectError(
                "мережа впала", request=httpx.Request("GET", "http://test"))
        return [dict(candle) for candle in state["pages"].get(symbol, [])
                if candle["open_time_ms"] >= start_time_ms][:limit]

    monkeypatch.setattr(main_module.service, "fetch_history_page", fake_fetch_page)

    async def fake_server_time(*, timeout_seconds=None):
        return (state.get("server_now_ms") or int(time.time() * 1000), 0.0)

    monkeypatch.setattr(main_module.service.client, "_get_server_time_ms", fake_server_time)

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
    # Count (5) < початкового вікна (1500): добір повторно проходить вікно
    # від initial_start (gap-fill, 0.1.32), дедуплікація відсіває вже збережені.
    assert result2["duplicates"] == 5
    assert all(start <= BASE for _symbol, start in state["starts"][-1:])

    (status,) = call([("GET", "/api/history/status", {"headers": AUTH})])
    entry = next(item for item in status.json()["entries"]
                 if item["symbol"] == "BTCUSDT" and item["interval"] == "1m")
    assert entry["candles"] == 5
    assert entry["checksum_ok"] is True
    assert entry["gaps_total"] == 0  # 5 поспільних хвилин без пропусків


def test_backfill_repairs_internal_gap_in_full_series(history_client):
    # 0.1.72: серія вже має >= початкового вікна свічок, але всередині дірка —
    # добір стартує з першої прогалини (store.first_gap_ms), а не тільки з хвоста.
    state, call = history_client
    step = STEP
    t0 = BASE - 2000 * step

    def segment(first_index, last_index):
        return [_raw_candle(t0 + i * step) for i in range(first_index, last_index + 1)]

    state["server_now_ms"] = t0 + 1600 * step
    state["pages"]["BTCUSDT"] = segment(0, 1599)
    (first,) = call([_backfill()])
    assert first.status_code == 200, first.text
    assert first.json()["results"][0]["added"] == 1500

    state["server_now_ms"] = t0 + 1800 * step
    state["pages"]["BTCUSDT"] = segment(1700, 1799)
    (second,) = call([_backfill()])
    assert second.json()["results"][0]["added"] == 100

    def _entry():
        (status,) = call([("GET", "/api/history/status", {"headers": AUTH})])
        return next(item for item in status.json()["entries"]
                    if item["symbol"] == "BTCUSDT" and item["interval"] == "1m")

    entry = _entry()
    assert entry["candles"] == 1600
    assert entry["gaps_total"] == 100

    state["pages"]["BTCUSDT"] = segment(0, 1799)
    (third,) = call([_backfill()])
    assert third.status_code == 200, third.text
    assert third.json()["results"][0]["added"] == 100
    assert _entry()["gaps_total"] == 0


def test_backfill_skips_fresh_full_series_without_network(history_client):
    # 0.2.39: повна свіжа серія без прогалин — добір не робить ЖОДНОГО
    # запиту до Binance (раніше кожна пара брала зайву сторінку на кожен
    # запуск автоматики). Серія з прогалиною свіжий вихід не отримує.
    state, call = history_client
    step = STEP
    t0 = BASE - 2000 * step

    def segment(first_index, last_index):
        return [_raw_candle(t0 + i * step) for i in range(first_index, last_index + 1)]

    state["server_now_ms"] = t0 + 1600 * step
    state["pages"]["BTCUSDT"] = segment(0, 1599)
    (first,) = call([_backfill()])
    assert first.status_code == 200, first.text
    assert first.json()["results"][0]["added"] == 1500
    fetches_after_first = len(state["starts"])

    (second,) = call([_backfill()])
    result = second.json()["results"][0]
    assert result["added"] == 0
    assert result["reached_latest"] is True
    assert len(state["starts"]) == fetches_after_first  # без мережі взагалі


def test_backfill_all_continues_past_rate_limited_symbol(history_client):
    state, call = history_client
    state["pages"]["BTCUSDT"] = [_raw_candle(BASE)]
    state["pages"]["SOLUSDT"] = [_raw_candle(BASE)]
    state["pages"]["BNBUSDT"] = [_raw_candle(BASE)]
    state["pages"]["XRPUSDT"] = [_raw_candle(BASE)]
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
    # DIAG-001i: запис свічок графіка — фоновий (відповідь не чекає лок
    # історії); чекаємо, доки фонова задача допише, з дедлайном.
    entry = None
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        (status,) = call([("GET", "/api/history/status", {"headers": AUTH})])
        entry = next(item for item in status.json()["entries"]
                     if item["symbol"] == "BTCUSDT" and item["interval"] == "1m")
        if entry["candles"] == 1:
            break
        time.sleep(0.05)
    assert entry["candles"] == 1  # лише закрита свічка


def test_backfill_fills_past_gap_when_count_below_initial_window(history_client):
    # Регресія Windows-скріншота: перший добір BTC перервався, але свічки
    # графіка вже створили watermark, тож resume ішов лише вперед і BTC
    # назавжди лишався з ~140 свічками. Тепер при count < 1500 добір
    # стартує від початку початкового вікна і закриває прогалину.
    state, call = history_client
    seeded = [_raw_candle(BASE + i * STEP) for i in range(3)]
    main_module._get_history_store().append_candles(
        "BTCUSDT", "1m", seeded,
        received_at=datetime.fromtimestamp((BASE + 12 * STEP) / 1000, tz=timezone.utc),
    )
    older = [_raw_candle(BASE - 100 * STEP), _raw_candle(BASE - 99 * STEP)]
    state["pages"]["BTCUSDT"] = older + seeded

    (response,) = call([_backfill()])
    assert response.status_code == 200, response.text
    result = response.json()["results"][0]
    assert result["added"] == 2  # лише старіші; перекриття — дублікати
    assert result["duplicates"] == 3
    first_start = min(start for _symbol, start in state["starts"])
    assert first_start <= BASE - 100 * STEP  # старт від початкового вікна, не від watermark


def test_backfill_never_stores_candle_still_forming_on_exchange_clock(history_client):
    # AUD-06: серверний час у середині третьої свічки — вона ще формується
    # за біржею (навіть якщо локальний годинник показує пізніше), тож
    # зберігаються лише перші дві закриті.
    state, call = history_client
    state["server_now_ms"] = BASE + 2 * STEP + STEP // 2
    state["pages"]["BTCUSDT"] = [_raw_candle(BASE + i * STEP) for i in range(5)]

    (response,) = call([_backfill()])
    assert response.status_code == 200, response.text
    result = response.json()["results"][0]
    assert result["added"] == 2
    assert result["last_open_time_ms"] == BASE + STEP


# 0.2.41: пара, якій Binance стабільно відмовляє (SNDKBUSDT), позначається
# unavailable і пропускається без запитів у наступних запусках.
def test_backfill_all_skips_invalid_symbol_and_remembers(history_client):
    state, call = history_client
    for sym in ("BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT"):
        if sym != "SOLUSDT":
            state["pages"][sym] = [_raw_candle(BASE)]
    state["invalid"] = {"SOLUSDT"}
    (response,) = call([_backfill(symbol="ALL")])
    assert response.status_code == 200, response.text
    body = response.json()
    assert [item["symbol"] for item in body["skipped_unavailable"]] == ["SOLUSDT"]
    assert body["failed"] == []
    attempts_before = len([s for s, _ in state["starts"] if s == "SOLUSDT"])
    assert attempts_before == 1
    (response2,) = call([_backfill(symbol="ALL")])
    body2 = response2.json()
    assert [item["symbol"] for item in body2["skipped_unavailable"]] == ["SOLUSDT"]
    # без повторних мережевих спроб
    assert len([s for s, _ in state["starts"] if s == "SOLUSDT"]) == attempts_before


def test_backfill_single_invalid_symbol_returns_skipped_not_503(history_client):
    state, call = history_client
    state["invalid"] = {"SOLUSDT"}
    (response,) = call([_backfill(symbol="SOLUSDT")])
    assert response.status_code == 200, response.text
    body = response.json()
    assert [item["symbol"] for item in body["skipped_unavailable"]] == ["SOLUSDT"]
    assert body["failed"] == []


def test_backfill_transient_error_stays_failed_and_retried(history_client):
    state, call = history_client
    for sym in ("BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT"):
        state["pages"][sym] = [_raw_candle(BASE)]
    state["flaky"] = {"XRPUSDT"}
    (response,) = call([_backfill(symbol="ALL")])
    body = response.json()
    assert [item["symbol"] for item in body["failed"]] == ["XRPUSDT"]
    assert body["skipped_unavailable"] == []
    # тимчасова помилка НЕ позначається: наступний запуск пробує знову
    (response2,) = call([_backfill(symbol="ALL")])
    assert [item["symbol"] for item in response2.json()["failed"]] == ["XRPUSDT"]


def test_backfill_empty_history_marked_unavailable(history_client):
    # 0.2.41: Binance повернув порожньо для нової пари — позначаємо, не failed.
    state, call = history_client
    for sym in ("BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT"):
        state["pages"][sym] = [_raw_candle(BASE)]
    (response,) = call([_backfill(symbol="ALL")])
    body = response.json()
    assert [item["symbol"] for item in body["skipped_unavailable"]] == ["XRPUSDT"]
    assert body["failed"] == []


def test_unavailable_pairs_expire_after_ttl(tmp_path):
    from backend.app.history import HistoryStore, _UNAVAILABLE_TTL_MS
    store = HistoryStore(tmp_path)
    store.mark_unavailable("SNDKBUSDT", "1h", "немає споту", now_ms=1_000_000)
    assert store.unavailable_pairs("1h", now_ms=1_000_000) == {"SNDKBUSDT": "немає споту"}
    assert store.unavailable_pairs("1m", now_ms=1_000_000) == {}
    assert store.unavailable_pairs("1h", now_ms=1_000_000 + _UNAVAILABLE_TTL_MS + 1) == {}


def test_backfill_repeated_bad_payload_eventually_unavailable(history_client):
    # 0.2.45: стабільні некоректні відповіді для пари рахуються; після порогу
    # пара пропускається без запитів, як і прямі unavailable-відмови.
    from backend.app.history import _UNAVAILABLE_FAILURE_THRESHOLD
    state, call = history_client
    for sym in ("BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT"):
        state["pages"][sym] = [_raw_candle(BASE)]
    state["bad_payload"] = {"XRPUSDT"}
    for _ in range(_UNAVAILABLE_FAILURE_THRESHOLD):
        (response,) = call([_backfill(symbol="ALL")])
        body = response.json()
        assert [item["symbol"] for item in body["failed"]] == ["XRPUSDT"]
        assert body["skipped_unavailable"] == []
    attempts = len([s for s, _ in state["starts"] if s == "XRPUSDT"])
    assert attempts == _UNAVAILABLE_FAILURE_THRESHOLD
    (response,) = call([_backfill(symbol="ALL")])
    body = response.json()
    assert [item["symbol"] for item in body["skipped_unavailable"]] == ["XRPUSDT"]
    assert body["failed"] == []
    # більше без запитів до Binance для цієї пари
    assert len([s for s, _ in state["starts"] if s == "XRPUSDT"]) == attempts


def test_backfill_network_errors_never_mark_unavailable(history_client):
    # 0.2.45: мережеві збої не рахуються до unavailable — пара пробується далі.
    from backend.app.history import _UNAVAILABLE_FAILURE_THRESHOLD
    state, call = history_client
    for sym in ("BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT"):
        state["pages"][sym] = [_raw_candle(BASE)]
    state["flaky"] = {"XRPUSDT"}
    for _ in range(_UNAVAILABLE_FAILURE_THRESHOLD + 1):
        (response,) = call([_backfill(symbol="ALL")])
        body = response.json()
        assert [item["symbol"] for item in body["failed"]] == ["XRPUSDT"]
        assert body["skipped_unavailable"] == []


def test_backfill_failure_counter_marks_after_threshold_and_clears(tmp_path):
    from backend.app.history import HistoryStore, _UNAVAILABLE_FAILURE_THRESHOLD
    store = HistoryStore(tmp_path)
    for _ in range(_UNAVAILABLE_FAILURE_THRESHOLD - 1):
        assert store.note_backfill_failure("SNDKBUSDT", "1m", "бита відповідь", now_ms=1000) is False
    assert store.unavailable_pairs("1m", now_ms=1000) == {}
    store.clear_backfill_failures("SNDKBUSDT", "1m")  # успішний добір скидає рахунок
    for _ in range(_UNAVAILABLE_FAILURE_THRESHOLD - 1):
        assert store.note_backfill_failure("SNDKBUSDT", "1m", "бита відповідь", now_ms=1000) is False
    assert store.note_backfill_failure("SNDKBUSDT", "1m", "бита відповідь", now_ms=1000) is True
    assert store.unavailable_pairs("1m", now_ms=1000) == {"SNDKBUSDT": "бита відповідь"}
