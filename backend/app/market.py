"""Validated, read-only Binance Spot public market-data client."""
from __future__ import annotations

import asyncio
import math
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
MAX_TIMESTAMP_MS = 8_640_000_000_000_000
INTERVAL_MILLISECONDS = {
    "1m": 60_000,
    "3m": 180_000,
    "5m": 300_000,
    "15m": 900_000,
    "30m": 1_800_000,
    "1h": 3_600_000,
    "2h": 7_200_000,
    "4h": 14_400_000,
    "1d": 86_400_000,
}
DEFAULT_RETRY_AFTER_SECONDS = 60
MAX_RETRY_AFTER_SECONDS = 259_200
CANDLE_SNAPSHOT_CLOCK_TOLERANCE_MS = 250


class BinanceAPIError(RuntimeError):
    """A Binance response was malformed or failed its data-quality checks."""


class BinanceRateLimitError(BinanceAPIError):
    """Binance requested a shared cooldown; retry only after its deadline."""

    def __init__(self, retry_after_seconds: int, status_code: int) -> None:
        self.retry_after_seconds = retry_after_seconds
        self.status_code = status_code
        super().__init__(f"Binance тимчасово обмежив запити. Повторіть спробу через {retry_after_seconds} с.")


class InstrumentNotTradingError(BinanceAPIError):
    """The requested Binance instrument is not currently in TRADING status."""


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
    if isinstance(value, bool):
        raise BinanceAPIError(f"Binance повернув некоректне поле часу {field}.")
    if isinstance(value, str):
        if len(value) > 16 or not re.fullmatch(r"[0-9]+", value):
            raise BinanceAPIError(f"Binance повернув некоректне поле часу {field}.")
        result = int(value)
    elif isinstance(value, int):
        result = value
    else:
        raise BinanceAPIError(f"Binance повернув некоректне поле часу {field}.")
    if result <= 0 or result > MAX_TIMESTAMP_MS:
        raise BinanceAPIError(f"Binance повернув поле часу {field} поза допустимим діапазоном.")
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
        self._rate_limit_until = 0.0
        self._rate_limit_status_code = 429

    @property
    def _retry_after_remaining_seconds(self) -> int:
        return max(0, math.ceil(self._rate_limit_until - time.monotonic()))

    @staticmethod
    def _retry_after_seconds(response: httpx.Response) -> int:
        raw = response.headers.get("Retry-After", "")
        try:
            seconds = float(raw)
        except (TypeError, ValueError):
            seconds = float(DEFAULT_RETRY_AFTER_SECONDS)
        if not math.isfinite(seconds):
            seconds = float(DEFAULT_RETRY_AFTER_SECONDS)
        return min(MAX_RETRY_AFTER_SECONDS, max(1, math.ceil(seconds)))

    async def _get(self, path: str, *, params: dict[str, Any] | None = None) -> httpx.Response:
        remaining = self._retry_after_remaining_seconds
        if remaining:
            raise BinanceRateLimitError(remaining, self._rate_limit_status_code)
        response = await self._client.get(path, params=params)
        status_code = getattr(response, "status_code", 200)
        if status_code in (418, 429):
            retry_after = self._retry_after_seconds(response)
            self._rate_limit_status_code = status_code
            self._rate_limit_until = max(self._rate_limit_until, time.monotonic() + retry_after)
            raise BinanceRateLimitError(self._retry_after_remaining_seconds or retry_after, status_code)
        if status_code == 400 and path.endswith("/api/v3/ticker/bookTicker"):
            try:
                payload = response.json()
            except (ValueError, TypeError):
                payload = None
            if isinstance(payload, dict) and payload.get("code") == -1220:
                symbol = (params or {}).get("symbol", "")
                raise InstrumentNotTradingError(
                    f"Торгівля парою {symbol} на Binance зараз не має статусу TRADING."
                )
        response.raise_for_status()
        return response

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def get_ticker(self, symbol: str) -> dict[str, Any]:
        if symbol not in SYMBOLS:
            raise UnsupportedSymbolError("На цьому етапі доступні лише BTC, ETH, SOL, BNB та XRP.")
        ticker_response, book_response = await asyncio.gather(
            self._get("/api/v3/ticker/24hr", params={"symbol": symbol}),
            self._get("/api/v3/ticker/bookTicker", params={"symbol": symbol, "symbolStatus": "TRADING"}),
        )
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
        if last < low or last > high:
            raise BinanceAPIError("Binance повернув lastPrice поза межами 24h low/high.")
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
        interval_ms = INTERVAL_MILLISECONDS.get(interval)
        if interval_ms is None:
            raise UnsupportedSymbolError("Цей таймфрейм ще не підтримується.")

        # Read exchange time first. A candle may open between the /time and
        # /klines responses, so allow the measured monotonic request window when
        # validating future timestamps. `closed` still uses server_time_ms only.
        time_request_started = time.monotonic()
        time_response = await self._get("/api/v3/time")
        server_time_ms = _timestamp_ms(_object_payload(time_response, "server time").get("serverTime"), "serverTime")
        candles_response = await self._get(
            "/api/v3/klines",
            params={"symbol": symbol, "interval": interval, "limit": min(max(limit, 10), 500)},
        )
        elapsed_ms = max(0, int((time.monotonic() - time_request_started) * 1000))
        latest_possible_open_time_ms = server_time_ms + elapsed_ms + CANDLE_SNAPSHOT_CLOCK_TOLERANCE_MS
        try:
            rows = candles_response.json()
        except (ValueError, TypeError) as exc:
            raise BinanceAPIError("Binance повернув пошкоджений набір свічок.") from exc
        if not isinstance(rows, list):
            raise BinanceAPIError("Binance повернув некоректний набір свічок.")

        result: list[dict[str, Any]] = []
        previous_open_time_ms: int | None = None
        for index, row in enumerate(rows):
            if not isinstance(row, list) or len(row) < 7:
                raise BinanceAPIError(f"Binance повернув неповний запис свічки #{index}.")
            open_time_ms = _timestamp_ms(row[0], f"candles[{index}].open_time")
            close_time_ms = _timestamp_ms(row[6], f"candles[{index}].close_time")
            if open_time_ms > latest_possible_open_time_ms:
                raise BinanceAPIError(f"Binance повернув свічку #{index} за межами можливого часу знімка.")
            if open_time_ms % interval_ms != 0:
                raise BinanceAPIError(f"Binance повернув свічку #{index} поза часовою сіткою інтервалу.")
            if close_time_ms <= open_time_ms or close_time_ms - open_time_ms + 1 != interval_ms:
                raise BinanceAPIError(f"Binance повернув некоректну тривалість свічки #{index}.")
            if previous_open_time_ms is not None:
                difference = open_time_ms - previous_open_time_ms
                if difference <= 0:
                    raise BinanceAPIError("Binance повернув дублікати або немонотонний порядок свічок.")
                if difference != interval_ms:
                    raise BinanceAPIError("Binance повернув пропуск у послідовності свічок.")
            previous_open_time_ms = open_time_ms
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
        self._last_cycle_received_symbols: set[str] = set()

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
                cache_status = "CACHED" if age <= self.stale_after_seconds else "STALE"
                return {
                    **cached[1],
                    "status": cache_status,
                    "local_receive_age_seconds": round(age, 1),
                    "warning": (
                        "Показано останню отриману відповідь із локального кешу. Вона не оновилася в останній спробі; перевірте вік даних перед використанням."
                        + (f" {exc}" if isinstance(exc, InstrumentNotTradingError) else "")
                    ),
                }
            if isinstance(exc, (BinanceRateLimitError, InstrumentNotTradingError)):
                raise
            raise BinanceAPIError("Не вдалося отримати перевірене числове значення з Binance.") from exc

    async def snapshot(self) -> dict[str, Any]:
        results = await asyncio.gather(*(self.ticker(symbol) for symbol in SYMBOLS), return_exceptions=True)
        quotes: list[dict[str, Any]] = []
        for symbol, result in zip(SYMBOLS, results, strict=True):
            if isinstance(result, BaseException):
                detail = str(result) if isinstance(result, BinanceAPIError) else "Дані для цієї монети зараз недоступні."
                quotes.append({"symbol": symbol, "status": "UNAVAILABLE", "error": detail})
            else:
                quotes.append(result)
        received_symbols = {quote["symbol"] for quote in quotes if quote["status"] == "TIME_UNVERIFIED"}
        received_count = len(received_symbols)
        cached_count = sum(quote["status"] == "CACHED" for quote in quotes)
        stale_count = sum(quote["status"] == "STALE" for quote in quotes)
        all_quality_gates_passed = received_count == len(SYMBOLS)
        self._last_cycle_success = all_quality_gates_passed
        self._last_cycle_received = received_count
        self._last_cycle_received_symbols = received_symbols
        retry_after = getattr(self.client, "_retry_after_remaining_seconds", 0)
        return {
            "quotes": quotes,
            "status": self._aggregate_status(received_count),
            "symbols_total": len(SYMBOLS),
            "quotes_received": received_count,
            "quotes_cached": cached_count,
            "quotes_stale": stale_count,
            "last_cycle_success": all_quality_gates_passed,
            "retry_after_seconds": retry_after or None,
            "event_time_verified": False,
        }

    def _aggregate_status(self, received: int) -> str:
        if received == len(SYMBOLS):
            return "CONNECTED"
        if received > 0:
            return "DEGRADED"
        return "DISCONNECTED"

    def status(self) -> dict[str, Any]:
        now = time.monotonic()
        cycle_received_symbols = {
            symbol for symbol in self._last_cycle_received_symbols
            if symbol in self._cache and now - self._cache[symbol][0] <= self.stale_after_seconds
        }
        cycle_received = len(cycle_received_symbols)
        recent_cached = 0
        stale_cache = 0
        cache_recent_by_threshold = 0
        for symbol, (received_at, _) in self._cache.items():
            age = max(0.0, now - received_at)
            if age <= self.stale_after_seconds:
                cache_recent_by_threshold += 1
            else:
                stale_cache += 1
            if age <= self.stale_after_seconds and symbol not in cycle_received_symbols:
                recent_cached += 1
        state = self._aggregate_status(cycle_received)
        retry_after = getattr(self.client, "_retry_after_remaining_seconds", 0)
        return {
            "connection": state,
            "quotes_total": len(SYMBOLS),
            "quotes_received": cycle_received,
            "quotes_cached": recent_cached,
            "quotes_stale": stale_cache,
            "cache_recent_by_threshold": cache_recent_by_threshold,
            "last_cycle_success": self._last_cycle_success,
            "last_cycle_received": self._last_cycle_received,
            "event_time_verified": False,
            "poll_interval_seconds": self.poll_interval_seconds,
            "stale_after_seconds": self.stale_after_seconds,
            "retry_after_seconds": retry_after or None,
            "source": "Binance Spot public REST API",
            "real_trading": False,
        }
