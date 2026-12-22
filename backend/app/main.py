from __future__ import annotations

import hashlib
import hmac
import os
from contextlib import asynccontextmanager
from typing import AsyncIterator

import httpx
import psutil
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from starlette.responses import JSONResponse

from .market import (
    BinanceAPIError,
    BinanceRateLimitError,
    InstrumentNotTradingError,
    MarketService,
    POLL_INTERVAL_SECONDS,
    STALE_AFTER_SECONDS,
    SYMBOLS,
    UnsupportedSymbolError,
)

service = MarketService()
ALLOWED_ORIGINS = {"http://localhost:5173", "http://127.0.0.1:5173", "file://"}


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    yield
    await service.client.close()


app = FastAPI(title="Crypto AI Scalper Pro  2 Z API", version="0.1.3", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(
    CORSMiddleware,
    allow_origins=list(ALLOWED_ORIGINS),
    allow_methods=["GET"],
    allow_headers=["x-session-token", "x-readiness-signature", "content-type"],
)


@app.middleware("http")
async def local_session_guard(request: Request, call_next):
    # Use the exact ASGI path consumed by Starlette's router; request.url.path is
    # reconstructed from the untrusted Host header and can be made misleading.
    scope_path = request.scope.get("path", "")
    if scope_path.startswith("/api/") and scope_path != "/api/health":
        expected = os.getenv("SESSION_TOKEN", "")
        if scope_path == "/api/system/readiness":
            nonce = request.query_params.get("nonce", "")
            supplied = request.headers.get("x-readiness-signature", "")
            expected_signature = hmac.new(
                expected.encode("utf-8"), f"request:{nonce}".encode("utf-8"), hashlib.sha256
            ).hexdigest() if expected else ""
            if not expected or not hmac.compare_digest(supplied, expected_signature):
                return JSONResponse({"detail": "Локальна сесія не авторизована."}, status_code=401)
        else:
            supplied = request.headers.get("x-session-token", "")
            if not expected or supplied != expected:
                return JSONResponse({"detail": "Локальна сесія не авторизована."}, status_code=401)
        origin = request.headers.get("origin")
        if origin and origin not in ALLOWED_ORIGINS:
            return JSONResponse({"detail": "Запит з неперевіреного джерела заблоковано."}, status_code=403)
    return await call_next(request)


@app.get("/api/health")
async def health():
    return {"status": "ok", "app": "Crypto AI Scalper Pro  2 Z", "version": "0.1.3", "trading_mode": "PAPER_ONLY"}


@app.get("/api/system/readiness")
async def system_readiness(nonce: str = ""):
    if len(nonce) != 64 or any(character not in "0123456789abcdef" for character in nonce):
        return JSONResponse({"detail": "Некоректний readiness nonce."}, status_code=400)
    token = os.getenv("SESSION_TOKEN", "").encode("utf-8")
    if not token:
        return JSONResponse({"detail": "Секрет локальної сесії не налаштований."}, status_code=503)
    pid = os.getpid()
    try:
        parent_pids = [parent.pid for parent in psutil.Process(pid).parents()[:32]]
    except (psutil.Error, OSError):
        parent_pids = []
    parent_pids_text = ",".join(str(parent_pid) for parent_pid in parent_pids)
    proof = hmac.new(
        token,
        f"response:{nonce}:{pid}:{parent_pids_text}".encode("ascii"),
        hashlib.sha256,
    ).hexdigest()
    return {"pid": pid, "parent_pids": parent_pids, "proof": proof}


@app.get("/api/system/status")
async def system_status():
    try:
        memory = psutil.virtual_memory()
        cpu = psutil.cpu_percent(interval=None)
        disk = psutil.disk_usage(os.getcwd())
        return {
            "cpu_percent": cpu,
            "ram_used_gb": round(memory.used / 1024**3, 2),
            "ram_total_gb": round(memory.total / 1024**3, 2),
            "disk_free_gb": round(disk.free / 1024**3, 2),
            "gpu": "Не перевірено в цьому середовищі",
            "poll_interval_seconds": service.poll_interval_seconds,
            "stale_after_seconds": service.stale_after_seconds,
        }
    except Exception:
        return {
            "cpu_percent": None,
            "ram_used_gb": None,
            "ram_total_gb": None,
            "disk_free_gb": None,
            "gpu": "Не перевірено",
            "poll_interval_seconds": service.poll_interval_seconds,
            "stale_after_seconds": service.stale_after_seconds,
        }


@app.get("/api/market/symbols")
async def symbols():
    return {"symbols": list(SYMBOLS), "market": "SPOT", "quote_asset": "USDT", "source": "Binance Spot public REST API"}


@app.get("/api/market/status")
async def market_status():
    return service.status()


@app.get("/api/market/prices")
async def prices():
    return await service.snapshot()


@app.get("/api/market/prices/{symbol}")
async def price(symbol: str):
    symbol = symbol.upper()
    try:
        return await service.ticker(symbol)
    except UnsupportedSymbolError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except BinanceRateLimitError as exc:
        raise HTTPException(
            status_code=503,
            detail=str(exc),
            headers={"Retry-After": str(exc.retry_after_seconds)},
        ) from exc
    except InstrumentNotTradingError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except (httpx.HTTPError, BinanceAPIError, KeyError) as exc:
        raise HTTPException(status_code=503, detail="Не вдалося отримати перевірені дані Binance. Спробуйте ще раз.") from exc


@app.get("/api/market/candles/{symbol}")
async def candles(symbol: str, interval: str = Query("1m"), limit: int = Query(100, ge=10, le=500)):
    try:
        data = await service.client.get_candles(symbol.upper(), interval, limit)
        return {
            "symbol": symbol.upper(),
            "interval": interval,
            "candles": data,
            "source": "Binance Spot public REST API",
        }
    except UnsupportedSymbolError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except BinanceRateLimitError as exc:
        raise HTTPException(
            status_code=503,
            detail=str(exc),
            headers={"Retry-After": str(exc.retry_after_seconds)},
        ) from exc
    except (httpx.HTTPError, BinanceAPIError, KeyError, ValueError) as exc:
        raise HTTPException(status_code=503, detail="Не вдалося отримати перевірені свічки Binance.") from exc
