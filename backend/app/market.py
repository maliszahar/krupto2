"""Validated, read-only Binance Spot public market-data client."""
from __future__ import annotations

import asyncio
import bisect
import math
import re
import time
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx

from .diag_log import log_slow_http, record

BASE_URL = "https://api.binance.com"
# Featured five keep the dashboard polling snapshot small; any other
# USDT pair (Stage 07 universe) is reachable per-symbol on demand.
SYMBOLS = ("BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT")
# 0.2.67 (за проханням користувача): пара прибрана з універсу застосунку —
# у неї немає спот-історії/Parquet, тож датасет і самоперевірка вічно
# попереджали про неї дарма. Список порожній за замовчуванням не буде:
# сюди додаються лише пари, які користувач явно попросив прибрати.
EXCLUDED_UNIVERSE_SYMBOLS = frozenset({"SNDKBUSDT"})
_USDT_PAIR_PATTERN = re.compile(r"^[A-Z0-9]{2,20}USDT$")


def is_usdt_pair(symbol: object) -> bool:
    """Format gate for user-supplied symbols: a spot USDT pair like BTCUSDT.

    Existence/status is proven by Binance itself at fetch time (exchangeInfo
    universe for discovery, per-symbol endpoints for data); this check only
    rejects malformed input honestly before any network call.
    """
    return isinstance(symbol, str) and bool(_USDT_PAIR_PATTERN.fullmatch(symbol)) and symbol != "USDTUSDT"


def validate_usdt_symbol(symbol: str) -> str:
    if not is_usdt_pair(symbol):
        raise UnsupportedSymbolError(
            "Непідтримуваний символ: потрібна USDT-пара у форматі BTCUSDT."
        )
    return symbol
POLL_INTERVAL_SECONDS = 5
STALE_AFTER_SECONDS = 15
# Лише для ВІДОБРАЖЕННЯ ціни вибраної монети: тонкі пари (напр. PEPE) можуть
# не торгуватися секундами, і жорсткий 15-с поріг робив їхню ціну вічно
# недоступною попри свіжі свічки. Виконання угод і захисні продажі цей
# грейс НЕ використовують (там статус TIME_UNVERIFIED обов'язковий).
DISPLAY_MAX_CLOSE_AGE_SECONDS = 600.0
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
# 0.2.44: було 6.5 с — під фонового тренування (автозапуск 0.2.42) на
# завантаженому хості події event loop запізнювалися, і ціна оновлення
# графіка сипала 503-тайм-аутами. 10 с — усе ще менше за поллінг 15 с і за
# інтерактивний ліміт оболонки 30 с; сетингово це бюджет двох запитів на
# кшталт час+свічки, а не очікування тренування.
CANDLE_OPERATION_BUDGET_SECONDS = 10.0
# 0.2.46: кеш серверного часу — 30 с замість 1 с. Значення екстраполюється
# монотонним годинником (як і раніше), тож дрейф за 30 с нехтуваний, а
# кожен поллінг свічок/цін більше не платить зайвий RTT на /api/v3/time
# у критичному шляху бюджету. На завантаженому хості саме цей RTT разом
# із часом подій loop з'їдав бюджет свічок (скарги користувача на 0.2.45).
SERVER_TIME_CACHE_TTL_SECONDS = 30.0
# Stage 09 scanner (0.1.92): зміна ціни лише між ЗАКРИТИМИ свічками.
# period -> інтервал klines, скільки барів назад порівнюємо, скільки рядів
# тягнути (закриті + одна формувана) і скільки секунд тримати кеш.
SCANNER_PERIODS: dict[str, dict[str, Any]] = {
    "1h": {"interval": "1m", "bars_back": 60, "limit": 62, "cache_seconds": 60},
    "7d": {"interval": "1d", "bars_back": 7, "limit": 9, "cache_seconds": 300},
    "30d": {"interval": "1d", "bars_back": 30, "limit": 32, "cache_seconds": 300},
}
SCANNER_CONCURRENCY = 10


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


class StaleMarketDataError(BinanceAPIError):
    """An exchange response refers to market activity older than the freshness threshold."""


class CandleOperationTimeoutError(BinanceAPIError):
    """The bounded time budget for a multi-request candle snapshot expired."""


