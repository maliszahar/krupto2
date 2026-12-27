import asyncio
import time
from decimal import Decimal

import pytest
from httpx import AsyncClient, ASGITransport

from backend.app.main import app
from backend.app.market import SYMBOLS, BinanceAPIError, BinancePublicClient, MarketService, decimal_value


class FakeResponse:
    def __init__(self, data):
        self.data = data

    def raise_for_status(self):
        return None

    def json(self):
        return self.data


class FakeHttp:
    def __init__(self, *, ticker=None, book=None, candles=None, server_time=1735689700000):
        self.ticker = ticker
        self.book = book
        self.candles = candles
        self.server_time = server_time
        self.calls = []

    async def get(self, path, params=None, timeout=None):
        self.calls.append((path, params or {}))
        symbol = (params or {}).get("symbol", "BTCUSDT")
        if path.endswith("/api/v3/time"):
            return FakeResponse({"serverTime": self.server_time})
        if "bookTicker" in path:
            return FakeResponse(self.book or {"symbol": symbol, "bidPrice": "99.5", "askPrice": "100.5"})
        if "24hr" in path:
            return FakeResponse(self.ticker or {
                "symbol": symbol, "lastPrice": "100", "priceChangePercent": "2",
                "volume": "30", "quoteVolume": "3000", "highPrice": "110",
                "lowPrice": "90", "closeTime": self.server_time - 1000,
            })
        return FakeResponse(self.candles if self.candles is not None else [[1735689600000, "99", "105", "98", "102", "12", 1735689659999]])


def test_ticker_spread_decimal_and_unknown_event_time():
    async def run():
        value = await BinancePublicClient(FakeHttp()).get_ticker("BTCUSDT")
        assert value["spread"] == "1.0"
        assert Decimal(value["spread_bps"]) == Decimal("100.00")
        assert value["event_time_ms"] is None
        assert value["local_receive_time"]
        assert "market_event_time" not in value
    asyncio.run(run())


def test_unsupported_symbol_is_rejected():
    # Stage 07 universe: будь-яка USDT-пара у форматі (SCAMUSDT) валідна,
    # але невалідний формат (без суфікса USDT / USDTUSDT) відхиляється клієнтом.
    async def run():
        for bad in ("SCAM", "USDTUSDT", "BTC-USD", "btcusdt"):
            with pytest.raises(ValueError, match="форматі"):
                await BinancePublicClient(FakeHttp()).get_ticker(bad)
        # Валідний формат проходить валідацію (далі FakeHttp відповідає).
        value = await BinancePublicClient(FakeHttp()).get_ticker("SCAMUSDT")
        assert value["symbol"] == "SCAMUSDT"
    asyncio.run(run())


@pytest.mark.parametrize("value", ["bad", None, "NaN", "Infinity", "-Infinity", "1e999999", "0e-999999"])
def test_malformed_decimal_is_never_coerced_to_zero(value):
    with pytest.raises(BinanceAPIError):
        decimal_value(value, "test")


def test_negative_volume_is_rejected_not_rewritten():
    async def run():
        ticker = {"symbol":"BTCUSDT", "lastPrice":"100", "priceChangePercent":"0", "volume":"-2", "quoteVolume":"100", "highPrice":"101", "lowPrice":"99", "closeTime":1735689600000}
        with pytest.raises(BinanceAPIError, match="від'ємне поле volume"):
            await BinancePublicClient(FakeHttp(ticker=ticker)).get_ticker("BTCUSDT")
    asyncio.run(run())


def test_crossed_book_and_wrong_symbol_payload_are_rejected():
    async def run():
        with pytest.raises(BinanceAPIError, match="Bid перевищив Ask"):
            await BinancePublicClient(FakeHttp(book={"symbol":"BTCUSDT", "bidPrice":"101", "askPrice":"99"})).get_ticker("BTCUSDT")
        with pytest.raises(BinanceAPIError, match="іншої торгової пари"):
            await BinancePublicClient(FakeHttp(ticker={"symbol":"ETHUSDT", "lastPrice":"100", "priceChangePercent":"0", "volume":"1", "quoteVolume":"100", "highPrice":"101", "lowPrice":"99"})).get_ticker("BTCUSDT")
    asyncio.run(run())


def test_candle_values_are_validated_and_closed_uses_exchange_clock():
    async def run():
        client = BinancePublicClient(FakeHttp(server_time=1735689700000))
        candles = await client.get_candles("ETHUSDT", limit=1)
        assert candles[0]["open"] == "99"
        assert candles[0]["close"] == "102"
        assert candles[0]["time"] == 1735689600
        assert candles[0]["event_time_ms"] == 1735689600000
        assert candles[0]["closed"] is True

        broken = [[1735689600000, "100", "99", "101", "100", "1", 1735689659999]]
        with pytest.raises(BinanceAPIError, match="OHLC межі"):
            await BinancePublicClient(FakeHttp(candles=broken)).get_candles("ETHUSDT", limit=1)
    asyncio.run(run())


def test_health_is_public_but_market_status_needs_session_and_has_separate_thresholds(monkeypatch):
    import backend.app.main as main_module

    monkeypatch.setenv("SESSION_TOKEN", "test-secret")
    monkeypatch.setattr(main_module.psutil, "cpu_percent", lambda interval=None: 37.5 if interval == 0.1 else 0.0)
    async def run():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            health = await client.get("/api/health")
            unauthorized = await client.get("/api/system/status")
            authorized = await client.get("/api/system/status", headers={"x-session-token":"test-secret"})
        assert health.status_code == 200
        assert unauthorized.status_code == 401
        assert authorized.status_code == 200
        values = authorized.json()
        assert values["poll_interval_seconds"] != values["stale_after_seconds"]
        assert values["cpu_percent"] == 37.5
        # 0.1.24: диск має total (для % зайнятості), GPU/VRAM — ключі завжди присутні.
        assert values["disk_total_gb"] is not None
        # 0.1.90: окремий том програми (cwd) — дані й програма можуть бути на різних дисках.
        assert values["program_disk_total_gb"] is not None
        assert "program_disk_drive" in values and "disk_drive" in values
        # 0.2.30: точний шлях папки даних — щоб у налаштуваннях було видно, де дані.
        assert values["data_dir"].endswith("Crypto AI Scalper Pro 2 Z")
        assert "gpu_percent" in values and "vram_percent" in values
        assert "vram_used_mb" in values and "vram_total_mb" in values
        assert isinstance(values["gpu"], str)
    asyncio.run(run())


def test_system_status_survives_missing_data_dir(monkeypatch, tmp_path):
    # RA-14 (0.2.51): каталогу даних ще немає (чистий HOME / холодний
    # старт) — метрики деградують поштучно: CPU лишається, диск міряється
    # за батьківським томом, а не падає весь payload у None.
    import backend.app.main as main_module

    monkeypatch.setenv("SESSION_TOKEN", "test-secret")
    monkeypatch.setattr(main_module.psutil, "cpu_percent",
                        lambda interval=None: 37.5 if interval == 0.1 else 0.0)
    missing = tmp_path / "nope" / "Crypto AI Scalper Pro 2 Z"
    monkeypatch.setattr(main_module, "default_data_dir", lambda: missing)

    async def run():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            authorized = await client.get("/api/system/status", headers={"x-session-token": "test-secret"})
        assert authorized.status_code == 200
        values = authorized.json()
        assert values["cpu_percent"] == 37.5
        assert values["disk_total_gb"] is not None
        assert values["data_dir"].endswith("Crypto AI Scalper Pro 2 Z")

    asyncio.run(run())


