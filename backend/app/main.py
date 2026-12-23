from __future__ import annotations

import asyncio
import hashlib
import hmac
import os
import re
import threading
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import AsyncIterator

import httpx
import psutil
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from starlette.responses import JSONResponse

from pydantic import BaseModel

from .market import (
    BinanceAPIError,
    BinanceRateLimitError,
    CandleDataQualityError,
    CandleOperationTimeoutError,
    InstrumentNotTradingError,
    MarketService,
    POLL_INTERVAL_SECONDS,
    StaleMarketDataError,
    STALE_AFTER_SECONDS,
    SYMBOLS,
    UnsupportedSymbolError,
)
from .fee_engine import FeePolicy
from .wallet import PaperTradeResult, SpotPaperWallet, SpotWalletSnapshot, WalletError, open_spot_paper_wallet

service = MarketService()
ALLOWED_ORIGINS = {"http://localhost:5173", "http://127.0.0.1:5173", "file://"}


def _process_create_time(pid: int) -> float | None:
    try:
        process = psutil.Process(pid)
        if not process.is_running():
            return None
        return process.create_time()
    except psutil.Error:
        return None


def _same_process_instance(pid: int, expected_create_time: float) -> bool:
    current_create_time = _process_create_time(pid)
    return current_create_time is not None and abs(current_create_time - expected_create_time) < 0.05


async def watch_main_process(pid: int, expected_create_time: float, poll_interval: float = 1.0) -> None:
    while True:
        await asyncio.sleep(poll_interval)
        if not _same_process_instance(pid, expected_create_time):
            # Main has disappeared or the PID has been reused. Do not leave a
            # token-bearing local server orphaned after a hard Electron crash.
            os._exit(0)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    watchdog: asyncio.Task[None] | None = None
    raw_main_pid = os.getenv("ELECTRON_MAIN_PID")
    if raw_main_pid is not None:
        try:
            main_pid = int(raw_main_pid)
        except ValueError as exc:
            raise RuntimeError("ELECTRON_MAIN_PID must be a positive process id") from exc
        if main_pid <= 0:
            raise RuntimeError("ELECTRON_MAIN_PID must be a positive process id")
        main_create_time = _process_create_time(main_pid)
        if main_create_time is None:
            raise RuntimeError("Electron Main process is not alive at backend startup")
        watchdog = asyncio.create_task(watch_main_process(main_pid, main_create_time))
    try:
        yield
    finally:
        if watchdog is not None:
            watchdog.cancel()
            try:
                await watchdog
            except asyncio.CancelledError:
                pass
        await service.client.close()


