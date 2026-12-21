import asyncio
from httpx import AsyncClient, ASGITransport
from backend.app.main import app

def test_market_api_requires_local_session(monkeypatch):
    monkeypatch.setenv("SESSION_TOKEN", "test-secret")
    async def run():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            no_token = await client.get("/api/market/symbols")
            with_token = await client.get("/api/market/symbols", headers={"x-session-token":"test-secret"})
        assert no_token.status_code == 401
        assert with_token.status_code == 200
    asyncio.run(run())

def test_market_api_rejects_untrusted_origin(monkeypatch):
    monkeypatch.setenv("SESSION_TOKEN", "test-secret")
    async def run():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.get("/api/market/symbols", headers={"x-session-token":"test-secret", "origin":"https://example.invalid"})
        assert response.status_code == 403
    asyncio.run(run())

def test_binance_client_has_only_public_read_methods():
    from backend.app.market import BinancePublicClient
    public_methods = {name for name in vars(BinancePublicClient) if not name.startswith("_")}
    assert public_methods == {"close", "get_ticker", "get_candles"}
    assert not any("order" in name.lower() or "trade" in name.lower() for name in public_methods)