def test_gpu_metrics_parses_nvidia_smi_output(monkeypatch):
    import backend.app.main as main_module

    class Completed:
        returncode = 0
        stdout = "NVIDIA GeForce RTX 5060 Ti, 42, 4096, 16384\n"

    monkeypatch.setattr(main_module.subprocess, "run", lambda *args, **kwargs: Completed())
    metrics = main_module._gpu_metrics()
    assert metrics["gpu_percent"] == 42
    assert metrics["vram_percent"] == 25  # 4096 / 16384 MiB
    assert metrics["vram_used_mb"] == 4096
    assert metrics["vram_total_mb"] == 16384
    assert "5060 Ti" in metrics["gpu"]


def test_gpu_metrics_unavailable_without_nvidia_smi(monkeypatch):
    import backend.app.main as main_module

    def boom(*args, **kwargs):
        raise FileNotFoundError

    monkeypatch.setattr(main_module.subprocess, "run", boom)
    metrics = main_module._gpu_metrics()
    assert metrics["gpu_percent"] is None
    assert metrics["vram_percent"] is None
    assert metrics["vram_used_mb"] is None
    assert metrics["vram_total_mb"] is None


def test_market_service_returns_recent_cache_without_claiming_freshness():
    class FlakyClient:
        def __init__(self): self.calls = 0
        async def get_ticker(self, symbol):
            self.calls += 1
            if self.calls > 1:
                import httpx
                raise httpx.ConnectError("offline")
            return {"symbol":symbol, "price":"100", "local_receive_time":"2026-12-21T00:00:00+00:00", "event_time_ms":None, "source":"test"}
    async def run():
        service = MarketService(FlakyClient())
        first = await service.ticker("BTCUSDT")
        second = await service.ticker("BTCUSDT")
        assert first["status"] == "TIME_UNVERIFIED"
        assert first["event_time_ms"] is None
        assert second["status"] == "CACHED"
        assert "не оновилася в останній спробі" in second["warning"]
    asyncio.run(run())


def test_bad_poll_cycle_does_not_prevent_next_cycle_from_recovering():
    class RecoveringClient:
        def __init__(self): self.calls = 0
        async def get_ticker(self, symbol):
            self.calls += 1
            if self.calls <= 5:
                raise BinanceAPIError("malformed payload")
            return {"symbol":symbol, "price":"100", "local_receive_time":"2026-12-21T00:00:00+00:00", "event_time_ms":None, "source":"test"}
    async def run():
        service = MarketService(RecoveringClient())
        failed = await service.snapshot()
        recovered = await service.snapshot()
        assert failed["status"] == "DISCONNECTED"
        assert failed["last_cycle_success"] is False
        assert recovered["status"] == "CONNECTED"
        assert recovered["quotes_received"] == 5
        assert recovered["last_cycle_success"] is True
        assert recovered["event_time_verified"] is False
    asyncio.run(run())


def test_mixed_quotes_are_degraded_and_do_not_mark_cycle_successful():
    class MixedClient:
        async def get_ticker(self, symbol):
            if symbol == "BTCUSDT":
                return {"symbol":symbol, "price":"100", "local_receive_time":"2026-12-21T00:00:00+00:00", "event_time_ms":None, "source":"test"}
            raise BinanceAPIError("unavailable")
    async def run():
        snapshot = await MarketService(MixedClient()).snapshot()
        assert snapshot["status"] == "DEGRADED"
        assert snapshot["quotes_received"] == 1
        assert snapshot["last_cycle_success"] is False
        assert snapshot["quotes"][0]["status"] == "TIME_UNVERIFIED"
        assert all(q["status"] == "UNAVAILABLE" for q in snapshot["quotes"][1:])
    asyncio.run(run())

def test_candles_read_server_time_before_klines_and_keep_forming_bar_open():
    async def run():
        t0 = 1735689600000
        fake = FakeHttp(
            server_time=t0 + 59_800,
            candles=[[t0, "100", "105", "99", "102", "12", t0 + 59_999]],
        )
        candles = await BinancePublicClient(fake).get_candles("BTCUSDT", "1m", 1)
        assert [call[0].rsplit("/", 1)[-1] for call in fake.calls] == ["time", "klines"]
        assert candles[0]["close"] == "102"
        assert candles[0]["closed"] is False

    asyncio.run(run())


def test_candle_opened_between_time_and_klines_requests_is_accepted_as_forming(monkeypatch):
    import backend.app.market as market_module

    class FakeClock:
        now = 100.0
        def monotonic(self):
            return self.now

    clock = FakeClock()
    monkeypatch.setattr(market_module, "time", clock)
    t0 = 1735689600000

    class DelayedKlines(FakeHttp):
        async def get(self, path, params=None, timeout=None):
            response = await super().get(path, params)
            if path.endswith("/api/v3/klines"):
                clock.now += 2.0
            return response

    async def run():
        rows = [[t0, "100", "105", "99", "102", "12", t0 + 59_999]]
        fake = DelayedKlines(server_time=t0 - 1000, candles=rows)
        candles = await BinancePublicClient(fake).get_candles("BTCUSDT", "1m", 1)
        assert candles[0]["time"] == t0 // 1000
        assert candles[0]["closed"] is False

        # A later candle outside the measured request window remains rejected.
        fake = DelayedKlines(server_time=t0 - 40, candles=[[
            t0 + 60_000, "100", "105", "99", "102", "12", t0 + 119_999,
        ]])
        with pytest.raises(BinanceAPIError, match="межами можливого часу знімка"):
            await BinancePublicClient(fake).get_candles("BTCUSDT", "1m", 1)

    asyncio.run(run())


def test_candle_timestamp_and_series_quality_gates_reject_bad_rows():
    async def run():
        t0 = 1735689600000

        def row(open_time, *, close_time=None):
            return [open_time, "100", "105", "99", "102", "12", close_time if close_time is not None else open_time + 59_999]

        bad_sets = [
            [row(t0), row(t0)],  # duplicate open time
            [row(t0 + 60_000), row(t0)],  # reversed order
            [row(t0), row(t0 + 120_000)],  # missing interval
            [row(t0, close_time=t0)],  # zero duration
            [row(t0 + 3_600_000)],  # future candle
            [row(10_000_000_000_000_000)],  # outside JavaScript Date range
            [["9" * 5000, "100", "105", "99", "102", "12", "9" * 5000]],
        ]
        for rows in bad_sets:
            with pytest.raises(BinanceAPIError):
                await BinancePublicClient(FakeHttp(candles=rows)).get_candles("BTCUSDT", "1m", len(rows))

    asyncio.run(run())


