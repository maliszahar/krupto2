"""Validated, read-only Binance Spot public market-data client."""
from __future__ import annotations

import asyncio
import re
import time
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx

BASE_URL = "https://api.binance.com"
SYMBOLS = ("BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT")
POLL_INTERVAL_SECONDS = 5
STALE_AFTER_SECONDS = 15


class BinanceAPIError(RuntimeError):
    """A Binance response was malformed or failed its data-quality checks."""


class UnsupportedSymbolError(ValueError):
    """The requested symbol or interval is outside the supported read-only scope."""


def decimal_value(value: Any, field: str, *, positive: bool = False, non_negative: bool = False) -> Decimal:
    """Parse an exchange number strictly; never turn malformed input into zero."""
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise BinanceAPIError(f"Binance повернув некоректне поле {field}.") from exc
    if not result.is_finite():
        raise BinanceAPIError(f"Binance повернув нескінченне або невизначене поле {field}.")
    if abs(result.as_tuple().exponent) > 100 or result != 0 and not -100 <= result.adjusted() <= 100:
        raise BinanceAPIError(f"Binance повернув поле {field} поза допустимим числовим діапазоном.")
    if positive and result <= 0:
        raise BinanceAPIError(f"Binance повернув недодатне поле {field}.")
    if non_negative and result < 0:
        raise BinanceAPIError(f"Binance повернув від'ємне поле {field}.")
    return result


def decimal_text(value: Decimal) -> str:
    if not value.is_finite():
        raise BinanceAPIError("Неможливо серіалізувати некоректне числове значення Binance.")
    return format(value, "f")


def _timestamp_ms(value: Any, field: str) -> int:
    if isinstance(value, bool) or not (isinstance(value, int) or isinstance(value, str) and re.fullmatch(r"[0-9]+", value)):
        raise BinanceAPIError(f"Binance повернув некоректне поле часу {field}.")
    result = int(value)
    if result <= 0:
        raise BinanceAPIError(f"Binance повернув недодатне поле часу {field}.")
    return result


def _object_payload(response: httpx.Response, endpoint: str) -> dict[str, Any]:
    try:
        payload = response.json()
    except (ValueError, TypeError) as exc:
        raise BinanceAPIError(f"Binance повернув пошкоджену відповідь {endpoint}.") from exc
    if not isinstance(payload, dict):
        raise BinanceAPIError(f"Binance повернув відповідь неправильного типу {endpoint}.")
    return payload


