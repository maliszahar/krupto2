"""Read-only public Binance Spot market-data client."""
from __future__ import annotations

import asyncio
import time
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx

BASE_URL = "https://api.binance.com"
SYMBOLS = ("BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT")


def dec(value: Any) -> str:
    try:
        return format(Decimal(str(value)), "f")
    except (InvalidOperation, ValueError, TypeError):
        return "0"


class BinancePublicClient:
    """Public endpoints only; this class has no private/trading methods."""

    def __init__(self, client: httpx.AsyncClient | None = None) -> None:
        self._client = client or httpx.AsyncClient(
            base_url=BASE_URL, timeout=httpx.Timeout(6.0),
            headers={"User-Agent": "CryptoAIScalperPro/0.1 (public market data)"},
        )
        self._owns_client = client is None

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def get_ticker(self, symbol: str) -> dict[str, Any]:
        if symbol not in SYMBOLS:
            raise ValueError("На цьому етапі доступні лише BTC, ETH, SOL, BNB та XRP.")
        ticker, book = await asyncio.gather(
            self._client.get("/api/v3/ticker/24hr", params={"symbol": symbol}),
            self._client.get("/api/v3/ticker/bookTicker", params={"symbol": symbol}),
        )
        ticker.raise_for_status()
        book.raise_for_status()
        t, b = ticker.json(), book.json()
        if t.get("symbol") != symbol or b.get("symbol") != symbol:
            raise ValueError("Джерело повернуло дані для іншого торгового символу.")
        bid, ask = Decimal(b["bidPrice"]), Decimal(b["askPrice"])
        last_price = Decimal(t["lastPrice"])
        if not all(value.is_finite() and value > 0 for value in (bid, ask, last_price)):
            raise ValueError("Джерело повернуло некоректне значення ціни.")
        if ask < bid:
            raise ValueError("Bid перевищив Ask — отриманий знімок ринку відхилено.")
        mid = (bid + ask) / 2
        spread = ask - bid
        server_ms = int(t.get("closeTime") or int(time.time() * 1000))
        return {
            "symbol": symbol,
            "price": dec(t["lastPrice"]),
            "bid": dec(bid), "ask": dec(ask), "spread": dec(spread),
            "spread_bps": dec(spread / mid * Decimal(10000)) if mid else "0",
            "change_24h_pct": dec(t["priceChangePercent"]),
            "volume_24h": dec(t["volume"]),
            "quote_volume_24h": dec(t["quoteVolume"]),
            "high_24h": dec(t["highPrice"]), "low_24h": dec(t["lowPrice"]),
            "market_event_time": datetime.fromtimestamp(server_ms / 1000, tz=timezone.utc).isoformat(),
            "received_at": datetime.now(timezone.utc).isoformat(),
            "source": "Binance Spot public REST API",
        }

    async def get_candles(self, symbol: str, interval: str = "1m", limit: int = 100) -> list[dict[str, Any]]:
        if symbol not in SYMBOLS:
            raise ValueError("Невідома монета.")
        if interval not in {"1m", "3m", "5m", "15m", "30m", "1h", "2h", "4h", "1d"}:
            raise ValueError("Цей таймфрейм ще не підтримується.")
        response = await self._client.get("/api/v3/klines", params={"symbol": symbol, "interval": interval, "limit": min(max(limit, 10), 500)})
        response.raise_for_status()
        rows = response.json()
        return [{
            "time": int(row[0] // 1000), "open": dec(row[1]), "high": dec(row[2]),
            "low": dec(row[3]), "close": dec(row[4]), "volume": dec(row[5]),
            "closed": int(row[6]) <= int(time.time() * 1000),
        } for row in rows]


class MarketService:
    def __init__(self, client: BinancePublicClient | None = None) -> None:
        self.client = client or BinancePublicClient()
        self._cache: dict[str, tuple[float, dict[str, Any]]] = {}
        self._last_success: float | None = None
        self._last_error: str | None = None

    async def ticker(self, symbol: str) -> dict[str, Any]:
        try:
            value = await self.client.get_ticker(symbol)
            self._cache[symbol] = (time.monotonic(), value)
            self._last_success, self._last_error = time.monotonic(), None
            return {**value, "status": "LIVE", "age_seconds": 0}
        except (httpx.HTTPError, ValueError, KeyError, InvalidOperation) as exc:
            self._last_error = str(exc)
            cached = self._cache.get(symbol)
            if cached:
                age = max(0, time.monotonic() - cached[0])
                return {**cached[1], "status": "STALE", "age_seconds": round(age, 1), "warning": "З'єднання втрачено. Показано останні отримані дані — не використовуйте їх як актуальні."}
            raise

    def status(self) -> dict[str, Any]:
        age = None if self._last_success is None else round(time.monotonic() - self._last_success, 1)
        return {"connection": "CONNECTED" if age is not None and age < 30 and not self._last_error else "DISCONNECTED",
                "last_success_age_seconds": age, "error": self._last_error,
                "source": "Binance Spot public REST API", "real_trading": False}