def test_ticker_last_price_must_be_inside_24h_range():
    async def run():
        for last in ("500", "50"):
            ticker = {
                "symbol": "BTCUSDT", "lastPrice": last, "priceChangePercent": "0",
                "volume": "10", "quoteVolume": "1000", "highPrice": "110", "lowPrice": "90",
                "closeTime": 1735689699000,
            }
            with pytest.raises(BinanceAPIError, match="lastPrice поза межами"):
                await BinancePublicClient(FakeHttp(ticker=ticker)).get_ticker("BTCUSDT")

    asyncio.run(run())


def test_market_cache_freshness_and_aggregate_status_stay_consistent(monkeypatch):
    import httpx
    import backend.app.market as market_module

    class FakeClock:
        now = 100.0
        def monotonic(self):
            return self.now

    clock = FakeClock()
    monkeypatch.setattr(market_module, "time", clock)

    class Client:
        online = True
        successful_symbols = set()

        async def get_ticker(self, symbol):
            if self.online and (not self.successful_symbols or symbol in self.successful_symbols):
                return {
                    "symbol": symbol, "price": "100", "local_receive_time": "2026-12-21T00:00:00+00:00",
                    "event_time_ms": None, "source": "test",
                }
            raise httpx.ConnectError("offline")

    async def run():
        client = Client()
        service = MarketService(client, stale_after_seconds=15)
        first = await service.snapshot()
        first_status = service.status()
        assert first["status"] == "CONNECTED"
        assert first["quotes_received"] == 5
        assert first_status["quotes_received"] == 5
        assert first_status["quotes_cached"] == 0
        assert first_status["cache_recent_by_threshold"] == 5

        # A failed refresh must not turn a five-second-old cache into a new quote,
        # but it must not call it stale before the configured fifteen-second limit.
        client.online = False
        clock.now += 5
        recent_cache = await service.snapshot()
        recent_status = service.status()
        assert recent_cache["status"] == "DISCONNECTED"
        assert recent_cache["quotes_received"] == 0
        assert recent_cache["quotes_cached"] == 5
        assert recent_cache["quotes_stale"] == 0
        assert recent_status["connection"] == recent_cache["status"]
        assert recent_status["quotes_received"] == recent_cache["quotes_received"]
        assert recent_status["quotes_cached"] == recent_cache["quotes_cached"]
        assert recent_status["quotes_stale"] == recent_cache["quotes_stale"]

        # After the configured threshold, the same cached values become stale.
        clock.now += 11
        stale_cache = await service.snapshot()
        stale_status = service.status()
        assert stale_cache["quotes_cached"] == 0
        assert stale_cache["quotes_stale"] == 5
        assert stale_cache["status"] == "DISCONNECTED"
        assert stale_status["connection"] == stale_cache["status"]
        assert stale_status["quotes_stale"] == 5

        # A partial successful cycle remains DEGRADED and reports matching counts.
        client.online = True
        client.successful_symbols = {"BTCUSDT"}
        partial = await service.snapshot()
        partial_status = service.status()
        assert partial["status"] == "DEGRADED"
        assert partial["quotes_received"] == 1
        assert partial["quotes_cached"] == 0
        assert partial["quotes_stale"] == 4
        assert partial_status["connection"] == partial["status"]
        assert partial_status["quotes_received"] == partial["quotes_received"]
        assert partial_status["quotes_stale"] == partial["quotes_stale"]

    asyncio.run(run())


def test_halted_instrument_is_rejected_via_binance_symbol_status_filter():
    import httpx

    seen = []

    def handler(request):
        params = dict(request.url.params)
        seen.append((request.url.path, params))
        if request.url.path.endswith("/time"):
            return httpx.Response(200, json={"serverTime": 1735689700000})
        if (request.url.path.endswith("bookTicker") and params.get("symbol") == "BTCUSDT"
                and params.get("symbolStatus") == "TRADING"):
            return httpx.Response(400, json={"code": -1220, "msg": "Symbol does not match status"})
        symbol = params.get("symbol", "BTCUSDT")
        if request.url.path.endswith("bookTicker"):
            return httpx.Response(200, json={"symbol": symbol, "bidPrice": "99.5", "askPrice": "100.5"})
        return httpx.Response(200, json={
            "symbol": symbol, "lastPrice": "100", "priceChangePercent": "0", "volume": "10",
            "quoteVolume": "1000", "highPrice": "110", "lowPrice": "90", "closeTime": 1735689699000,
        })

    async def run():
        async with httpx.AsyncClient(base_url="https://api.binance.com", transport=httpx.MockTransport(handler)) as transport:
            snapshot = await MarketService(BinancePublicClient(transport)).snapshot()
        assert snapshot["status"] == "DEGRADED"
        assert snapshot["quotes_received"] == 4
        assert snapshot["last_cycle_success"] is False
        btc = next(quote for quote in snapshot["quotes"] if quote["symbol"] == "BTCUSDT")
        assert btc["status"] == "UNAVAILABLE"
        assert "статусу TRADING" in btc["error"]
        assert any(path.endswith("bookTicker") and params.get("symbolStatus") == "TRADING" for path, params in seen)

    asyncio.run(run())


def test_rate_limit_retry_after_blocks_followup_requests_and_recovers(monkeypatch):
    import httpx
    import backend.app.market as market_module

    class FakeClock:
        now = 1_000.0
        def monotonic(self):
            return self.now

    clock = FakeClock()
    monkeypatch.setattr(market_module, "time", clock)
    calls = []

    def handler(request):
        calls.append(request.url.path)
        if clock.now < 1_120:
            return httpx.Response(429, headers={"Retry-After": "120"}, json={"code": -1003, "msg": "rate limit"})
        params = dict(request.url.params)
        if request.url.path.endswith("/time"):
            return httpx.Response(200, json={"serverTime": 1735689700000})
        symbol = params.get("symbol", "BTCUSDT")
        if request.url.path.endswith("bookTicker"):
            return httpx.Response(200, json={"symbol": symbol, "bidPrice": "99.5", "askPrice": "100.5"})
        return httpx.Response(200, json={
            "symbol": symbol, "lastPrice": "100", "priceChangePercent": "0", "volume": "10",
            "quoteVolume": "1000", "highPrice": "110", "lowPrice": "90", "closeTime": 1735689699000,
        })

    async def run():
        async with httpx.AsyncClient(base_url="https://api.binance.com", transport=httpx.MockTransport(handler)) as transport:
            service = MarketService(BinancePublicClient(transport))
            limited = await service.snapshot()
            assert limited["status"] == "DISCONNECTED"
            assert limited["retry_after_seconds"] == 120
            first_call_count = len(calls)
            assert first_call_count > 0
            await service.snapshot()
            assert len(calls) == first_call_count
            clock.now += 120.1
            recovered = await service.snapshot()
            assert recovered["status"] == "CONNECTED"
            assert recovered["last_cycle_success"] is True
            assert len(calls) > first_call_count

    asyncio.run(run())


def test_http_418_uses_retry_after_cooldown_too():
    import httpx
    from backend.app.market import BinanceRateLimitError

    calls = []

    def handler(request):
        calls.append(request.url.path)
        return httpx.Response(418, headers={"Retry-After": "3"}, json={"code": -1003})

    async def run():
        async with httpx.AsyncClient(base_url="https://api.binance.com", transport=httpx.MockTransport(handler)) as transport:
            client = BinancePublicClient(transport)
            with pytest.raises(BinanceRateLimitError) as initial:
                await client.get_ticker("BTCUSDT")
            assert initial.value.status_code == 418
            initial_count = len(calls)
            with pytest.raises(BinanceRateLimitError) as cooldown:
                await client.get_ticker("BTCUSDT")
            assert cooldown.value.status_code == 418
            assert len(calls) == initial_count

    asyncio.run(run())