class BinancePublicClient:
    """Public endpoints only; this class intentionally has no private/trading methods."""

    def __init__(self, client: httpx.AsyncClient | None = None) -> None:
        self._client = client or httpx.AsyncClient(
            base_url=BASE_URL,
            timeout=httpx.Timeout(6.0),
            headers={"User-Agent": "CryptoAIScalperPro/0.1 (public market data)"},
        )
        self._owns_client = client is None

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def get_ticker(self, symbol: str) -> dict[str, Any]:
        if symbol not in SYMBOLS:
            raise UnsupportedSymbolError("На цьому етапі доступні лише BTC, ETH, SOL, BNB та XRP.")
        ticker_response, book_response = await asyncio.gather(
            self._client.get("/api/v3/ticker/24hr", params={"symbol": symbol}),
            self._client.get("/api/v3/ticker/bookTicker", params={"symbol": symbol}),
        )
        ticker_response.raise_for_status()
        book_response.raise_for_status()
        ticker = _object_payload(ticker_response, "24hr ticker")
        book = _object_payload(book_response, "book ticker")
        if ticker.get("symbol") != symbol or book.get("symbol") != symbol:
            raise BinanceAPIError("Binance повернув дані для іншої торгової пари.")

        last = decimal_value(ticker.get("lastPrice"), "lastPrice", positive=True)
        change = decimal_value(ticker.get("priceChangePercent"), "priceChangePercent")
        base_volume = decimal_value(ticker.get("volume"), "volume", non_negative=True)
        quote_volume = decimal_value(ticker.get("quoteVolume"), "quoteVolume", non_negative=True)
        high = decimal_value(ticker.get("highPrice"), "highPrice", positive=True)
        low = decimal_value(ticker.get("lowPrice"), "lowPrice", positive=True)
        bid = decimal_value(book.get("bidPrice"), "bidPrice", positive=True)
        ask = decimal_value(book.get("askPrice"), "askPrice", positive=True)
        if high < low:
            raise BinanceAPIError("Binance повернув некоректний діапазон high/low.")
        if ask < bid:
            raise BinanceAPIError("Bid перевищив Ask — отриманий знімок ринку відхилено.")

        midpoint = (bid + ask) / Decimal(2)
        spread = ask - bid
        # These REST payloads do not include a trustworthy event timestamp. closeTime
        # is not treated as the event time for either response.
        received = datetime.now(timezone.utc).isoformat()
        return {
            "symbol": symbol,
            "price": decimal_text(last),
            "bid": decimal_text(bid),
            "ask": decimal_text(ask),
            "spread": decimal_text(spread),
            "spread_bps": decimal_text(spread / midpoint * Decimal(10000)),
            "change_24h_pct": decimal_text(change),
            "volume_24h": decimal_text(base_volume),
            "quote_volume_24h": decimal_text(quote_volume),
            "high_24h": decimal_text(high),
            "low_24h": decimal_text(low),
            "event_time_ms": None,
            "local_receive_time": received,
            "source": "Binance Spot public REST API (24hr ticker + book ticker)",
        }

    async def get_candles(self, symbol: str, interval: str = "1m", limit: int = 100) -> list[dict[str, Any]]:
        if symbol not in SYMBOLS:
            raise UnsupportedSymbolError("Невідома монета.")
        if interval not in {"1m", "3m", "5m", "15m", "30m", "1h", "2h", "4h", "1d"}:
            raise UnsupportedSymbolError("Цей таймфрейм ще не підтримується.")
        candles_response, time_response = await asyncio.gather(
            self._client.get("/api/v3/klines", params={"symbol": symbol, "interval": interval, "limit": min(max(limit, 10), 500)}),
            self._client.get("/api/v3/time"),
        )
        candles_response.raise_for_status()
        time_response.raise_for_status()
        try:
            rows = candles_response.json()
        except (ValueError, TypeError) as exc:
            raise BinanceAPIError("Binance повернув пошкоджений набір свічок.") from exc
        server_time_ms = _timestamp_ms(_object_payload(time_response, "server time").get("serverTime"), "serverTime")
        if not isinstance(rows, list):
            raise BinanceAPIError("Binance повернув некоректний набір свічок.")

        result: list[dict[str, Any]] = []
        for index, row in enumerate(rows):
            if not isinstance(row, list) or len(row) < 7:
                raise BinanceAPIError(f"Binance повернув неповний запис свічки #{index}.")
            open_time_ms = _timestamp_ms(row[0], f"candles[{index}].open_time")
            close_time_ms = _timestamp_ms(row[6], f"candles[{index}].close_time")
            if close_time_ms < open_time_ms:
                raise BinanceAPIError(f"Binance повернув некоректний діапазон часу свічки #{index}.")
            open_price = decimal_value(row[1], f"candles[{index}].open", positive=True)
            high = decimal_value(row[2], f"candles[{index}].high", positive=True)
            low = decimal_value(row[3], f"candles[{index}].low", positive=True)
            close = decimal_value(row[4], f"candles[{index}].close", positive=True)
            volume = decimal_value(row[5], f"candles[{index}].volume", non_negative=True)
            if low > min(open_price, close) or high < max(open_price, close) or high < low:
                raise BinanceAPIError(f"Binance повернув порушені OHLC межі свічки #{index}.")
            result.append({
                "time": open_time_ms // 1000,
                "event_time_ms": open_time_ms,
                "open": decimal_text(open_price),
                "high": decimal_text(high),
                "low": decimal_text(low),
                "close": decimal_text(close),
                "volume": decimal_text(volume),
                "closed": close_time_ms < server_time_ms,
            })
        return result


