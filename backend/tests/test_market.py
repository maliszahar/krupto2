from decimal import Decimal
import asyncio
import pytest
from httpx import AsyncClient, ASGITransport
from backend.app.main import app
from backend.app.market import BinancePublicClient, MarketService

class FakeResponse:
    def __init__(self, data): self.data = data
    def raise_for_status(self): return None
    def json(self): return self.data

class FakeHttp:
    def __init__(self): self.closed = False
    async def get(self, path, params=None):
        symbol = params["symbol"]
        if "bookTicker" in path:
            return FakeResponse({"symbol":symbol,"bidPrice":"99.5","askPrice":"100.5"})
        if "24hr" in path:
            return FakeResponse({"symbol":symbol,"lastPrice":"100","priceChangePercent":"2","volume":"30","quoteVolume":"3000","highPrice":"110","lowPrice":"90","closeTime":1735689600000})
        return FakeResponse([[1735689600000,"99","105","98","102","12",1735689659999]])

@pytest.mark.parametrize("symbol", ["BTCUSDT"])
def test_public_ticker_decimal_spread_and_symbol_validation(symbol):
    async def run():
        client = BinancePublicClient(FakeHttp())
        value = await client.get_ticker(symbol)
        assert value["spread"] == "1.0"
        assert Decimal(value["spread_bps"]) == Decimal("100.00")
        with pytest.raises(ValueError): await client.get_ticker("SCAMUSDT")
    asyncio.run(run())

def test_candle_conversion_uses_real_source_shape():
    async def run():
        client = BinancePublicClient(FakeHttp())
        candles = await client.get_candles("ETHUSDT")
        assert candles[0]["open"] == "99"
        assert candles[0]["close"] == "102"
        assert candles[0]["time"] == 1735689600
    asyncio.run(run())

def test_health_does_not_require_auth():
    async def run():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.get("/api/health")
        assert response.status_code == 200
        assert response.json()["trading_mode"] == "PAPER_ONLY"
    asyncio.run(run())

def test_market_service_marks_cached_quote_stale_after_disconnect():
    class FlakyClient:
        def __init__(self): self.calls = 0
        async def get_ticker(self, symbol):
            self.calls += 1
            if self.calls > 1:
                import httpx
                raise httpx.ConnectError("offline")
            return {"symbol": symbol, "price": "100", "received_at": "2026-12-21T00:00:00+00:00", "source": "test"}
    async def run():
        service = MarketService(FlakyClient())
        live = await service.ticker("BTCUSDT")
        stale = await service.ticker("BTCUSDT")
        assert live["status"] == "LIVE"
        assert stale["status"] == "STALE"
        assert "не використовуйте їх як актуальні" in stale["warning"]
    asyncio.run(run())

def test_crossed_or_wrong_symbol_market_snapshot_is_rejected():
    class CrossedHttp(FakeHttp):
        async def get(self, path, params=None):
            if "bookTicker" in path:
                return FakeResponse({"symbol": params["symbol"], "bidPrice":"101", "askPrice":"99"})
            if "24hr" in path:
                return FakeResponse({"symbol": params["symbol"], "lastPrice":"100", "priceChangePercent":"0", "volume":"1", "quoteVolume":"100", "highPrice":"101", "lowPrice":"99", "closeTime":1735689600000})
            return await super().get(path, params)
    async def run():
        client = BinancePublicClient(CrossedHttp())
        with pytest.raises(ValueError, match="Bid перевищив Ask"):
            await client.get_ticker("BTCUSDT")
    asyncio.run(run())