def test_candle_rate_limit_is_returned_with_retry_after_header(monkeypatch):
    import httpx
    from backend.app import main as main_module

    async def run():
        transport = httpx.AsyncClient(
            base_url="https://api.binance.com",
            transport=httpx.MockTransport(lambda request: httpx.Response(429, headers={"Retry-After": "120"}, json={"code": -1003})),
        )
        original_service = main_module.service
        main_module.service = MarketService(BinancePublicClient(transport))
        monkeypatch.setenv("SESSION_TOKEN", "test-secret")
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                response = await client.get(
                    "/api/market/candles/BTCUSDT?interval=1m&limit=10",
                    headers={"x-session-token": "test-secret"},
                )
            assert response.status_code == 503
            assert response.headers["retry-after"] == "120"
            assert "обмежив запити" in response.json()["detail"]
        finally:
            main_module.service = original_service
            await transport.aclose()

    asyncio.run(run())


def test_stale_cache_does_not_claim_connected_and_status_matches_snapshot(monkeypatch):
    import httpx
    import backend.app.market as market_module

    class FakeClock:
        now = 500.0
        def monotonic(self):
            return self.now

    clock = FakeClock()
    monkeypatch.setattr(market_module, "time", clock)

    class FlakyClient:
        def __init__(self):
            self.calls = 0
        async def get_ticker(self, symbol):
            self.calls += 1
            if self.calls > 5:
                raise httpx.ConnectError("offline")
            return {"symbol": symbol, "price": "100", "local_receive_time": "test", "event_time_ms": None, "source": "test"}

    async def run():
        service = MarketService(FlakyClient(), stale_after_seconds=15)
        assert (await service.snapshot())["status"] == "CONNECTED"
        clock.now += 5
        offline = await service.snapshot()
        status = service.status()
        assert offline["status"] == status["connection"] == "DISCONNECTED"
        assert offline["quotes_received"] == status["quotes_received"] == 0
        assert offline["quotes_cached"] == status["quotes_cached"] == 5
        assert offline["quotes_stale"] == status["quotes_stale"] == 0
        assert status["cache_recent_by_threshold"] == 5
        clock.now += 11
        offline_stale = await service.snapshot()
        status_stale = service.status()
        assert offline_stale["status"] == status_stale["connection"] == "DISCONNECTED"
        assert offline_stale["quotes_received"] == status_stale["quotes_received"] == 0
        assert offline_stale["quotes_cached"] == status_stale["quotes_cached"] == 0
        assert offline_stale["quotes_stale"] == status_stale["quotes_stale"] == 5
        clock.now += 86_400
        offline_day = await service.snapshot()
        status_day = service.status()
        assert offline_day["status"] == status_day["connection"] == "DISCONNECTED"
        assert status_day["quotes_received"] == 0
        assert status_day["quotes_stale"] == 5
        assert status_day["quotes_cached"] == 0
        assert status_day["cache_recent_by_threshold"] == 0

    asyncio.run(run())


def test_oversized_candle_timestamp_is_controlled_503_not_http_500(monkeypatch):
    from backend.app import main as main_module

    class CandleOnlyService:
        client = BinancePublicClient(FakeHttp(candles=[["9" * 5000, "100", "105", "99", "102", "12", "9" * 5000]]))

    monkeypatch.setattr(main_module, "service", CandleOnlyService())
    monkeypatch.setenv("SESSION_TOKEN", "test-secret")

    async def run():
        async with AsyncClient(transport=ASGITransport(app=app, raise_app_exceptions=False), base_url="http://test") as client:
            response = await client.get(
                "/api/market/candles/BTCUSDT?interval=1m&limit=10",
                headers={"x-session-token": "test-secret"},
            )
        assert response.status_code == 503
        assert "перевірені свічки" in response.json()["detail"]

    asyncio.run(run())


def test_prices_route_returns_aggregated_state_and_malformed_payload_is_controlled_503(monkeypatch):
    from backend.app import main as main_module
    class ValidSnapshotService:
        async def snapshot(self):
            return {"quotes": [{"symbol":"BTCUSDT","status":"TIME_UNVERIFIED"}], "status":"DEGRADED", "last_cycle_success":False}
        async def ticker(self, symbol, **_kwargs):
            raise BinanceAPIError("bad exchange value")
    monkeypatch.setattr(main_module, "service", ValidSnapshotService())
    monkeypatch.setenv("SESSION_TOKEN", "test-secret")
    async def run():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            headers={"x-session-token":"test-secret"}
            snapshot=await client.get("/api/market/prices",headers=headers)
            malformed=await client.get("/api/market/prices/BTCUSDT",headers=headers)
        assert snapshot.status_code==200
        assert snapshot.json()["status"]=="DEGRADED"
        assert snapshot.json()["last_cycle_success"] is False
        assert malformed.status_code==503
        assert "перевірені дані" in malformed.json()["detail"]
    asyncio.run(run())


def test_ticker_close_time_uses_exchange_clock_to_reject_stale_market_data():
    async def run():
        fresh_time = 1_735_689_700_000
        fresh = await BinancePublicClient(FakeHttp(server_time=fresh_time)).get_ticker("BTCUSDT")
        assert fresh["exchange_close_time_ms"] == fresh_time - 1000
        assert fresh["exchange_close_age_seconds"] == 1.0
        assert fresh["event_time_ms"] is None

        stale_ticker = {
            "symbol": "BTCUSDT", "lastPrice": "100", "priceChangePercent": "0",
            "volume": "10", "quoteVolume": "1000", "highPrice": "110", "lowPrice": "90",
            "closeTime": fresh_time - 86_400_000,
        }
        with pytest.raises(BinanceAPIError, match="застаріла: вік 86400.0 с"):
            await BinancePublicClient(FakeHttp(ticker=stale_ticker, server_time=fresh_time)).get_ticker("BTCUSDT")

        # One exchange-time read is shared by all five concurrent quote requests.
        fake = FakeHttp(server_time=fresh_time)
        snapshot = await MarketService(BinancePublicClient(fake)).snapshot()
        assert snapshot["status"] == "CONNECTED"
        assert sum(path.endswith("/time") for path, _ in fake.calls) == 1

        class StaleTickerHttp(FakeHttp):
            async def get(self, path, params=None, timeout=None):
                if "24hr" in path:
                    symbol = (params or {}).get("symbol", "BTCUSDT")
                    return FakeResponse({
                        "symbol": symbol, "lastPrice": "100", "priceChangePercent": "0",
                        "volume": "10", "quoteVolume": "1000", "highPrice": "110", "lowPrice": "90",
                        "closeTime": fresh_time - 86_400_000,
                    })
                return await super().get(path, params)

        stale_snapshot = await MarketService(BinancePublicClient(StaleTickerHttp(server_time=fresh_time))).snapshot()
        assert stale_snapshot["status"] == "DISCONNECTED"
        assert stale_snapshot["quotes_received"] == 0
        assert all(quote["status"] == "UNAVAILABLE" for quote in stale_snapshot["quotes"])
        assert all("застаріла" in quote["error"] for quote in stale_snapshot["quotes"])

    asyncio.run(run())


