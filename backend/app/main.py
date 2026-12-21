from __future__ import annotations

import os
from contextlib import asynccontextmanager
from typing import AsyncIterator

import httpx
from fastapi import FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware

from .market import MarketService, SYMBOLS

service = MarketService()
ALLOWED_ORIGINS = {"http://localhost:5173", "http://127.0.0.1:5173", "file://"}

@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    yield
    await service.client.close()

app = FastAPI(title="Crypto AI Scalper Pro API", version="0.1.0", lifespan=lifespan, docs_url=None, redoc_url=None)
app.add_middleware(CORSMiddleware, allow_origins=list(ALLOWED_ORIGINS), allow_methods=["GET"], allow_headers=["x-session-token", "content-type"])

@app.middleware("http")
async def local_session_guard(request: Request, call_next):
    if request.url.path.startswith("/api/") and request.url.path != "/api/health":
        expected = os.getenv("SESSION_TOKEN", "")
        supplied = request.headers.get("x-session-token", "")
        if not expected or supplied != expected:
            return __import__("starlette.responses", fromlist=["JSONResponse"]).JSONResponse({"detail": "Локальна сесія не авторизована."}, status_code=401)
        origin = request.headers.get("origin")
        if origin and origin not in ALLOWED_ORIGINS:
            return __import__("starlette.responses", fromlist=["JSONResponse"]).JSONResponse({"detail": "Запит з неперевіреного джерела заблоковано."}, status_code=403)
    return await call_next(request)

@app.get("/api/health")
async def health():
    return {"status": "ok", "app": "Crypto AI Scalper Pro", "version": "0.1.0", "trading_mode": "PAPER_ONLY"}

@app.get("/api/system/status")
async def system_status():
    try:
        import psutil
        memory = psutil.virtual_memory()
        cpu = psutil.cpu_percent(interval=None)
        disk = psutil.disk_usage(os.getcwd())
        return {"cpu_percent": cpu, "ram_used_gb": round(memory.used / 1024**3, 2), "ram_total_gb": round(memory.total / 1024**3, 2),
                "disk_free_gb": round(disk.free / 1024**3, 2), "gpu": "Не перевірено в цьому середовищі"}
    except Exception:
        return {"cpu_percent": None, "ram_used_gb": None, "ram_total_gb": None, "disk_free_gb": None, "gpu": "Не перевірено"}

@app.get("/api/market/symbols")
async def symbols():
    return {"symbols": list(SYMBOLS), "market": "SPOT", "quote_asset": "USDT", "source": "Binance Spot public REST API"}

@app.get("/api/market/status")
async def market_status():
    return service.status()

@app.get("/api/market/prices/{symbol}")
async def price(symbol: str):
    symbol = symbol.upper()
    try:
        return await service.ticker(symbol)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (httpx.HTTPError, KeyError) as exc:
        raise HTTPException(status_code=503, detail="Не вдалося отримати актуальні дані Binance. Перевірте інтернет і спробуйте ще раз.") from exc

@app.get("/api/market/candles/{symbol}")
async def candles(symbol: str, interval: str = Query("1m"), limit: int = Query(100, ge=10, le=500)):
    try:
        data = await service.client.get_candles(symbol.upper(), interval, limit)
        return {"symbol": symbol.upper(), "interval": interval, "candles": data, "source": "Binance Spot public REST API"}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=503, detail="Не вдалося отримати свічки Binance. Дані не підмінено демонстраційними значеннями.") from exc
