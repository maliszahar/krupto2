import asyncio
import hashlib
import hmac
import os

from httpx import ASGITransport, AsyncClient

from backend.app.main import app


def test_market_api_requires_local_session(monkeypatch):
    monkeypatch.setenv("SESSION_TOKEN", "test-secret")

    async def run():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            no_token = await client.get("/api/market/symbols")
            with_token = await client.get("/api/market/symbols", headers={"x-session-token": "test-secret"})
        assert no_token.status_code == 401
        assert with_token.status_code == 200

    asyncio.run(run())


def test_market_guard_uses_asgi_path_not_host_derived_url(monkeypatch):
    monkeypatch.setenv("SESSION_TOKEN", "test-secret")
    protected_routes = (
        "/api/system/status",
        "/api/market/symbols",
        "/api/market/status",
        "/api/market/prices",
        "/api/market/prices/BTCUSDT",
        "/api/market/candles/BTCUSDT?interval=1m&limit=10",
    )

    async def run():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1:8765") as client:
            for route in protected_routes:
                bypass_attempt = await client.get(route, headers={"host": "127.0.0.1/api/health?x="})
                origin_attempt = await client.get(route, headers={
                    "host": "127.0.0.1/api/health?x=",
                    "x-session-token": "test-secret",
                    "origin": "https://example.invalid",
                })
                assert bypass_attempt.status_code == 401, route
                assert origin_attempt.status_code == 403, route

    asyncio.run(run())


def test_readiness_proof_is_nonce_bound_and_does_not_require_sending_session_secret(monkeypatch):
    token = "test-secret"
    monkeypatch.setenv("SESSION_TOKEN", token)
    nonce = "ab" * 32

    async def run():
        signature = hmac.new(token.encode(), f"request:{nonce}".encode(), hashlib.sha256).hexdigest()
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            unauthorized = await client.get(f"/api/system/readiness?nonce={nonce}")
            response = await client.get(
                f"/api/system/readiness?nonce={nonce}", headers={"x-readiness-signature": signature}
            )
            malformed = await client.get(
                "/api/system/readiness?nonce=short",
                headers={"x-readiness-signature": hmac.new(token.encode(), b"request:short", hashlib.sha256).hexdigest()},
            )
        assert unauthorized.status_code == 401
        assert response.status_code == 200
        payload = response.json()
        assert payload["pid"] == os.getpid()
        assert isinstance(payload["parent_pids"], list)
        assert len(payload["parent_pids"]) <= 32
        assert all(isinstance(parent_pid, int) and parent_pid > 0 for parent_pid in payload["parent_pids"])
        parent_pids_text = ",".join(str(parent_pid) for parent_pid in payload["parent_pids"])
        assert hmac.compare_digest(
            payload["proof"],
            hmac.new(
                token.encode(),
                f"response:{nonce}:{payload['pid']}:{parent_pids_text}".encode(),
                hashlib.sha256,
            ).hexdigest(),
        )
        assert malformed.status_code == 400

    asyncio.run(run())


def test_openapi_schema_is_not_exposed_and_health_remains_public(monkeypatch):
    monkeypatch.setenv("SESSION_TOKEN", "test-secret")

    async def run():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            schema = await client.get("/openapi.json")
            health = await client.get("/api/health")
        assert schema.status_code == 404
        assert health.status_code == 200

    asyncio.run(run())


def test_market_api_rejects_untrusted_origin(monkeypatch):
    monkeypatch.setenv("SESSION_TOKEN", "test-secret")

    async def run():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.get("/api/market/symbols", headers={
                "x-session-token": "test-secret", "origin": "https://example.invalid"
            })
        assert response.status_code == 403

    asyncio.run(run())


def test_binance_client_has_only_public_read_methods():
    from backend.app.market import BinancePublicClient

    public_methods = {name for name in vars(BinancePublicClient) if not name.startswith("_")}
    assert public_methods == {"close", "get_ticker", "get_candles"}
    assert not any("order" in name.lower() or "trade" in name.lower() for name in public_methods)