def test_candle_snapshot_reports_counts_age_and_rejects_empty_short_or_stale_data():
    from backend.app.market import CandleDataQualityError

    interval_ms = 60_000
    latest_open = 1_735_689_600_000

    def rows(count):
        return [
            [latest_open - (count - index - 1) * interval_ms, "100", "105", "99", "102", "12",
             latest_open - (count - index - 1) * interval_ms + interval_ms - 1]
            for index in range(count)
        ]

    async def run():
        expected_server_time = latest_open + interval_ms + 10_000
        snapshot = await BinancePublicClient(FakeHttp(
            server_time=expected_server_time, candles=rows(10),
        ))._get_candle_snapshot("BTCUSDT", "1m", 10)
        assert snapshot["status"] == "FRESH"
        assert snapshot["expected_count"] == snapshot["received_count"] == 10
        assert snapshot["latest_age_seconds"] == 10.001
        assert snapshot["stale_after_seconds"] == 60.25

        for payload, expected_code, expected_received in [
            ([], "EMPTY", 0),
            (rows(9), "INCOMPLETE", 9),
        ]:
            with pytest.raises(CandleDataQualityError) as captured:
                await BinancePublicClient(FakeHttp(
                    server_time=expected_server_time, candles=payload,
                ))._get_candle_snapshot("BTCUSDT", "1m", 10)
            error = captured.value
            assert error.code == expected_code
            assert error.expected_count == 10
            assert error.received_count == expected_received

        for intervals_old in (2, 1440):
            old_server_time = latest_open + interval_ms + intervals_old * interval_ms
            with pytest.raises(CandleDataQualityError) as captured:
                await BinancePublicClient(FakeHttp(
                    server_time=old_server_time, candles=rows(10),
                ))._get_candle_snapshot("BTCUSDT", "1m", 10)
            error = captured.value
            assert error.code == "STALE"
            assert error.expected_count == error.received_count == 10
            assert error.latest_age_seconds == intervals_old * 60 + 0.001

        one_interval_old_server_time = latest_open + interval_ms + interval_ms
        one_interval_old = await BinancePublicClient(FakeHttp(
            server_time=one_interval_old_server_time, candles=rows(10),
        ))._get_candle_snapshot("BTCUSDT", "1m", 10)
        assert one_interval_old["latest_age_seconds"] == 60.001
        assert one_interval_old["status"] == "FRESH"

    asyncio.run(run())


@pytest.mark.parametrize(
    ("quality_status", "expected_count", "received_count", "latest_age_seconds", "detail"),
    [
        ("STALE", 90, 90, 86400.0, "Застарілі свічки: вік 86400.0 с."),
        ("EMPTY", 90, 0, None, "Binance повернув порожній набір свічок."),
        ("INCOMPLETE", 90, 1, 0.0, "Неповна або неочікувана кількість свічок: отримано 1 з 90."),
    ],
)
def test_candle_quality_errors_return_explicit_api_diagnostics(
    monkeypatch, quality_status, expected_count, received_count, latest_age_seconds, detail,
):
    from backend.app import main as main_module
    from backend.app.market import CandleDataQualityError

    class QualityClient:
        async def _get_candle_snapshot(self, symbol, interval, limit):
            raise CandleDataQualityError(
                quality_status, detail, expected_count=expected_count,
                received_count=received_count, latest_age_seconds=latest_age_seconds,
            )

    class QualityService:
        client = QualityClient()

    monkeypatch.setattr(main_module, "service", QualityService())
    monkeypatch.setenv("SESSION_TOKEN", "test-secret")

    async def run():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.get(
                "/api/market/candles/BTCUSDT?interval=1m&limit=90",
                headers={"x-session-token": "test-secret"},
            )
        assert response.status_code == 503
        assert response.json() == {
            "detail": detail,
            "quality_status": quality_status,
            "expected_count": expected_count,
            "received_count": received_count,
            "latest_age_seconds": latest_age_seconds,
        }

    asyncio.run(run())


def test_candles_route_returns_freshness_age_and_expected_counts(monkeypatch):
    from backend.app import main as main_module

    interval_ms = 60_000
    latest_open = 1_735_689_600_000
    rows = [
        [latest_open - (9 - index) * interval_ms, "100", "105", "99", "102", "12",
         latest_open - (9 - index) * interval_ms + interval_ms - 1]
        for index in range(10)
    ]
    exchange_time = latest_open + interval_ms + 10_000
    monkeypatch.setattr(
        main_module, "service",
        MarketService(BinancePublicClient(FakeHttp(server_time=exchange_time, candles=rows))),
    )
    monkeypatch.setenv("SESSION_TOKEN", "test-secret")

    async def run():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.get(
                "/api/market/candles/BTCUSDT?interval=1m&limit=10",
                headers={"x-session-token": "test-secret"},
            )
        assert response.status_code == 200
        payload = response.json()
        assert payload["status"] == "FRESH"
        assert payload["expected_count"] == payload["received_count"] == len(payload["candles"]) == 10
        assert payload["latest_age_seconds"] == 10.001
        assert payload["stale_after_seconds"] == 60.25

    asyncio.run(run())


def test_single_ticker_route_surfaces_stale_exchange_age(monkeypatch):
    from backend.app import main as main_module

    server_time = 1_735_689_700_000
    stale_ticker = {
        "symbol": "BTCUSDT", "lastPrice": "100", "priceChangePercent": "0",
        "volume": "10", "quoteVolume": "1000", "highPrice": "110", "lowPrice": "90",
        "closeTime": server_time - 86_400_000,
    }
    monkeypatch.setattr(
        main_module, "service",
        MarketService(BinancePublicClient(FakeHttp(ticker=stale_ticker, server_time=server_time))),
    )
    monkeypatch.setenv("SESSION_TOKEN", "test-secret")

    async def run():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.get(
                "/api/market/prices/BTCUSDT", headers={"x-session-token": "test-secret"},
            )
        assert response.status_code == 503
        assert "застаріла: вік 86400.0 с" in response.json()["detail"]

    asyncio.run(run())