class MarketService:
    def __init__(
        self,
        client: BinancePublicClient | None = None,
        *,
        poll_interval_seconds: int = POLL_INTERVAL_SECONDS,
        stale_after_seconds: int = STALE_AFTER_SECONDS,
    ) -> None:
        if poll_interval_seconds <= 0 or stale_after_seconds <= 0:
            raise ValueError("Інтервали опитування й застарівання мають бути додатними.")
        self.client = client or BinancePublicClient()
        self.poll_interval_seconds = poll_interval_seconds
        self.stale_after_seconds = stale_after_seconds
        self._cache: dict[str, tuple[float, dict[str, Any]]] = {}
        self._errors: dict[str, str] = {}
        self._last_cycle_success = False
        self._last_cycle_received = 0

    async def ticker(self, symbol: str) -> dict[str, Any]:
        try:
            value = await self.client.get_ticker(symbol)
            received_monotonic = time.monotonic()
            self._cache[symbol] = (received_monotonic, value)
            self._errors.pop(symbol, None)
            return {**value, "status": "TIME_UNVERIFIED", "local_receive_age_seconds": 0.0,
                    "freshness_note": "Час ринкової події Binance для цих REST відповідей не надається."}
        except UnsupportedSymbolError:
            raise
        except (httpx.HTTPError, BinanceAPIError, ValueError, KeyError, TypeError) as exc:
            self._errors[symbol] = str(exc)
            cached = self._cache.get(symbol)
            if cached:
                age = max(0.0, time.monotonic() - cached[0])
                return {
                    **cached[1],
                    "status": "STALE",
                    "local_receive_age_seconds": round(age, 1),
                    "warning": "Показано останні отримані дані. Час події невідомий, а відповідь не оновилася — не сприймайте ціну як актуальну.",
                }
            raise BinanceAPIError("Не вдалося отримати перевірене числове значення з Binance.") from exc

    async def snapshot(self) -> dict[str, Any]:
        results = await asyncio.gather(*(self.ticker(symbol) for symbol in SYMBOLS), return_exceptions=True)
        quotes: list[dict[str, Any]] = []
        for symbol, result in zip(SYMBOLS, results, strict=True):
            if isinstance(result, BaseException):
                quotes.append({"symbol": symbol, "status": "UNAVAILABLE", "error": "Дані для цієї монети зараз недоступні."})
            else:
                quotes.append(result)
        received_count = sum(quote["status"] == "TIME_UNVERIFIED" for quote in quotes)
        cached_count = sum(quote["status"] == "STALE" for quote in quotes)
        all_quality_gates_passed = received_count == len(SYMBOLS)
        self._last_cycle_success = all_quality_gates_passed
        self._last_cycle_received = received_count
        return {
            "quotes": quotes,
            "status": self._aggregate_status(received_count, cached_count),
            "symbols_total": len(SYMBOLS),
            "quotes_received": received_count,
            "quotes_stale": cached_count,
            "last_cycle_success": all_quality_gates_passed,
            "event_time_verified": False,
        }

    def _aggregate_status(self, received: int, stale: int) -> str:
        if received == len(SYMBOLS):
            return "CONNECTED"
        if received > 0 or stale > 0:
            return "DEGRADED"
        return "DISCONNECTED"

    def status(self) -> dict[str, Any]:
        now = time.monotonic()
        recent = sum(now - received_at <= self.stale_after_seconds for received_at, _ in self._cache.values())
        stale = len(self._cache) - recent
        state = self._aggregate_status(recent, stale)
        return {
            "connection": state,
            "quotes_total": len(SYMBOLS),
            "quotes_received": recent,
            "quotes_stale": stale,
            "last_cycle_success": self._last_cycle_success,
            "last_cycle_received": self._last_cycle_received,
            "event_time_verified": False,
            "poll_interval_seconds": self.poll_interval_seconds,
            "stale_after_seconds": self.stale_after_seconds,
            "source": "Binance Spot public REST API",
            "real_trading": False,
        }
