import asyncio
from decimal import Decimal

import pytest
from httpx import AsyncClient, ASGITransport

from backend.app.main import app
from backend.app.market import BinanceAPIError, BinancePublicClient, MarketService, decimal_value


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

    async def get(self, path, params=None):
        symbol = (params or {}).get("symbol", "BTCUSDT")
        if path.endswith("/api/v3/time"):
            return FakeResponse({"serverTime": self.server_time})
        if "bookTicker" in path:
            return FakeResponse(self.book or {"symbol": symbol, "bidPrice": "99.5", "askPrice": "100.5"})
        if "24hr" in path:
            return FakeResponse(self.ticker or {
                "symbol": symbol, "lastPrice": "100", "priceChangePercent": "2",
                "volume": "30", "quoteVolume": "3000", "highPrice": "110",
                "lowPrice": "90", "closeTime": 1735689600000,
            })
        return FakeResponse(self.candles or [[1735689600000, "99", "105", "98", "102", "12", 1735689659999]])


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
    async def run():
        with pytest.raises(ValueError, match="лише BTC"):
            await BinancePublicClient(FakeHttp()).get_ticker("SCAMUSDT")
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
        candles = await client.get_candles("ETHUSDT")
        assert candles[0]["open"] == "99"
        assert candles[0]["close"] == "102"
        assert candles[0]["time"] == 1735689600
        assert candles[0]["event_time_ms"] == 1735689600000
        assert candles[0]["closed"] is True

        broken = [[1735689600000, "100", "99", "101", "100", "1", 1735689659999]]
        with pytest.raises(BinanceAPIError, match="OHLC межі"):
            await BinancePublicClient(FakeHttp(candles=broken)).get_candles("ETHUSDT")
    asyncio.run(run())


def test_health_is_public_but_market_status_needs_session_and_has_separate_thresholds(monkeypatch):
    monkeypatch.setenv("SESSION_TOKEN", "test-secret")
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
    asyncio.run(run())


def test_market_service_stale_cache_is_not_called_live():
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
        assert second["status"] == "STALE"
        assert "не сприймайте ціну як актуальну" in second["warning"]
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

def test_prices_route_returns_aggregated_state_and_malformed_payload_is_controlled_503(monkeypatch):
    from backend.app import main as main_module
    class ValidSnapshotService:
        async def snapshot(self):
            return {"quotes": [{"symbol":"BTCUSDT","status":"TIME_UNVERIFIED"}], "status":"DEGRADED", "last_cycle_success":False}
        async def ticker(self, symbol):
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