@pytest.mark.parametrize("delay_seconds, expected_status", [(2, 200), (6, 503), (11, 503)])
def test_candle_endpoint_obeys_one_budget_across_delayed_exchange_calls(
    monkeypatch, delay_seconds, expected_status,
):
    import httpx
    from backend.app import main as main_module
    from backend.app.market import CANDLE_OPERATION_BUDGET_SECONDS

    latest_open = 1_735_689_600_000
    interval_ms = 60_000
    rows = [
        [latest_open - (9 - index) * interval_ms, "100", "105", "99", "102", "12",
         latest_open - (9 - index) * interval_ms + interval_ms - 1]
        for index in range(10)
    ]
    exchange_time = latest_open + interval_ms + 10_000
    requested_paths = []

    async def delayed_exchange(request):
        requested_paths.append(request.url.path)
        await asyncio.sleep(delay_seconds)
        if request.url.path.endswith("/time"):
            return httpx.Response(200, json={"serverTime": exchange_time})
        if request.url.path.endswith("/klines"):
            return httpx.Response(200, json=rows)
        raise AssertionError(f"Unexpected exchange request: {request.url.path}")

    exchange_client = httpx.AsyncClient(
        base_url="https://api.binance.com",
        transport=httpx.MockTransport(delayed_exchange),
        timeout=20,
    )
    monkeypatch.setattr(main_module, "service", MarketService(BinancePublicClient(exchange_client)))
    monkeypatch.setenv("SESSION_TOKEN", "test-secret")

    async def run():
        started = asyncio.get_running_loop().time()
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.get(
                "/api/market/candles/BTCUSDT?interval=1m&limit=10",
                headers={"x-session-token": "test-secret"},
            )
        elapsed = asyncio.get_running_loop().time() - started
        await exchange_client.aclose()

        assert response.status_code == expected_status
        if expected_status == 200:
            payload = response.json()
            assert payload["status"] == "FRESH"
            assert payload["received_count"] == payload["expected_count"] == 10
            assert requested_paths == ["/api/v3/time", "/api/v3/klines"]
            assert elapsed < CANDLE_OPERATION_BUDGET_SECONDS + 0.5
        else:
            assert f"загальний бюджет {CANDLE_OPERATION_BUDGET_SECONDS:.1f} с" in response.json()["detail"]
            assert elapsed < CANDLE_OPERATION_BUDGET_SECONDS + 1.0, "Backend error must reach Electron well before its 30-second interactive IPC timeout"
            if delay_seconds == 11:
                assert requested_paths == ["/api/v3/time"]
            else:
                assert requested_paths == ["/api/v3/time", "/api/v3/klines"]

    asyncio.run(run())


class _ExchangeInfoHttp(FakeHttp):
    def __init__(self, rows):
        super().__init__()
        self.rows = rows

    async def get(self, path, params=None, timeout=None):
        if path.endswith("/api/v3/exchangeInfo"):
            self.calls.append((path, params or {}))
            return FakeResponse({"symbols": self.rows})
        return await super().get(path, params, timeout)


def _exchange_row(symbol, base, quote="USDT", status="TRADING", spot=True):
    return {"symbol": symbol, "baseAsset": base, "quoteAsset": quote,
            "status": status, "isSpotTradingAllowed": spot}


def test_universe_discovers_all_trading_usdt_pairs_and_excludes_leverage():
    # Включно зі щойно випущеними (місяць тому) монетами; леверидж-токени UP/DOWN — ні.
    rows = [
        _exchange_row("BTCUSDT", "BTC"),
        _exchange_row("NEWCOINUSDT", "NEWCOIN"),
        _exchange_row("BTCUPUSDT", "BTCUP"),
        _exchange_row("ETHDOWNUSDT", "ETHDOWN"),
        _exchange_row("HALTUSDT", "HALT", status="BREAK"),
        _exchange_row("USDPAIR", "USDPAIR", quote="USD"),
        _exchange_row("NONSPOTUSDT", "NONSPOT", spot=False),
        # 0.2.67: SNDKBUSDT прибрано з універсу за проханням користувача.
        _exchange_row("SNDKBUSDT", "SNDKB"),
    ]

    async def run():
        client = BinancePublicClient(_ExchangeInfoHttp(rows))
        symbols = await client.get_universe_symbols()
        assert symbols == ("BTCUSDT", "NEWCOINUSDT")

    asyncio.run(run())


def test_service_universe_falls_back_to_featured_five_when_binance_down():
    class DownClient:
        async def get_universe_symbols(self):
            raise BinanceAPIError("down")

    async def run():
        service = MarketService(DownClient())
        result = await service.universe()
        assert result["source"] == "FALLBACK_FEATURED_5"
        assert result["symbols"] == ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT"]
        assert result["discovered_at"] is None
        assert result["error"]  # причина fallback видима для діагностики на екрані

    asyncio.run(run())


def test_service_universe_caches_discovery_for_an_hour():
    calls = {"count": 0}

    class CountingClient:
        async def get_universe_symbols(self):
            calls["count"] += 1
            return ("BTCUSDT", "NEWCOINUSDT")

    async def run():
        service = MarketService(CountingClient())
        first = await service.universe()
        second = await service.universe()
        assert first["source"] == second["source"] == "BINANCE_EXCHANGEINFO"
        assert second["symbols"] == ["BTCUSDT", "NEWCOINUSDT"]
        assert second["featured"] == ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT"]
        assert calls["count"] == 1  # другий виклик — з кешу

    asyncio.run(run())


def test_service_universe_retries_after_fallback_window():
    # Спостережено на Windows: миттєвий збій першого exchangeInfo лишав
    # програму на 5 монетах до перезапуску. Fallback кешується лише на 60 с.
    calls = {"count": 0}

    class FlakyClient:
        async def get_universe_symbols(self):
            calls["count"] += 1
            if calls["count"] == 1:
                raise BinanceAPIError("transient")
            return ("BTCUSDT", "NEWCOINUSDT")

    async def run():
        service = MarketService(FlakyClient())
        first = await service.universe()
        assert first["source"] == "FALLBACK_FEATURED_5"
        # Усередині вікна повторний виклик не молотить Binance.
        second = await service.universe()
        assert second["source"] == "FALLBACK_FEATURED_5"
        assert calls["count"] == 1
        # Після вікна — повторна спроба, цього разу успішна.
        service._universe_fallback_at = 0.0
        third = await service.universe()
        assert third["source"] == "BINANCE_EXCHANGEINFO"
        assert third["symbols"] == ["BTCUSDT", "NEWCOINUSDT"]
        assert calls["count"] == 2

    asyncio.run(run())


def test_universe_parser_tolerates_missing_spot_flag():
    # Binance міг змінити формат: без isSpotTradingAllowed, але з
    # permissions=["SPOT"] пара має проходити; явний False — ні.
    rows = [
        {"symbol": "AAAUSDT", "baseAsset": "AAA", "quoteAsset": "USDT",
         "status": "TRADING", "permissions": ["SPOT"]},
        {"symbol": "BBBUSDT", "baseAsset": "BBB", "quoteAsset": "USDT",
         "status": "TRADING", "isSpotTradingAllowed": False, "permissions": ["SPOT"]},
        {"symbol": "CCCUSDT", "baseAsset": "CCC", "quoteAsset": "USDT",
         "status": "TRADING", "permissions": ["MARGIN"]},
        {"symbol": "DDDUSDT", "baseAsset": "DDD", "quoteAsset": "USDT",
         "status": "TRADING"},
    ]

    async def run():
        client = BinancePublicClient(_ExchangeInfoHttp(rows))
        assert await client.get_universe_symbols() == ("AAAUSDT", "DDDUSDT")

    asyncio.run(run())


