import asyncio
import hashlib
import hmac
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import psutil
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


def test_real_uvicorn_rejects_host_header_path_confusion_on_protected_routes(monkeypatch):
    import uvicorn

    monkeypatch.setenv("SESSION_TOKEN", "test-secret")
    protected_routes = (
        "/api/system/status",
        "/api/market/symbols",
        "/api/market/status",
        "/api/market/prices",
        "/api/market/prices/BTCUSDT",
        "/api/market/candles/BTCUSDT?interval=1m&limit=10",
    )
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", 0))
    listener.listen(16)
    server = uvicorn.Server(uvicorn.Config(app, log_level="error", lifespan="off"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    thread.start()

    def request(route: str, headers: tuple[str, ...]) -> int:
        with socket.create_connection(listener.getsockname(), timeout=3) as connection:
            connection.settimeout(3)
            request_lines = [f"GET {route} HTTP/1.1", *headers, "Connection: close", "", ""]
            connection.sendall("\r\n".join(request_lines).encode("ascii"))
            response = bytearray()
            while True:
                chunk = connection.recv(4096)
                if not chunk:
                    break
                response.extend(chunk)
        status_line = bytes(response).split(b"\r\n", 1)[0]
        return int(status_line.split()[1])

    try:
        deadline = time.monotonic() + 5
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.01)
        assert server.started, "temporary loopback uvicorn did not start"
        for route in protected_routes:
            spoofed_host = ("Host: 127.0.0.1/api/health?x=",)
            assert request(route, spoofed_host) == 401, route
            assert request(route, (
                *spoofed_host,
                "X-Session-Token: test-secret",
                "Origin: https://example.invalid",
            )) == 403, route
        assert request("/api/health", ("Host: 127.0.0.1",)) == 200
    finally:
        server.should_exit = True
        thread.join(timeout=5)
        listener.close()
        assert not thread.is_alive(), "temporary loopback uvicorn did not stop"


def test_candle_limit_validation_returns_structured_422_detail(monkeypatch):
    monkeypatch.setenv("SESSION_TOKEN", "test-secret")

    async def run():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            for limit in ("5", "501"):
                response = await client.get(
                    f"/api/market/candles/BTCUSDT?interval=1m&limit={limit}",
                    headers={"x-session-token": "test-secret"},
                )
                assert response.status_code == 422
                assert isinstance(response.json()["detail"], list)

    asyncio.run(run())


def test_readiness_hmac_matches_desktop_protocol_vectors():
    token = "a" * 64
    nonce = "b" * 64
    request_signature = hmac.new(token.encode(), f"request:{nonce}".encode(), hashlib.sha256).hexdigest()
    response_proof = hmac.new(
        token.encode(), f"response:{nonce}:900:800,700".encode(), hashlib.sha256
    ).hexdigest()
    assert request_signature == "da09dedb6ab4b4cae530365138d6fdd2f560eb5af8e5e19c2366c38d797cf36d"
    assert response_proof == "f3c5429e8de995823bb9cfb1187c4763cdd27d6e85e21c8564bf3c78b8159d27"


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


def test_backend_watchdog_exits_after_its_electron_main_process_is_killed():
    project_root = Path(__file__).resolve().parents[2]
    watcher_code = (
        "import asyncio, sys; "
        "from backend.app.main import watch_main_process; "
        "asyncio.run(watch_main_process(int(sys.argv[1]), float(sys.argv[2]), 0.1))"
    )
    parent_code = (
        "import os, psutil, subprocess, sys, time; "
        "pid=os.getpid(); created=psutil.Process(pid).create_time(); "
        f"child=subprocess.Popen([sys.executable, '-c', {watcher_code!r}, str(pid), str(created)], "
        f"cwd={str(project_root)!r}, env={{**os.environ, 'PYTHONPATH': {str(project_root)!r}}}); "
        "print(child.pid, flush=True); time.sleep(30)"
    )
    parent = subprocess.Popen(
        [sys.executable, "-c", parent_code],
        cwd=project_root,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    watcher_pid = None
    try:
        assert parent.stdout is not None
        watcher_pid = int(parent.stdout.readline().strip())
        parent.kill()
        parent.wait(timeout=3)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            try:
                if psutil.Process(watcher_pid).status() == psutil.STATUS_ZOMBIE:
                    break
            except psutil.NoSuchProcess:
                break
            time.sleep(0.05)
        else:
            raise AssertionError("backend watchdog залишив процес живим після завершення Main")
    finally:
        if parent.poll() is None:
            parent.kill()
            parent.wait(timeout=3)
        if watcher_pid is not None:
            try:
                watcher = psutil.Process(watcher_pid)
                if watcher.is_running() and watcher.status() != psutil.STATUS_ZOMBIE:
                    watcher.kill()
                    watcher.wait(timeout=3)
            except psutil.NoSuchProcess:
                pass
        if parent.stdout:
            parent.stdout.close()
        if parent.stderr:
            parent.stderr.close()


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
    # get_klines_page / get_universe_symbols (Stage 07) — лише читання публічних
    # klines та exchangeInfo, без жодних дій; get_recent_klines (Stage 09,
    # 0.1.92) — той самий публічний klines для сканера, нічого нового:
    # fetch_timings (LATENCY-001, 0.2.14) — локальна статистика тривалостей
    # власних запитів, жодної мережевої дії; get_exchange_info
    # (INSTRUMENT-001, 0.2.17) — лише читання публічного exchangeInfo;
    # get_depth (EXEC-002, 0.2.20) — лише читання публічної книги заявок;
    # білий список лишається явним:
    assert public_methods == {"close", "get_ticker", "get_candles", "get_klines_page", "get_recent_klines", "get_universe_symbols", "fetch_timings", "get_exchange_info", "get_depth"}
    assert not any("order" in name.lower() or "trade" in name.lower() for name in public_methods)