app = FastAPI(title="Crypto AI Scalper Pro  2 Z API", version="0.1.17", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(
    CORSMiddleware,
    allow_origins=list(ALLOWED_ORIGINS),
    allow_methods=["GET", "POST"],
    allow_headers=["x-session-token", "x-readiness-signature", "content-type"],
)


# --- Віртуальний Spot paper-гаманець (Stage 05, крок 1: рахунок і баланс) ---
# Ledger створюється ліниво при першому зверненні, щоб імпорт застосунку
# (і тести безпеки) не торкався файлової системи користувача.
_wallet: SpotPaperWallet | None = None
_wallet_lock = threading.Lock()


def _get_wallet() -> SpotPaperWallet:
    global _wallet
    if _wallet is None:
        with _wallet_lock:
            if _wallet is None:
                _wallet = open_spot_paper_wallet()
    return _wallet


class WalletInitializeRequest(BaseModel):
    amount_usdt: str


class WalletBuyRequest(BaseModel):
    symbol: str
    amount_usdt: str
    idempotency_key: str


class WalletSellRequest(BaseModel):
    symbol: str
    quantity: str
    idempotency_key: str


def _simulation_fee_policy() -> FeePolicy:
    """Conditional Stage 05 assumptions from Master Specification §17.

    These are editable simulation parameters, NOT verified Binance tariffs.
    BNB-paid fees and venue rounding arrive in later substeps.
    """
    return FeePolicy(
        maker_rate=Decimal("0.001"),
        taker_rate=Decimal("0.001"),
        bnb_discount=Decimal("0"),
        assumption_source="Master Specification V3.0 §17 conditional Spot defaults (simulation assumptions, not Binance tariffs)",
        as_of=datetime.now(timezone.utc).date().isoformat(),
    )


def _wallet_payload(snapshot: SpotWalletSnapshot) -> dict:
    policy = _simulation_fee_policy()
    net_result = snapshot.realized_gross_pnl_usdt - snapshot.trading_fees_paid_usdt
    return {
        "initialized": snapshot.initialized,
        "quote_asset": snapshot.quote_asset,
        "cash_usdt": format(snapshot.cash, "f"),
        "reserved_usdt": format(snapshot.reserved, "f"),
        "available_usdt": format(snapshot.available, "f"),
        "mode": "PAPER_ONLY",
        "positions": [
            {
                "symbol": position.symbol,
                "quantity": format(position.quantity, "f"),
                "cost_usdt": format(position.cost_usdt, "f"),
                "average_cost_usdt": format(position.average_cost_usdt, "f") if position.average_cost_usdt is not None else None,
            }
            for position in snapshot.positions
        ],
        "trading_fees_paid_usdt": format(snapshot.trading_fees_paid_usdt, "f"),
        "realized_gross_pnl_usdt": format(snapshot.realized_gross_pnl_usdt, "f"),
        "net_trading_result_usdt": format(net_result, "f"),
        "fee_assumptions": {
            "maker_rate": format(policy.maker_rate, "f"),
            "taker_rate": format(policy.taker_rate, "f"),
            "bnb_discount": format(policy.bnb_discount, "f"),
            "source": policy.assumption_source,
            "as_of": policy.as_of,
            "note": "Умовні параметри симуляції за §17 специфікації; це не перевірені тарифи Binance.",
        },
    }


def _trade_payload(result: PaperTradeResult) -> dict:
    return {
        "side": result.side,
        "symbol": result.symbol,
        "price": format(result.price, "f"),
        "quantity": format(result.quantity, "f"),
        "gross_notional_usdt": format(result.gross_notional_usdt, "f"),
        "fee_usdt": format(result.fee_usdt, "f"),
        "fee_rate": format(result.fee_rate, "f"),
        "cash_change_usdt": format(result.cash_change_usdt, "f"),
        "cost_basis_released_usdt": format(result.cost_basis_released_usdt, "f") if result.cost_basis_released_usdt is not None else None,
        "realized_gross_pnl_usdt": format(result.realized_gross_pnl_usdt, "f") if result.realized_gross_pnl_usdt is not None else None,
        "idempotency_key": result.idempotency_key,
        "replayed": result.replayed,
        "mode": "PAPER_ONLY",
    }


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
    return {"status": "ok", "app": "Crypto AI Scalper Pro  2 Z", "version": "0.1.17", "trading_mode": "PAPER_ONLY"}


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
        # A blocking sample avoids psutil's synthetic 0.0 on its first call.
        cpu = await asyncio.to_thread(psutil.cpu_percent, interval=0.1)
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
    except StaleMarketDataError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except (httpx.HTTPError, BinanceAPIError, KeyError) as exc:
        raise HTTPException(status_code=503, detail="Не вдалося отримати перевірені дані Binance. Спробуйте ще раз.") from exc


@app.get("/api/market/candles/{symbol}")
async def candles(symbol: str, interval: str = Query("1m"), limit: int = Query(100, ge=10, le=500)):
    try:
        snapshot = await service.client._get_candle_snapshot(symbol.upper(), interval, limit)
        return {
            "symbol": symbol.upper(),
            "interval": interval,
            **snapshot,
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
    except CandleOperationTimeoutError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except CandleDataQualityError as exc:
        return JSONResponse(
            status_code=503,
            content={
                "detail": str(exc),
                "quality_status": exc.code,
                "expected_count": exc.expected_count,
                "received_count": exc.received_count,
                "latest_age_seconds": exc.latest_age_seconds,
            },
        )
    except (httpx.HTTPError, BinanceAPIError, KeyError, ValueError) as exc:
        raise HTTPException(status_code=503, detail="Не вдалося отримати перевірені свічки Binance.") from exc


_WALLET_AMOUNT_PATTERN = re.compile(r"^\d+(\.\d+)?$")


@app.get("/api/wallet/status")
async def wallet_status():
    try:
        return _wallet_payload(_get_wallet().snapshot())
    except WalletError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except OSError as exc:
        raise HTTPException(status_code=503, detail="Не вдалося відкрити локальний журнал віртуального гаманця.") from exc


@app.post("/api/wallet/initialize")
async def wallet_initialize(payload: WalletInitializeRequest):
    amount_text = payload.amount_usdt.strip() if isinstance(payload.amount_usdt, str) else ""
    if len(amount_text) > 40 or not _WALLET_AMOUNT_PATTERN.fullmatch(amount_text):
        raise HTTPException(
            status_code=422,
            detail="Сума має бути додатним числом у USDT, наприклад 1000 або 500.50.",
        )
    try:
        amount = Decimal(amount_text)
    except InvalidOperation as exc:
        raise HTTPException(
            status_code=422,
            detail="Сума має бути додатним числом у USDT, наприклад 1000 або 500.50.",
        ) from exc
    if not amount.is_finite() or amount <= 0:
        raise HTTPException(
            status_code=422,
            detail="Сума має бути додатним числом у USDT, наприклад 1000 або 500.50.",
        )
    try:
        return _wallet_payload(_get_wallet().initialize(amount))
    except WalletError as exc:
        # Повторна ініціалізація іншою сумою або заблокований журнал: не
        # змінюємо баланс мовчки, чесно повідомляємо конфлікт.
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except OSError as exc:
        raise HTTPException(status_code=503, detail="Не вдалося записати локальний журнал віртуального гаманця.") from exc


_TRADE_AMOUNT_PATTERN = re.compile(r"^\d+(\.\d+)?$")
_TRADE_KEY_PATTERN = re.compile(r"^[A-Za-z0-9:_-]{1,128}$")


def _parse_trade_amount(text: object, label: str) -> Decimal:
    amount_text = text.strip() if isinstance(text, str) else ""
    if len(amount_text) > 40 or not _TRADE_AMOUNT_PATTERN.fullmatch(amount_text):
        raise HTTPException(status_code=422, detail=f"{label} має бути додатним числом, наприклад 100 або 0.05.")
    try:
        amount = Decimal(amount_text)
    except InvalidOperation as exc:
        raise HTTPException(status_code=422, detail=f"{label} має бути додатним числом, наприклад 100 або 0.05.") from exc
    if not amount.is_finite() or amount <= 0:
        raise HTTPException(status_code=422, detail=f"{label} має бути додатним числом, наприклад 100 або 0.05.")
    return amount


def _parse_trade_key(text: object) -> str:
    if not isinstance(text, str) or not _TRADE_KEY_PATTERN.fullmatch(text):
        raise HTTPException(status_code=422, detail="Некоректний ключ ідемпотентності угоди.")
    return text


async def _fresh_execution_price(symbol: str, side: str) -> Decimal:
    """Execution price from a just-received Binance answer only.

    CACHED/STALE answers are never used for a (paper) execution: without a
    fresh public price the trade is rejected honestly.
    """
    try:
        ticker = await service.ticker(symbol)
    except UnsupportedSymbolError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except BinanceRateLimitError as exc:
        raise HTTPException(
            status_code=503,
            detail=str(exc),
            headers={"Retry-After": str(exc.retry_after_seconds)},
        ) from exc
    except (InstrumentNotTradingError, StaleMarketDataError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except (httpx.HTTPError, BinanceAPIError, KeyError) as exc:
        raise HTTPException(status_code=503, detail="Не вдалося отримати свіжу перевірену ціну Binance для виконання.") from exc
    if ticker.get("status") != "TIME_UNVERIFIED":
        raise HTTPException(
            status_code=503,
            detail="Немає свіжої ціни Binance. Застарілі дані не використовуються для угод; спробуйте ще раз.",
        )
    field = "ask" if side == "BUY" else "bid"
    try:
        price = Decimal(str(ticker[field]))
        bid = Decimal(str(ticker["bid"]))
        ask = Decimal(str(ticker["ask"]))
    except (InvalidOperation, KeyError, ValueError) as exc:
        raise HTTPException(status_code=503, detail="Binance повернув некоректні ціни bid/ask.") from exc
    if not (price.is_finite() and bid.is_finite() and ask.is_finite()) or price <= 0 or bid <= 0 or ask < bid:
        raise HTTPException(status_code=503, detail="Binance повернув некоректні ціни bid/ask.")
    return price


def _run_wallet_trade(trade_callable) -> dict:
    try:
        return _trade_payload(trade_callable())
    except WalletError as exc:
        message = str(exc)
        if "Непідтримуваний символ" in message:
            raise HTTPException(status_code=400, detail=message) from exc
        raise HTTPException(status_code=409, detail=message) from exc
    except OSError as exc:
        raise HTTPException(status_code=503, detail="Не вдалося записати локальний журнал віртуального гаманця.") from exc


@app.post("/api/wallet/trades/buy")
async def wallet_buy(payload: WalletBuyRequest):
    symbol = payload.symbol.strip().upper()
    if symbol not in SYMBOLS:
        raise HTTPException(status_code=400, detail=f"Непідтримуваний символ: {payload.symbol!r}.")
    amount = _parse_trade_amount(payload.amount_usdt, "Сума купівлі")
    key = _parse_trade_key(payload.idempotency_key)
    price = await _fresh_execution_price(symbol, "BUY")
    wallet = _get_wallet()
    return _run_wallet_trade(lambda: wallet.buy_market(symbol, amount, price, _simulation_fee_policy(), key))


@app.post("/api/wallet/trades/sell")
async def wallet_sell(payload: WalletSellRequest):
    symbol = payload.symbol.strip().upper()
    if symbol not in SYMBOLS:
        raise HTTPException(status_code=400, detail=f"Непідтримуваний символ: {payload.symbol!r}.")
    quantity = _parse_trade_amount(payload.quantity, "Кількість для продажу")
    key = _parse_trade_key(payload.idempotency_key)
    price = await _fresh_execution_price(symbol, "SELL")
    wallet = _get_wallet()
    return _run_wallet_trade(lambda: wallet.sell_market(symbol, quantity, price, _simulation_fee_policy(), key))