def test_universe_retries_with_permissions_param_after_first_failure():
    class ShakyHttp(_ExchangeInfoHttp):
        def __init__(self, rows):
            super().__init__(rows)
            self.exchange_calls = 0

        async def get(self, path, params=None, timeout=None):
            if path.endswith("/api/v3/exchangeInfo"):
                self.exchange_calls += 1
                if not (params or {}).get("permissions"):
                    raise ConnectionError("simulated reset on the full payload")
            return await super().get(path, params, timeout)

    rows = [_exchange_row("BTCUSDT", "BTC"), _exchange_row("NEWCOINUSDT", "NEWCOIN")]

    async def run():
        http = ShakyHttp(rows)
        client = BinancePublicClient(http)
        assert await client.get_universe_symbols() == ("BTCUSDT", "NEWCOINUSDT")
        assert http.exchange_calls == 2  # перша спроба впала, друга — з permissions

    asyncio.run(run())


def test_universe_route_uses_module_service_when_app_state_unset(monkeypatch):
    # Регресія Windows-скріншота 2026-12-24: маршрут читав відсутній
    # app.state.market_service і вічно відповідав fallback із помилкою
    # «market service недоступний», ніколи не доходячи до Binance.
    from backend.app import main as main_module

    monkeypatch.setenv("SESSION_TOKEN", "test-secret")
    monkeypatch.setattr(app.state, "market_service", None, raising=False)

    class _StubService:
        async def universe(self):
            return {"symbols": ["BTCUSDT", "NEWCOINUSDT"], "count": 2,
                    "featured": ["BTCUSDT"], "source": "BINANCE_EXCHANGEINFO",
                    "discovered_at": "2026-12-24T00:00:00+00:00", "error": None}

    monkeypatch.setattr(main_module, "service", _StubService())

    async def run():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            return await client.get(
                "/api/market/universe", headers={"x-session-token": "test-secret"})

    response = asyncio.run(run())
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["symbols"] == ["BTCUSDT", "NEWCOINUSDT"]
    assert body["source"] == "BINANCE_EXCHANGEINFO"


def test_display_ticker_tolerates_old_last_trade_but_marks_stale():
    """PEPE-style thin pair: display shows last price marked STALE (0.1.43).

    The strict execution path must never receive the display grace, and a
    STALE-marked quote can never pass the TIME_UNVERIFIED checks that buy,
    sell and protective evaluation depend on.
    """
    import asyncio

    from backend.app.market import DISPLAY_MAX_CLOSE_AGE_SECONDS, MarketService

    class _StubClient:
        def __init__(self):
            self.calls = []

        async def get_ticker(self, symbol, **kwargs):
            self.calls.append(kwargs)
            return {"symbol": symbol, "price": "0.0000042",
                    "exchange_close_age_seconds": 120.0}

    async def run():
        client = _StubClient()
        service = MarketService(client, stale_after_seconds=15)
        shown = await service.ticker("PEPEUSDT", for_display=True)
        strict = await service.ticker("PEPEUSDT")
        return client, shown, strict

    client, shown, strict = asyncio.run(run())
    assert client.calls[0] == {"max_close_age_seconds": DISPLAY_MAX_CLOSE_AGE_SECONDS}
    assert client.calls[1] == {}
    assert shown["price"] == "0.0000042"
    assert shown["status"] == "STALE"
    assert "120" in shown["warning"]
    assert shown["local_receive_age_seconds"] == 120.0
    assert strict["status"] == "TIME_UNVERIFIED"


def test_universe_tickers_filters_usdt_skips_broken_and_caches():
    """0.1.47: one all-symbol request, USDT-only, 60 s cache."""
    import asyncio

    from backend.app.market import MarketService

    class _Resp:
        def __init__(self, payload):
            self._payload = payload

        def json(self):
            return self._payload

    class _StubClient:
        def __init__(self):
            self.calls = 0

        async def _get(self, path, **_kw):
            self.calls += 1
            assert path == "/api/v3/ticker/24hr"
            return _Resp([
                {"symbol": "BTCUSDT", "lastPrice": "100000", "priceChangePercent": "1.5",
                 "quoteVolume": "123", "highPrice": "101000", "lowPrice": "99000"},
                {"symbol": "ETHBTC", "lastPrice": "0.03", "priceChangePercent": "2",
                 "quoteVolume": "5"},
                {"symbol": "PEPEUSDT", "lastPrice": "0.0000039", "priceChangePercent": "-2.5",
                 "quoteVolume": "999"},
                {"symbol": "BROKENUSDT", "lastPrice": "oops", "priceChangePercent": "1",
                 "quoteVolume": "1"},
                # 0.2.67: виключена пара не потрапляє і в тікери сканера.
                {"symbol": "SNDKBUSDT", "lastPrice": "10", "priceChangePercent": "1",
                 "quoteVolume": "777"},
            ])

    async def run():
        client = _StubClient()
        service = MarketService(client)
        first = await service.universe_tickers()
        second = await service.universe_tickers()
        return client, first, second

    client, first, second = asyncio.run(run())
    assert client.calls == 1  # другий виклик — з кешу
    assert set(first["tickers"]) == {"BTCUSDT", "PEPEUSDT"}
    assert first["tickers"]["PEPEUSDT"]["change_24h_pct"] == "-2.5"
    assert first["tickers"]["BTCUSDT"]["high_24h"] == "101000"
    assert second["count"] == 2


def test_period_change_pct_exact_values():
    from backend.app.market import period_change_pct

    closes = [100.0] * 61
    closes[-1] = 110.0
    assert period_change_pct(closes, 60) == 10.0
    assert period_change_pct(closes, 61) is None  # треба bars_back+1 закритих
    assert period_change_pct([100.0, 50.0], 1) == -50.0
    assert period_change_pct([100.0, 0.0], 1) is None
    assert period_change_pct([], 1) is None
    assert period_change_pct([100.0, 101.0], 0) is None


_SCANNER_STEP_MS = 86_400_000
_SCANNER_BASE_MS = 1_700_000_000_000
_SCANNER_NOW_MS = _SCANNER_BASE_MS + 8 * _SCANNER_STEP_MS


def _scanner_rows(closes):
    rows = []
    for index, close in enumerate(closes):
        open_ms = _SCANNER_BASE_MS + index * _SCANNER_STEP_MS
        rows.append({
            "open_time_ms": open_ms,
            "close_time_ms": open_ms + _SCANNER_STEP_MS - 1,
            "close": str(close),
        })
    forming_open = _SCANNER_BASE_MS + len(closes) * _SCANNER_STEP_MS
    rows.append({
        "open_time_ms": forming_open,
        "close_time_ms": forming_open + _SCANNER_STEP_MS - 1,
        "close": "999",
    })
    return rows


class _ScannerStubClient:
    def __init__(self):
        self.klines_calls = 0

    async def _get_server_time_ms(self, *, timeout_seconds=None):
        import time as _time

        return (_SCANNER_NOW_MS, _time.monotonic())

    async def get_universe_symbols(self):
        return ("BTCUSDT", "ETHUSDT", "NEWUSDT")

    async def get_recent_klines(self, symbol, interval, limit):
        self.klines_calls += 1
        if symbol == "NEWUSDT":
            raise RuntimeError("boom")
        if symbol == "ETHUSDT":
            return _scanner_rows([10, 11, 12])
        assert interval == "1d" and limit == 9
        return _scanner_rows([100, 101, 102, 103, 104, 105, 106, 107])

    async def _get(self, path, **kwargs):
        raise RuntimeError("tickers unavailable")