class CandleDataQualityError(BinanceAPIError):
    """A candle response is empty, incomplete, or older than its interval permits."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        expected_count: int,
        received_count: int,
        latest_age_seconds: float | None,
    ) -> None:
        self.code = code
        self.expected_count = expected_count
        self.received_count = received_count
        self.latest_age_seconds = latest_age_seconds
        super().__init__(message)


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


OPPORTUNITY_WEIGHTS = {"momentum": 0.5, "consistency": 0.2, "volume": 0.3}
OPPORTUNITY_SCORE_NOTE = (
    "Оцінка можливості (SCAN-002) — прозорий ранг для перегляду монет "
    "(momentum/сталість руху/обсяг), окремий від імовірності моделей та "
    "від risk-гейтів: сигналом до угоди вона не є і цикл нею не торгує.")


def _clamp01(value: float) -> float:
    return min(1.0, max(0.0, value))


def opportunity_components(change_pct: float | None, closes: list[float],
                           *, bars_back: int,
                           volume_percentile: float | None = None) -> dict:
    """SCAN-002 (0.3.0): компоненти оцінки можливості 0..100 для сканера.

    Чиста функція від уже зібраних закритих свічок і персентиля обсягу:
    momentum — лінійна шкала зміни за період (-10%→0, +10%→1);
    consistency — частка зростаючих барів у вікні періоду (один різкий
    бар не дає повної оцінки); volume — персентиль quote_volume_24h
    по універсу. Загальна оцінка — зважене середнє ДОСТУПНИХ компонент
    (ваги OPPORTUNITY_WEIGHTS), недоступні чесно None, а не вигадані.
    """
    momentum = _clamp01((change_pct + 10.0) / 20.0) if change_pct is not None else None
    window = closes[-(bars_back + 1):] if bars_back and bars_back > 0 else closes[-2:]
    returns = [cur / prev - 1.0 for prev, cur in zip(window, window[1:])
               if prev > 0 and cur > 0 and math.isfinite(prev) and math.isfinite(cur)]
    consistency = (sum(1 for r in returns if r > 0) / len(returns)) if returns else None
    volume = _clamp01(volume_percentile) if volume_percentile is not None else None
    raw = {"momentum": momentum, "consistency": consistency, "volume": volume}
    weighted = 0.0
    weight_sum = 0.0
    for name, value in raw.items():
        if value is not None:
            weighted += value * OPPORTUNITY_WEIGHTS[name]
            weight_sum += OPPORTUNITY_WEIGHTS[name]
    score = round(100.0 * weighted / weight_sum, 1) if weight_sum > 0 else None
    return {
        "score": score,
        "momentum": round(momentum, 4) if momentum is not None else None,
        "consistency": round(consistency, 4) if consistency is not None else None,
        "volume": round(volume, 4) if volume is not None else None,
        "weights": dict(OPPORTUNITY_WEIGHTS),
    }


def period_change_pct(closed_closes: list[float], bars_back: int) -> float | None:
    """Зміна у % між останньою закритою свічкою та закритою на bars_back раніше.

    Повертає None, коли чесне порівняння неможливе: замало закритих барів,
    недодатні/нескінченні ціни. Формована свічка сюди не потрапляє — її
    відрізає той, хто зібрав closed_closes за часом закриття.
    """
    if bars_back <= 0 or len(closed_closes) <= bars_back:
        return None
    base = closed_closes[-1 - bars_back]
    last = closed_closes[-1]
    if not (math.isfinite(base) and math.isfinite(last)) or base <= 0 or last <= 0:
        return None
    return round((last / base - 1.0) * 100.0, 4)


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
        self._server_time_cache: tuple[int, float] | None = None
        self._server_time_lock = asyncio.Lock()
        # LATENCY-001 (0.2.14): LOCAL request-duration measurements per
        # endpoint label. Honest scope: this is how long OUR call took
        # (network + TLS + server time + parsing of the response object
        # by httpx) — it is NOT an RTT/network-latency estimate and is
        # never presented as one.
        self._fetch_timings: dict[str, dict[str, float]] = {}

    @staticmethod
    def _fetch_label(path: str) -> str:
        if "bookTicker" in path:
            return "ticker"
        if "klines" in path:
            return "klines"
        if "exchangeInfo" in path:
            return "universe"
        if "ticker/24hr" in path:
            return "ticker24h"
        if path.rstrip("/").endswith("/time"):
            return "server_time"
        return path.rstrip("/").rsplit("/", 1)[-1] or "other"

    def _record_fetch(self, label: str, elapsed_seconds: float) -> None:
        entry = self._fetch_timings.setdefault(
            label, {"last_ms": 0.0, "total_ms": 0.0, "samples": 0})
        ms = max(0.0, elapsed_seconds * 1000.0)
        entry["last_ms"] = ms
        entry["total_ms"] += ms
        entry["samples"] += 1

    def fetch_timings(self) -> dict[str, dict[str, float]]:
        """Snapshot of local fetch durations (last/avg per endpoint label)."""
        result: dict[str, dict[str, float]] = {}
        for label, entry in self._fetch_timings.items():
            samples = int(entry["samples"])
            if samples <= 0:
                continue
            result[label] = {
                "last_ms": round(entry["last_ms"], 1),
                "avg_ms": round(entry["total_ms"] / samples, 1),
                "samples": samples,
            }
        return result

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

    async def _get(
        self,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        timeout_seconds: float | None = None,
    ) -> httpx.Response:
        remaining = self._retry_after_remaining_seconds
        if remaining:
            raise BinanceRateLimitError(remaining, self._rate_limit_status_code)
        request_options: dict[str, Any] = {"params": params}
        if timeout_seconds is not None:
            request_options["timeout"] = timeout_seconds
        _started = time.monotonic()
        _status: int | None = None
        _error: str | None = None
        try:
            response = await self._client.get(path, **request_options)
            _status = getattr(response, "status_code", None)
        except BaseException as exc:
            _error = type(exc).__name__
            raise
        finally:
            # LATENCY-001: measured even when the request itself failed.
            _elapsed = time.monotonic() - _started
            self._record_fetch(self._fetch_label(path), _elapsed)
            # DIAG-001: slow or failed outbound calls go to the diagnostic log.
            log_slow_http(path, _elapsed, _status, _error)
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

    async def _get_server_time_ms(self, *, timeout_seconds: float | None = None) -> tuple[int, float]:
        """Return a short-lived exchange-clock estimate, coalescing concurrent reads."""
        now = time.monotonic()
        cached = self._server_time_cache
        if cached and now - cached[1] <= SERVER_TIME_CACHE_TTL_SECONDS:
            return cached[0] + max(0, int((now - cached[1]) * 1000)), now
        async with self._server_time_lock:
            now = time.monotonic()
            cached = self._server_time_cache
            if cached and now - cached[1] <= SERVER_TIME_CACHE_TTL_SECONDS:
                return cached[0] + max(0, int((now - cached[1]) * 1000)), now
            response = await self._get("/api/v3/time", timeout_seconds=timeout_seconds)
            server_time_ms = _timestamp_ms(_object_payload(response, "server time").get("serverTime"), "serverTime")
            received = time.monotonic()
            self._server_time_cache = (server_time_ms, received)
            return server_time_ms, received

    async def get_ticker(self, symbol: str, *,
                         max_close_age_seconds: float | None = None) -> dict[str, Any]:
        validate_usdt_symbol(symbol)
        ticker_response, book_response, server_time = await asyncio.gather(
            self._get("/api/v3/ticker/24hr", params={"symbol": symbol}),
            self._get("/api/v3/ticker/bookTicker", params={"symbol": symbol, "symbolStatus": "TRADING"}),
            self._get_server_time_ms(),
        )
        server_time_ms, server_time_read_at = server_time
        server_time_ms += max(0, int((time.monotonic() - server_time_read_at) * 1000))
        ticker = _object_payload(ticker_response, "24hr ticker")
        book = _object_payload(book_response, "book ticker")
        if ticker.get("symbol") != symbol or book.get("symbol") != symbol:
            raise BinanceAPIError("Binance повернув дані для іншої торгової пари.")

        last = decimal_value(ticker.get("lastPrice"), "lastPrice", positive=True)
        change = decimal_value(ticker.get("priceChangePercent"), "priceChangePercent")
        base_volume = decimal_value(ticker.get("volume"), "volume", non_negative=True)
        quote_volume = decimal_value(ticker.get("quoteVolume"), "quoteVolume", non_negative=True)
        close_time_ms = _timestamp_ms(ticker.get("closeTime"), "closeTime")
        close_age_seconds = max(0.0, (server_time_ms - close_time_ms) / 1000)
        if close_time_ms > server_time_ms + CANDLE_SNAPSHOT_CLOCK_TOLERANCE_MS:
            raise BinanceAPIError("Binance повернув ticker closeTime з майбутнього відносно serverTime.")
        age_limit = STALE_AFTER_SECONDS if max_close_age_seconds is None else max_close_age_seconds
        if close_age_seconds > age_limit:
            raise StaleMarketDataError(
                f"Остання угода {symbol} застаріла: вік {close_age_seconds:.1f} с, поріг {age_limit:.0f} с."
            )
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
        # Keep the UI event-time field unverified; ticker closeTime is used only
        # as an exchange-clock freshness signal for the 24-hour ticker.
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
            "exchange_close_time_ms": close_time_ms,
            "exchange_close_age_seconds": round(close_age_seconds, 3),
            "local_receive_time": received,
            "source": "Binance Spot public REST API (24hr ticker + book ticker)",
        }

    async def _get_candle_snapshot(self, symbol: str, interval: str = "1m", limit: int = 100) -> dict[str, Any]:
        validate_usdt_symbol(symbol)
        interval_ms = INTERVAL_MILLISECONDS.get(interval)
        if interval_ms is None:
            raise UnsupportedSymbolError("Цей таймфрейм ще не підтримується.")

        # Use Binance server time to classify both future timestamps and the
        # age of the newest candle; the host clock is not used as the authority.
        expected_count = min(max(limit, 1), 500)
        deadline = time.monotonic() + CANDLE_OPERATION_BUDGET_SECONDS

        def remaining_budget() -> float:
            return max(0.001, deadline - time.monotonic())

        stage = "server_time"
        try:
            async with asyncio.timeout(CANDLE_OPERATION_BUDGET_SECONDS):
                server_time_ms, server_time_read_at = await self._get_server_time_ms(
                    timeout_seconds=remaining_budget(),
                )
                stage = "klines"
                candles_response = await self._get(
                    "/api/v3/klines",
                    params={"symbol": symbol, "interval": interval, "limit": expected_count},
                    timeout_seconds=remaining_budget(),
                )
        except (TimeoutError, httpx.TimeoutException) as exc:
            # DIAG-001: which stage consumed the budget (server time vs klines).
            record(
                "CANDLE_FAIL",
                f"symbol={symbol} interval={interval} stage={stage} "
                f"elapsed={CANDLE_OPERATION_BUDGET_SECONDS - remaining_budget():.3f}s "
                f"error={type(exc).__name__}",
            )
            raise CandleOperationTimeoutError(
                f"Перевищено загальний бюджет {CANDLE_OPERATION_BUDGET_SECONDS:.1f} с для отримання свічок."
            ) from exc

        snapshot_server_time_ms = server_time_ms + max(0, int((time.monotonic() - server_time_read_at) * 1000))
        latest_possible_open_time_ms = snapshot_server_time_ms + CANDLE_SNAPSHOT_CLOCK_TOLERANCE_MS
        try:
            rows = candles_response.json()
        except (ValueError, TypeError) as exc:
            raise BinanceAPIError("Binance повернув пошкоджений набір свічок.") from exc
        if not isinstance(rows, list):
            raise BinanceAPIError("Binance повернув некоректний набір свічок.")

        if not rows:
            raise CandleDataQualityError(
                "EMPTY", "Binance повернув порожній набір свічок.",
                expected_count=expected_count, received_count=0, latest_age_seconds=None,
            )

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
                "closed": close_time_ms < snapshot_server_time_ms,
            })

        received_count = len(rows)
        latest_close_time_ms = _timestamp_ms(rows[-1][6], f"candles[{received_count - 1}].close_time")
        latest_age_seconds = max(0.0, (snapshot_server_time_ms - latest_close_time_ms) / 1000)
        if received_count != expected_count:
            quality_code = "INCOMPLETE" if received_count < expected_count else "COUNT_MISMATCH"
            raise CandleDataQualityError(
                quality_code,
                f"Неповна або неочікувана кількість свічок: отримано {received_count} з {expected_count}.",
                expected_count=expected_count, received_count=received_count,
                latest_age_seconds=round(latest_age_seconds, 3),
            )
        stale_after_seconds = interval_ms / 1000 + CANDLE_SNAPSHOT_CLOCK_TOLERANCE_MS / 1000
        if latest_age_seconds > stale_after_seconds:
            raise CandleDataQualityError(
                "STALE",
                f"Застарілі свічки: остання закрилася {latest_age_seconds:.1f} с тому "
                f"(поріг {stale_after_seconds:.2f} с; отримано {received_count} з {expected_count}).",
                expected_count=expected_count, received_count=received_count,
                latest_age_seconds=round(latest_age_seconds, 3),
            )
        return {
            "candles": result,
            "status": "FRESH",
            "expected_count": expected_count,
            "received_count": received_count,
            "latest_age_seconds": round(latest_age_seconds, 3),
            "stale_after_seconds": round(stale_after_seconds, 3),
            "server_time_ms": snapshot_server_time_ms,
        }

    async def get_candles(self, symbol: str, interval: str = "1m", limit: int = 100) -> list[dict[str, Any]]:
        snapshot = await self._get_candle_snapshot(symbol, interval, limit)
        return snapshot["candles"]

    async def get_klines_page(self, symbol: str, interval: str, start_time_ms: int,
                              limit: int = 1000) -> list[dict[str, Any]]:
        """One raw klines page for history backfill (Stage 07, step 1).

        Unlike the chart snapshot this tolerates gaps between rows (the
        history store detects and reports them honestly) but keeps the
        same per-row sanity validation and ascending-order requirement.
        """
        validate_usdt_symbol(symbol)
        interval_ms = INTERVAL_MILLISECONDS.get(interval)
        if interval_ms is None:
            raise UnsupportedSymbolError("Цей таймфрейм ще не підтримується.")
        page_limit = min(max(int(limit), 1), 1000)
        response = await self._get(
            "/api/v3/klines",
            params={"symbol": symbol, "interval": interval,
                    "startTime": int(start_time_ms), "limit": page_limit},
        )
        try:
            rows = response.json()
        except (ValueError, TypeError) as exc:
            raise BinanceAPIError("Binance повернув пошкоджений набір свічок.") from exc
        if not isinstance(rows, list):
            raise BinanceAPIError("Binance повернув некоректний набір свічок.")
        result: list[dict[str, Any]] = []
        previous_open_time_ms: int | None = None
        for index, row in enumerate(rows):
            if not isinstance(row, list) or len(row) < 7:
                raise BinanceAPIError(f"Binance повернув неповний запис свічки #{index}.")
            open_time_ms = _timestamp_ms(row[0], f"history[{index}].open_time")
            close_time_ms = _timestamp_ms(row[6], f"history[{index}].close_time")
            if open_time_ms % interval_ms != 0:
                raise BinanceAPIError(f"Binance повернув свічку #{index} поза часовою сіткою.")
            if close_time_ms <= open_time_ms or close_time_ms - open_time_ms + 1 != interval_ms:
                raise BinanceAPIError(f"Binance повернув некоректну тривалість свічки #{index}.")
            if previous_open_time_ms is not None and open_time_ms <= previous_open_time_ms:
                raise BinanceAPIError("Binance повернув дублікати або немонотонний порядок свічок.")
            previous_open_time_ms = open_time_ms
            open_price = decimal_value(row[1], f"history[{index}].open", positive=True)
            high = decimal_value(row[2], f"history[{index}].high", positive=True)
            low = decimal_value(row[3], f"history[{index}].low", positive=True)
            close = decimal_value(row[4], f"history[{index}].close", positive=True)
            volume = decimal_value(row[5], f"history[{index}].volume", non_negative=True)
            if low > min(open_price, close) or high < max(open_price, close) or high < low:
                raise BinanceAPIError(f"Binance повернув порушені OHLC межі свічки #{index}.")
            result.append({
                "open_time_ms": open_time_ms,
                "close_time_ms": close_time_ms,
                "open": decimal_text(open_price),
                "high": decimal_text(high),
                "low": decimal_text(low),
                "close": decimal_text(close),
                "volume": decimal_text(volume),
            })
        return result

    async def get_recent_klines(self, symbol: str, interval: str,
                                limit: int) -> list[dict[str, Any]]:
        """Найсвіжіші klines без startTime — основа сканера (Stage 09, 0.1.92).

        Та сама per-row валідація, що в get_klines_page (сітка часу,
        тривалість, монотонність, OHLC-межі), але без вимоги точної
        кількості рядів: нові монети можуть мати менше барів, і сканер
        чесно позначить їх як «замало історії», а не впаде.
        """
        validate_usdt_symbol(symbol)
        interval_ms = INTERVAL_MILLISECONDS.get(interval)
        if interval_ms is None:
            raise UnsupportedSymbolError("Цей таймфрейм ще не підтримується.")
        page_limit = min(max(int(limit), 1), 1000)
        response = await self._get(
            "/api/v3/klines",
            params={"symbol": symbol, "interval": interval, "limit": page_limit},
        )
        try:
            rows = response.json()
        except (ValueError, TypeError) as exc:
            raise BinanceAPIError("Binance повернув пошкоджений набір свічок.") from exc
        if not isinstance(rows, list):
            raise BinanceAPIError("Binance повернув некоректний набір свічок.")
        result: list[dict[str, Any]] = []
        previous_open_time_ms: int | None = None
        for index, row in enumerate(rows):
            if not isinstance(row, list) or len(row) < 7:
                raise BinanceAPIError(f"Binance повернув неповний запис свічки #{index}.")
            open_time_ms = _timestamp_ms(row[0], f"scanner[{index}].open_time")
            close_time_ms = _timestamp_ms(row[6], f"scanner[{index}].close_time")
            if open_time_ms % interval_ms != 0:
                raise BinanceAPIError(f"Binance повернув свічку #{index} поза часовою сіткою.")
            if close_time_ms <= open_time_ms or close_time_ms - open_time_ms + 1 != interval_ms:
                raise BinanceAPIError(f"Binance повернув некоректну тривалість свічки #{index}.")
            if previous_open_time_ms is not None and open_time_ms <= previous_open_time_ms:
                raise BinanceAPIError("Binance повернув дублікати або немонотонний порядок свічок.")
            previous_open_time_ms = open_time_ms
            open_price = decimal_value(row[1], f"scanner[{index}].open", positive=True)
            high = decimal_value(row[2], f"scanner[{index}].high", positive=True)
            low = decimal_value(row[3], f"scanner[{index}].low", positive=True)
            close = decimal_value(row[4], f"scanner[{index}].close", positive=True)
            volume = decimal_value(row[5], f"scanner[{index}].volume", non_negative=True)
            if low > min(open_price, close) or high < max(open_price, close) or high < low:
                raise BinanceAPIError(f"Binance повернув порушені OHLC межі свічки #{index}.")
            result.append({
                "open_time_ms": open_time_ms,
                "close_time_ms": close_time_ms,
                "open": decimal_text(open_price),
                "high": decimal_text(high),
                "low": decimal_text(low),
                "close": decimal_text(close),
                "volume": decimal_text(volume),
            })
        return result


    @staticmethod
    def _parse_universe_payload(payload: dict[str, Any]) -> tuple[str, ...]:
        rows = payload.get("symbols")
        if not isinstance(rows, list):
            raise BinanceAPIError("Binance повернув неповний опис інструментів.")
        symbols: list[str] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            symbol = row.get("symbol")
            base = str(row.get("baseAsset", ""))
            if row.get("quoteAsset") != "USDT" or row.get("status") != "TRADING":
                continue
            # Толерантний spot-фільтр: Binance міг змінити/прибрати прапор.
            # Відсіваємо лише явний False, або permissions без SPOT.
            spot_flag = row.get("isSpotTradingAllowed")
            permissions = row.get("permissions")
            if spot_flag is False:
                continue
            if spot_flag is None and isinstance(permissions, list) and "SPOT" not in permissions:
                continue
            if base.endswith(("UP", "DOWN", "BULL", "BEAR")):
                continue
            if isinstance(symbol, str) and is_usdt_pair(symbol) \
                    and symbol not in EXCLUDED_UNIVERSE_SYMBOLS:
                symbols.append(symbol)
        return tuple(sorted(symbols))

    async def get_universe_symbols(self) -> tuple[str, ...]:
        """All TRADING Spot USDT pairs from public exchangeInfo (Stage 07).

        Leveraged tokens (base ends with UP/DOWN/BULL/BEAR) are excluded:
        they are not plain spot pairs our paper wallet models.

        Two attempts (2026-12-24, Windows screenshots): the full payload
        timed out / was rejected repeatedly on the user's PC while ticker
        endpoints worked, so a second attempt asks Binance for
        SPOT-permission symbols only (smaller response). The last error
        is preserved in the raised message for on-screen diagnostics.
        """
        errors: list[str] = []
        for params in (None, {"permissions": "SPOT"}):
            try:
                response = await self._get("/api/v3/exchangeInfo", params=params,
                                            timeout_seconds=30.0)
                symbols = self._parse_universe_payload(
                    _object_payload(response, "exchangeInfo"))
                if symbols:
                    return symbols
                errors.append("порожній список після фільтрів")
            except Exception as exc:  # друга спроба — інший варіант запиту
                errors.append(f"{type(exc).__name__}: {exc}"[:200])
        raise BinanceAPIError(
            "Не вдалося отримати список пар Binance: " + " | ".join(errors)
        )

    async def get_exchange_info(self) -> dict[str, Any]:
        """Raw public exchangeInfo payload (INSTRUMENT-001, 0.2.17).

        SPOT-permission payload (smaller, mirrors get_universe_symbols'
        fallback): every spot symbol with status + filters, TRADING
        or not — the registry needs halted/delisted-to-be symbols too.
        """
        response = await self._get(
            "/api/v3/exchangeInfo", params={"permissions": "SPOT"},
            timeout_seconds=30.0)
        return _object_payload(response, "exchangeInfo")

    async def get_depth(self, symbol: str, limit: int = 20) -> dict[str, Any]:
        """Public order-book depth snapshot (EXEC-002, 0.2.20): read-only."""
        response = await self._get(
            "/api/v3/depth", params={"symbol": symbol, "limit": limit},
            timeout_seconds=5.0)
        return _object_payload(response, "depth")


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
        self._universe_cache: tuple[tuple[str, ...], float, str] | None = None
        self._universe_tickers_cache: tuple[dict[str, Any], float] | None = None
        self._universe_fallback_at: float | None = None
        self._universe_last_error: str | None = None
        self._scanner_cache: dict[str, tuple[dict[str, Any], float]] = {}
        # 0.2.46: спільний «політ» снапшота цін для паралельних викликів.
        self._snapshot_task: asyncio.Task | None = None
        self._snapshot_loop: asyncio.AbstractEventLoop | None = None

    async def ticker(self, symbol: str, *, for_display: bool = False) -> dict[str, Any]:
        try:
            extra = ({"max_close_age_seconds": DISPLAY_MAX_CLOSE_AGE_SECONDS}
                     if for_display else {})
            value = await self.client.get_ticker(symbol, **extra)
            received_monotonic = time.monotonic()
            self._cache[symbol] = (received_monotonic, value)
            self._errors.pop(symbol, None)
            close_age = value.get("exchange_close_age_seconds")
            display_stale = (
                for_display
                and isinstance(close_age, (int, float))
                and close_age > self.stale_after_seconds
            )
            result = {**value,
                      "status": "STALE" if display_stale else "TIME_UNVERIFIED",
                      "local_receive_age_seconds": (
                          round(float(close_age), 1) if display_stale else 0.0),
                      "freshness_note": "Час ринкової події Binance для цих REST відповідей не надається."}
            if display_stale:
                result["warning"] = (
                    f"Остання угода Binance за {symbol} була приблизно "
                    f"{float(close_age):.0f} с тому — ціну показано з позначкою "
                    "«застаріла». Для віртуальних угод потрібна свіжа ціна.")
            return result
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
            if isinstance(exc, (BinanceRateLimitError, InstrumentNotTradingError, StaleMarketDataError)):
                raise
            raise BinanceAPIError("Не вдалося отримати перевірене числове значення з Binance.") from exc

    async def universe_tickers(self) -> dict[str, Any]:
        """24h tickers for ALL USDT pairs in one Binance request (60 s cache).

        Powers the overview filters (gainers/losers/volume over 24h) and
        fills price/change/volume cells for non-featured coins. Display
        data only -- execution paths never read this cache.
        """
        now = time.monotonic()
        cached = self._universe_tickers_cache
        if cached is not None and now - cached[1] <= 60:
            return cached[0]
        response = await self.client._get("/api/v3/ticker/24hr")
        try:
            payload = response.json()
        except (ValueError, TypeError) as exc:
            raise BinanceAPIError("Binance повернув некоректний список тикерів.") from exc
        tickers: dict[str, Any] = {}
        if isinstance(payload, list):
            for item in payload:
                if not isinstance(item, dict):
                    continue
                symbol = item.get("symbol")
                if not isinstance(symbol, str) or not is_usdt_pair(symbol) \
                        or symbol in EXCLUDED_UNIVERSE_SYMBOLS:
                    continue
                try:
                    float(item["lastPrice"])
                    float(item["priceChangePercent"])
                    float(item["quoteVolume"])
                except (KeyError, TypeError, ValueError):
                    continue
                tickers[symbol] = {
                    "price": str(item["lastPrice"]),
                    "change_24h_pct": str(item["priceChangePercent"]),
                    "quote_volume_24h": str(item["quoteVolume"]),
                    "high_24h": str(item.get("highPrice") or ""),
                    "low_24h": str(item.get("lowPrice") or ""),
                }
        result = {
            "tickers": tickers,
            "count": len(tickers),
            "fetched_at": datetime.now(timezone.utc).isoformat(),
        }
        self._universe_tickers_cache = (result, now)
        return result

    async def scanner(self, period: str, *, refresh: bool = False) -> dict[str, Any]:
        """Stage 09 (0.1.92): зміна ціни за період по всьому універсу.

        Для кожної USDT-пари тягне свіжі klines потрібного інтервалу,
        відрізає формувану свічку за часом сервера (один запит часу на
        весь скан, не на монету) і рахує зміну між закритими барами.
        Помилки окремих монет не валять скан: вони рахуються в failed,
        а монети з короткою історією — у insufficient. Якщо не вдалося
        жодної (напр. rate limit), підіймається чесна помилка.
        Display-only: шляхи виконання цей метод не читають, а оцінка
        можливості (SCAN-002, 0.3.0) — окремий ранг для перегляду,
        не імовірність моделі й не дозвіл на угоду (hard gates — ризик).
        """
        spec = SCANNER_PERIODS.get(period)
        if spec is None:
            raise ValueError(f"Невідомий період сканера: {period!r}.")
        cached = self._scanner_cache.get(period)
        if not refresh and cached is not None \
                and time.monotonic() - cached[1] <= spec["cache_seconds"]:
            return {**cached[0], "cached": True}

        universe_data = await self.universe()
        symbols = list(universe_data["symbols"])
        server_time_ms, read_at = await self.client._get_server_time_ms()
        snapshot_ms = server_time_ms + max(0, int((time.monotonic() - read_at) * 1000))
        try:
            tickers = (await self.universe_tickers())["tickers"]
        except Exception:
            tickers = {}  # обсяг 24г — лише підказка в таблиці, не суть скану

        semaphore = asyncio.Semaphore(SCANNER_CONCURRENCY)

        async def scan_symbol(symbol: str) -> tuple[dict[str, Any] | None, str, Exception | None]:
            async with semaphore:
                try:
                    rows = await self.client.get_recent_klines(
                        symbol, spec["interval"], spec["limit"])
                    closed = [(row["close_time_ms"], row["close"]) for row in rows
                              if row["close_time_ms"] < snapshot_ms]
                    closes = [float(close) for _close_time, close in closed]
                except BinanceRateLimitError as exc:
                    return None, "rate_limit", exc
                except Exception:
                    return None, "failed", None
                change = period_change_pct(closes, spec["bars_back"])
                if change is None:
                    return None, "insufficient", None
                ticker = tickers.get(symbol) or {}
                return ({
                    "symbol": symbol,
                    "price": closed[-1][1],
                    "change_pct": change,
                    "quote_volume_24h": ticker.get("quote_volume_24h"),
                    # SCAN-002: вікно закритих цін — лише для компонентів
                    # оцінки; прибирається перед відповіддю кеша нижче.
                    "_window_closes": closes[-(spec["bars_back"] + 1):],
                }, "ok", None)

        outcomes = await asyncio.gather(*(scan_symbol(symbol) for symbol in symbols))
        coins = sorted((row for row, kind, _exc in outcomes if kind == "ok" and row is not None),
                       key=lambda row: row["change_pct"], reverse=True)
        # SCAN-002: персентиль обсягу по тому самому скану (None — чесно
        # відсутній компонент) і прозора оцінка можливості для кожної монети.
        volumes: list[float] = []
        for row in coins:
            try:
                volume_value = float(row.get("quote_volume_24h"))
            except (TypeError, ValueError):
                volume_value = None
            if volume_value is not None and math.isfinite(volume_value) and volume_value >= 0:
                volumes.append(volume_value)
        volumes.sort()
        for row in coins:
            try:
                own_volume = float(row.get("quote_volume_24h"))
            except (TypeError, ValueError):
                own_volume = None
            if own_volume is None or not math.isfinite(own_volume) or len(volumes) < 2:
                percentile = None
            else:
                percentile = bisect.bisect_left(volumes, own_volume) / (len(volumes) - 1)
            components = opportunity_components(
                row["change_pct"], row.pop("_window_closes"),
                bars_back=spec["bars_back"], volume_percentile=percentile)
            row["opportunity_score"] = components["score"]
            row["opportunity_components"] = components
        failed = sum(1 for _row, kind, _exc in outcomes if kind == "failed")
        insufficient = sum(1 for _row, kind, _exc in outcomes if kind == "insufficient")
        if not coins:
            rate_limit = next((exc for _row, kind, exc in outcomes
                               if kind == "rate_limit" and exc is not None), None)
            if rate_limit is not None:
                raise rate_limit
            raise BinanceAPIError(
                "Сканер не отримав жодної серії закритих свічок від Binance. "
                "Спробуйте ще раз трохи згодом.")
        result = {
            "period": period,
            "interval": spec["interval"],
            "bars_back": spec["bars_back"],
            "coins": coins,
            "count": len(coins),
            "symbols_total": len(symbols),
            "failed": failed,
            "insufficient": insufficient,
            "universe_source": universe_data.get("source"),
            "opportunity_weights": dict(OPPORTUNITY_WEIGHTS),
            "opportunity_score_note": OPPORTUNITY_SCORE_NOTE,
            "fetched_at": datetime.now(timezone.utc).isoformat(),
            "cached": False,
        }
        self._scanner_cache[period] = (result, time.monotonic())
        return result

    async def fetch_history_page(self, symbol: str, interval: str, start_time_ms: int,
                                 limit: int = 1000) -> list[dict[str, Any]]:
        """History page for Stage 07 backfill; errors propagate to the API layer."""
        validate_usdt_symbol(symbol)
        return await self.client.get_klines_page(symbol, interval, start_time_ms, limit)

    async def universe(self) -> dict[str, Any]:
        """Discovered USDT spot universe, cached for an hour.

        Never raises: Binance unavailability falls back to the cached list
        or, on a cold start, to the featured five — flagged honestly via
        `source` so the UI never presents the fallback as the full market.
        """
        now = time.monotonic()
        cached = self._universe_cache
        if cached is not None and now - cached[1] <= 3600:
            symbols, _fetched, discovered_at = cached
            return {"symbols": list(symbols), "count": len(symbols), "featured": list(SYMBOLS),
                    "source": "BINANCE_EXCHANGEINFO", "discovered_at": discovered_at, "error": None}
        # Негативний кеш fallback-у на 60 с: не молотити Binance щосекунди,
        # але й не залипати на 5 монетах до перезапуску (спостережено на
        # Windows-скріншоті користувача: миттєвий збій першого запиту).
        if (cached is None and self._universe_fallback_at is not None
                and now - self._universe_fallback_at <= 60):
            return {"symbols": list(SYMBOLS), "count": len(SYMBOLS), "featured": list(SYMBOLS),
                    "source": "FALLBACK_FEATURED_5", "discovered_at": None,
                    "error": getattr(self, "_universe_last_error", None)}
        try:
            symbols = await self.client.get_universe_symbols()
            if not symbols:
                raise BinanceAPIError("Binance повернув порожній список USDT-пар.")
        except Exception as exc:
            self._universe_fallback_at = now
            self._universe_last_error = f"{type(exc).__name__}: {exc}"[:300]
            if cached is not None:
                old_symbols, _fetched, discovered_at = cached
                return {"symbols": list(old_symbols), "count": len(old_symbols),
                        "featured": list(SYMBOLS), "source": "BINANCE_EXCHANGEINFO_CACHE",
                        "discovered_at": discovered_at,
                        "error": getattr(self, "_universe_last_error", None)}
            return {"symbols": list(SYMBOLS), "count": len(SYMBOLS), "featured": list(SYMBOLS),
                    "source": "FALLBACK_FEATURED_5", "discovered_at": None,
                    "error": self._universe_last_error}
        discovered_at = datetime.now(timezone.utc).isoformat()
        self._universe_cache = (symbols, now, discovered_at)
        self._universe_fallback_at = None
        return {"symbols": list(symbols), "count": len(symbols), "featured": list(SYMBOLS),
                "source": "BINANCE_EXCHANGEINFO", "discovered_at": discovered_at, "error": None}

    async def snapshot(self) -> dict[str, Any]:
        """0.2.46: паралельні виклики ділять один політ до Binance.

        Кілька компонентів інтерфейсу можуть опитувати ціни в один момент;
        раніше кожен такий дубль робив свіжі 10 запитів і подовжував
        очікування всіх. Послідовні виклики поведінку не змінюють: кожен
        іде у Binance сам (жодного TTL-кешу снапшота — статуси лишаються
        чесними, як вимагає тест офлайн-переходу).
        """
        loop = asyncio.get_running_loop()
        task = self._snapshot_task
        if task is None or task.done() or self._snapshot_loop is not loop:
            task = asyncio.create_task(self._fetch_snapshot_once())
            self._snapshot_task = task
            self._snapshot_loop = loop
        return await asyncio.shield(task)

    async def _fetch_snapshot_once(self) -> dict[str, Any]:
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
            "fetch_timings": self.fetch_timings(),
            "retry_after_seconds": retry_after or None,
            "event_time_verified": False,
        }

    def _aggregate_status(self, received: int) -> str:
        if received == len(SYMBOLS):
            return "CONNECTED"
        if received > 0:
            return "DEGRADED"
        return "DISCONNECTED"

    async def depth(self, symbol: str, limit: int = 20) -> dict[str, Any] | None:
        """EXEC-002: book depth when available; None -> top-price fallback.

        Tolerant by design: execution must never break because the
        depth endpoint hiccupped — callers fall back to the fresh
        top price and say so honestly in the order record.
        """
        fetch = getattr(self.client, "get_depth", None)
        if not callable(fetch):
            return None
        try:
            return await fetch(symbol, limit)
        except Exception:
            return None

    async def exchange_info(self) -> dict[str, Any]:
        """INSTRUMENT-001 (0.2.17): raw exchangeInfo via the client."""
        fetch = getattr(self.client, "get_exchange_info", None)
        if not callable(fetch):
            raise BinanceAPIError(
                "Поточний клієнт Binance не підтримує exchangeInfo.")
        return await fetch()

    def fetch_timings(self) -> dict[str, dict[str, float]]:
        """LATENCY-001: local Binance fetch durations from the client, if any."""
        timings = getattr(self.client, "fetch_timings", None)
        if not callable(timings):
            return {}
        try:
            value = timings()
        except Exception:  # a broken clock must never break market status
            return {}
        return value if isinstance(value, dict) else {}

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
            # LATENCY-001 (0.2.14): local durations, explicitly not RTT.
            "fetch_timings": self.fetch_timings(),
            "fetch_timings_note": (
                "Локальні виміри тривалості наших запитів до Binance "
                "(мережа + TLS + час сервера), НЕ RTT і не затримка мережі."),
            "poll_interval_seconds": self.poll_interval_seconds,
            "stale_after_seconds": self.stale_after_seconds,
            "retry_after_seconds": retry_after or None,
            "source": "Binance Spot public REST API",
            "real_trading": False,
        }