def test_scanner_counts_failed_and_insufficient_and_caches():
    client = _ScannerStubClient()
    service = MarketService(client=client)

    async def run():
        return await service.scanner("7d")

    report = asyncio.run(run())
    assert report["period"] == "7d"
    assert report["interval"] == "1d"
    assert report["bars_back"] == 7
    assert report["symbols_total"] == 3
    assert report["count"] == 1
    assert report["failed"] == 1
    assert report["insufficient"] == 1
    assert report["cached"] is False
    coin = report["coins"][0]
    assert coin["symbol"] == "BTCUSDT"
    assert coin["price"] == "107"  # остання ЗАКРИТА, не формована 999
    assert coin["change_pct"] == 7.0
    assert coin["quote_volume_24h"] is None  # ticker впав — чесний None
    # SCAN-002 (0.3.0): оцінка можливості поруч, компоненти прозорі;
    # volume недоступний → None і вага перерозподілена між доступними.
    assert coin["opportunity_score"] == 89.3  # (0.85*0.5 + 1.0*0.2) / 0.7 * 100
    components = coin["opportunity_components"]
    assert components["momentum"] == 0.85  # +7% за шкалою -10%..+10%
    assert components["consistency"] == 1.0  # усі бари вікна зростаючі
    assert components["volume"] is None
    assert report["opportunity_weights"] == {"momentum": 0.5, "consistency": 0.2, "volume": 0.3}
    assert "окремий від імовірності" in report["opportunity_score_note"]
    assert client.klines_calls == 3

    cached = asyncio.run(service.scanner("7d"))
    assert cached["cached"] is True
    assert client.klines_calls == 3  # кеш: без нових запитів

    refreshed = asyncio.run(service.scanner("7d", refresh=True))
    assert refreshed["cached"] is False
    assert client.klines_calls == 6


def test_scanner_unknown_period_and_total_failure():
    service = MarketService(client=_ScannerStubClient())
    with pytest.raises(ValueError):
        asyncio.run(service.scanner("3d"))

    class _AllFailClient(_ScannerStubClient):
        async def get_recent_klines(self, symbol, interval, limit):
            raise RuntimeError("down")

    failing = MarketService(client=_AllFailClient())
    with pytest.raises(BinanceAPIError):
        asyncio.run(failing.scanner("7d"))


def test_scanner_route_validates_period(monkeypatch):
    monkeypatch.setenv("SESSION_TOKEN", "test-secret")

    class _StubScannerService:
        async def scanner(self, period, *, refresh=False):
            return {
                "period": period, "interval": "1d", "bars_back": 7,
                "coins": [{"symbol": "BTCUSDT", "price": "107",
                           "change_pct": 7.0, "quote_volume_24h": None}],
                "count": 1, "symbols_total": 1, "failed": 0, "insufficient": 0,
                "universe_source": "BINANCE_EXCHANGEINFO",
                "fetched_at": "2026-12-25T00:00:00+00:00", "cached": False,
            }

    monkeypatch.setattr(app.state, "market_service", _StubScannerService(), raising=False)

    async def run():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            ok = await client.get("/api/market/scanner?period=7d",
                                  headers={"x-session-token": "test-secret"})
            bad = await client.get("/api/market/scanner?period=3d",
                                   headers={"x-session-token": "test-secret"})
            return ok, bad

    ok, bad = asyncio.run(run())
    assert ok.status_code == 200, ok.text
    assert ok.json()["coins"][0]["change_pct"] == 7.0
    assert bad.status_code == 422


def test_fetch_timings_measure_local_durations_not_rtt():
    # LATENCY-001 (0.2.14): durations are recorded per endpoint label from
    # OUR side of the wire; the snapshot exposes last/avg/samples and the
    # service status carries the explicit not-RTT note.
    async def run():
        client = BinancePublicClient(FakeHttp())
        await client.get_ticker("BTCUSDT")
        await client.get_ticker("BTCUSDT")
        timings = client.fetch_timings()
        assert timings["ticker"]["samples"] >= 2
        assert timings["ticker"]["last_ms"] >= 0
        assert timings["ticker"]["avg_ms"] >= 0
        assert "server_time" in timings  # get_ticker читає серверний час

        service = MarketService(client)
        status = service.status()
        assert status["fetch_timings"]["ticker"]["samples"] >= 2
        assert "НЕ RTT" in status["fetch_timings_note"]

    asyncio.run(run())


def test_service_fetch_timings_tolerates_clients_without_timings():
    class BareClient:
        pass

    service = MarketService(BareClient())
    assert service.fetch_timings() == {}


def test_server_time_cache_lives_30_seconds():
    # 0.2.46: /api/v3/time не повинен ходити на кожен поллінг свічок/цін —
    # кеш живе 30 с (екстраполяція монотонним годинником зберігається).
    async def run():
        http = FakeHttp()
        client = BinancePublicClient(http)
        first, _ = await client._get_server_time_ms()
        second, _ = await client._get_server_time_ms()
        time_calls = [c for c in http.calls if c[0].endswith("/api/v3/time")]
        assert len(time_calls) == 1
        assert second >= first
        server_time, _read_at = client._server_time_cache
        client._server_time_cache = (server_time, time.monotonic() - 31.0)
        await client._get_server_time_ms()
        time_calls = [c for c in http.calls if c[0].endswith("/api/v3/time")]
        assert len(time_calls) == 2

    asyncio.run(run())


def test_snapshot_coalesces_parallel_calls_but_refetches_sequentially():
    # 0.2.46: паралельні опитування цін ділять один політ до Binance;
    # послідовний виклик іде у мережу сам (без TTL-кешу снапшота).
    class CountingClient:
        def __init__(self):
            self.calls = 0

        async def get_ticker(self, symbol, **kwargs):
            self.calls += 1
            await asyncio.sleep(0.05)
            return {"symbol": symbol, "price": "100"}

    async def run():
        client = CountingClient()
        service = MarketService(client)
        results = await asyncio.gather(
            service.snapshot(), service.snapshot(), service.snapshot())
        assert client.calls == len(SYMBOLS)
        assert all(r["status"] == "CONNECTED" for r in results)
        await service.snapshot()
        assert client.calls == 2 * len(SYMBOLS)

    asyncio.run(run())


def test_opportunity_components_scale_and_bounds():
    # SCAN-002 (0.3.0): чиста функція оцінки — шкали компонентів і межі.
    from backend.app.market import opportunity_components

    down = opportunity_components(-25.0, [100, 90, 80, 70], bars_back=3,
                                  volume_percentile=0.0)
    assert down["momentum"] == 0.0
    assert down["consistency"] == 0.0
    assert down["score"] == 0.0

    mixed = opportunity_components(0.0, [100, 100, 110, 100], bars_back=3,
                                   volume_percentile=0.5)
    assert mixed["momentum"] == 0.5
    assert mixed["consistency"] == round(1 / 3, 4)  # flat-, up-, down-бари вікна
    assert 0.0 < mixed["score"] < 100.0

    empty = opportunity_components(None, [], bars_back=7)
    assert empty["score"] is None
    assert empty["momentum"] is None and empty["consistency"] is None
