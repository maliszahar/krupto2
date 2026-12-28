from __future__ import annotations

import asyncio
import hashlib
import json
import math
import hmac
import os
from pathlib import Path
import re
import subprocess
import time
import sys
import threading
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import AsyncIterator
from uuid import uuid4

import logging

import httpx
import psutil
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from starlette.responses import JSONResponse

from pydantic import BaseModel, ConfigDict

from .market import (
    BinanceAPIError,
    BinanceRateLimitError,
    CandleDataQualityError,
    CandleOperationTimeoutError,
    EXCLUDED_UNIVERSE_SYMBOLS,
    InstrumentNotTradingError,
    MarketService,
    POLL_INTERVAL_SECONDS,
    SCANNER_PERIODS,
    StaleMarketDataError,
    STALE_AFTER_SECONDS,
    SYMBOLS,
    UnsupportedSymbolError,
    is_usdt_pair,
)
from .fee_engine import FeeAsset, FeePolicy, Liquidity
from .fee_settings import BNB as _FEE_MODE_BNB, USDT as _FEE_MODE_USDT
from .fee_settings import FeeSettingsError, FeeSettingsStore
# MY SIGNALS (0.2.89): рушій сигналів, гейт права голосу, налаштування стору.
from . import my_signals as _my_signals
from .my_signals import (
    GATE_MIN_SCORED as _SIGNAL_GATE_MIN_SCORED,
    SIGNAL_INTERVALS as _SIGNAL_INTERVALS,
    STRATEGIES as _SIGNAL_STRATEGIES,
    SignalEngine as _SignalEngine,
    SignalSettingsError as _SignalSettingsError,
    SignalSettingsStore as _SignalSettingsStore,
)
from .history import INTERVALS_MS as HISTORY_INTERVALS_MS
from .history import HistoryError, HistoryStore
from .backtest import BacktestError, evaluate_parquet_backtest, evaluate_parquet_backtest_model
from .coin_stats import attach_champion_scores, build_coin_statistics, global_coin_leaderboard
from .stats_math import wilson_ci95_pct
from .paper_cycle import (PaperCycleError, PaperCycleStore, build_funnel,
                            decide_action, hold_reason)
from .baselines import (BaselineError, _load_history_columns, evaluate_parquet, evaluate_parquet_horizons,
                        evaluate_history_live_predictions, evaluate_parquet_live_predictions,
                        evaluate_parquet_per_bar,
                        evaluate_parquet_triple_barrier, evaluate_parquet_triple_barrier_model)
from .lab import LabError, evaluate_parquet_lab_race
from .signals import SignalsError, scan_top_signals
from .labels import LabelError
from .prediction_journal import (
    PredictionJournalError,
    PredictionJournalStore,
    build_baseline_record,
    build_horizon_record,
    build_labels_record,
    build_live_record,
    build_per_bar_record,
    build_backtest_record,
    build_triple_barrier_model_record,
)
from .recovery import reconcile as _reconcile_stores
from .execution import (
    PROTECTIVE_TRANSITIONS,
    InvalidTransitionError,
    Order,
    OrderState,
    ProtectiveState,
    validate_transition as _validate_protective_transition,
    parse_depth_levels,
    plan_book_walk,
)
from .environments import (
    ENVIRONMENT_SPECS,
    BnbReserve,
    EnvironmentError,
    assert_isolated as _environments_isolated,
    environment_paths as _environment_paths,
    validate_amount as _validate_env_amount,
    validate_environment_name as _validate_environment_name,
)
from .ledger import Ledger
from .instruments import (
    InstrumentRegistryStore,
    diff_snapshots as _diff_instrument_snapshots,
    parse_exchange_info as _parse_exchange_info,
)
from .resources import (
    BACKGROUND_TASKS_UK,
    GPU_MODE,
    GPU_NOTE_UK,
    PROFILES as RESOURCE_PROFILES,
    BackgroundGate,
    ResourceSettingsError,
    ResourceStore,
    detect_profile as _detect_resource_profile,
    ram_guard_allows,
    ram_reserve_gb,
)
from .prediction_log import (
    MODEL_VERSION as PREDICTION_MODEL_VERSION,
    PREDICTION_LOG_VERSION,
    PredictionLogError,
    PredictionLogStore,
    prediction_dedup_key,
)
from .dataset import DatasetError, DatasetStore
from .parquet_store import ParquetError, ParquetStore
from .selfcheck import build_selfcheck
from .storage import perform_cleanup, storage_report
from .notifications import STORE as _notification_store
from .limit_orders import (CANCELLED as LIMIT_CANCELLED, FILLED as LIMIT_FILLED,
                             PLACED as LIMIT_PLACED,
                           PLACED as LIMIT_PLACED, REJECTED as LIMIT_REJECTED,
                           LimitOrderError, LimitOrderStore, limit_order_payload,
                           new_limit_order)
from .protective import ProtectiveError, ProtectiveOrder, ProtectiveStore, new_order, position_risk_usdt
from .risk import (RiskConfig, RiskError, RiskStore, daily_loss_fraction, drawdown_fraction,
                   evaluate_entry, pearson_correlation)
from .wallet import (
    SNAPSHOT_NAME_RE,
    PaperTradeResult,
    TradeRecord,
    SpotPaperWallet,
    SpotWalletSnapshot,
    WalletError,
    default_data_dir,
    open_spot_paper_wallet,
)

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
    # AUD-01: SL/TP оцінюються backend-циклом незалежно від відкритої
    # сторінки інтерфейсу (раніше — лише на сторінці гаманця).
    protective_task = asyncio.create_task(_protective_background_loop())
    # 0.5.0: лімітні ордери оцінюються тим самим фоновим ритмом (30 с),
    # лише коли активні ордери стоять (як AUD-01 захисні).
    limit_task = asyncio.create_task(_limit_background_loop())
    # PRED-002 (0.1.88): фоновий live-цикл для серій, де користувач уже
    # запускав live-прогнози (nested: один прохід на хвилину, без спаму журналу).
    live_task = asyncio.create_task(_live_prediction_loop())
    # PAPER-001 (0.1.94): автономний paper-цикл — одна хвилина, лише коли
    # користувач сам увімкнув його в гаманці (за замовчуванням вимкнено).
    paper_task = asyncio.create_task(_paper_cycle_loop())
    # MY SIGNALS (0.2.89): сигнали формуються й оновлюються у фоні, навіть коли розділ закритий.
    signals_task = asyncio.create_task(_my_signals_loop())
    # 0.2.21: Parquet-експорт оновлюється сам у фоні, коли історія виросла
    # на >=1000 рядків після останнього експорту (інакше самоперевірка
    # тривожно червоніє і просить натиснути кнопку вручну).
    parquet_task = asyncio.create_task(_parquet_auto_refresh_loop())
    # 0.2.71: реєстр інструментів сам підтягує снапшот, коли порожній/старий.
    instruments_task = asyncio.create_task(_instruments_auto_sync_loop())
    # REC-001 (0.2.15): звірка при старті — після аварійного завершення
    # нові входи лишаються заблокованими, доки вердикт не чистий.
    # 0.2.70: НЕ чекаємо її тут. Холодна звірка синхронно читає обидва
    # журнали (після масового тренування — сотні тисяч рядків), і на
    # машині користувача це не вкладалося у бюджет старту оболонки:
    # backend убивали на півдорозі, програма не стартувала зовсім.
    # Семантика збережена: гейт купівлі без кешу рахує вердикт на вимогу
    # (_recovery_verdict), а ця фонова задача лише прогріває кеш.
    reconciliation_task = asyncio.ensure_future(asyncio.to_thread(_run_reconciliation))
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
        reconciliation_task.cancel()
        try:
            await reconciliation_task
        except asyncio.CancelledError:
            pass
        live_task.cancel()
        try:
            await live_task
        except asyncio.CancelledError:
            pass
        paper_task.cancel()
        try:
            await paper_task
        except asyncio.CancelledError:
            pass
        signals_task.cancel()
        try:
            await signals_task
        except asyncio.CancelledError:
            pass
        protective_task.cancel()
        try:
            await protective_task
        except asyncio.CancelledError:
            pass
        limit_task.cancel()
        try:
            await limit_task
        except asyncio.CancelledError:
            pass
        parquet_task.cancel()
        try:
            await parquet_task
        except asyncio.CancelledError:
            pass
        instruments_task.cancel()
        try:
            await instruments_task
        except asyncio.CancelledError:
            pass
        if watchdog is not None:
            watchdog.cancel()
            try:
                await watchdog
            except asyncio.CancelledError:
                pass
        await service.client.close()


app = FastAPI(title="Crypto AI Scalper Pro  2 Z API", version="0.2.94", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

logger = logging.getLogger(__name__)


@app.exception_handler(Exception)
async def _unhandled_exception_handler(request: Request, exc: Exception):
    """Never leak Starlette's plain-text 500 to the desktop shell.

    Electron parses every backend answer as JSON; a plain-text body made
    failures cryptic ("некоректний JSON"). Log the traceback locally and
    answer with an honest JSON 500 instead.
    """
    logger.exception("Необроблена помилка backend на %s", request.url.path)
    return JSONResponse(
        status_code=500,
        content={"detail": "Внутрішня помилка локального сервера. Спробуйте ще раз; "
                           "докладний запис збережено в журналі програми."},
    )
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


# --- Модуль ризиків (Stage 06, крок 1) ---
# Незалежний шлюз: читає знімок гаманця, але ніколи не пише в Ledger.
# Налаштування та якорі зберігаються в risk.json поруч із даними гаманця.
_risk_store: RiskStore | None = None
_risk_lock = threading.Lock()


def _get_risk_store() -> RiskStore:
    global _risk_store
    if _risk_store is None:
        with _risk_lock:
            if _risk_store is None:
                _risk_store = RiskStore(default_data_dir() / "risk.json")
    return _risk_store


# --- Захисні ордери SL/TP (Stage 06, крок 2) ---
_protective_store: ProtectiveStore | None = None
_protective_lock = threading.Lock()


def _get_protective_store() -> ProtectiveStore:
    global _protective_store
    if _protective_store is None:
        with _protective_lock:
            if _protective_store is None:
                _protective_store = ProtectiveStore(default_data_dir() / "protective.json")
    return _protective_store


_limit_store: LimitOrderStore | None = None
_limit_store_lock = threading.Lock()


def _get_limit_store() -> LimitOrderStore:
    global _limit_store
    if _limit_store is None:
        with _limit_store_lock:
            if _limit_store is None:
                _limit_store = LimitOrderStore(default_data_dir() / "limit_orders.json")
    return _limit_store


_fee_settings_store_instance: FeeSettingsStore | None = None
_fee_settings_lock = threading.Lock()


def _get_fee_settings_store() -> FeeSettingsStore:
    global _fee_settings_store_instance
    if _fee_settings_store_instance is None:
        with _fee_settings_lock:
            if _fee_settings_store_instance is None:
                _fee_settings_store_instance = FeeSettingsStore(
                    default_data_dir() / "fee_settings.json")
    return _fee_settings_store_instance


_signal_settings_store_instance: _SignalSettingsStore | None = None
_signal_settings_lock = threading.Lock()
_signal_engine_instance: _SignalEngine | None = None
_signal_engine_lock = threading.Lock()


def _get_signal_settings_store() -> _SignalSettingsStore:
    global _signal_settings_store_instance
    if _signal_settings_store_instance is None:
        with _signal_settings_lock:
            if _signal_settings_store_instance is None:
                _signal_settings_store_instance = _SignalSettingsStore(
                    default_data_dir() / "signal_settings.json")
    return _signal_settings_store_instance


def _get_signal_engine() -> _SignalEngine:
    global _signal_engine_instance
    if _signal_engine_instance is None:
        with _signal_engine_lock:
            if _signal_engine_instance is None:
                engine = _SignalEngine()
                engine.load(default_data_dir() / "my_signals.json")
                _signal_engine_instance = engine
    return _signal_engine_instance


def _current_fee_mode() -> str:
    """Збережений режим комісії; пошкоджений файл — гучний 500, не мовчазний фолбек."""
    try:
        return _get_fee_settings_store().get_mode()
    except FeeSettingsError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


async def _resolve_fee_kwargs(side: str, fee_mode: str | None = None) -> dict:
    """FEE-001 (0.7.0): kwargs комісії для гаманця за режимом.

    Явно переданий некоректний режим — 400. Пошкоджений файл налаштувань або
    недоступна свіжа ціна BNB — чесний відкат до USDT-комісії (фактичний
    актив комісії видно в payload угоди) + сповіщення, а не блокування торгів.
    """
    if fee_mode is not None:
        if fee_mode not in (_FEE_MODE_USDT, _FEE_MODE_BNB):
            raise HTTPException(status_code=400,
                                detail=f"Некоректний режим комісії: {fee_mode!r}. Доступні: USDT, BNB.")
        mode = fee_mode
    else:
        try:
            mode = _get_fee_settings_store().get_mode()
        except FeeSettingsError as exc:
            _notify("error", "fees", "Налаштування комісії пошкоджено",
                    f"{exc} Комісія тимчасово списується в USDT.",
                    dedup_key="fee-settings-corrupt", dedup_window_s=600.0)
            return {}
    if mode != _FEE_MODE_BNB:
        return {}
    try:
        _price, bid, ask = await _fresh_execution_prices("BNBUSDT", "BUY")
    except HTTPException:
        _notify("warn", "fees", "Ціна BNB недоступна — комісія у USDT",
                "Не вдалося отримати свіжу ціну BNB/USDT для конвертації комісії.",
                dedup_key="fee-bnb-price", dedup_window_s=600.0)
        return {}
    return {"fee_asset": FeeAsset.BNB,
            "bnb_quote_price": ask if side == "BUY" else bid,
            "bnb_price_source": "BINANCE_SPOT_TICKER_BNBUSDT",
            "bnb_price_as_of": datetime.now(timezone.utc).isoformat()}


def _fee_settings_payload() -> dict:
    return {"mode": _current_fee_mode(),
            "supported": [_FEE_MODE_USDT, _FEE_MODE_BNB],
            "bnb_discount": format(_simulation_fee_policy().bnb_discount, "f")}


# --- Історія свічок (Stage 07, крок 1) ---
_history_store: HistoryStore | None = None
_history_lock = threading.Lock()
_parquet_store: ParquetStore | None = None
_parquet_lock = threading.Lock()


def _get_history_store() -> HistoryStore:
    global _history_store
    if _history_store is None:
        with _history_lock:
            if _history_store is None:
                _history_store = HistoryStore(default_data_dir())
    return _history_store


_dataset_store: DatasetStore | None = None
_dataset_lock = threading.Lock()


def _get_dataset_store() -> DatasetStore:
    global _dataset_store
    if _dataset_store is None:
        with _dataset_lock:
            if _dataset_store is None:
                _dataset_store = DatasetStore(_get_parquet_store(), default_data_dir())
    return _dataset_store


def _get_parquet_store() -> ParquetStore:
    global _parquet_store
    if _parquet_store is None:
        with _parquet_lock:
            if _parquet_store is None:
                _parquet_store = ParquetStore(_get_history_store(), default_data_dir())
    return _parquet_store


_prediction_journal: PredictionJournalStore | None = None
_prediction_journal_lock = threading.Lock()


def _get_prediction_journal() -> PredictionJournalStore:
    global _prediction_journal
    if _prediction_journal is None:
        with _prediction_journal_lock:
            if _prediction_journal is None:
                _prediction_journal = PredictionJournalStore(default_data_dir())
    return _prediction_journal


_prediction_log: PredictionLogStore | None = None
_prediction_log_lock = threading.Lock()


_paper_cycle_store: PaperCycleStore | None = None
_paper_cycle_lock = threading.Lock()


def _get_paper_cycle_store() -> PaperCycleStore:
    global _paper_cycle_store
    if _paper_cycle_store is None:
        with _paper_cycle_lock:
            if _paper_cycle_store is None:
                _paper_cycle_store = PaperCycleStore(default_data_dir())
    return _paper_cycle_store


def _get_prediction_log() -> PredictionLogStore:
    global _prediction_log
    if _prediction_log is None:
        with _prediction_log_lock:
            if _prediction_log is None:
                _prediction_log = PredictionLogStore(default_data_dir())
    return _prediction_log


class WalletInitializeRequest(BaseModel):
    amount_usdt: str


class WalletTopupRequest(BaseModel):
    amount_usdt: str
    idempotency_key: str


class WalletResetRequest(BaseModel):
    confirm: bool
    idempotency_key: str


class WalletBuyRequest(BaseModel):
    symbol: str
    amount_usdt: str
    idempotency_key: str
    # Stage 06 step 2: optional protective levels attached to this buy.
    stop_loss_price: str | None = None
    take_profit_price: str | None = None
    # FEE-001 (0.7.0): явний режим комісії запиту; None — збережений у налаштуваннях.
    fee_mode: str | None = None


class WalletSellRequest(BaseModel):
    symbol: str
    quantity: str
    idempotency_key: str
    fee_mode: str | None = None  # FEE-001 (0.7.0)


class FeeSettingsRequest(BaseModel):
    mode: str  # USDT | BNB (FEE-001, 0.7.0)


class SignalSettingsRequest(BaseModel):
    # MY SIGNALS (0.2.89): частковий патч; валідація значень — у сторі.
    min_accuracy_pct: int | None = None
    notifications: dict | None = None


class WalletLimitOrderRequest(BaseModel):
    symbol: str
    side: str  # BUY | SELL
    limit_price: str
    amount_usdt: str | None = None  # BUY spend (fee included)
    quantity: str | None = None  # SELL base quantity


def _roundtrip_fee_pct() -> float | None:
    """DIAG-001k (0.2.82): round-trip taker-комісія у % за чинними
    симуляційними налаштуваннями (2 × taker_rate). None — не змогли."""
    try:
        return float(2 * _simulation_fee_policy().taker_rate * 100)
    except Exception:
        return None


def _simulation_fee_policy() -> FeePolicy:
    """Conditional Stage 05 assumptions from Master Specification §17.

    These are editable simulation parameters, NOT verified Binance tariffs.
    FEE-001 (0.7.0): комісія може сплачуватися в BNB зі знижкою bnb_discount
    за явного режиму в налаштуваннях (fee_settings), ціна BNB — свіжий тікер.
    """
    return FeePolicy(
        maker_rate=Decimal("0.001"),
        taker_rate=Decimal("0.001"),
        bnb_discount=Decimal("0.25"),  # FEE-001: симуляційне припущення знижки за BNB-комісію
        assumption_source="Master Specification V3.0 §17 conditional Spot defaults (simulation assumptions, not Binance tariffs)",
        as_of=datetime.now(timezone.utc).date().isoformat(),
    )


def _wallet_payload(snapshot: SpotWalletSnapshot, fee_mode: str = "USDT") -> dict:
    policy = _simulation_fee_policy()
    # AUD-04: єдине визначення — чистий результат ЗАКРИТИХ частин угод
    # (сума realized_net по історії). Вхідні комісії відкритих позицій
    # лежать окремо в buy_fees_open_usdt і визнаються при закритті.
    net_result = snapshot.net_result_closed_usdt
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
        "net_result_closed_usdt": format(snapshot.net_result_closed_usdt, "f"),
        "buy_fees_open_usdt": format(snapshot.buy_fees_open_usdt, "f"),
        "fee_payment_mode": fee_mode,
        "bnb_fees_paid": format(snapshot.bnb_fees_paid, "f"),
        "topups_total_usdt": format(snapshot.topups_total_usdt, "f"),
        "fee_assumptions": {
            "maker_rate": format(policy.maker_rate, "f"),
            "taker_rate": format(policy.taker_rate, "f"),
            "bnb_discount": format(policy.bnb_discount, "f"),
            "source": policy.assumption_source,
            "as_of": policy.as_of,
            "note": "Умовні параметри симуляції за §17 специфікації; це не перевірені тарифи Binance.",
        },
    }


def _notify(level: str, category: str, title: str, detail: str = "", *,
            dedup_key: str | None = None, dedup_window_s: float = 60.0) -> None:
    """NOTIFY-001 (0.6.0): записати сповіщення; ніколи не ламає торгові шляхи."""
    try:
        _notification_store.emit(level, category, title, detail,
                                 dedup_key=dedup_key, dedup_window_s=dedup_window_s)
    except Exception:
        pass


def _notify_trade(result: PaperTradeResult) -> None:
    """Успішне виконання → success-сповіщення (усі шляхи йдуть через _trade_payload)."""
    key = result.idempotency_key or ""
    if key.startswith("limit-"):
        category = "limit"
    elif key.startswith("protective-"):
        category = "protective"
    elif key.startswith("paper-cycle:"):
        category = "cycle"
    else:
        category = "trade"
    word = "Куплено" if result.side == "BUY" else "Продано"
    _notify("success", category, f"{word} {result.symbol}",
            f"{format(result.quantity, 'f')} за {format(result.price, 'f')} USDT "
            f"· комісія {format(result.fee_usdt, 'f')} USDT",
            dedup_key=key or None, dedup_window_s=120.0)


def _notify_execution_error(key: str, exc: BaseException) -> None:
    """Ручне виконання впало → error-сповіщення; цикл звітує сам (його ключі пропускаємо)."""
    if key.startswith("paper-cycle:"):
        return
    if isinstance(exc, HTTPException) and exc.status_code == 422:
        return  # помилка форми — інтерфейс покаже її без звуку
    detail = str(getattr(exc, "detail", "") or exc)[:300]
    _notify("error", "trade", "Угоду не виконано", detail,
            dedup_key=f"exec-error:{key}", dedup_window_s=120.0)


def _trade_payload(result: PaperTradeResult) -> dict:
    if not result.replayed:
        _notify_trade(result)
    return {
        "side": result.side,
        "symbol": result.symbol,
        "price": format(result.price, "f"),
        "quantity": format(result.quantity, "f"),
        "gross_notional_usdt": format(result.gross_notional_usdt, "f"),
        "fee_usdt": format(result.fee_usdt, "f"),
        "fee_rate": format(result.fee_rate, "f"),
        "fee_asset": result.fee_asset,
        "fee_bnb": format(result.fee_bnb, "f"),
        "cash_change_usdt": format(result.cash_change_usdt, "f"),
        "cost_basis_released_usdt": format(result.cost_basis_released_usdt, "f") if result.cost_basis_released_usdt is not None else None,
        "realized_gross_pnl_usdt": format(result.realized_gross_pnl_usdt, "f") if result.realized_gross_pnl_usdt is not None else None,
        "idempotency_key": result.idempotency_key,
        "replayed": result.replayed,
        "mode": "PAPER_ONLY",
    }


def _trade_record_payload(record: TradeRecord) -> dict:
    fmt = lambda value: format(value, "f") if value is not None else None
    return {
        "side": record.side,
        "symbol": record.symbol,
        "price": format(record.price, "f"),
        "quantity": format(record.quantity, "f"),
        "gross_notional_usdt": format(record.gross_notional_usdt, "f"),
        "fee_usdt": format(record.fee_usdt, "f"),
        "fee_asset": record.fee_asset,
        "fee_bnb": format(record.fee_bnb, "f"),
        "cash_change_usdt": format(record.cash_change_usdt, "f"),
        "cost_basis_released_usdt": fmt(record.cost_basis_released_usdt),
        "realized_gross_pnl_usdt": fmt(record.realized_gross_pnl_usdt),
        "realized_net_pnl_usdt": fmt(record.realized_net_pnl_usdt),
        "realized_pnl_pct": fmt(record.realized_pnl_pct),
        "allocated_buy_fee_usdt": fmt(record.allocated_buy_fee_usdt),
        "created_at": record.created_at,
        "idempotency_key": record.idempotency_key,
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
            if not expected or not hmac.compare_digest(supplied, expected):
                return JSONResponse({"detail": "Локальна сесія не авторизована."}, status_code=401)
        origin = request.headers.get("origin")
        if origin and origin not in ALLOWED_ORIGINS:
            return JSONResponse({"detail": "Запит з неперевіреного джерела заблоковано."}, status_code=403)
    return await call_next(request)


@app.get("/api/health")
async def health():
    return {"status": "ok", "app": "Crypto AI Scalper Pro  2 Z", "version": app.version, "trading_mode": "PAPER_ONLY"}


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


def _gpu_metrics() -> dict:
    """NVIDIA GPU load/VRAM via nvidia-smi when available; honest Nones otherwise.

    Fixed argument list, no shell. Percent values are display-only system
    telemetry (never financial data).
    """
    empty = {"gpu": "Не перевірено", "gpu_percent": None, "vram_percent": None,
             "vram_used_mb": None, "vram_total_mb": None}
    query = ["--query-gpu=name,utilization.gpu,memory.used,memory.total",
             "--format=csv,noheader,nounits"]
    try:
        result = subprocess.run(
            ["nvidia-smi", *query],
            capture_output=True, text=True, timeout=3, check=False,
        )
    except FileNotFoundError:
        # Windows: nvidia-smi usually lives in System32 even when the
        # backend process PATH does not include it.
        if not sys.platform.startswith("win"):
            return empty
        try:
            result = subprocess.run(
                [r"C:\Windows\System32\nvidia-smi.exe", *query],
                capture_output=True, text=True, timeout=3, check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return empty
    except (OSError, subprocess.TimeoutExpired):
        return empty
    if result.returncode != 0 or not result.stdout.strip():
        return empty
    parts = [part.strip() for part in result.stdout.strip().splitlines()[0].split(",")]
    if len(parts) != 4:
        return empty

    def _int_or_none(text: str) -> int | None:
        try:
            return int(float(text))
        except (TypeError, ValueError):
            return None

    gpu_raw = _int_or_none(parts[1])
    gpu_percent = max(0, min(100, gpu_raw)) if gpu_raw is not None else None
    used_mb = _int_or_none(parts[2])
    total_mb = _int_or_none(parts[3])
    if total_mb is not None and total_mb <= 0:
        total_mb = None
    vram_percent = None
    if used_mb is not None and total_mb:
        vram_percent = max(0, min(100, round(used_mb / total_mb * 100)))
    return {"gpu": parts[0], "gpu_percent": gpu_percent, "vram_percent": vram_percent,
            "vram_used_mb": used_mb, "vram_total_mb": total_mb}


# --- Ресурсні профілі (RES-001, 0.2.16): пріоритети завдань ---
# Інтерактивні шляхи (ціни, гаманець, захисні виходи) слотів гейта ніколи
# не беруть; важкі фонові задачі йдуть через _run_heavy (ліміт паралельності
# профілю + RAM-guard перед стартом).
_resource_store: ResourceStore | None = None
_resource_store_lock = threading.Lock()
_resource_gate: BackgroundGate | None = None
_resource_gate_lock = threading.Lock()


def _get_resource_store() -> ResourceStore:
    global _resource_store
    if _resource_store is None:
        with _resource_store_lock:
            if _resource_store is None:
                _resource_store = ResourceStore(default_data_dir() / "resources.json")
    return _resource_store


def _hardware_summary() -> dict:
    try:
        cores = psutil.cpu_count(logical=True) or os.cpu_count() or 1
    except Exception:
        cores = os.cpu_count() or 1
    ram_total = ram_available = None
    try:
        memory = psutil.virtual_memory()
        ram_total = round(memory.total / 1024**3, 2)
        ram_available = round(memory.available / 1024**3, 2)
    except Exception:
        pass
    return {"cpu_count": int(cores), "ram_total_gb": ram_total,
            "ram_available_gb": ram_available}


def _effective_resource_profile(hardware: dict | None = None) -> tuple[str, str]:
    saved = _get_resource_store().get_profile()
    if saved is not None:
        return saved, "saved"
    hw = hardware or _hardware_summary()
    return _detect_resource_profile(hw["cpu_count"], hw["ram_total_gb"] or 0), "auto"


def _get_resource_gate() -> BackgroundGate:
    global _resource_gate
    workers = RESOURCE_PROFILES[_effective_resource_profile()[0]]["background_workers"]
    with _resource_gate_lock:
        if _resource_gate is None or _resource_gate.workers != workers:
            _resource_gate = BackgroundGate(workers)
        return _resource_gate


def _enforce_ram_guard() -> None:
    profile, _source = _effective_resource_profile()
    hw = _hardware_summary()
    total, available = hw["ram_total_gb"], hw["ram_available_gb"]
    if total and available is not None and not ram_guard_allows(profile, total, available):
        reserve = ram_reserve_gb(profile, total)
        pct = RESOURCE_PROFILES[profile]["ram_reserve_pct"]
        label = RESOURCE_PROFILES[profile]["label_uk"]
        raise HTTPException(
            status_code=409,
            detail=("[RESOURCE_GUARD] Важку задачу зупинено ресурсним профілем: "
                    f"вільно {available:.1f} ГБ із {total:.1f} ГБ, а профіль «{label}» "
                    f"тримає резерв {reserve:.1f} ГБ ({pct}% памʼяті). Звільніть памʼять "
                    "або оберіть легший профіль у «Стан системи»."))


def _run_heavy(fn, *args, **kwargs):
    """Run a CPU-heavy background job under the resource gate (RES-001)."""
    gate = _get_resource_gate()
    gate.acquire()
    try:
        _enforce_ram_guard()
        return fn(*args, **kwargs)
    finally:
        gate.release()


def _resources_payload(gpu: dict) -> dict:
    hw = _hardware_summary()
    profile, source = _effective_resource_profile(hw)
    total = hw["ram_total_gb"] or 0
    profiles = {}
    for name, info in RESOURCE_PROFILES.items():
        profiles[name] = {**info, "ram_reserve_gb": ram_reserve_gb(name, total)}
    return {
        "profile": profile,
        "profile_source": source,
        "saved_profile": _get_resource_store().get_profile(),
        "suggested_profile": _detect_resource_profile(hw["cpu_count"], total),
        "profiles": profiles,
        "background_workers": RESOURCE_PROFILES[profile]["background_workers"],
        "background_active": _get_resource_gate().active_count,
        "ram_reserve_gb": ram_reserve_gb(profile, total),
        "ram_guard_blocked": not ram_guard_allows(profile, total, hw["ram_available_gb"] or 0),
        "hardware": {**hw, "gpu": gpu.get("gpu"), "vram_total_mb": gpu.get("vram_total_mb")},
        "gpu_mode": GPU_MODE,
        "gpu_note": GPU_NOTE_UK,
        "background_tasks": BACKGROUND_TASKS_UK,
        "interactive_note": ("Ціни, гаманець і продажі ніколи не чекають "
                               "у черзі за важкими задачами."),
    }


def _resources_selfcheck_state() -> dict:
    hw = _hardware_summary()
    profile, _source = _effective_resource_profile(hw)
    total = hw["ram_total_gb"] or 0
    return {
        "profile": profile,
        "label_uk": RESOURCE_PROFILES[profile]["label_uk"],
        "background_workers": RESOURCE_PROFILES[profile]["background_workers"],
        "ram_reserve_gb": ram_reserve_gb(profile, total),
        "ram_available_gb": hw["ram_available_gb"],
        "blocked": not ram_guard_allows(profile, total, hw["ram_available_gb"] or 0),
    }


@app.get("/api/system/resources")
async def system_resources():
    """RES-001 (0.2.16): effective profile, hardware tiers, gate state."""
    gpu = await asyncio.to_thread(_gpu_metrics)
    return await asyncio.to_thread(_resources_payload, gpu)


@app.post("/api/system/resources/settings")
async def system_resources_settings(payload: dict | None = None):
    """RES-001: save the chosen profile ({"profile": "eco|balanced|full"})."""
    if not isinstance(payload, dict) or set(payload) != {"profile"}:
        raise HTTPException(
            status_code=422,
            detail='Тіло має бути рівно {"profile": "eco" | "balanced" | "full"}.')
    raw = payload.get("profile")
    try:
        await asyncio.to_thread(_get_resource_store().set_profile, raw)
    except ResourceSettingsError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    gpu = await asyncio.to_thread(_gpu_metrics)
    return await asyncio.to_thread(_resources_payload, gpu)


# --- Реєстр інструментів (INSTRUMENT-001, 0.2.17) ---
# Append-only снапшоти exchangeInfo: лістинги/делістинги/фільтри в часі.
_instrument_registry: InstrumentRegistryStore | None = None
_instrument_registry_lock = threading.Lock()


def _get_instrument_registry() -> InstrumentRegistryStore:
    global _instrument_registry
    if _instrument_registry is None:
        with _instrument_registry_lock:
            if _instrument_registry is None:
                _instrument_registry = InstrumentRegistryStore(
                    default_data_dir() / "instruments.jsonl")
    return _instrument_registry


def _sync_instrument_snapshot(records: list[dict], recorded_at_ms: int) -> tuple[int, int | None, dict]:
    store = _get_instrument_registry()
    prev_ts, prev_map = store.latest_snapshot()
    written = store.record_snapshot(records, recorded_at_ms)
    diff = _diff_instrument_snapshots(
        prev_map, {record["symbol"]: record for record in records})
    return written, prev_ts, diff


@app.post("/api/system/instruments/sync")
async def instruments_sync(payload: dict | None = None):
    """INSTRUMENT-001: fetch exchangeInfo and append a point-in-time snapshot."""
    try:
        raw = await _market_service().exchange_info()
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail=f"Не вдалося отримати exchangeInfo з Binance: {type(exc).__name__}: {exc}"[:300],
        ) from exc
    records = _parse_exchange_info(raw)
    if not records:
        raise HTTPException(
            status_code=503,
            detail="Binance повернув порожній список інструментів — снапшот не записано.")
    recorded_at_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    written, prev_ts, diff = await asyncio.to_thread(
        _sync_instrument_snapshot, records, recorded_at_ms)
    return {
        "recorded_at_ms": recorded_at_ms,
        "symbols": len(records),
        "written": written,
        "previous_snapshot_at_ms": prev_ts,
        "diff": diff,
    }


@app.get("/api/system/instruments/status")
async def instruments_status():
    """INSTRUMENT-001: registry coverage (symbols/snapshots/invalid lines)."""
    return await asyncio.to_thread(_get_instrument_registry().status)


_INSTRUMENTS_SYNC_FRESH_MS = 86_400_000  # 0.2.71: снапшот свіжий добу
_INSTRUMENTS_AUTO_INTERVAL_S = 86_400.0  # 0.2.71: перевірка раз на добу


def _instruments_sync_due(status: dict, now_ms: int) -> bool:
    """0.2.71: автосинк потрібен, коли реєстр порожній або снапшот старий."""
    if not status.get("records"):
        return True
    last = status.get("last_recorded_at_ms")
    if last is None:
        return True
    try:
        return now_ms - int(last) >= _INSTRUMENTS_SYNC_FRESH_MS
    except (TypeError, ValueError):
        return True


async def _instruments_auto_sync_loop() -> None:
    """0.2.71: реєстр інструментів синхронізується сам у фоні.

    Раніше снапшот існував лише після ручної кнопки, тож самоперевірка
    вічно попереджала «Реєстр порожній» на свіжих установках (діагностика
    користувача 0.2.70). Тепер: порожній/старий реєстр підтягується сам
    при старті й далі раз на добу; помилки ковтаються (фонова зручність,
    ручна кнопка в «Стан системи» лишається і працює як раніше).
    """
    while True:
        try:
            status = await asyncio.to_thread(_get_instrument_registry().status)
            now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
            if _instruments_sync_due(status, now_ms):
                raw = await _market_service().exchange_info()
                records = _parse_exchange_info(raw)
                if records:
                    await asyncio.to_thread(
                        _sync_instrument_snapshot, records, now_ms)
        except Exception:
            pass  # наступна перевірка повторить; цикл не має права вбити застосунок
        await asyncio.sleep(_INSTRUMENTS_AUTO_INTERVAL_S)


@app.get("/api/system/instruments/{symbol}")
async def instrument_info(symbol: str):
    """INSTRUMENT-001: point-in-time facts for one symbol."""
    cleaned = symbol.strip().upper()
    if not is_usdt_pair(cleaned):
        raise HTTPException(
            status_code=422,
            detail=f"Непідтримуваний символ: {symbol!r}. Потрібна одна USDT-пара (напр. BTCUSDT).")
    store = _get_instrument_registry()

    def _collect() -> tuple[dict | None, dict | None, list[dict]]:
        return (store.latest_as_of(cleaned), store.first_seen(cleaned),
                store.history(cleaned, limit=10))

    latest, first, history = await asyncio.to_thread(_collect)
    if latest is None:
        raise HTTPException(
            status_code=404,
            detail=(f"Символ {cleaned} ще не траплявся в жодному снапшоті реєстру. "
                    "Натисніть «Синхронізувати реєстр інструментів» у «Стан системи»."))
    return {
        "symbol": cleaned,
        "first_seen": first,
        "latest": latest,
        "history": history,
        "note": ("Записи — лише те, що Binance повідомляв у моментах синхронізацій; "
                 "між ними зміни не фіксуються."),
    }


def _safe_disk_usage(path: str):
    """disk_usage that survives a not-yet-created data directory (RA-14).

    On a cold start (or a clean CI HOME) the data dir may not exist yet;
    measuring the nearest existing parent still describes the same
    volume in practice, instead of failing the whole status payload.
    """
    try:
        return psutil.disk_usage(path)
    except Exception:
        candidate = Path(path)
        while not candidate.exists() and candidate.parent != candidate:
            candidate = candidate.parent
        try:
            return psutil.disk_usage(str(candidate))
        except Exception:
            return None


@app.get("/api/system/status")
async def system_status():
    # RA-14 (0.2.51): кожна група метрик деградує окремо. Раніше один
    # виняток (напр., disk_usage на відсутньому каталозі даних) обнуляв
    # УСЮ панель — CPU/RAM/GPU зникали через диск.
    payload: dict = {
        "cpu_percent": None,
        "ram_used_gb": None,
        "ram_total_gb": None,
        "disk_free_gb": None,
        "disk_total_gb": None,
        "disk_drive": None,
        "data_dir": str(default_data_dir()),
        "program_disk_free_gb": None,
        "program_disk_total_gb": None,
        "program_disk_drive": None,
        "disk_min_free_gb": None,
        "disk_reserve_ok": None,
        "gpu": "Не перевірено",
        "gpu_percent": None,
        "vram_percent": None,
        "vram_used_mb": None,
        "vram_total_mb": None,
        "poll_interval_seconds": service.poll_interval_seconds,
        "stale_after_seconds": service.stale_after_seconds,
    }
    try:
        memory = psutil.virtual_memory()
        payload["ram_used_gb"] = round(memory.used / 1024**3, 2)
        payload["ram_total_gb"] = round(memory.total / 1024**3, 2)
    except Exception:
        pass
    try:
        # A blocking sample avoids psutil's synthetic 0.0 on its first call.
        payload["cpu_percent"] = await asyncio.to_thread(psutil.cpu_percent, interval=0.1)
    except Exception:
        pass
    # 0.1.83: міряємо той самий том, що й самоперевірка (каталог даних),
    # а не cwd процесу — інакше панель і перевірка показували різне.
    disk = _safe_disk_usage(str(default_data_dir()))
    if disk is not None:
        payload["disk_free_gb"] = round(disk.free / 1024**3, 2)
        payload["disk_total_gb"] = round(disk.total / 1024**3, 2)
        payload["disk_drive"] = Path(str(default_data_dir())).drive or None
    # 0.1.90: окремо — том із файлами програми (cwd), бо дані й програма
    # можуть жити на різних дисках (напр. дані на C:, програма на F:).
    program_disk = _safe_disk_usage(os.getcwd())
    if program_disk is not None:
        payload["program_disk_free_gb"] = round(program_disk.free / 1024**3, 2)
        payload["program_disk_total_gb"] = round(program_disk.total / 1024**3, 2)
        payload["program_disk_drive"] = Path(os.getcwd()).drive or None
    try:
        payload.update(await asyncio.to_thread(_gpu_metrics))
    except Exception:
        pass
    try:  # STOR-001 (0.4.0): резерв диска — окрема група, деградує сама (RA-14).
        store = _get_history_store()
        payload["disk_min_free_gb"] = round(store.min_free_bytes / 1024**3, 2)
        free = store.free_bytes()
        payload["disk_reserve_ok"] = None if free is None else free >= store.min_free_bytes
    except Exception:
        pass
    return payload


@app.get("/api/market/symbols")
async def symbols():
    return {"symbols": list(SYMBOLS), "market": "SPOT", "quote_asset": "USDT", "source": "Binance Spot public REST API"}


def _market_service() -> MarketService:
    # Справжній сервіс — модульна змінна `service` (як в інших маршрутах);
    # app.state.market_service існував лише як тестовий гачок. Раніше за його
    # відсутності універс мовчки падав у fallback (знайдено за скріншотом
    # користувача: «market service недоступний»).
    return getattr(app.state, "market_service", None) or service


@app.get("/api/system/selfcheck")
async def system_selfcheck(force: bool = False):
    """Plain-language diagnostics: what is broken and what to do (0.1.47).

    DIAG-001p (0.2.86): результат кешується на 45 с під single-flight —
    авто-переперевірка панелі кожні 30 с раніше щоразу ганяла повний
    прохід сховищ і під навантаженням зривала бюджет мосту («Стан
    системи» вічно «перевіряємо…»). Ручне «Перевірити ще раз» — force=1."""
    cache = getattr(app.state, "_selfcheck_cache", None)
    if cache is None:
        cache = app.state._selfcheck_cache = {"at": 0.0, "result": None}
    lock = getattr(app.state, "_selfcheck_lock", None)
    if lock is None:
        lock = app.state._selfcheck_lock = asyncio.Lock()
    if not force and cache["result"] is not None \
            and time.monotonic() - cache["at"] < 45.0:
        return cache["result"]
    async with lock:
        if not force and cache["result"] is not None \
                and time.monotonic() - cache["at"] < 45.0:
            return cache["result"]
        try:
            wallet = _get_wallet()
        except Exception:  # діагностика покаже це як помилку перевірки гаманця
            wallet = None
        result = await build_selfcheck(
        market_service=_market_service(),
        wallet=wallet,
        history_store=_get_history_store(),
        parquet_store=_get_parquet_store(),
        dataset_store=_get_dataset_store(),
        recovery_state=await asyncio.to_thread(_recovery_verdict),
        resources_state=await asyncio.to_thread(_resources_selfcheck_state),
        instruments_state=await asyncio.to_thread(_get_instrument_registry().status),
            environments_state=await asyncio.to_thread(
                lambda: {"isolated": _environments_isolated(
                    _environment_paths(default_data_dir()))}),
            data_dir=default_data_dir(),
        )
        cache.update({"at": time.monotonic(), "result": result})
        return result


@app.get("/api/notifications")
async def notifications_list(after_id: int = 0, limit: int = 50):
    """NOTIFY-001 (0.6.0): кільце сповіщень для polling інтерфейсу (тостів/звуку)."""
    return _notification_store.list_after(after_id, max(1, min(limit, 200)))


@app.post("/api/notifications/test")
async def notifications_test():
    """NOTIFY-001: тестове сповіщення для перевірки каналу та звуку в UI."""
    item = _notification_store.emit(
        "info", "system", "Тестове сповіщення",
        "Так виглядатимуть сповіщення програми (розділ «Налаштування» → «Сповіщення»).",
        dedup_key=f"test-{uuid4().hex}")
    return item


@app.get("/api/system/storage")
async def system_storage():
    """STOR-001 (0.4.0): бюджет/резерв диска + сухий план безпечної очистки."""
    return await asyncio.to_thread(
        storage_report, default_data_dir(), _get_history_store(), _get_parquet_store())


@app.post("/api/system/storage/cleanup")
async def system_storage_cleanup(payload: dict | None = None):
    """STOR-001: очистка ЛИШЕ похідних даних; без apply=true — сухий звіт."""
    if not isinstance(payload, dict) or not set(payload) <= {"apply", "include_unpinned_parquet"}:
        raise HTTPException(
            status_code=422,
            detail='Тіло може містити лише {"apply": bool, "include_unpinned_parquet": bool}.')
    apply_flag = payload.get("apply", False)
    unpinned = payload.get("include_unpinned_parquet", False)
    if not isinstance(apply_flag, bool) or not isinstance(unpinned, bool):
        raise HTTPException(
            status_code=422,
            detail='apply та include_unpinned_parquet мають бути булевими.')
    if not apply_flag:
        return await asyncio.to_thread(
            storage_report, default_data_dir(), _get_history_store(), _get_parquet_store(),
            include_unpinned_parquet=unpinned)
    return await asyncio.to_thread(
        perform_cleanup, default_data_dir(), _get_history_store(), _get_parquet_store(),
        include_unpinned_parquet=unpinned)


@app.get("/api/market/universe")
async def universe():
    """All TRADING Spot USDT pairs from Binance exchangeInfo (Stage 07).

    Falls back to the featured five when Binance is unreachable — flagged
    via `source` (BINANCE_EXCHANGEINFO_CACHE / FALLBACK_FEATURED_5).
    """
    return await _market_service().universe()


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
        # Display path: a thin pair whose last trade is older than the
        # execution-grade 15 s still shows its last price, marked STALE.
        # Execution/protective paths keep the strict ticker() untouched.
        return await service.ticker(symbol, for_display=True)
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


@app.get("/api/market/universe-tickers")
async def universe_tickers():
    """All USDT pairs' 24h tickers for overview filters (display only)."""
    try:
        return await service.universe_tickers()
    except BinanceRateLimitError as exc:
        raise HTTPException(
            status_code=503,
            detail=str(exc),
            headers={"Retry-After": str(exc.retry_after_seconds)},
        ) from exc
    except (httpx.HTTPError, BinanceAPIError, KeyError, TypeError, ValueError) as exc:
        raise HTTPException(status_code=503, detail="Не вдалося отримати 24-годинні дані Binance для всього універсу. Спробуйте ще раз.") from exc


@app.get("/api/market/scanner")
async def market_scanner(period: str = Query("7d"), refresh: bool = False):
    """Stage 09 scanner: зміна ціни за закритими свічками по універсу (0.1.92).

    Display-only огляд для пошуку цікавих монет; жоден торговий шлях
    ці дані не використовує, і сигналом вони не є.
    """
    if period not in SCANNER_PERIODS:
        raise HTTPException(status_code=422, detail="Період сканера має бути одним із: 1h, 7d, 30d.")
    try:
        return await _market_service().scanner(period, refresh=refresh)
    except BinanceRateLimitError as exc:
        raise HTTPException(
            status_code=503,
            detail=str(exc),
            headers={"Retry-After": str(exc.retry_after_seconds)},
        ) from exc
    except (httpx.HTTPError, BinanceAPIError, KeyError, TypeError, ValueError) as exc:
        raise HTTPException(status_code=503, detail="Не вдалося зібрати дані сканера з Binance. Спробуйте ще раз трохи згодом.") from exc


@app.get("/api/market/candles/{symbol}")
async def candles(symbol: str, interval: str = Query("1m"), limit: int = Query(100, ge=10, le=500)):
    try:
        snapshot = await service.client._get_candle_snapshot(symbol.upper(), interval, limit)
        # DIAG-001i: запис закритих свічок — фоном, відповідь НЕ чекає на
        # лок історії. Раніше await у потоці: поки перший статус/selfcheck
        # хешував історію під локом, запис чекав, і графік висів на
        # «Завантажуємо свічки» до 30-с таймауту оболонки, хоча Binance
        # відповідав за ~0,4 с. Persist лишається best-effort.
        _schedule_chart_persist(symbol.upper(), interval, snapshot.get("candles") or [])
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


# DIAG-001r (0.2.88): display-кеш снапшоту гаманця за токеном голови
# журналу (TTL 30 с). wallet/status і protective/status опитувалися
# кожні кілька секунд і кожен перечитував+аудитив увесь журнал угод
# (подвійна робота на кожен тік). Кеш — лише для статусних payload'ів:
# кожен post у журнал змінює токен (стан після угод одразу свіжий),
# а торгові/ризикові шляхи викликають wallet.snapshot() напряму
# (повний свіжий аудит) і кеш не зачіпають.
_WALLET_SNAPSHOT_CACHE: dict = {"wallet": None, "token": None, "at": 0.0, "snapshot": None}
_WALLET_SNAPSHOT_CACHE_LOCK = threading.Lock()


def _wallet_snapshot_cached():
    wallet = _get_wallet()
    token = wallet.ledger_head_token()
    now = time.monotonic()
    with _WALLET_SNAPSHOT_CACHE_LOCK:
        # Ідентичність гаманця в ключі: різні леджери можуть збігатися за
        # (count, max id) — чужий снапшот ніколи не віддається.
        if _WALLET_SNAPSHOT_CACHE["snapshot"] is not None \
                and _WALLET_SNAPSHOT_CACHE.get("wallet") is wallet \
                and _WALLET_SNAPSHOT_CACHE["token"] == token \
                and now - _WALLET_SNAPSHOT_CACHE["at"] < 30.0:
            return _WALLET_SNAPSHOT_CACHE["snapshot"]
    snapshot = wallet.snapshot()
    with _WALLET_SNAPSHOT_CACHE_LOCK:
        _WALLET_SNAPSHOT_CACHE.update(
            {"wallet": wallet, "token": token, "at": now, "snapshot": snapshot})
    return snapshot


@app.get("/api/wallet/trades")
async def wallet_trades():
    """Executed paper trades from the journal, newest first (history UI)."""
    try:
        # 0.2.46: читання журналу — у потоці, не на event loop (як
        # protective/status із 0.2.40): під фоновим навантаженням саме
        # синхронні читання гаманця ловили тайм-аути оболонки.
        records = await asyncio.to_thread(_get_wallet().trade_history)
    except WalletError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except OSError as exc:
        raise HTTPException(status_code=503, detail="Не вдалося відкрити локальний журнал віртуального гаманця.") from exc
    return {"trades": [_trade_record_payload(record) for record in records],
            "count": len(records), "mode": "PAPER_ONLY"}


@app.get("/api/wallet/fee-settings")
async def fee_settings_get():
    return _fee_settings_payload()


@app.post("/api/wallet/fee-settings")
async def fee_settings_set(payload: FeeSettingsRequest):
    try:
        _get_fee_settings_store().set_mode(payload.mode)
    except FeeSettingsError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _fee_settings_payload()


def _signal_settings_payload() -> dict:
    settings = _get_signal_settings_store().get()
    return {**settings, "gate_min_scored": _SIGNAL_GATE_MIN_SCORED,
            "intervals": list(_SIGNAL_INTERVALS)}


@app.get("/api/signals/settings")
async def signals_settings_get():
    return _signal_settings_payload()


@app.post("/api/signals/settings")
async def signals_settings_set(payload: SignalSettingsRequest):
    patch_body: dict = {}
    if payload.min_accuracy_pct is not None:
        patch_body["min_accuracy_pct"] = payload.min_accuracy_pct
    if payload.notifications is not None:
        patch_body["notifications"] = payload.notifications
    try:
        _get_signal_settings_store().update(patch_body)
    except _SignalSettingsError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _signal_settings_payload()


@app.get("/api/signals")
async def signals_list():
    engine = _get_signal_engine()
    view = await asyncio.to_thread(engine.view)
    settings = _get_signal_settings_store().get()
    return {
        **view,
        "signals": [_my_signals.public_signal(s) for s in view["signals"]],
        "history": [_my_signals.public_signal(s) for s in view["history"]],
        "min_accuracy_pct": settings["min_accuracy_pct"],
        "gate_min_scored": _SIGNAL_GATE_MIN_SCORED,
        "assumptions": {
            "sl_atr_mult": _my_signals.SL_ATR_MULT,
            "tp1_atr_mult": _my_signals.TP1_ATR_MULT,
            "tp2_atr_mult": _my_signals.TP2_ATR_MULT,
            "expiry_bars": _my_signals.EXPIRY_BARS,
            "fee_roundtrip_pct": _my_signals.FEE_ROUNDTRIP_PCT,
            "slippage_per_side_pct": _my_signals.SLIPPAGE_PER_SIDE_PCT,
        },
    }


@app.get("/api/signals/voting")
async def signals_voting(symbol: str = "BTCUSDT", interval: str = "1m"):
    if interval not in _SIGNAL_INTERVALS:
        raise HTTPException(
            status_code=422,
            detail=f"Інтервал сигналу має бути одним із {', '.join(_SIGNAL_INTERVALS)}.")
    settings = _get_signal_settings_store().get()
    threshold = settings["min_accuracy_pct"]

    def _compute():
        log = _get_prediction_log()
        latest = {name: log.latest_predictions(name) for name in _SIGNAL_STRATEGIES}
        joint = log.per_joint_stats()
        ready = bool(joint.get("ready"))
        gate = _my_signals.build_gate(joint.get("cells") or [], ready, threshold)
        rows = _my_signals.voting_table(symbol, interval, latest, gate, ready, threshold,
                                        _my_signals.now_ms())
        return rows, ready

    try:
        rows, ready = await asyncio.to_thread(_compute)
    except Exception as exc:
        raise HTTPException(
            status_code=503, detail=f"Не вдалося порахувати право голосу моделей: {exc}") from exc
    return {
        "symbol": symbol, "interval": interval, "rows": rows, "gate_ready": ready,
        "admitted_count": sum(1 for row in rows if row["admitted"]),
        "min_accuracy_pct": threshold, "gate_min_scored": _SIGNAL_GATE_MIN_SCORED,
    }


@app.get("/api/wallet/status")
async def wallet_status():
    try:
        # 0.2.46: snapshot() перечитує весь журнал угод — у потоці, щоб він
        # не блокував event loop (ціни/свічки/heartbeat) під навантаженням.
        return await asyncio.to_thread(
            lambda: _wallet_payload(_wallet_snapshot_cached(), _current_fee_mode()))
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
        snapshot = _get_wallet().initialize(amount)
    except WalletError as exc:
        # Повторна ініціалізація іншою сумою або заблокований журнал: не
        # змінюємо баланс мовчки, чесно повідомляємо конфлікт.
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except OSError as exc:
        raise HTTPException(status_code=503, detail="Не вдалося записати локальний журнал віртуального гаманця.") from exc
    try:
        # Якорі ризику (початок дня та історичний максимум) стартують
        # від початкового віртуального капіталу.
        _get_risk_store().initialize_anchors(amount)
    except (RiskError, OSError) as exc:
        raise HTTPException(
            status_code=503,
            detail="Віртуальний рахунок створено, але не вдалося зберегти якорі модуля ризиків. "
                   "Перевірте файл risk.json у каталозі даних програми.",
        ) from exc
    return _wallet_payload(snapshot, _current_fee_mode())


@app.post("/api/wallet/topup")
async def wallet_topup(payload: WalletTopupRequest):
    """WALLET-001 (0.2.56): ідемпотентне поповнення віртуального балансу."""
    amount = _parse_trade_amount(payload.amount_usdt, "Сума поповнення")
    key = _parse_trade_key(payload.idempotency_key)
    try:
        snapshot = await asyncio.to_thread(_get_wallet().top_up, amount, key)
    except WalletError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except OSError as exc:
        raise HTTPException(status_code=503, detail="Не вдалося записати локальний журнал віртуального гаманця.") from exc
    return _wallet_payload(snapshot, _current_fee_mode())


@app.post("/api/wallet/reset")
async def wallet_reset(payload: WalletResetRequest):
    """WALLET-001 (0.2.57): скидання віртуального рахунку з архівом журналу.

    Деструктивна операція: потребує явного confirm=true, блокується за
    активних захисних/лімітних ордерів та увімкненого paper-циклу (вони
    посилаються на стару шкалу гаманця). Ризик-якорі очищуються ДО заміни
    журналу; повторний виклик на порожньому гаманці — no-op.
    """
    if payload.confirm is not True:
        raise HTTPException(
            status_code=422,
            detail="Скидання гаманця потребує явного підтвердження (confirm=true).")
    key = _parse_trade_key(payload.idempotency_key)
    blockers: list[str] = []
    try:
        protective_orders = _get_protective_store().list_orders()
    except (ProtectiveError, OSError):
        protective_orders = ()
        _notify("warn", "wallet", "Захисні ордери не вдалося прочитати перед скиданням гаманця",
                "Скидання продовжено; старі захисні ордери можуть лишитися в сторі.",
                dedup_key="wallet-reset-protective-read", dedup_window_s=600.0)
    if protective_orders:
        blockers.append(f"активних захисних ордерів: {len(protective_orders)}")
    try:
        active_limits = [order for order in _get_limit_store().list_orders()
                         if order.status == LIMIT_PLACED]
    except (LimitOrderError, OSError):
        active_limits = []
        _notify("warn", "wallet", "Лімітні ордери не вдалося прочитати перед скиданням гаманця",
                "Скидання продовжено; старі лімітні ордери можуть лишитися в сторі.",
                dedup_key="wallet-reset-limit-read", dedup_window_s=600.0)
    if active_limits:
        blockers.append(f"активних лімітних ордерів: {len(active_limits)}")
    try:
        cycle_settings, _cycle_state = await asyncio.to_thread(_get_paper_cycle_store().get)
    except Exception:
        cycle_settings = {}
    if cycle_settings.get("enabled"):
        blockers.append("увімкнений автономний paper-цикл")
    if blockers:
        raise HTTPException(
            status_code=409,
            detail=("Скидання заблоковано: " + "; ".join(blockers) +
                    ". Скасуйте ордери / вимкніть цикл і повторіть."))
    try:
        await asyncio.to_thread(_get_risk_store().reset_anchors)
    except (RiskError, OSError) as exc:
        raise HTTPException(
            status_code=503,
            detail="Не вдалося очистити якірний стан ризиків; гаманець не скинуто.") from exc
    try:
        snapshot = await asyncio.to_thread(_get_wallet().reset, key)
    except WalletError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except OSError as exc:
        raise HTTPException(status_code=503, detail="Не вдалося архівувати журнал віртуального гаманця.") from exc
    _notify("warn", "wallet", "Віртуальний гаманець скинуто",
            "Журнал архівовано поруч із поточним; задайте початковий баланс заново.",
            dedup_key=f"wallet-reset-{key}", dedup_window_s=600.0)
    return _wallet_payload(snapshot, _current_fee_mode())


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


def _parse_non_negative_amount(text: object, label: str) -> Decimal:
    """Like _parse_trade_amount, but zero is allowed (0 = gate disabled)."""
    amount_text = text.strip() if isinstance(text, str) else ""
    if len(amount_text) > 40 or not _TRADE_AMOUNT_PATTERN.fullmatch(amount_text):
        raise HTTPException(status_code=422, detail=f"{label} має бути невід'ємним числом, наприклад 0 або 1000000.")
    try:
        amount = Decimal(amount_text)
    except InvalidOperation as exc:
        raise HTTPException(status_code=422, detail=f"{label} має бути невід'ємним числом, наприклад 0 або 1000000.") from exc
    if not amount.is_finite() or amount < 0:
        raise HTTPException(status_code=422, detail=f"{label} має бути невід'ємним числом, наприклад 0 або 1000000.")
    return amount


def _parse_optional_price(text: object, label: str) -> Decimal | None:
    """Optional SL/TP level: None/blank means 'not set'; otherwise positive Decimal."""
    if text is None:
        return None
    if isinstance(text, str) and text.strip() == "":
        return None
    return _parse_trade_amount(text, label)


def _parse_trade_key(text: object) -> str:
    if not isinstance(text, str) or not _TRADE_KEY_PATTERN.fullmatch(text):
        raise HTTPException(status_code=422, detail="Некоректний ключ ідемпотентності угоди.")
    return text


async def _fresh_execution_prices(symbol: str, side: str) -> tuple[Decimal, Decimal, Decimal]:
    """(execution price, bid, ask) from one fresh ticker answer (AUD-19)."""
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
        # Статус/вік кешу в деталі: на скріншотах 0.1.97 загальний текст без
        # причини читався як «програма суперечить сама собі» поряд зі свіжою
        # вивіскою ціни. Кешована відповідь для виконання ніколи не годиться.
        status_text = str(ticker.get("status") or "невідомий")
        cache_age = ticker.get("local_receive_age_seconds")
        age_text = (f", кеш {cache_age} с" if isinstance(cache_age, (int, float)) else "")
        raise HTTPException(
            status_code=503,
            detail=f"Немає свіжої ціни Binance (статус {status_text}{age_text}). "
                   "Застарілі дані не використовуються для угод; спробуйте ще раз.",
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
    return price, bid, ask


async def _fresh_execution_price(symbol: str, side: str) -> Decimal:
    price, _bid, _ask = await _fresh_execution_prices(symbol, side)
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


async def _current_equity(snapshot: SpotWalletSnapshot) -> tuple[Decimal, str]:
    """Equity = cash + positions; fresh Binance bid when available, else cost.

    The basis is reported honestly ("MARKET"/"COST"/"MIXED"/"CASH") so the
    UI never presents a cost-based valuation as a live market value. A
    pricing failure falls back to cost for that position only.
    """
    equity = snapshot.cash
    used_market = False
    used_cost = False
    for position in snapshot.positions:
        market_price: Decimal | None = None
        try:
            ticker = await service.ticker(position.symbol)
            if ticker.get("status") == "TIME_UNVERIFIED":
                bid = Decimal(str(ticker["bid"]))
                if bid.is_finite() and bid > 0:
                    market_price = bid
        except Exception:
            market_price = None  # оцінка ризику не повинна падати через ринок
        if market_price is not None:
            equity += position.quantity * market_price
            used_market = True
        else:
            equity += position.cost_usdt
            used_cost = True
    if used_market and used_cost:
        basis = "MIXED"
    elif used_market:
        basis = "MARKET"
    elif used_cost:
        basis = "COST"
    else:
        basis = "CASH"
    return equity, basis


def _candidate_correlations(
    symbol: str, position_symbols: list[str],
) -> tuple[tuple[tuple[str, Decimal], ...], list[str]]:
    """RISK-004 (0.1.104): кореляції кандидата з відкритими позиціями за історією 1m.

    Повертає (пари (символ, коефіцієнт), символи без достатньої спільної
    історії). Кореляція рахується за відносними змінами закриттів на
    спільних мітках часу: останні щонайбільше 201 закриття (200 доходностей),
    мінімум 50 доходностей (51 спільне закриття). Синхронний файл-доступ —
    викликач має запускати через asyncio.to_thread.
    """
    store = _get_history_store()

    def closes_by_time(target: str) -> dict[int, float]:
        try:
            records = store.read_records(target, "1m")
        except Exception:
            return {}
        closes: dict[int, float] = {}
        for record in records:
            try:
                close = float(record["close"])
                moment = int(record["open_time_ms"])
            except (KeyError, TypeError, ValueError):
                continue
            if close > 0 and close == close and close not in (float("inf"), float("-inf")):
                closes[moment] = close
        return closes

    candidate_closes = closes_by_time(symbol)
    pairs: list[tuple[str, Decimal]] = []
    unverified: list[str] = []
    for other in position_symbols:
        other_closes = closes_by_time(other)
        common = sorted(set(candidate_closes) & set(other_closes))[-201:]
        if len(common) < 51:
            unverified.append(other)
            continue
        candidate_returns = [
            candidate_closes[common[i]] / candidate_closes[common[i - 1]] - 1.0
            for i in range(1, len(common))
        ]
        other_returns = [
            other_closes[common[i]] / other_closes[common[i - 1]] - 1.0
            for i in range(1, len(common))
        ]
        correlation = pearson_correlation(candidate_returns, other_returns)
        if correlation is None:
            unverified.append(other)
            continue
        pairs.append((other, Decimal(str(round(correlation, 4)))))
    return tuple(pairs), unverified


async def _enforce_risk_gate(symbol: str, amount_usdt: Decimal, idempotency_key: str,
                             proposed_risk_usdt: Decimal | None = None) -> None:
    """Block a NEW paper entry when Stage 06 limits are breached (403).

    Protective exits never call this. An idempotent replay of an already
    executed buy is not a new entry and passes through to the wallet,
    which returns the original result without moving money again.
    When the buy carries a stop-loss price, theestimated stop distance
    risk is passed as `proposed_risk_usdt` and the 0.5% limit applies.
    """
    wallet = _get_wallet()
    try:
        snapshot = wallet.snapshot()
    except WalletError:
        return  # справжню помилку журналу покаже виконання угоди нижче
    if not snapshot.initialized:
        return  # wallet.buy_market поверне коректний 409 для незакритої ініціалізації
    try:
        if wallet.lookup_trade(idempotency_key, "PAPER_BUY") is not None:
            return
    except WalletError:
        return  # ключ іншої операції: wallet поверне коректний 409
    store = _get_risk_store()
    try:
        config, _state = store.get()
    except (RiskError, OSError) as exc:
        raise HTTPException(
            status_code=503,
            detail="Модуль ризиків недоступний: не вдалося прочитати налаштування ризиків (risk.json).",
        ) from exc
    equity, basis = await _current_equity(snapshot)
    if snapshot.positions and basis in ("COST", "MIXED"):
        # AUD-05: капітал частково оцінено за собівартістю — збиток може
        # маскуватися. Fail-closed для НОВИХ входів; продажі не блокуються.
        raise HTTPException(
            status_code=403,
            detail="Модуль ризиків блокує новий вхід [EQUITY_UNVERIFIED]: немає свіжих цін "
                   "для всіх відкритих позицій, тому капітал для лімітів достовірно не оцінити. "
                   "Продажі доступні завжди; зачекайте свіжих даних і спробуйте ще раз.",
        )
    try:
        state = store.refresh(equity)
    except (RiskError, OSError) as exc:
        raise HTTPException(
            status_code=503,
            detail="Модуль ризиків недоступний: не вдалося оновити стан ризиків (risk.json).",
        ) from exc
    # RISK-004 (0.1.97): ліквідність КАНДИДАТА. Обсяг — не ціна виконання,
    # тому приймаємо і свіжий, і кешований ticker (статус TIME_UNVERIFIED
    # або CACHED); STALE/відсутність поля = непідтверджено → fail-closed
    # для НОВОГО входу, як AUD-05 для капіталу. Продажі гейт не бачать.
    quote_volume: Decimal | None = None
    if config.min_quote_volume_24h > 0:
        try:
            candidate_ticker = await service.ticker(symbol)
            if candidate_ticker.get("status") in ("TIME_UNVERIFIED", "CACHED"):
                parsed_volume = Decimal(str(candidate_ticker.get("quote_volume_24h")))
                if parsed_volume.is_finite() and parsed_volume >= 0:
                    quote_volume = parsed_volume
        except Exception:
            quote_volume = None
    is_new_position = all(position.symbol != symbol for position in snapshot.positions)
    # RISK-004 (0.1.104): кореляції кандидата з уже відкритими позиціями
    # за історією 1m. Рахуємо лише для НОВОЇ монети при відкритих позиціях;
    # пари без достатньої спільної історії повертаються окремим списком і
    # нижче дають fail-closed CORRELATION_UNVERIFIED (як ліквідність).
    correlated_pairs: tuple[tuple[str, Decimal], ...] | None = None
    unverified_corr: list[str] = []
    if config.correlation_threshold > 0 and config.max_correlated_positions >= 1 \
            and is_new_position and snapshot.positions:
        others = [position.symbol for position in snapshot.positions if position.symbol != symbol]
        if others:
            correlated_pairs, unverified_corr = await asyncio.to_thread(
                _candidate_correlations, symbol, others)
    decision = evaluate_entry(
        config,
        state,
        equity=equity,
        open_position_count=len(snapshot.positions),
        is_new_position=is_new_position,
        proposed_notional_usdt=amount_usdt,
        proposed_risk_usdt=proposed_risk_usdt,
        proposed_quote_volume_24h=quote_volume,
        correlated_open_positions=correlated_pairs,
    )
    if not decision.allowed:
        raise HTTPException(
            status_code=403,
            detail=("Модуль ризиків блокує новий вхід ["
                    + ",".join(decision.codes) + "]: " + " ".join(decision.reasons)),
        )
    if config.min_quote_volume_24h > 0 and quote_volume is None:
        # Інші ліміти пройдено, але ліквідність не підтверджено — окремий
        # fail-closed код, щоб причина не маскувалася іншими гейтами.
        raise HTTPException(
            status_code=403,
            detail="Модуль ризиків блокує новий вхід [LIQUIDITY_UNVERIFIED]: не вдалося "
                   "підтвердити 24-годинний обсяг пари з Binance, мінімальну ліквідність "
                   f"({format(config.min_quote_volume_24h, 'f')} USDT) не перевірено. "
                   "Продажі доступні завжди; спробуйте ще раз зі свіжими даними.",
        )
    if unverified_corr:
        raise HTTPException(
            status_code=403,
            detail="Модуль ризиків блокує новий вхід [CORRELATION_UNVERIFIED]: не вдалося "
                   f"порахувати кореляцію {symbol} з відкритою позицією "
                   f"{', '.join(unverified_corr)} за історією 1m (треба щонайменше "
                   "50 спільних свічок; даних замало або ряд не читається). "
                   "Продажі доступні завжди; спершу зберіть історію на сторінці "
                   "«Стан системи» або вимкніть кореляційний гейт у налаштуваннях ризиків.",
        )


async def _risk_status_payload() -> dict:
    store = _get_risk_store()
    try:
        config, state = store.get()
    except (RiskError, OSError) as exc:
        raise HTTPException(
            status_code=503,
            detail="Не вдалося прочитати налаштування ризиків (risk.json).",
        ) from exc
    try:
        snapshot = _get_wallet().snapshot()
    except (WalletError, OSError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    equity_text: str | None = None
    equity_basis = "NOT_INITIALIZED"
    daily_text: str | None = None
    drawdown_text: str | None = None
    entry_preview: bool | None = None
    entry_preview_codes: list[str] = []
    entry_preview_reasons: list[str] = []
    if snapshot.initialized:
        equity, equity_basis = await _current_equity(snapshot)
        try:
            state = store.refresh(equity)
        except (RiskError, OSError) as exc:
            raise HTTPException(
                status_code=503,
                detail="Не вдалося оновити стан ризиків (risk.json).",
            ) from exc
        equity_text = format(equity, "f")
        daily = daily_loss_fraction(state, equity)
        drawdown = drawdown_fraction(state, equity)
        daily_text = format(daily, "f") if daily is not None else None
        drawdown_text = format(drawdown, "f") if drawdown is not None else None
        # RA-18 (0.2.51): превʼю — частковий гейт (без суми входу,
        # ліквідності, кореляції та ризику за стопом), тож payload чесно
        # несе коди/причини й примітку про частковість, а UI показує рівно
        # одну пігулку зі списком причин. Базис капіталу — той самий
        # fail-closed (EQUITY_UNVERIFIED), що й у реального входу/стопа.
        decision = evaluate_entry(
            config,
            state,
            equity=equity,
            open_position_count=len(snapshot.positions),
            is_new_position=True,
        )
        entry_preview = decision.allowed
        entry_preview_codes = list(decision.codes)
        entry_preview_reasons = list(decision.reasons)
        if equity_basis in ("COST", "MIXED"):
            entry_preview = False
            entry_preview_codes.append("EQUITY_UNVERIFIED")
            entry_preview_reasons.append(
                "Капітал оцінено за собівартістю (немає свіжих цін для всіх "
                "відкритих позицій) — реальний вхід буде заблоковано "
                "[EQUITY_UNVERIFIED].")

    return {
        "initialized": snapshot.initialized,
        "equity_usdt": equity_text,
        "equity_basis": equity_basis,
        "config": {
            "risk_per_trade_pct": format(config.risk_per_trade, "f"),
            "daily_loss_limit_pct": format(config.daily_loss_limit, "f"),
            "max_drawdown_pct": format(config.max_drawdown, "f"),
            "max_positions": config.max_positions,
            "max_leverage": format(config.max_leverage, "f"),
            "min_quote_volume_24h": format(config.min_quote_volume_24h, "f"),
            "correlation_threshold": format(config.correlation_threshold, "f"),
            "max_correlated_positions": config.max_correlated_positions,
        },
        "day_date": state.day_date,
        "day_start_adjusted_equity_usdt": (
            format(state.day_start_adjusted_equity, "f")
            if state.day_start_adjusted_equity is not None else None
        ),
        "adjusted_high_water_mark_usdt": format(state.adjusted_high_water_mark, "f"),
        "external_net_total_usdt": format(state.external_net_total, "f"),
        "daily_loss_fraction": daily_text,
        "drawdown_fraction": drawdown_text,
        "open_positions_count": len(snapshot.positions),
        "entries_stopped": state.entries_stopped,
        "observation_mode": state.observation_mode,
        "new_entry_allowed_preview": entry_preview,
        "entry_preview_codes": entry_preview_codes,
        "entry_preview_reasons": entry_preview_reasons,
        "entry_preview_partial": True,
        "entry_preview_note": (
            "Попередній перегляд частковий: без суми входу, ліквідності "
            "([LIQUIDITY_UNVERIFIED]), кореляції ([CORRELATION_UNVERIFIED]) "
            "і ризику за стопом — реальна купівля може бути заблокована "
            "цими гейтами, навіть якщо превʼю дозволяє."),
        "per_trade_risk_basis": "STOP_LOSS_DISTANCE_WHEN_SET",
        "correlation_basis": "HISTORY_1M_COMMON_RETURNS_50_200",
        "mode": "PAPER_ONLY",
    }


class WalletRestoreRequest(BaseModel):
    snapshot: str


# --- Ізоляція середовищ (WALLET-002, 0.2.18): Spot/Futures/BNB/експерименти ---
# Кожне середовище — окремий журнал; Spot лишається єдиним торговим контуром.
_env_wallets: dict[str, SpotPaperWallet] = {}
_env_wallets_lock = threading.Lock()
_bnb_reserve: BnbReserve | None = None
_bnb_reserve_lock = threading.Lock()


def _get_env_wallet(name: str) -> SpotPaperWallet:
    """Futures/experiment wallet on its OWN ledger (spot uses _get_wallet)."""
    if name == "spot":
        return _get_wallet()
    with _env_wallets_lock:
        wallet = _env_wallets.get(name)
        if wallet is None:
            root = default_data_dir()
            wallet = SpotPaperWallet(
                Ledger(root / ENVIRONMENT_SPECS[name]["ledger_file"]),
                root / f"snapshots-{name}")
            _env_wallets[name] = wallet
        return wallet


def _get_bnb_reserve() -> BnbReserve:
    global _bnb_reserve
    if _bnb_reserve is None:
        with _bnb_reserve_lock:
            if _bnb_reserve is None:
                _bnb_reserve = BnbReserve(
                    Ledger(default_data_dir() / ENVIRONMENT_SPECS["bnb"]["ledger_file"]))
    return _bnb_reserve


def _environment_row(name: str) -> dict:
    spec = ENVIRONMENT_SPECS[name]
    row = {
        "name": name,
        "label_uk": spec["label_uk"],
        "unit": spec["unit"],
        "tradable": bool(spec["tradable"]),
        "ledger_file": spec["ledger_file"],
        "note_uk": spec["note_uk"],
        "initialized": False,
        "cash": None,
        "positions_count": 0,
        "error": None,
    }
    try:
        if spec["driver"] == "bnb_reserve":
            snap = _get_bnb_reserve().snapshot()
            row["initialized"] = bool(snap["initialized"])
            row["cash"] = str(snap["balance"])
        else:
            snap = _get_env_wallet(name).snapshot()
            row["initialized"] = bool(snap.initialized)
            row["cash"] = str(snap.cash)
            row["positions_count"] = len(snap.positions)
    except Exception as exc:  # one broken scope must not hide the others
        row["error"] = f"{type(exc).__name__}: {exc}"[:300]
    return row


def _environments_payload() -> dict:
    return {
        "environments": [_environment_row(name) for name in ENVIRONMENT_SPECS],
        "isolated": _environments_isolated(_environment_paths(default_data_dir())),
        "active_trading_environment": "spot",
        "note": ("Spot, Futures, BNB-резерв і експерименти живуть в окремих "
                 "журналах: ініціалізація одного контуру не чіпає баланс іншого. "
                 "Торгівля підключена лише до Spot."),
    }


@app.get("/api/wallet/environments")
async def wallet_environments():
    """WALLET-002 (0.2.18): per-environment isolation status."""
    return await asyncio.to_thread(_environments_payload)


@app.post("/api/wallet/environments/{env}/initialize")
async def wallet_environment_initialize(env: str, payload: dict | None = None):
    """WALLET-002: initialize an isolated scope (futures/experiment/bnb only)."""
    if not isinstance(payload, dict) or set(payload) != {"amount"}:
        raise HTTPException(
            status_code=422,
            detail='Тіло має бути рівно {"amount": "<сума>"}.')
    try:
        name = _validate_environment_name(env)
    except EnvironmentError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if name == "spot":
        raise HTTPException(
            status_code=409,
            detail=("Spot-середовище ініціалізується наявним шляхом "
                    "POST /api/wallet/initialize; цей маршрут — лише для "
                    "ізольованих контурів (futures/experiment/bnb)."))
    spec = ENVIRONMENT_SPECS[name]
    try:
        amount = _validate_env_amount(payload.get("amount"), unit=spec["unit"])
    except EnvironmentError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    def _initialize() -> None:
        if spec["driver"] == "bnb_reserve":
            reserve = _get_bnb_reserve()
            if reserve.snapshot()["initialized"]:
                raise HTTPException(
                    status_code=409,
                    detail="BNB-резерв уже ініціалізовано; повторна ініціалізація заборонена.")
            reserve.initialize(amount)
        else:
            wallet = _get_env_wallet(name)
            current = wallet.snapshot()
            if current.initialized:
                raise HTTPException(
                    status_code=409,
                    detail=(f"Середовище «{spec['label_uk']}» уже ініціалізовано "
                            f"(баланс {current.cash} {spec['unit']})."))
            wallet.initialize(amount)

    try:
        await asyncio.to_thread(_initialize)
    except HTTPException:
        raise
    except (WalletError, OSError) as exc:
        raise HTTPException(
            status_code=503,
            detail=f"Не вдалося ініціалізувати середовище {name}: {exc}") from exc
    return await asyncio.to_thread(_environments_payload)


@app.get("/api/wallet/snapshots")
async def wallet_snapshots():
    """AUD-10: list journal backups available for verified restore."""
    try:
        items = _get_wallet().list_snapshots()
    except WalletError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {"snapshots": list(items), "count": len(items), "mode": "PAPER_ONLY"}


@app.post("/api/wallet/restore")
async def wallet_restore(payload: WalletRestoreRequest):
    """AUD-10: restore journal from a verified snapshot (safety backup first)."""
    name = payload.snapshot.strip()
    if not SNAPSHOT_NAME_RE.fullmatch(name):
        raise HTTPException(status_code=422, detail="Некоректна назва резервної копії журналу.")
    wallet = _get_wallet()
    try:
        result = wallet.restore_from_snapshot(name)
    except WalletError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except OSError as exc:
        raise HTTPException(status_code=503, detail=f"Не вдалося виконати відновлення журналу: {exc}") from exc
    # Якорі ризику мають відповідати відновленому капіталу, інакше HWM
    # старої часової лінії міг би назавжди блокувати входи.
    try:
        snapshot = wallet.snapshot()
        equity, _basis = await _current_equity(snapshot)
        risk_store = _get_risk_store()
        _config, state = risk_store.get()
        risk_store.reanchor(equity - state.external_net_total)
    except Exception:
        pass  # відновлення журналу вже відбулося; refresh виправить якорі при наступному вході
    return {**result, "mode": "PAPER_ONLY"}


# --- Формальні стани ордерів (EXEC-001, 0.2.19) ---
# Кожна спроба виконання — Order із формальною машиною станів; переходи
# виконує лише execution.py (неможливі — InvalidTransitionError, тут
# ковтаються: буккіпінг ніколи не ламає саму угоду).
_orders: dict[str, Order] = {}
_orders_lock = threading.Lock()
_MAX_ORDERS = 200
_protective_states: dict[str, str] = {}

# RA-17 (0.2.51): реєстр станів переживає перезапуск — знімок останніх
# _MAX_ORDERS ордерів зберігається на диск при кожній зміні (best-effort:
# буккіпінг ніколи не ламає саму угоду) і підмішується назад при читанні.
_ORDER_STATES_FILENAME = "order_states.json"


def _order_states_path() -> Path:
    return default_data_dir() / _ORDER_STATES_FILENAME


def _persist_orders_locked() -> None:
    """Best-effort знімок реєстру станів. Викликач тримає _orders_lock."""
    try:
        payload = {"version": 1,
                   "orders": [order.to_payload() for order in _orders.values()]}
        text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        path = _order_states_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = path.parent / (path.name + ".tmp")
        tmp_path.write_text(text, encoding="utf-8")
        os.replace(tmp_path, path)
    except (OSError, TypeError, ValueError):
        pass


def _restore_orders_locked() -> None:
    """Підмішати збережені стани, яких ще немає в памʼяті. Викликач тримає лок."""
    try:
        payload = json.loads(_order_states_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if not isinstance(payload, dict) or payload.get("version") != 1:
        return
    items = payload.get("orders")
    if not isinstance(items, list):
        return
    for item in items:
        if not isinstance(item, dict):
            continue
        key = item.get("key")
        if not isinstance(key, str) or not key or key in _orders:
            continue
        try:
            state = OrderState(str(item.get("state") or ""))
            order = Order(
                key=key,
                symbol=str(item.get("symbol") or ""),
                side=str(item.get("side") or ""),
                amount=item.get("amount") if isinstance(item.get("amount"), str) else None,
            )
        except ValueError:
            continue
        order.state = state
        order.execution_mode = item.get("execution_mode") if isinstance(item.get("execution_mode"), str) else None
        order.filled_quantity = item.get("filled_quantity") if isinstance(item.get("filled_quantity"), str) else None
        order.filled_notional = item.get("filled_notional") if isinstance(item.get("filled_notional"), str) else None
        order.reject_reason = item.get("reject_reason") if isinstance(item.get("reject_reason"), str) else None
        history = item.get("history")
        if isinstance(history, list) and history:
            restored_history = [
                {"state": str(entry.get("state") or ""), "at": str(entry.get("at") or ""),
                 "reason": str(entry.get("reason") or "")}
                for entry in history if isinstance(entry, dict)
            ]
            if restored_history:
                order.history = restored_history
        _orders[key] = order
    while len(_orders) > _MAX_ORDERS:
        _orders.pop(next(iter(_orders)))


def _register_order(key: str, symbol: str, side: str, amount: str | None = None) -> Order:
    with _orders_lock:
        existing = _orders.get(key)
        if existing is not None:
            return existing
        order = Order(key=key, symbol=symbol, side=side, amount=amount)
        _orders[key] = order
        while len(_orders) > _MAX_ORDERS:
            _orders.pop(next(iter(_orders)))
        _persist_orders_locked()
        return order


def _order_transition(order: Order, new_state: OrderState, reason: str = "") -> None:
    with _orders_lock:
        if order.is_terminal:
            return
        try:
            order.transition(new_state, reason)
        except InvalidTransitionError:
            pass
        else:
            # RA-17: кожен успішний перехід одразу на диск — перезапуск
            # не губить історію станів (FILLED/REJECTED із причинами).
            _persist_orders_locked()


def _reject_reason(exc: Exception) -> str:
    detail = getattr(exc, "detail", None)
    if isinstance(detail, str) and detail:
        return detail[:500]
    return f"{type(exc).__name__}: {exc}"[:500]


def _set_protective_state(symbol: str, new_state: ProtectiveState) -> None:
    with _orders_lock:
        current = _protective_states.get(symbol)
        if current is None:
            _protective_states[symbol] = new_state.value
            return
        try:
            _validate_protective_transition(
                PROTECTIVE_TRANSITIONS, ProtectiveState(current), new_state)
        except (InvalidTransitionError, ValueError):
            return
        _protective_states[symbol] = new_state.value


def _place_protective_state(symbol: str) -> None:
    """Новий захисний ордер = нова інкарнація життєвого циклу (PLACED)."""
    with _orders_lock:
        _protective_states[symbol] = ProtectiveState.PLACED.value
        while len(_protective_states) > _MAX_ORDERS:
            _protective_states.pop(next(iter(_protective_states)))



def _execution_payload(plan: dict, *, top_price: Decimal, result=None,
                       venue_filters_applied: bool = False) -> dict:
    return {
        # RA-08 (0.2.50): чи застосовувалися фільтри інструмента
        # (stepSize/minQty/minNotional) до цієї угоди; false = чесні 8dp.
        "venue_filters_applied": venue_filters_applied,
        "mode": plan["mode"],
        "avg_price": format(plan["avg_price"], "f") if plan["avg_price"] is not None else None,
        "top_price": format(top_price, "f"),
        "impact_bps": plan["impact_bps"],
        "levels_used": plan["levels_used"],
        "partial": bool(plan["partial"]),
        "filled_quantity": format(result.quantity, "f") if result is not None else None,
        "filled_notional": format(result.gross_notional_usdt, "f") if result is not None else None,
    }


async def _venue_filters(symbol: str) -> dict | None:
    """RA-08 (0.2.50): фільтри інструмента з реєстру точок-у-часі.

    Реєстр живе лише там, де користувач синхронізував exchangeInfo.
    Немає запису/синхронізації — None: виконання йде без venue-фільтрів
    (8dp) і payload чесно каже venue_filters_applied=false, а не мовчить.
    """
    try:
        record = await asyncio.to_thread(_get_instrument_registry().latest_as_of, symbol)
    except Exception:
        return None
    if not isinstance(record, dict):
        return None
    parsed: dict[str, Decimal | None] = {}
    for field in ("step_size", "min_qty", "min_notional"):
        raw = record.get(field)
        value: Decimal | None = None
        if isinstance(raw, str) and raw:
            try:
                candidate = Decimal(raw)
            except InvalidOperation:
                candidate = None
            if candidate is not None and candidate.is_finite() and candidate > 0:
                value = candidate
        parsed[field] = value
    return parsed if any(parsed.values()) else None


async def _plan_execution(symbol: str, side: str, *, top_price: Decimal,
                          want_notional: Decimal | None = None,
                          want_quantity: Decimal | None = None) -> dict:
    """EXEC-002: план виконання проходом по книзі; fallback — топ-ціна.

    Книга недоступна/порожня -> чесний top-price-fallback (стара поведінка);
    інакше рівні проходяться по порядку цін, середня ціна деградує від
    топової (це і є вплив на ринок у симуляції), а невиконаний залишок
    безпечно скасовується (кошти/позиція залишку не чіпаються).
    """
    fallback = {
        "mode": "top-price-fallback", "avg_price": top_price,
        "impact_bps": "0.00", "levels_used": 0, "partial": False,
        "filled_quantity": None, "filled_notional": None,
    }
    book = await _market_service().depth(symbol)
    if not book:
        return fallback
    levels = parse_depth_levels(book.get("asks" if side == "BUY" else "bids"))
    if not levels:
        return fallback
    planned = plan_book_walk(levels, want_notional=want_notional,
                             want_quantity=want_quantity)
    if planned["filled_quantity"] <= 0 or planned["avg_price"] is None:
        return fallback
    # Ledger вимагає скінченної точності сум: середня ціна — до 8 знаків.
    avg = planned["avg_price"].quantize(Decimal("0.00000001"))
    if side == "BUY":
        impact = (avg - top_price) / top_price * Decimal("10000")
    else:
        impact = (top_price - avg) / top_price * Decimal("10000")
    return {
        "mode": "book-walk",
        "avg_price": avg,
        "impact_bps": format(impact, ".2f"),
        "levels_used": planned["levels_used"],
        "partial": not planned["fully_filled"],
        "filled_quantity": planned["filled_quantity"],
        "filled_notional": planned["filled_notional"],
    }


@app.get("/api/wallet/orders")
async def wallet_orders():
    """EXEC-001 (0.2.19): формальні стани ордерів і захисних ордерів."""
    with _orders_lock:
        _restore_orders_locked()  # RA-17: стани після перезапуску підмішуються з диска
        orders = [record.to_payload() for record in reversed(list(_orders.values()))][:50]
        tracked = dict(_protective_states)
    protective: list[dict] = []
    try:
        for standing in _get_protective_store().list_orders():
            protective.append({
                "symbol": standing.symbol,
                "state": tracked.get(standing.symbol, ProtectiveState.PLACED.value),
            })
    except Exception:
        pass  # проблеми сховища чесно показує /api/protective/status
    seen = {item["symbol"] for item in protective}
    for symbol, state in tracked.items():
        if symbol not in seen:
            protective.append({"symbol": symbol, "state": state})
    return {
        "orders": orders,
        "protective": protective,
        "order_states": [state.value for state in OrderState],
        "protective_states": [state.value for state in ProtectiveState],
        "note": ("Стани формальні: перехід, якого немає в машині, записати неможливо. "
                 "PARTIALLY_FILLED — стан для часткових виконань (EXEC-002). "
                 "Останні 200 станів зберігаються на диск і переживають перезапуск (RA-17)."),
    }


_buy_lock = asyncio.Lock()

# REC-001 (0.2.15): emergency-recovery reconciliation verdict, cached in
# memory and recomputed at startup / on demand. While BLOCKED, new buys
# (manual AND paper-cycle — both go through _execute_buy) are refused
# with [RECONCILIATION_REQUIRED]; sells/protective exits never are.
_recovery_state: dict | None = None
# The cached verdict is tied to the identity of the wallet/protective
# store objects: swapped stores (tests, data-dir reset) force a fresh
# reconciliation instead of reusing a stale BLOCKED/OK from other stores.
_recovery_basis: tuple[object, object] | None = None
_recovery_lock = threading.Lock()


def _run_reconciliation() -> dict:
    """Collect store facts and recompute the recovery verdict (REC-001)."""
    global _recovery_state
    wallet_error: str | None = None
    position_symbols: set[str] = set()
    try:
        snapshot = _get_wallet().snapshot()
        if snapshot.initialized:
            position_symbols = {position.symbol for position in snapshot.positions}
    except Exception as exc:  # integrity audit failures land here (WalletError)
        wallet_error = f"{type(exc).__name__}: {exc}"[:300]
    protective_symbols: list[str] = []
    protective_error: str | None = None
    try:
        protective_symbols = [order.symbol for order in _get_protective_store().list_orders()]
    except Exception as exc:
        protective_error = f"{type(exc).__name__}: {exc}"[:300]
    journal_invalid = 0
    try:
        journal_invalid = int(_get_prediction_journal().status(limit=0).get("invalid_lines") or 0)
    except Exception:
        journal_invalid = 0
    prediction_log_invalid = 0
    try:
        prediction_log_invalid = int(_get_prediction_log().status().get("invalid_lines") or 0)
    except Exception:
        prediction_log_invalid = 0
    state = _reconcile_stores(
        checked_at=datetime.now(timezone.utc).isoformat(),
        wallet_error=wallet_error,
        protective_error=protective_error,
        position_symbols=position_symbols,
        protective_symbols=protective_symbols,
        journal_invalid_lines=journal_invalid,
        prediction_log_invalid_lines=prediction_log_invalid,
    )
    with _recovery_lock:
        global _recovery_basis
        _recovery_state = state
        _recovery_basis = (_get_wallet(), _get_protective_store())
    return state


def _recovery_verdict() -> dict:
    with _recovery_lock:
        state, basis = _recovery_state, _recovery_basis
    if state is not None and basis is not None and basis[0] is _get_wallet() \
            and basis[1] is _get_protective_store():
        return state
    return _run_reconciliation()


def _enforce_recovery_gate() -> None:
    """Block new ENTRIES while reconciliation is BLOCKED (REC-001).

    Synchronous on purpose: the verdict is cached (refreshed at startup
    and by the reconcile endpoint), so the buy lock never waits on IO
    beyond the rare first computation.
    """
    state = _recovery_verdict()
    if state.get("blocked"):
        issues = "; ".join(state.get("issues") or [])
        raise HTTPException(
            status_code=409,
            detail=("[RECONCILIATION_REQUIRED] Нові купівлі заблоковано до звірки "
                    "після відновлення. Проблеми: " + issues +
                    " Натисніть «Звірити зараз» у гаманці після усунення причин."))


@app.get("/api/recovery/status")
async def recovery_status():
    """REC-001 (0.2.15): current reconciliation verdict (cached; computes once)."""
    return await asyncio.to_thread(_recovery_verdict)


@app.post("/api/recovery/reconcile")
async def recovery_reconcile(payload: dict | None = None):
    """REC-001: re-run reconciliation now (empty body). Returns fresh verdict."""
    return await asyncio.to_thread(_run_reconciliation)


def _planned_stop_risk(plan: dict, amount: Decimal, top_price: Decimal,
                       stop_loss: Decimal | None) -> Decimal | None:
    """RA-06 (0.2.50): ризик стопа від ЗАПЛАНОВАНОЇ ціни виконання.

    Кількість і середня ціна беруться після book-walk плану: на тонкій
    книзі середня гірша за топ, і чесний ризик — qty × (avg − stop).
    Топ-цінна оцінка занижувала його до ×2 саме на вузьких стопах
    (10000 USDT, топ 100, стоп 99, avg 101: було 100, насправді 197.8).
    Fallback без книги (top-price): колишня топ-оцінка.
    """
    if stop_loss is None:
        return None
    avg = plan.get("avg_price")
    quantity = plan.get("filled_quantity")
    if avg is None or quantity is None:
        return (amount / top_price) * (top_price - stop_loss)
    return quantity * (avg - stop_loss)


async def _execute_buy(symbol: str, amount: Decimal, key: str, *,
                       stop_loss: Decimal | None = None,
                       take_profit: Decimal | None = None,
                       fee_mode: str | None = None) -> dict:
    """One paper buy through fresh prices + risk gate + wallet (shared path).

    The manual buy endpoint and the autonomous paper cycle (PAPER-001,
    0.1.94) both trade through here, so automatic entries obey exactly
    the same rules as manual ones: fresh Binance ask only, Stage 06
    risk gate under the buy lock, idempotent ledger journal.
    """
    order = _register_order(key, symbol, "BUY", amount=str(amount))
    try:
        price, bid_now, _ask_now = await _fresh_execution_prices(symbol, "BUY")
        if stop_loss is not None and stop_loss >= bid_now:
            # AUD-19: тригер стопа працює від Bid — SL у спреді Bid..Ask був би
            # «пробитий» уже першою оцінкою; валідуємо від Bid, як і окреме встановлення.
            raise HTTPException(
                status_code=422,
                detail=f"Стоп-лос ({format(stop_loss, 'f')}) має бути нижчим за поточний Bid ({format(bid_now, 'f')}).",
            )
        if take_profit is not None and take_profit <= price:
            raise HTTPException(
                status_code=422,
                detail=f"Тейк-профіт ({format(take_profit, 'f')}) має бути вищим за ціну купівлі ({format(price, 'f')}).",
            )
        fee_kwargs = await _resolve_fee_kwargs("BUY", fee_mode)
        _bnb_fee = fee_kwargs.get("fee_asset") is FeeAsset.BNB
        _rate = _simulation_fee_policy().rate_for(Liquidity.TAKER)
        _plan = await _plan_execution(
            symbol, "BUY", top_price=price,
            want_notional=(amount if _bnb_fee else amount / (Decimal(1) + _rate)))
        order.execution_mode = _plan["mode"]
        order.impact_bps = _plan["impact_bps"]
        _exec_price = _plan["avg_price"]
        _spend = amount
        if _plan["mode"] == "book-walk" and _plan["partial"]:
            _spend = (_plan["filled_notional"] if _bnb_fee
                      else _plan["filled_notional"] * (Decimal(1) + _rate))
        wallet = _get_wallet()
        executed: list[PaperTradeResult] = []
        _venue: dict | None = None  # RA-08: під локом перед виконанням

        def _buy_call() -> PaperTradeResult:
            # RA-07 (0.2.50): відбиток ідемпотентності — запитувана сума
            # користувача, а не фактичний спенд після book-walk (часткове
            # заповнення не має ламати чесний replay тієї самої операції).
            # RA-08: venue-фільтри інструмента, якщо реєстр їх знає.
            venue_kwargs = ({"quantity_step": _venue.get("step_size"),
                             "min_qty": _venue.get("min_qty"),
                             "min_notional": _venue.get("min_notional")}
                            if _venue is not None else {})
            result = wallet.buy_market(symbol, _spend, _exec_price, _simulation_fee_policy(), key,
                                       request_amount_usdt=amount, **fee_kwargs,
                                       **venue_kwargs)
            executed.append(result)
            return result

        # AUD-21: гейт (snapshot → equity → рішення) і виконання — під одним
        # локом, щоб паралельні купівлі не проходили за одним застарілим станом.
        async with _buy_lock:
            # REC-001 (0.2.15): після аварійного відновлення нові входи чекають
            # чистої звірки — раніше за ризик-гейт, щоб блок було видно одразу.
            _enforce_recovery_gate()
            # RA-05 (0.2.50): план перераховується ПІД локом безпосередньо
            # перед виконанням. Первинний план здобуто до гейтів, а гейт —
            # це секунди мережних запитів; без перепланування в ledger
            # лягала б середня ціна книги, якої на ринку вже немає.
            price, _bid_now, _ask_now = await _fresh_execution_prices(symbol, "BUY")
            _plan = await _plan_execution(
                symbol, "BUY", top_price=price,
                want_notional=(amount if _bnb_fee else amount / (Decimal(1) + _rate)))
            _exec_price = _plan["avg_price"]
            _spend = amount
            if _plan["mode"] == "book-walk" and _plan["partial"]:
                _spend = (_plan["filled_notional"] if _bnb_fee
                      else _plan["filled_notional"] * (Decimal(1) + _rate))
            order.execution_mode = _plan["mode"]
            order.impact_bps = _plan["impact_bps"]
            _venue = await _venue_filters(symbol)
            # Ідемпотентний replay не є новим входом: свіжий план його не
            # стосується, гаманець поверне оригінальну угоду. RA-07 звірить
            # параметри запиту окремо; тут лише не блокуємо replay свіжим
            # стоп-ціновим гардом нижче.
            try:
                _is_replay = wallet.lookup_trade(key, "PAPER_BUY") is not None
            except WalletError:
                _is_replay = False
            if stop_loss is not None and not _is_replay and _exec_price <= stop_loss:
                raise HTTPException(
                    status_code=422,
                    detail=(f"Стоп-лос ({format(stop_loss, 'f')}) уже на рівні або вище "
                            f"свіжої ціни виконання ({format(_exec_price, 'f')}); "
                            "купівлю скасовано, бо ринок змінився під час перевірок ризику."),
                )
            # RA-06 (0.2.50): ризик стопа для ліміту 0.5% — від запланованої
            # середньої ціни та кількості після book-walk, не від топ-ціни.
            proposed_risk = _planned_stop_risk(_plan, amount, price, stop_loss)
            # Stage 06: модуль ризиків може заблокувати НОВИЙ вхід (403).
            # Продажі цим шлюзом не проходять — захисні виходи доступні завжди.
            await _enforce_risk_gate(symbol, amount, key, proposed_risk_usdt=proposed_risk)
            _order_transition(order, OrderState.RISK_CHECKED)
            result_payload = _run_wallet_trade(_buy_call)
        result = executed[0] if executed else None
        if result is not None and not result.replayed and (stop_loss is not None or take_profit is not None):
            store = _get_protective_store()
            try:
                store.upsert(new_order(symbol, stop_loss, take_profit, price))
                _place_protective_state(symbol)
            except (ProtectiveError, OSError) as exc:
                # AUD-22: купівля ВЖЕ в журналі — не маскуємо успіх під 503;
                # повертаємо угоду з явним попередженням для UI.
                result_payload["protective_warning"] = (
                    "Купівлю виконано, але захисний ордер зберегти не вдалося; "
                    "встановіть його вручну для цієї позиції."
                )
        if result is not None:
            order.filled_quantity = format(result.quantity, "f")
            order.filled_notional = format(result.gross_notional_usdt, "f")
        if (_plan["mode"] == "book-walk" and _plan["partial"]
                and result is not None and not result.replayed):
            _order_transition(
                order, OrderState.PARTIALLY_FILLED,
                f"виконано за книгою: {_plan['filled_notional']} з {amount} USDT "
                f"(рівнів пройдено: {_plan['levels_used']})")
            _order_transition(
                order, OrderState.CANCELLED,
                "залишок скасовано безпечно: видима ліквідність книги вичерпана; "
                "кошти залишку лишилися на рахунку")
        result_payload["execution"] = _execution_payload(
            _plan, top_price=price, result=result, venue_filters_applied=_venue is not None)
        if not order.is_terminal:
            _order_transition(order, OrderState.FILLED)
        return result_payload
    except Exception as exc:
        _order_transition(order, OrderState.REJECTED, _reject_reason(exc))
        _notify_execution_error(key, exc)  # NOTIFY-001 (0.6.0)
        raise


@app.post("/api/wallet/trades/buy")
async def wallet_buy(payload: WalletBuyRequest):
    symbol = payload.symbol.strip().upper()
    if not is_usdt_pair(symbol):
        raise HTTPException(
            status_code=400,
            detail=f"Непідтримуваний символ: {payload.symbol!r}. Потрібна USDT-пара у форматі BTCUSDT.",
        )
    amount = _parse_trade_amount(payload.amount_usdt, "Сума купівлі")
    key = _parse_trade_key(payload.idempotency_key)
    stop_loss = _parse_optional_price(payload.stop_loss_price, "Стоп-лос")
    take_profit = _parse_optional_price(payload.take_profit_price, "Тейк-профіт")
    return await _execute_buy(symbol, amount, key, stop_loss=stop_loss, take_profit=take_profit,
                                fee_mode=payload.fee_mode)


async def _execute_sell(symbol: str, quantity: Decimal, key: str,
                        fee_mode: str | None = None) -> dict:
    """One paper sell through fresh bid (shared manual/cycle path).

    Sells are never risk-gated; a full exit cleans up the standing
    protective order exactly like a manual sell.
    """
    order = _register_order(key, symbol, "SELL", amount=str(quantity))
    try:
        price = await _fresh_execution_price(symbol, "SELL")
        fee_kwargs = await _resolve_fee_kwargs("SELL", fee_mode)
        _plan = await _plan_execution(symbol, "SELL", top_price=price, want_quantity=quantity)
        order.execution_mode = _plan["mode"]
        order.impact_bps = _plan["impact_bps"]
        _sell_qty = quantity
        _exec_price = _plan["avg_price"]
        if _plan["mode"] == "book-walk" and _plan["partial"]:
            _sell_qty = _plan["filled_quantity"]
        wallet = _get_wallet()
        _venue = await _venue_filters(symbol)
        venue_kwargs = ({"quantity_step": _venue.get("step_size"),
                         "min_qty": _venue.get("min_qty"),
                         "min_notional": _venue.get("min_notional")}
                        if _venue is not None else {})
        payload = _run_wallet_trade(lambda: wallet.sell_market(
            symbol, _sell_qty, _exec_price, _simulation_fee_policy(), key,
            **fee_kwargs, **venue_kwargs))
        _drop_protective_if_position_closed(wallet, symbol)
        if _plan["mode"] == "book-walk":
            order.filled_quantity = format(_plan["filled_quantity"], "f")
            order.filled_notional = format(_plan["filled_notional"], "f")
        if _plan["mode"] == "book-walk" and _plan["partial"]:
            _order_transition(
                order, OrderState.PARTIALLY_FILLED,
                f"продано за книгою: {_plan['filled_quantity']} з {quantity} "
                f"(рівнів пройдено: {_plan['levels_used']})")
            _order_transition(
                order, OrderState.CANCELLED,
                "залишок скасовано безпечно: видима ліквідність книги вичерпана; "
                "позиція лишається відкритою на непроданий залишок")
        payload["execution"] = _execution_payload(
            _plan, top_price=price, venue_filters_applied=_venue is not None)
        if not order.is_terminal:
            _order_transition(order, OrderState.FILLED)
        return payload
    except Exception as exc:
        _order_transition(order, OrderState.REJECTED, _reject_reason(exc))
        _notify_execution_error(key, exc)  # NOTIFY-001 (0.6.0)
        raise


@app.post("/api/wallet/trades/sell")
async def wallet_sell(payload: WalletSellRequest):
    symbol = payload.symbol.strip().upper()
    if not is_usdt_pair(symbol):
        raise HTTPException(
            status_code=400,
            detail=f"Непідтримуваний символ: {payload.symbol!r}. Потрібна USDT-пара у форматі BTCUSDT.",
        )
    quantity = _parse_trade_amount(payload.quantity, "Кількість для продажу")
    key = _parse_trade_key(payload.idempotency_key)
    return await _execute_sell(symbol, quantity, key, fee_mode=payload.fee_mode)

def _drop_protective_if_position_closed(wallet: SpotPaperWallet, symbol: str) -> None:
    """Best-effort cleanup: a fully sold position needs no standing SL/TP.

    If the store cannot be updated now, protective evaluation cleans the
    stale order later (POSITION_GONE) and status reports it honestly.
    """
    try:
        snapshot = wallet.snapshot()
        if snapshot.initialized and all(position.symbol != symbol for position in snapshot.positions):
            if _get_protective_store().remove(symbol):
                _set_protective_state(symbol, ProtectiveState.DROPPED)
    except (WalletError, ProtectiveError, OSError):
        pass


# --- Автономний paper-цикл (PAPER-001, 0.1.94) ---

_PAPER_CYCLE_INTERVAL_SECONDS = 60


class PaperCycleSettingsRequest(BaseModel):
    enabled: bool
    # 0.2.47 (RA-01): без поля — logistic (старі клієнти/тести).
    signal_strategy: str = "logistic"
    buy_probability: float
    sell_probability: float
    order_percent: float


def _paper_cycle_bar_id(prediction: dict) -> str:
    """Stable per-bar identity for idempotency keys and dedupe."""
    open_time = prediction.get("bar_open_time_ms")
    if isinstance(open_time, int) and not isinstance(open_time, bool):
        return f"t{open_time}"
    return f"i{prediction.get('bar_index')}"


def _funnel_pass(code: str, count: int = 1) -> dict:
    """FUNNEL-001: воронка рівня проходу (не серії) одним кодом із кількістю."""
    funnel = build_funnel([{"reason_code": code}])
    funnel["series"] = []
    if count != 1:
        funnel["counts"] = {code: count}
    return funnel


async def _paper_cycle_once() -> dict:
    """One autonomous PAPER pass: latest model signal → paper trade.

    Complete no-op while disabled (the default). When enabled, acts
    only on series the user already watches (latest live predictions
    in the PRED-002 log) and trades ONLY the paper wallet through
    _execute_buy/_execute_sell — fresh prices, risk gate, idempotent
    journal, protective cleanup on full exits. Risk blocks (403) are
    recorded as BLOCKED decisions; the same (series, bar, action) is
    never re-traded on the next minute.
    """
    store = _get_paper_cycle_store()
    try:
        settings, state = await asyncio.to_thread(store.get)
    except Exception:
        return {"enabled": False, "decisions": 0, "skipped": 0,
                "funnel": _funnel_pass("STATE_UNAVAILABLE")}
    summary: dict = {"enabled": settings["enabled"], "decisions": 0, "skipped": 0,
                     "skipped_stale": 0, "funnel": build_funnel([])}
    if not settings["enabled"]:
        summary["funnel"] = _funnel_pass("CYCLE_DISABLED")
        return summary
    decisions: list[dict] = []
    try:
        # 0.2.47 (RA-01): сигнал — лише закріплена стратегія; новіший
        # запис іншої моделі арени цей цикл не чіпає.
        latest = await asyncio.to_thread(
            _get_prediction_log().latest_predictions, settings["signal_strategy"])
        wallet = _get_wallet()
        snapshot = await asyncio.to_thread(wallet.snapshot)
    except Exception as exc:
        funnel_snapshot = _funnel_pass("STATE_UNAVAILABLE")
        await asyncio.to_thread(store.record_cycle, [], error=str(exc)[:300],
                                funnel=funnel_snapshot)
        summary["error"] = str(exc)[:300]
        summary["funnel"] = funnel_snapshot
        return summary
    if not snapshot.initialized:
        message = "Paper-гаманець ще не ініціалізовано — цикл нічого не робить."
        funnel_snapshot = _funnel_pass("WALLET_NOT_INITIALIZED")
        await asyncio.to_thread(store.record_cycle, [], error=message,
                                funnel=funnel_snapshot)
        summary["error"] = message
        summary["funnel"] = funnel_snapshot
        return summary
    # 0.1.95: свіжість сигналу. Прогноз, записаний давно (історія не росла,
    # програма була закрита), не повинен торгувати за ПОТОЧНОЮ ціною:
    # бар сигналу має бути серед найновіших закритих для свого горизонту.
    # Час беремо біржовий (один запит на прохід).
    server_now_ms: int | None = None
    try:
        fetched_now_ms, _read_at = await service.client._get_server_time_ms()
        server_now_ms = int(fetched_now_ms)
    except Exception:
        server_now_ms = None
    if server_now_ms is None:
        # RA-09 (0.2.50): без підтвердженого серверного часу гард свіжості
        # не працює, тож прохід пропускається fail-closed (як виконання
        # пропускає угоду без свіжої ціни) — сигнал будь-якої давнини
        # торгувати не має права. Причина пишеться в стан циклу.
        message = ("Серверний час Binance недоступний — прохід paper-циклу пропущено: "
                   "без нього неможливо відрізнити свіжий сигнал від застарілого.")
        funnel_snapshot = _funnel_pass("NO_SERVER_TIME", max(1, len(latest)))
        await asyncio.to_thread(store.record_cycle, [], error=message,
                                funnel=funnel_snapshot)
        summary["error"] = message
        summary["skipped_stale"] = len(latest)
        summary["funnel"] = funnel_snapshot
        return summary
    last_by_series = state.get("last_by_series") or {}
    # FUNNEL-001 (0.3.0): кожна серія проходу отримує фактичний код причини —
    # "чому не торгує" більше не лишається за кадром мовчазним continue.
    funnel_entries: list[dict] = []
    for (symbol, interval, horizon), prediction in sorted(latest.items()):
        probability = float(prediction["probability_up"])
        has_position = any(position.symbol == symbol for position in snapshot.positions)
        action = decide_action(probability, has_position=has_position, settings=settings)
        entry: dict = {
            "symbol": symbol,
            "interval": interval,
            "horizon_bars": horizon,
            "probability_up": round(probability, 4),
            "has_position": has_position,
        }
        if action == "HOLD":
            entry["reason_code"] = hold_reason(probability, has_position=has_position,
                                               settings=settings)
            funnel_entries.append(entry)
            continue
        open_time = prediction.get("bar_open_time_ms")
        step_ms = HISTORY_INTERVALS_MS.get(interval)
        if step_ms \
                and isinstance(open_time, int) and not isinstance(open_time, bool) \
                and server_now_ms - open_time > step_ms * (horizon * 3 + 3):
            summary["skipped_stale"] += 1
            entry["reason_code"] = "STALE_SIGNAL"
            funnel_entries.append(entry)
            continue
        bar_id = _paper_cycle_bar_id(prediction)
        series_key = f"{symbol}|{interval}|{horizon}|{settings['signal_strategy']}"
        previous = last_by_series.get(series_key) or {}
        if previous.get("bar_id") == bar_id and \
                previous.get("intended", previous.get("action")) == action:
            summary["skipped"] += 1
            entry["reason_code"] = "ALREADY_DECIDED"
            funnel_entries.append(entry)
            continue
        decision: dict = {
            "at": datetime.now(timezone.utc).isoformat(),
            "series_key": series_key,
            "symbol": symbol,
            "interval": interval,
            "horizon_bars": horizon,
            "action": action,
            "intended_action": action,
            "probability_up": round(probability, 4),
            "bar_open_time_ms": prediction.get("bar_open_time_ms"),
            "bar_index": prediction.get("bar_index"),
            "bar_id": bar_id,
            "strategy": settings["signal_strategy"],
            "detail": "",
            "reason_code": "EXECUTED_BUY" if action == "BUY" else "EXECUTED_SELL",
        }
        try:
            if action == "BUY":
                percent = Decimal(str(settings["order_percent"]))
                amount = (snapshot.cash * percent / Decimal("100")).quantize(Decimal("0.01"))
                if amount > snapshot.cash:
                    amount = snapshot.cash.quantize(Decimal("0.01"))
                if amount < Decimal("1"):
                    decision.update(
                        action="ERROR",
                        reason_code="INSUFFICIENT_CASH",
                        detail=(f"Вільних коштів замало для ордера {settings['order_percent']}% "
                                f"(є {snapshot.cash} USDT, мінімум 1 USDT)."),
                    )
                else:
                    key = f"paper-cycle:{symbol}:{interval}:{horizon}:{bar_id}:buy"[:128]
                    await _execute_buy(symbol, amount, key)
                    decision["detail"] = (
                        f"Куплено на {amount} USDT за сигналом {settings['signal_strategy']} (p UP={probability:.2f}).")
            else:  # SELL: продаємо всю позицію по монеті
                position = next(item for item in snapshot.positions if item.symbol == symbol)
                key = f"paper-cycle:{symbol}:{interval}:{horizon}:{bar_id}:sell"[:128]
                await _execute_sell(symbol, position.quantity, key)
                decision["detail"] = (
                    f"Продано всю позицію ({position.quantity}) за сигналом {settings['signal_strategy']} "
                    f"(p UP={probability:.2f}).")
            if decision["action"] in ("BUY", "SELL"):
                snapshot = await asyncio.to_thread(wallet.snapshot)
        except HTTPException as exc:
            # 403 ризик-гейту (і replay-обхід гейту всередині нього) — рішення
            # BLOCKED; 503/409/422 — ERROR. details чесно в журнал рішень.
            decision["action"] = "BLOCKED" if exc.status_code == 403 else "ERROR"
            decision["reason_code"] = "RISK_BLOCKED" if exc.status_code == 403 else "EXECUTION_ERROR"
            decision["detail"] = str(exc.detail)[:300]
        except Exception as exc:  # цикл не має права вбити застосунок
            decision["action"] = "ERROR"
            decision["reason_code"] = "EXECUTION_ERROR"
            decision["detail"] = str(exc)[:300]
        if decision["action"] in ("BLOCKED", "ERROR"):
            # NOTIFY-001 (0.6.0): цикл голосно каже про блокування; dedup за
            # символом+причиною (10 хв) — без щомилинного спаму звуком.
            _notify("warn" if decision["action"] == "BLOCKED" else "error", "cycle",
                    f"Цикл: {decision['action']} {symbol}", decision["detail"],
                    dedup_key=f"cycle-block:{symbol}:{decision['reason_code']}",
                    dedup_window_s=600.0)
        entry["reason_code"] = decision["reason_code"]
        entry["action"] = decision["action"]
        funnel_entries.append(entry)
        decisions.append(decision)
        last_by_series[series_key] = {"bar_id": bar_id, "action": decision["action"]}
    if not latest:
        funnel_entries.append({"reason_code": "NO_SERIES"})
    funnel_snapshot = build_funnel(funnel_entries)
    fresh_state = await asyncio.to_thread(store.record_cycle, decisions,
                                          funnel=funnel_snapshot)
    summary["decisions"] = len(decisions)
    summary["funnel"] = fresh_state.get("funnel") or funnel_snapshot
    return summary


_SIGNAL_ATR_CACHE: dict[tuple, tuple[float, int]] = {}
_SIGNAL_ATR_TTL_MS = 300_000


def _signal_price_from_ticker(ticker: dict):
    def _num(key: str):
        value = ticker.get(key) if isinstance(ticker, dict) else None
        try:
            return float(value) if value not in (None, "") else None
        except (TypeError, ValueError):
            return None

    bid, ask = _num("bid"), _num("ask")
    if bid and ask and bid > 0 and ask > 0:
        return (bid + ask) / 2
    return bid or ask or _num("price") or _num("lastPrice") or _num("last")


def _signals_snapshot():
    settings = _get_signal_settings_store().get()
    log = _get_prediction_log()
    latest = {name: log.latest_predictions(name) for name in _SIGNAL_STRATEGIES}
    joint = log.per_joint_stats()
    ready = bool(joint.get("ready"))
    gate = _my_signals.build_gate(joint.get("cells") or [], ready, settings["min_accuracy_pct"])
    return settings, latest, gate, ready


def _signal_atr_for(symbol: str, interval: str, now: int):
    cached = _SIGNAL_ATR_CACHE.get((symbol, interval))
    if cached is not None and now - cached[1] < _SIGNAL_ATR_TTL_MS:
        return cached[0]
    try:
        columns = _load_history_columns(_get_history_store(), symbol, interval)
        value = _my_signals.atr_from_columns(columns)
    except Exception:
        return None
    if value:
        _SIGNAL_ATR_CACHE[(symbol, interval)] = (float(value), now)
    return value


async def _my_signals_tick() -> None:
    engine = _get_signal_engine()
    settings, latest, gate, ready = await asyncio.to_thread(_signals_snapshot)
    now = _my_signals.now_ms()
    threshold = settings["min_accuracy_pct"]
    votes = _my_signals.collect_votes(latest, gate, ready, threshold, now)
    active = engine.active_signals()
    active_keys = {(s["symbol"], s["interval"]) for s in active}
    symbols = {s["symbol"] for s in active}
    formation_keys = [key for key in votes if key not in active_keys and key[0] not in EXCLUDED_UNIVERSE_SYMBOLS]  # 0.2.94: стабільні пари не формують нових сигналів
    for symbol, _interval in formation_keys:
        symbols.add(symbol)
    prices: dict[str, float] = {}
    if symbols:
        async def _fetch(sym: str):
            try:
                ticker = await asyncio.wait_for(service.ticker(sym), timeout=8)
                return sym, _signal_price_from_ticker(ticker)
            except Exception:
                return sym, None

        for sym, price in await asyncio.gather(*(_fetch(s) for s in sorted(symbols))):
            if price:
                prices[sym] = price
    atr_by_key: dict[tuple, float] = {}
    for key in formation_keys:
        value = await asyncio.to_thread(lambda k=key: _signal_atr_for(k[0], k[1], now))
        if value:
            atr_by_key[key] = float(value)
    events = await asyncio.to_thread(
        lambda: engine.evaluate(
            latest_by_strategy=latest, gate=gate, gate_ready=ready, prices=prices,
            atr_by_key=atr_by_key, now_ms=now, min_accuracy_pct=threshold))
    for event in events:
        if _my_signals.notification_allowed(settings, event["type"]):
            _notification_store.emit(
                event["level"], "signal", event["title"], event["detail"],
                dedup_key=f"{event['signal_id']}:{event['type']}:{event['at_ms']}",
                dedup_window_s=120.0)
    await asyncio.to_thread(
        lambda: engine.save(default_data_dir() / "my_signals.json"))


async def _my_signals_loop() -> None:
    """MY SIGNALS (0.2.89): фоновий тік рушія кожні 20 с — сигнали й сповіщення живуть незалежно від відкритої сторінки."""
    while True:
        try:
            await _my_signals_tick()
        except asyncio.CancelledError:
            raise
        except Exception:
            pass  # фонова задача не кладе застосунок через недоступний журнал/ціни
        await asyncio.sleep(20)


async def _paper_cycle_loop() -> None:
    """PAPER-001 background loop: one pass per minute, forever quiet."""
    while True:
        try:
            await _paper_cycle_once()
        except Exception:
            pass  # наступний цикл повторить; цикл не має права вбити застосунок
        await asyncio.sleep(_PAPER_CYCLE_INTERVAL_SECONDS)


@app.get("/api/paper-cycle/status")
async def paper_cycle_status():
    """PAPER-001: налаштування, лічильники, рішення та воронка причин (FUNNEL-001)."""
    settings, state = await asyncio.to_thread(_get_paper_cycle_store().get)
    funnel = state.get("funnel")
    if not settings["enabled"] and not (funnel or {}).get("counts"):
        # Вимкнений цикл воронку не рахує — чесна одна причина у статусі.
        funnel = _funnel_pass("CYCLE_DISABLED")
    return {"settings": settings, "state": state,
            "funnel": funnel or build_funnel([]), "mode": "PAPER_ONLY"}


@app.post("/api/paper-cycle/settings")
async def paper_cycle_settings(payload: PaperCycleSettingsRequest):
    raw = {
        "enabled": payload.enabled,
        "signal_strategy": payload.signal_strategy,
        "buy_probability": payload.buy_probability,
        "sell_probability": payload.sell_probability,
        "order_percent": payload.order_percent,
    }
    try:
        settings = await asyncio.to_thread(_get_paper_cycle_store().set_settings, raw)
    except (PaperCycleError, OSError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"settings": settings, "mode": "PAPER_ONLY"}


@app.post("/api/paper-cycle/run-once")
async def paper_cycle_run_once():
    """Ручний один прохід циклу зараз (той самий код, що й фоновий)."""
    summary = await _paper_cycle_once()
    _settings, state = await asyncio.to_thread(_get_paper_cycle_store().get)
    return {"summary": summary, "state": state, "mode": "PAPER_ONLY"}


# --- API модуля ризиків (Stage 06, крок 1) ---

class RiskSettingsRequest(BaseModel):
    risk_per_trade_pct: str
    daily_loss_limit_pct: str
    max_drawdown_pct: str
    max_positions: int
    # RISK-004 (0.1.97): необов'язкове для сумісності зі старими клієнтами —
    # відсутнє значення означає «лишити збережене».
    min_quote_volume_24h: str | None = None
    # RISK-004 (0.1.104): так само необов'язкові — None лишає збережене.
    correlation_threshold: str | None = None
    max_correlated_positions: int | None = None


class RiskEmergencyRequest(BaseModel):
    action: str


_RISK_EMERGENCY_ACTIONS = frozenset({
    "STOP_ENTRIES", "RESUME_ENTRIES", "OBSERVATION_ON", "OBSERVATION_OFF", "CLOSE_ALL",
})


@app.get("/api/risk/status")
async def risk_status():
    return await _risk_status_payload()


@app.post("/api/risk/settings")
async def risk_settings(payload: RiskSettingsRequest):
    risk_per_trade = _parse_trade_amount(payload.risk_per_trade_pct, "Ризик на угоду")
    daily_limit = _parse_trade_amount(payload.daily_loss_limit_pct, "Денний ліміт збитку")
    max_drawdown = _parse_trade_amount(payload.max_drawdown_pct, "Максимальна просадка")
    if isinstance(payload.max_positions, bool) or not isinstance(payload.max_positions, int) \
            or not 1 <= payload.max_positions <= 20:
        raise HTTPException(status_code=422, detail="Максимум одночасних позицій має бути цілим числом від 1 до 20.")
    if payload.min_quote_volume_24h is None:
        try:
            min_quote_volume = _get_risk_store().get()[0].min_quote_volume_24h
        except (RiskError, OSError) as exc:
            raise HTTPException(
                status_code=503,
                detail="Не вдалося прочитати налаштування ризиків (risk.json).",
            ) from exc
    else:
        min_quote_volume = _parse_non_negative_amount(
            payload.min_quote_volume_24h, "Мінімальний обсяг 24г")
    # RISK-004 (0.1.104): відсутні поля кореляційного гейта лишають збережені.
    if payload.correlation_threshold is None or payload.max_correlated_positions is None:
        try:
            current_config = _get_risk_store().get()[0]
        except (RiskError, OSError) as exc:
            raise HTTPException(
                status_code=503,
                detail="Не вдалося прочитати налаштування ризиків (risk.json).",
            ) from exc
        correlation_threshold = (
            current_config.correlation_threshold
            if payload.correlation_threshold is None
            else _parse_non_negative_amount(
                payload.correlation_threshold, "Поріг кореляції")
        )
        max_correlated = (
            current_config.max_correlated_positions
            if payload.max_correlated_positions is None
            else payload.max_correlated_positions
        )
    else:
        correlation_threshold = _parse_non_negative_amount(
            payload.correlation_threshold, "Поріг кореляції")
        max_correlated = payload.max_correlated_positions
    if isinstance(max_correlated, bool) or not isinstance(max_correlated, int) \
            or not 0 <= max_correlated <= 20:
        raise HTTPException(
            status_code=422,
            detail="Максимум корельованих відкритих позицій має бути цілим числом від 0 до 20.",
        )
    try:
        config = RiskConfig(
            risk_per_trade=risk_per_trade,
            daily_loss_limit=daily_limit,
            max_drawdown=max_drawdown,
            max_positions=payload.max_positions,
            max_leverage=Decimal("1"),
            min_quote_volume_24h=min_quote_volume,
            correlation_threshold=correlation_threshold,
            max_correlated_positions=max_correlated,
        )
    except RiskError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    try:
        _get_risk_store().set_config(config)
    except (RiskError, OSError) as exc:
        raise HTTPException(status_code=503, detail="Не вдалося зберегти налаштування ризиків (risk.json).") from exc
    return await _risk_status_payload()


@app.post("/api/risk/emergency")
async def risk_emergency(payload: RiskEmergencyRequest):
    action = payload.action.strip().upper() if isinstance(payload.action, str) else ""
    if action not in _RISK_EMERGENCY_ACTIONS:
        raise HTTPException(
            status_code=422,
            detail="Невідома аварійна дія. Доступно: STOP_ENTRIES, RESUME_ENTRIES, OBSERVATION_ON, OBSERVATION_OFF, CLOSE_ALL.",
        )
    store = _get_risk_store()
    try:
        if action == "STOP_ENTRIES":
            store.set_switches(entries_stopped=True)
        elif action == "RESUME_ENTRIES":
            store.set_switches(entries_stopped=False)
        elif action == "OBSERVATION_ON":
            store.set_switches(observation_mode=True)
        elif action == "OBSERVATION_OFF":
            store.set_switches(observation_mode=False)
    except (RiskError, OSError) as exc:
        raise HTTPException(status_code=503, detail="Не вдалося зберегти стан перемикачів ризику (risk.json).") from exc
    if action != "CLOSE_ALL":
        return await _risk_status_payload()

    # CLOSE_ALL — це вихід, тому шлюз ризиків його не блокує ніколи.
    # RA-17 (0.2.51): кожна позиція закривається через _execute_sell, а не
    # напряму через wallet — ордер проходить машину станів EXEC-001
    # (реєстр, план виконання, venue-фільтри), а захисний ордер прибирає
    # той самий шлях. Невдачі чесно повертаються у списку failed.
    wallet = _get_wallet()
    try:
        snapshot = wallet.snapshot()
    except (WalletError, OSError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    closed: list[dict] = []
    failed: list[dict] = []
    for position in snapshot.positions:
        try:
            result = await _execute_sell(
                position.symbol, position.quantity, f"close-all-{uuid4().hex}")
        except HTTPException as exc:
            failed.append({"symbol": position.symbol, "detail": str(exc.detail)})
            continue
        closed.append(result)
    return {"closed": closed, "failed": failed, "mode": "PAPER_ONLY"}


# --- API захисних ордерів SL/TP (Stage 06, крок 2) ---

class ProtectiveOrderRequest(BaseModel):
    symbol: str
    stop_loss_price: str | None = None
    take_profit_price: str | None = None


class ProtectiveCancelRequest(BaseModel):
    symbol: str


async def _fresh_bid(symbol: str) -> Decimal:
    """Fresh Binance bid for protective evaluation; honest 503 otherwise."""
    try:
        ticker = await service.ticker(symbol)
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail="Немає свіжої ціни Binance для перевірки захисного ордера.",
        ) from exc
    if ticker.get("status") != "TIME_UNVERIFIED":
        raise HTTPException(
            status_code=503,
            detail="Немає свіжої ціни Binance; застарілі дані не використовуються для захисних ордерів.",
        )
    try:
        bid = Decimal(str(ticker["bid"]))
    except (InvalidOperation, KeyError, ValueError) as exc:
        raise HTTPException(status_code=503, detail="Binance повернув некоректний Bid.") from exc
    if not bid.is_finite() or bid <= 0:
        raise HTTPException(status_code=503, detail="Binance повернув некоректний Bid.")
    return bid


async def _protective_status_payload() -> dict:
    store = _get_protective_store()

    def _load_orders_and_snapshot():
        return store.list_orders(), _wallet_snapshot_cached()

    # 0.2.40: синхронні читання сховищ — у потоці, не на event loop
    # (під GIL-навантаженням фоновим прогоном пустіли саме такі запити).
    try:
        orders, snapshot = await asyncio.to_thread(_load_orders_and_snapshot)
    except (ProtectiveError, WalletError, OSError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    positions = {position.symbol: position for position in snapshot.positions}
    payload_orders = []
    for order in orders:
        position = positions.get(order.symbol)
        fresh_bid: Decimal | None = None
        state = "MONITORING"
        if position is None:
            state = "POSITION_GONE"
        else:
            try:
                fresh_bid = await _fresh_bid(order.symbol)
            except HTTPException:
                fresh_bid = None
                state = "NO_FRESH_PRICE"
            if fresh_bid is not None:
                trigger = order.trigger_for(fresh_bid)
                if trigger == "STOP_LOSS":
                    state = "WOULD_TRIGGER_STOP_LOSS"
                elif trigger == "TAKE_PROFIT":
                    state = "WOULD_TRIGGER_TAKE_PROFIT"
        payload_orders.append({
            "symbol": order.symbol,
            "stop_loss_price": format(order.stop_loss_price, "f") if order.stop_loss_price is not None else None,
            "take_profit_price": format(order.take_profit_price, "f") if order.take_profit_price is not None else None,
            "reference_price": format(order.reference_price, "f"),
            "created_at": order.created_at,
            "quantity": format(position.quantity, "f") if position is not None else None,
            "average_cost_usdt": (
                format(position.average_cost_usdt, "f")
                if position is not None and position.average_cost_usdt is not None else None
            ),
            "fresh_bid": format(fresh_bid, "f") if fresh_bid is not None else None,
            "state": state,
        })
    return {"initialized": snapshot.initialized, "orders": payload_orders, "mode": "PAPER_ONLY"}


@app.get("/api/protective/status")
async def protective_status():
    return await _protective_status_payload()


@app.post("/api/protective/orders")
async def protective_place(payload: ProtectiveOrderRequest):
    symbol = payload.symbol.strip().upper()
    if not is_usdt_pair(symbol):
        raise HTTPException(
            status_code=400,
            detail=f"Непідтримуваний символ: {payload.symbol!r}. Потрібна USDT-пара у форматі BTCUSDT.",
        )
    stop_loss = _parse_optional_price(payload.stop_loss_price, "Стоп-лос")
    take_profit = _parse_optional_price(payload.take_profit_price, "Тейк-профіт")
    if stop_loss is None and take_profit is None:
        raise HTTPException(status_code=422, detail="Вкажіть щонайменше стоп-лос або тейк-профіт.")
    wallet = _get_wallet()
    try:
        snapshot = wallet.snapshot()
    except (WalletError, OSError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    position = next((item for item in snapshot.positions if item.symbol == symbol), None)
    if not snapshot.initialized or position is None:
        raise HTTPException(
            status_code=409,
            detail=f"Немає відкритої позиції {symbol}; захисний ордер не встановлено.",
        )
    reference = await _fresh_bid(symbol)
    if stop_loss is not None and stop_loss >= reference:
        raise HTTPException(
            status_code=422,
            detail=f"Стоп-лос ({format(stop_loss, 'f')}) має бути нижчим за поточний Bid ({format(reference, 'f')}).",
        )
    if take_profit is not None and take_profit <= reference:
        raise HTTPException(
            status_code=422,
            detail=f"Тейк-профіт ({format(take_profit, 'f')}) має бути вищим за поточний Bid ({format(reference, 'f')}).",
        )
    if stop_loss is not None:
        if position.average_cost_usdt is None:
            raise HTTPException(status_code=503, detail="Не вдалося визначити середню ціну позиції для перевірки ризику.")
        try:
            config, _state = _get_risk_store().get()
        except (RiskError, OSError) as exc:
            raise HTTPException(status_code=503, detail="Модуль ризиків недоступний (risk.json).") from exc
        equity, _basis = await _current_equity(snapshot)
        # RA-12 (0.2.51): той самий fail-closed, що й для нових входів
        # (AUD-05): капітал за собівартістю може завищувати знаменник
        # ліміту 0.5% — стоп за неверифікованого капіталу не ставимо.
        if _basis in ("COST", "MIXED"):
            raise HTTPException(
                status_code=403,
                detail=("Модуль ризиків блокує встановлення стопа [EQUITY_UNVERIFIED]: немає свіжих цін "
                        "для всіх відкритих позицій, тому капітал для ліміту достовірно не оцінити. "
                        "Зачекайте свіжих даних і спробуйте ще раз."),
            )
        risk_usdt = position_risk_usdt(position.quantity, position.average_cost_usdt, stop_loss)
        risk_limit_usdt = equity * config.risk_per_trade
        if risk_usdt > risk_limit_usdt:
            raise HTTPException(
                status_code=403,
                detail=(
                    f"Ризик позиції за цим стопом становить {format(risk_usdt, 'f')} USDT, "
                    f"що перевищує ліміт {format(config.risk_per_trade, 'f')} від капіталу "
                    f"({format(risk_limit_usdt, 'f')} USDT). Підніміть стоп ближче до ціни або зменшіть позицію."
                ),
            )
    store = _get_protective_store()
    try:
        store.upsert(new_order(symbol, stop_loss, take_profit, reference))
        _place_protective_state(symbol)
    except ProtectiveError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except OSError as exc:
        raise HTTPException(status_code=503, detail="Не вдалося зберегти захисний ордер (protective.json).") from exc
    return await _protective_status_payload()


@app.post("/api/protective/cancel")
async def protective_cancel(payload: ProtectiveCancelRequest):
    symbol = payload.symbol.strip().upper()
    if not is_usdt_pair(symbol):
        raise HTTPException(
            status_code=400,
            detail=f"Непідтримуваний символ: {payload.symbol!r}. Потрібна USDT-пара у форматі BTCUSDT.",
        )
    try:
        removed = _get_protective_store().remove(symbol)
    except (ProtectiveError, OSError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if removed:
        _set_protective_state(symbol, ProtectiveState.CANCELLED)
    return {"symbol": symbol, "removed": removed, "mode": "PAPER_ONLY"}


_protective_eval_lock = asyncio.Lock()
_limit_eval_lock = asyncio.Lock()


async def _evaluate_protective_now() -> dict:
    """One protective evaluation pass (route and background loop share it).

    Serialized by _protective_eval_lock so the UI button and the backend
    loop can never sell the same position twice. Never gated by risk
    limits: protective exits are exits. Orders whose position no longer
    exists are cleaned up and reported, not hidden.
    """
    async with _protective_eval_lock:
        return await _evaluate_protective_locked()


async def _evaluate_protective_locked() -> dict:
    store = _get_protective_store()
    try:
        orders = store.list_orders()
    except (ProtectiveError, OSError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    wallet = _get_wallet()
    try:
        snapshot = wallet.snapshot()
    except (WalletError, OSError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    positions = {position.symbol: position for position in snapshot.positions}
    executed: list[dict] = []
    failed: list[dict] = []
    cleaned: list[dict] = []
    for order in orders:
        position = positions.get(order.symbol)
        if position is None:
            try:
                if store.remove(order.symbol):
                    _set_protective_state(order.symbol, ProtectiveState.DROPPED)
            except (ProtectiveError, OSError):
                pass  # status чесно покаже POSITION_GONE, поки файл доступний
            cleaned.append({"symbol": order.symbol, "reason": "POSITION_GONE"})
            continue
        try:
            bid = await _fresh_bid(order.symbol)
        except HTTPException as exc:
            failed.append({"symbol": order.symbol, "detail": str(exc.detail)})
            continue
        trigger = order.trigger_for(bid)
        if trigger is None:
            continue
        trigger_key = f"protective-{uuid4().hex}"
        trigger_order = _register_order(
            trigger_key, order.symbol, "SELL", amount=str(position.quantity))
        trigger_order.execution_mode = "protective-trigger"
        fee_kwargs = await _resolve_fee_kwargs("SELL")
        try:
            result = wallet.sell_market(
                order.symbol, position.quantity, bid,
                _simulation_fee_policy(), trigger_key, **fee_kwargs,
            )
        except WalletError as exc:
            _order_transition(trigger_order, OrderState.REJECTED, str(exc))
            failed.append({"symbol": order.symbol, "detail": str(exc)})
            continue
        except OSError:
            _order_transition(trigger_order, OrderState.REJECTED,
                                "Не вдалося записати локальний журнал віртуального гаманця.")
            failed.append({"symbol": order.symbol, "detail": "Не вдалося записати локальний журнал віртуального гаманця."})
            continue
        _order_transition(trigger_order, OrderState.FILLED, f"trigger={trigger}")
        try:
            if store.remove(order.symbol):
                _set_protective_state(order.symbol, ProtectiveState.TRIGGERED)
        except (ProtectiveError, OSError):
            pass  # позиція вже закрита; evaluate прибере залишок наступного разу
        executed.append({"symbol": order.symbol, "trigger": trigger, "trade": _trade_payload(result)})
    return {"executed": executed, "failed": failed, "cleaned": cleaned, "mode": "PAPER_ONLY"}


@app.post("/api/protective/evaluate")
async def protective_evaluate():
    return await _evaluate_protective_now()


async def _protective_background_tick() -> None:
    """One background pass (AUD-01): evaluate only when orders stand.

    Failures here must never kill the loop or surface as fake success —
    the status endpoint reports store problems honestly; a missing fresh
    price simply leaves the order standing for the next pass.
    """
    try:
        if _get_protective_store().list_orders():
            await _evaluate_protective_now()
    except Exception:
        pass


async def _protective_background_loop() -> None:
    while True:
        await _protective_background_tick()
        await asyncio.sleep(30)


# --- Лімітні ордери (0.5.0): стояння, оцінка за свіжими цінами, maker-fill ---

def _limit_venue_kwargs(venue: dict | None) -> dict:
    if venue is None:
        return {}
    return {"quantity_step": venue.get("step_size"),
            "min_qty": venue.get("min_qty"),
            "min_notional": venue.get("min_notional")}


async def _evaluate_limit_orders_now() -> dict:
    """One limit-order evaluation pass (route, placement and loop share it).

    Serialized by _limit_eval_lock. A crossed BUY fills at exactly its
    limit price with the MAKER rate under the buy lock + recovery gate +
    Stage 06 risk gate (same entry rules as market buys); a crossed SELL
    fills at its limit price with the MAKER rate, never risk-gated.
    Transient failures (>=500, fresh-price outages) leave the order
    PLACED for the next pass; firm blocks (403 risk gate, 409 wallet)
    reject it honestly with the reason stored on the order.
    """
    async with _limit_eval_lock:
        return await _evaluate_limit_orders_locked()


async def _evaluate_limit_orders_locked() -> dict:
    store = _get_limit_store()
    try:
        orders = [order for order in store.list_orders() if order.status == LIMIT_PLACED]
    except (LimitOrderError, OSError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    wallet = _get_wallet()
    executed: list[dict] = []
    failed: list[dict] = []
    rejected: list[dict] = []
    for order in orders:
        try:
            _price, bid, ask = await _fresh_execution_prices(order.symbol, order.side)
        except HTTPException as exc:
            failed.append({"id": order.id, "symbol": order.symbol, "detail": str(exc.detail)})
            continue
        if not order.crossed(bid, ask):
            continue
        key = f"limit-{order.id}"
        registered = _register_order(
            key, order.symbol, order.side,
            amount=str(order.amount_usdt if order.side == "BUY" else order.quantity))
        registered.execution_mode = "limit-maker"
        try:
            venue_kwargs = _limit_venue_kwargs(await _venue_filters(order.symbol))
            fee_kwargs = await _resolve_fee_kwargs(order.side)
            if order.side == "BUY":
                async with _buy_lock:
                    _enforce_recovery_gate()
                    await _enforce_risk_gate(
                        order.symbol, order.amount_usdt, key, proposed_risk_usdt=None)
                    _order_transition(registered, OrderState.RISK_CHECKED)
                    trade_payload = _run_wallet_trade(lambda: wallet.buy_market(
                        order.symbol, order.amount_usdt, order.limit_price,
                        _simulation_fee_policy(), key,
                        request_amount_usdt=order.amount_usdt,
                        liquidity=Liquidity.MAKER, **fee_kwargs, **venue_kwargs))
            else:
                trade_payload = _run_wallet_trade(lambda: wallet.sell_market(
                    order.symbol, order.quantity, order.limit_price,
                    _simulation_fee_policy(), key,
                    liquidity=Liquidity.MAKER, **fee_kwargs, **venue_kwargs))
        except HTTPException as exc:
            _order_transition(registered, OrderState.REJECTED, str(exc.detail))
            if exc.status_code >= 500:
                failed.append({"id": order.id, "symbol": order.symbol, "detail": str(exc.detail)})
            else:
                updated = order.transitioned(LIMIT_REJECTED, reason=str(exc.detail))
                try:
                    store.save(updated)
                except (LimitOrderError, OSError):
                    failed.append({"id": order.id, "symbol": order.symbol,
                                   "detail": "Виконання відхилено, але стан ордера не збережено."})
                    continue
                _notify("warn", "limit", f"Лімітний ордер відхилено: {order.symbol}",
                        str(exc.detail), dedup_key=f"limit-rejected:{order.id}",
                        dedup_window_s=300.0)
                rejected.append({"order": limit_order_payload(updated), "detail": str(exc.detail)})
            continue
        except (WalletError, OSError) as exc:
            _order_transition(registered, OrderState.REJECTED, str(exc) or "Помилка гаманця.")
            failed.append({"id": order.id, "symbol": order.symbol, "detail": str(exc)})
            continue
        _order_transition(registered, OrderState.FILLED, "limit-maker")
        updated = order.transitioned(
            LIMIT_FILLED, reason="Лімітну ціну досягнуто свіжими котируваннями Binance.",
            fill_price=order.limit_price,
            fill_quantity=Decimal(str(trade_payload["quantity"])),
            fill_key=key)
        try:
            store.save(updated)
        except (LimitOrderError, OSError):
            # Угода в журналі є (ідемпотентний ключ limit-<id>): наступний
            # прохід replay-поверне її саму і стан збережеться тоді.
            failed.append({"id": order.id, "symbol": order.symbol,
                           "detail": "Угоду виконано, але стан ордера не збережено; повторить наступна оцінка."})
            continue
        executed.append({"order": limit_order_payload(updated), "trade": trade_payload})
    return {"executed": executed, "failed": failed, "rejected": rejected, "mode": "PAPER_ONLY"}


@app.post("/api/wallet/limit-orders", status_code=201)
async def wallet_limit_order_create(payload: WalletLimitOrderRequest):
    """Place a paper limit order; funds are validated now and again at fill."""
    symbol = payload.symbol.strip().upper()
    if not is_usdt_pair(symbol):
        raise HTTPException(
            status_code=400,
            detail=f"Непідтримуваний символ: {payload.symbol!r}. Потрібна USDT-пара у форматі BTCUSDT.")
    side = payload.side.strip().upper()
    if side not in ("BUY", "SELL"):
        raise HTTPException(status_code=422, detail='Сторона має бути "BUY" або "SELL".')
    limit_price = _parse_trade_amount(payload.limit_price, "Лімітна ціна")
    wallet = _get_wallet()
    try:
        snapshot = wallet.snapshot()
    except (WalletError, OSError) as exc:
        raise HTTPException(status_code=503, detail=f"Віртуальний гаманець недоступний: {exc}") from exc
    if not snapshot.initialized:
        raise HTTPException(
            status_code=409,
            detail="Віртуальний рахунок ще не створено; спочатку задайте початковий баланс.")
    amount = quantity = None
    if side == "BUY":
        if payload.quantity is not None:
            raise HTTPException(
                status_code=422, detail="Для купівлі вказуйте amount_usdt, а не quantity.")
        amount = _parse_trade_amount(payload.amount_usdt, "Сума купівлі")
        if amount > snapshot.cash:
            raise HTTPException(
                status_code=422,
                detail=f"Недостатньо віртуальних USDT: вільно {format(snapshot.cash, 'f')}, "
                       f"потрібно {format(amount, 'f')}.")
    else:
        if payload.amount_usdt is not None:
            raise HTTPException(
                status_code=422, detail="Для продажу вказуйте quantity, а не amount_usdt.")
        quantity = _parse_trade_amount(payload.quantity, "Кількість для продажу")
        position = next((p for p in snapshot.positions if p.symbol == symbol), None)
        if position is None or quantity > position.quantity:
            raise HTTPException(
                status_code=422,
                detail=f"Недостатньо {symbol} на рахунку для цього продажу.")
    order = new_limit_order(symbol, side, limit_price, amount_usdt=amount, quantity=quantity)
    try:
        _get_limit_store().create(order)
    except (LimitOrderError, OSError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    # Ринковий ліміт виконується без очікування фонового циклу; помилка
    # оцінки ордер не скасовує — він чесно лишається PLACED.
    try:
        await _evaluate_limit_orders_now()
    except Exception:
        pass
    try:
        current = _get_limit_store().get(order.id)
    except (LimitOrderError, OSError):
        current = None
    return limit_order_payload(current or order)


@app.get("/api/wallet/limit-orders")
async def wallet_limit_orders_list():
    try:
        orders = _get_limit_store().list_orders()
    except (LimitOrderError, OSError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {"orders": [limit_order_payload(order) for order in orders], "mode": "PAPER_ONLY"}


# POST, а не DELETE: Electron-міст (window.marketApi) має лише GET/POST.
@app.post("/api/wallet/limit-orders/{order_id}/cancel")
async def wallet_limit_order_cancel(order_id: str):
    store = _get_limit_store()
    try:
        order = store.get(order_id)
    except (LimitOrderError, OSError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if order is None:
        raise HTTPException(status_code=404, detail=f"Лімітний ордер {order_id!r} не знайдено.")
    if order.status != LIMIT_PLACED:
        raise HTTPException(
            status_code=409,
            detail=f"Ордер уже не активний (статус {order.status}); скасовувати нічого.")
    updated = order.transitioned(LIMIT_CANCELLED, reason="Скасовано користувачем.")
    try:
        store.save(updated)
    except (LimitOrderError, OSError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return limit_order_payload(updated)


@app.post("/api/wallet/limit-orders/evaluate")
async def wallet_limit_orders_evaluate():
    return await _evaluate_limit_orders_now()


async def _limit_background_tick() -> None:
    """One background pass: evaluate only when limit orders stand (0.5.0)."""
    try:
        if any(order.status == LIMIT_PLACED for order in _get_limit_store().list_orders()):
            await _evaluate_limit_orders_now()
    except Exception:
        pass


async def _limit_background_loop() -> None:
    while True:
        await _limit_background_tick()
        await asyncio.sleep(30)


# --- Історія свічок: API (Stage 07, крок 1) ---

# DIAG-001i: фонові записи свічок графіка з coalescing за серією —
# поки один запис чекає лок історії, наступні поллінги графіка (15 с)
# не плодять черги дублікатів: свіжий знімок кожен поллінг перекриває
# попередній, тож пропущене підхопить наступний вхід.
_chart_persist_pending: set[tuple[str, str]] = set()
_chart_persist_tasks: set[asyncio.Task] = set()


def _schedule_chart_persist(symbol: str, interval: str, candles) -> None:
    if not candles:
        return
    key = (symbol, interval)
    if key in _chart_persist_pending:
        return
    _chart_persist_pending.add(key)
    task = asyncio.create_task(
        asyncio.to_thread(_persist_chart_candles, symbol, interval, candles))

    def _done(done_task: asyncio.Task, _key=key) -> None:
        _chart_persist_pending.discard(_key)
        _chart_persist_tasks.discard(done_task)

    _chart_persist_tasks.add(task)
    task.add_done_callback(_done)


def _persist_chart_candles(symbol: str, interval: str, candles) -> None:
    """Best-effort capture of closed chart candles into the history store.

    The chart must never break because of storage: failures are recorded
    in history status (`last_error`) instead of failing the request.
    Only candles the server-time snapshot already classified as closed
    are persisted, and the store re-checks close_time < received time.
    """
    if interval not in HISTORY_INTERVALS_MS or not candles:
        return
    try:
        step = HISTORY_INTERVALS_MS[interval]
        records = []
        for candle in candles:
            if not candle.get("closed"):
                continue
            open_time = int(candle["event_time_ms"])
            records.append({
                "open_time_ms": open_time,
                "close_time_ms": open_time + step - 1,
                "open": candle["open"],
                "high": candle["high"],
                "low": candle["low"],
                "close": candle["close"],
                "volume": candle["volume"],
            })
        if records:
            _get_history_store().append_candles(symbol, interval, records)
    except Exception:
        pass  # статус історії чесно покаже last_error при наступному запиті


class HistoryBackfillRequest(BaseModel):
    symbol: str
    interval: str


_BACKFILL_INITIAL_CANDLES = 1500
_BACKFILL_MAX_PAGES = 20


@app.get("/api/history/status")
async def history_status():
    try:
        # 0.2.29: статус історії сканує сотні файлів — потік, не event loop.
        return await asyncio.to_thread(_get_history_store().status)
    except (HistoryError, OSError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


class HistoryParquetRequest(BaseModel):
    symbol: str
    interval: str



# --- Parquet auto-refresh (0.2.21) -------------------------------------------
# Жалоба користувача 2026-12-26: попередження про застарілий Parquet
# «завжди висить червоним». Тепер фоновий цикл сам переекспортовує лише
# застарілі серії, щойно історія виросла на >=1000 рядків після останнього
# експорту (той самий поріг, що в selfcheck _STALE_ROWS_WARN). Експорт іде
# через _run_heavy (ресурсний гейт + RAM-guard RES-001); блокування або
# помилка просто відкладають спробу до наступного раунду — цикл ніколи
# не ламає застосунок і не чіпає торгові шляхи.

_PARQUET_AUTO_STALE_ROWS = 1000
_PARQUET_AUTO_INTERVAL_S = 60.0
_PARQUET_AUTO_MIN_ATTEMPT_GAP_S = 120.0
_parquet_auto_lock = threading.Lock()
_parquet_auto_state: dict = {
    "last_attempt_at": 0.0,
    "last_export_at_ms": None,
    "last_files": 0,
    "last_error": None,
}


def _parquet_auto_targets(status: dict) -> dict[str, list[str]]:
    """interval -> symbols whose Parquet file lags the JSONL history."""
    targets: dict[str, list[str]] = {}
    for entry in status.get("entries", []):
        if entry.get("stale") and int(entry.get("rows_behind", 0) or 0) > 0:
            targets.setdefault(str(entry["interval"]), []).append(str(entry["symbol"]))
    return targets


def _parquet_auto_due(status: dict | None, *, now_s: float, last_attempt_s: float) -> bool:
    if not status:
        return False
    if int(status.get("stale_rows_behind", 0) or 0) < _PARQUET_AUTO_STALE_ROWS:
        return False
    if now_s - last_attempt_s < _PARQUET_AUTO_MIN_ATTEMPT_GAP_S:
        return False
    return bool(_parquet_auto_targets(status))


async def _maybe_auto_export_parquet() -> int:
    """Re-export stale Parquet series in background; returns files exported."""
    store = _get_parquet_store()
    try:
        status = await asyncio.to_thread(store.status)
    except Exception:
        return 0
    with _parquet_auto_lock:
        last_attempt = float(_parquet_auto_state.get("last_attempt_at", 0.0))
    if not _parquet_auto_due(status, now_s=time.monotonic(), last_attempt_s=last_attempt):
        return 0
    with _parquet_auto_lock:
        _parquet_auto_state["last_attempt_at"] = time.monotonic()
    exported = 0
    errors: list[str] = []
    for interval, symbols in _parquet_auto_targets(status).items():
        try:
            report = await asyncio.to_thread(_run_heavy, store.export_many, symbols, interval)
            exported += len(report.get("results", []))
            errors.extend(str(f.get("detail", "")) for f in report.get("failed", []))
        except Exception as exc:  # RAM-guard 409, IO — наступний раунд спробує ще
            errors.append(str(exc))
    with _parquet_auto_lock:
        _parquet_auto_state["last_error"] = "; ".join(e for e in errors if e)[:300] or None
        if exported:
            _parquet_auto_state["last_export_at_ms"] = int(
                datetime.now(timezone.utc).timestamp() * 1000)
            _parquet_auto_state["last_files"] = exported
    return exported


async def _parquet_auto_refresh_loop() -> None:
    while True:
        await asyncio.sleep(_PARQUET_AUTO_INTERVAL_S)
        try:
            await _maybe_auto_export_parquet()
        except Exception:
            pass  # фонова зручність ніколи не ламає застосунок


@app.get("/api/history/parquet/status")
async def history_parquet_status():
    try:
        payload = await asyncio.to_thread(_get_parquet_store().status)
    except (ParquetError, HistoryError, OSError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    with _parquet_auto_lock:
        payload["auto_refresh"] = {
            "last_export_at_ms": _parquet_auto_state["last_export_at_ms"],
            "last_files": _parquet_auto_state["last_files"],
            "last_error": _parquet_auto_state["last_error"],
        }
    return payload


@app.post("/api/history/parquet")
async def history_parquet_export(payload: HistoryParquetRequest):
    """Export stored JSONL candles to Parquet (Stage 07 step 2)."""
    symbol = payload.symbol.strip().upper()
    interval = payload.interval.strip()
    if symbol != "ALL" and not is_usdt_pair(symbol):
        raise HTTPException(
            status_code=400,
            detail=f"Непідтримуваний символ: {payload.symbol!r}. Потрібна USDT-пара у форматі BTCUSDT або ALL.",
        )
    if interval not in HISTORY_INTERVALS_MS:
        raise HTTPException(
            status_code=422,
            detail="Інтервал історії підтримується лише 1m, 3m, 5m, 15m або 1h (Stage 07 крок 1).",
        )
    store = _get_parquet_store()
    if symbol == "ALL":
        targets = list((await _market_service().universe())["symbols"])
        try:
            # Фоновий потік (0.1.71): синхронний експорт сотень файлів морозив
            # event loop — сторож Electron не отримував heartbeat і перезапускав
            # бекенд під час операції (ECONNRESET + недописані файли).
            report = await asyncio.to_thread(_run_heavy, store.export_many, targets, interval)
        except (ParquetError, HistoryError, OSError) as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return {**report, "source": "JSONL history -> Parquet (pyarrow)"}
    try:
        if not _get_history_store().read_records(symbol, interval):
            raise HTTPException(
                status_code=422,
                detail=f"Немає збережених свічок {symbol} {interval} для експорту в Parquet.",
            )
        entry = await asyncio.to_thread(_run_heavy, store.export, symbol, interval)
    except HTTPException:
        raise
    except (ParquetError, HistoryError, OSError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {"interval": interval, "results": [entry], "failed": [], "skipped": [],
            "source": "JSONL history -> Parquet (pyarrow)"}


class HistoryDatasetRequest(BaseModel):
    symbol: str
    interval: str
    as_of: str | None = None


def _parse_as_of_ms(value: str | None) -> int | None:
    if value is None or not str(value).strip():
        return None
    text = str(value).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        moment = datetime.fromisoformat(text)
    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail="as_of має бути ISO-часом (напр. 2026-12-24T10:00:00Z) або порожнім.",
        ) from exc
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return int(moment.timestamp() * 1000)


@app.get("/api/history/dataset/status")
async def history_dataset_status():
    try:
        return await asyncio.to_thread(_get_dataset_store().status)
    except (DatasetError, ParquetError, HistoryError, OSError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.post("/api/history/dataset")
async def history_dataset_build(payload: HistoryDatasetRequest):
    """Validate Parquet series and pin a versioned dataset manifest (DATA-003)."""
    symbol = payload.symbol.strip().upper()
    interval = payload.interval.strip()
    if symbol != "ALL" and not is_usdt_pair(symbol):
        raise HTTPException(
            status_code=400,
            detail=f"Непідтримуваний символ: {payload.symbol!r}. Потрібна USDT-пара у форматі BTCUSDT або ALL.",
        )
    if interval not in HISTORY_INTERVALS_MS:
        raise HTTPException(
            status_code=422,
            detail="Інтервал історії підтримується лише 1m, 3m, 5m, 15m або 1h (Stage 07 крок 1).",
        )
    as_of_ms = _parse_as_of_ms(payload.as_of)
    store = _get_dataset_store()
    try:
        if symbol == "ALL":
            targets = list((await _market_service().universe())["symbols"])
            # 0.2.41: пари без історії на Binance (SNDKBUSDT) не мають Parquet
            # і ніколи не з'являться — не рахуємо їх «виключеними без Parquet»
            # у кожному датасеті, а просто пропускаємо в переліку.
            unavailable = await asyncio.to_thread(
                _get_history_store().unavailable_pairs, interval)
            targets = [target for target in targets if target not in unavailable]
            return await asyncio.to_thread(_run_heavy, store.build, targets, interval, as_of_ms=as_of_ms)
        return await asyncio.to_thread(_run_heavy, store.build, [symbol], interval, as_of_ms=as_of_ms, single=True)
    except DatasetError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except (ParquetError, HistoryError, OSError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


async def _exchange_now_ms() -> int:
    """Binance server time for backfill discipline (AUD-06).

    Falls back to the local clock only when the exchange clock cannot be
    read at all (then the klines fetch itself will fail honestly).
    """
    try:
        server_ms, _receive = await service.client._get_server_time_ms(timeout_seconds=10.0)
        return int(server_ms)
    except Exception:
        return int(datetime.now(timezone.utc).timestamp() * 1000)


class TopSignalsRequest(BaseModel):
    interval: str
    limit: int = 8


class LabRaceRequest(BaseModel):
    symbol: str
    interval: str
    budget_usdt: float = 10000.0
    horizon: int = 5


class HistoryBaselinesRequest(BaseModel):
    # strict: bool/float/str must not coerce into horizon/folds silently.
    model_config = ConfigDict(strict=True)

    symbol: str
    interval: str
    horizon: int = 5
    folds: int = 0
    compare_horizons: bool = False
    triple_barrier: bool = False
    per_bar_predictions: bool = False
    live_predictions: bool = False
    triple_barrier_model: bool = False
    live_history: bool = False
    backtest: bool = False
    backtest_model: bool = False
    # BACKTEST-001 посилення (0.1.104): стратегія правила та вид моделі;
    # значення валідують backtest-функції (BacktestError → 422).
    backtest_strategy: str = "momentum"
    backtest_model_kind: str = "logistic"
    # BACKTEST-003 (0.1.111): необов'язкові бар'єри стоп/тейк у % від входу;
    # діапазон (0, 50] валідує backtest-ядро (BacktestError → 422).
    backtest_stop_loss_pct: float | None = None
    backtest_take_profit_pct: float | None = None


class PerBarBulkRequest(BaseModel):
    # 0.2.35: масовий прогін по свічках — лише інтервал і горизонт.
    model_config = ConfigDict(strict=True)

    interval: str
    horizon: int = 5


def _append_bar_records(report: dict, symbol: str, interval: str) -> int:
    """Append per-bar records from a report to the prediction log (sync).

    Shared by the single-coin route and the background bulk job (0.2.35).
    Dedup by (bar, horizon, strategy): reruns never duplicate records.
    Sets ``predictions_recorded`` on the report; failures are reported
    honestly in ``prediction_log_error`` instead of raising.
    """
    bar_records = report.pop("predictions", [])
    for bar_record in bar_records:
        # AI-арена (0.1.110 + AI4 у 0.2.34): кожен запис несе власну
        # стратегію/версію моделі; фолбек — як раніше, logistic звіту.
        bar_record.update({
            "prediction_version": PREDICTION_LOG_VERSION,
            "symbol": symbol,
            "interval": interval,
            "horizon_bars": report.get("horizon_bars"),
            "strategy": bar_record.get("strategy") or report.get("strategy"),
            "model_version": bar_record.get("model_version") or PREDICTION_MODEL_VERSION,
            "data_sha256": report.get("data_sha256"),
            "source_sha256": report.get("source_sha256"),
            "app_version": app.version,
        })
    log = _get_prediction_log()
    existing_keys = log.prediction_keys(symbol, interval)
    new_records = [
        r for r in bar_records
        if prediction_dedup_key(r) not in existing_keys
    ]
    try:
        recorded = log.append_many(new_records)
    except (PredictionLogError, OSError, TypeError, ValueError) as exc:
        report["predictions_recorded"] = 0
        report["prediction_log_error"] = f"Запис прогнозів по свічках не вдався: {exc}"
        return 0
    report["predictions_recorded"] = recorded
    return recorded


async def _apply_live_predictions(report: dict, symbol: str, interval: str) -> None:
    """PRED-002 live post-processing (0.1.84/0.1.86): resolve old pending
    predictions with resolution records, then append new pending ones for
    the newest bars. Failures are reported honestly; the summary survives.
    """
    outcomes = {int(k): v for k, v in report.pop("known_outcomes", {}).items()}
    log = _get_prediction_log()
    try:
        report["resolved"] = await asyncio.to_thread(
            log.resolve_pending, symbol=symbol, interval=interval,
            outcomes=outcomes, app_version=app.version)
    except (PredictionLogError, OSError, TypeError, ValueError) as exc:
        report["resolved"] = 0
        report["resolution_error"] = f"Закриття старих прогнозів не вдалося: {exc}"
    bar_records = report.pop("predictions", [])
    for bar_record in bar_records:
        bar_record.update({
            "prediction_version": PREDICTION_LOG_VERSION,
            "symbol": symbol,
            "interval": interval,
            "horizon_bars": report.get("horizon_bars"),
            "strategy": report.get("strategy"),
            "model_version": PREDICTION_MODEL_VERSION,
            "data_sha256": report.get("data_sha256"),
            "source_sha256": report.get("source_sha256"),
            "app_version": app.version,
        })
    existing_keys = await asyncio.to_thread(log.prediction_keys, symbol, interval)
    new_records = [
        r for r in bar_records
        if prediction_dedup_key(r) not in existing_keys
    ]
    try:
        report["predictions_recorded"] = await asyncio.to_thread(
            log.append_many, new_records)
    except (PredictionLogError, OSError, TypeError, ValueError) as exc:
        report["predictions_recorded"] = 0
        report["prediction_log_error"] = f"Запис прогнозів по свічках не вдався: {exc}"
    report["predicted_new"] = report["predictions_recorded"]
    try:
        report["pending_total"] = (
            await asyncio.to_thread(log.status))["pending"]
    except Exception:
        report["pending_total"] = None


_LIVE_LOOP_INTERVAL_SECONDS = 60
_LIVE_HISTORY_MAX_BARS = 50_000
# 0.2.46: бюджет одного live-проходу — час і кількість серій; курсор ротації
# між проходами (памʼять процесу; втрата курсора при рестарті нешкідлива).
_LIVE_CYCLE_BUDGET_SECONDS = 20.0
_LIVE_CYCLE_MAX_SERIES = 20
_live_cycle_cursor: dict[str, int] = {"index": 0}
# RA-21 (0.2.51): останній прохід live-циклу — проглядається в
# /api/predictions/status, включно з явними лічильниками пропусків.
_live_cycle_last_summary: dict = {}


async def _live_cycle_once() -> dict:
    """One background PRED-002 live pass over user-watched series.

    For every (symbol, interval, horizon) ever predicted on, resolve
    pending predictions whose outcome is now in JSONL history and
    predict the newest bars — exactly the manual "Live з історії"
    flow, without the button. Prediction/resolution records are
    appended; the run journal (PRED-001) is NOT spammed per minute —
    it continues to record manual evaluation runs only. A failing
    series never breaks the cycle or the app.
    """
    summary = {"series": 0, "resolved": 0, "predicted_new": 0,
               "series_total": 0, "skipped": 0, "deferred": 0, "failed": 0}
    log = _get_prediction_log()
    try:
        series_list = await asyncio.to_thread(log.watched_series)
    except Exception:
        _live_cycle_last_summary.update(summary)
        return summary
    store = _get_history_store()
    # 0.2.46: бюджет проходу + ротація курсора. Раніше цикл щохвилини
    # перетреновував logistic із нуля по КОЖНІЙ серії без межі в часі: на
    # десятках серій один прохід ішов хвилинами, тож CPU був зайнятий цим
    # циклом фактично постійно, а інтерактивні маршрути ловили тайм-аути.
    # Тепер прохід обмежено часом і кількістю серій; наступний починає з
    # місця зупинки — черга гарантовано дістається кожній серії.
    total = len(series_list)
    summary["series_total"] = total
    start = _live_cycle_cursor["index"] % total if total else 0
    rotated = series_list[start:] + series_list[:start]
    deadline = time.monotonic() + _LIVE_CYCLE_BUDGET_SECONDS
    processed = 0
    next_index = 0
    for position, (symbol, interval, horizon) in enumerate(rotated):
        if interval not in HISTORY_INTERVALS_MS:
            summary["skipped"] += 1
            continue
        if processed >= _LIVE_CYCLE_MAX_SERIES or (
                processed and time.monotonic() >= deadline):
            # RA-21: бюджет вичерпано — решта серій явно "відкладено",
            # наступний прохід продовжить із курсора (ротація 0.2.46).
            summary["deferred"] = len(rotated) - position
            next_index = (start + position) % total if total else 0
            break
        try:
            count = await asyncio.to_thread(store.candle_count, symbol, interval)
            if not count or count > _LIVE_HISTORY_MAX_BARS:
                # RA-21: раніше мовчазний пропуск (>50k свічок — тихо);
                # тепер пропуск лічиться в summary/status.
                summary["skipped"] += 1
                continue
            processed += 1
            report = await asyncio.to_thread(
                _run_heavy, evaluate_history_live_predictions, store, symbol, interval,
                horizon=horizon)
            await _apply_live_predictions(report, symbol, interval)
            summary["series"] += 1
            summary["resolved"] += int(report.get("resolved") or 0)
            summary["predicted_new"] += int(report.get("predicted_new") or 0)
        except Exception:
            summary["failed"] += 1
            continue
    _live_cycle_cursor["index"] = next_index if total else 0
    _live_cycle_last_summary.update(summary)
    return summary


async def _live_prediction_loop() -> None:
    """PRED-002 background loop: one live pass per minute, forever quiet."""
    while True:
        try:
            await _live_cycle_once()
        except Exception:
            pass  # наступний цикл повторить; цикл не має права вбити застосунок
        await asyncio.sleep(_LIVE_LOOP_INTERVAL_SECONDS)


@app.post("/api/history/baselines")
async def history_baselines(payload: HistoryBaselinesRequest):
    """ML-002/003: baseline rules (+logistic) on a split or walk-forward (Stage 08)."""
    symbol = payload.symbol.strip().upper()
    interval = payload.interval.strip()
    if not is_usdt_pair(symbol):
        raise HTTPException(
            status_code=400,
            detail=f"Непідтримуваний символ: {payload.symbol!r}. Потрібна одна USDT-пара (напр. BTCUSDT), не ALL.",
        )
    if interval not in HISTORY_INTERVALS_MS:
        raise HTTPException(
            status_code=422,
            detail="Інтервал історії підтримується лише 1m, 3m, 5m, 15m або 1h (Stage 07 крок 1).",
        )
    if not isinstance(payload.horizon, int) or isinstance(payload.horizon, bool) \
            or not 1 <= payload.horizon <= 60:
        raise HTTPException(status_code=422, detail="Горизонт має бути цілим від 1 до 60 барів.")
    if not isinstance(payload.folds, int) or isinstance(payload.folds, bool) \
            or not 0 <= payload.folds <= 12:
        raise HTTPException(status_code=422, detail="Кількість фолдів має бути цілим від 0 (один спліт) до 12 (walk-forward).")
    try:
        if payload.triple_barrier:
            # LABEL-001 (0.1.77): triple-barrier мітки з параметрами за
            # замовчуванням модуля (2×ATR TP, 1×ATR SL, вертикаль 30 барів).
            report = await asyncio.to_thread(
                _run_heavy, evaluate_parquet_triple_barrier, _get_parquet_store(), symbol, interval)
            builder = build_labels_record
        elif payload.triple_barrier_model:
            # LABEL-001 model (0.1.85): logistic вчиться передбачати самі
            # triple-barrier мітки (спочатку тейк чи стоп) на причинних ознаках.
            report = await asyncio.to_thread(
                _run_heavy, evaluate_parquet_triple_barrier_model, _get_parquet_store(), symbol, interval)
            builder = build_triple_barrier_model_record
        elif payload.backtest:
            # BACKTEST-001 core (0.1.89): симуляція правила на історії з комісією 0.1%/бік.
            # 0.1.104: стратегію обирає backtest_strategy (momentum за замовчуванням).
            report = await asyncio.to_thread(
                _run_heavy, evaluate_parquet_backtest, _get_parquet_store(), symbol, interval,
                strategy=payload.backtest_strategy,
                stop_loss_pct=payload.backtest_stop_loss_pct,
                take_profit_pct=payload.backtest_take_profit_pct)
            builder = build_backtest_record
        elif payload.backtest_model:
            # BACKTEST-001 model (0.1.91): walk-forward модель торгує з комісією.
            # 0.1.104: вид моделі обирає backtest_model_kind (logistic/forest).
            report = await asyncio.to_thread(
                _run_heavy, evaluate_parquet_backtest_model, _get_parquet_store(), symbol, interval,
                horizon=payload.horizon, model_kind=payload.backtest_model_kind,
                stop_loss_pct=payload.backtest_stop_loss_pct,
                take_profit_pct=payload.backtest_take_profit_pct)
            builder = build_backtest_record
        elif payload.per_bar_predictions:
            # PRED-002 core (0.1.83): прогноз по кожній тестовій свічці
            # (logistic, той самий спліт з ембарго) — записи підуть у
            # журнал по свічках після оцінки, нижче.
            report = await asyncio.to_thread(
                _run_heavy, evaluate_parquet_per_bar, _get_parquet_store(), symbol, interval,
                horizon=payload.horizon,
                multi_helper_interval=("5m" if interval == "1m" else None))
            builder = build_per_bar_record
        elif payload.live_predictions:
            # PRED-002 live layer (0.1.84): прогнози для найновіших свічок,
            # результат яких ще не настав; закриття старих pending — нижче.
            report = await asyncio.to_thread(
                _run_heavy, evaluate_parquet_live_predictions, _get_parquet_store(), symbol, interval,
                horizon=payload.horizon)
            builder = build_live_record
        elif payload.live_history:
            # PRED-002 live з історії (0.1.86): ті самі прогнози, але колонки
            # беруться напряму з JSONL-історії — експорт у Parquet не потрібен,
            # нові свічки графіка підхоплюються одразу.
            report = await asyncio.to_thread(
                _run_heavy, evaluate_history_live_predictions, _get_history_store(), symbol, interval,
                horizon=payload.horizon)
            builder = build_live_record
        elif payload.compare_horizons:
            # 0.1.74: той самий маршрут — порівняння 1/5/15/30 барів одним
            # запитом (folds=0 трактуємо як walk-forward із 5 фолдів).
            report = await asyncio.to_thread(
                _run_heavy, evaluate_parquet_horizons, _get_parquet_store(), symbol, interval,
                folds=payload.folds or 5)
            builder = build_horizon_record
        else:
            report = await asyncio.to_thread(
                _run_heavy, evaluate_parquet, _get_parquet_store(), symbol, interval,
                horizon=payload.horizon, folds=payload.folds)
            builder = build_baseline_record
    except (BaselineError, LabelError, BacktestError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ParquetError as exc:
        status_code = 503 if "pyarrow" in str(exc) else 422
        raise HTTPException(status_code=status_code, detail=str(exc)) from exc
    if payload.per_bar_predictions:
        # PRED-002: погорові записи з результатом — у журнал по свічках.
        # Збій запису не втрачає підсумок: звіт лишається, чесна помилка
        # їде в prediction_log_error, а журнал прогонів фіксує 0 записаних.
        await asyncio.to_thread(_append_bar_records, report, symbol, interval)
    if payload.live_predictions or payload.live_history:
        await _apply_live_predictions(report, symbol, interval)
    # PRED-001 (0.1.81): append-only журнал — оцінку пораховано, тепер вона
    # лишається записом. Збій запису не ховаємо, але й метрики не втрачаємо:
    # звіт повертається з journal_error, нота програми це показує чесно.
    try:
        stored = await asyncio.to_thread(
            _get_prediction_journal().append, builder(report, app_version=app.version))
        report["journal"] = {"seq": stored["seq"], "record_id": stored["record_id"]}
    except (PredictionJournalError, OSError, TypeError, ValueError) as exc:
        report["journal_error"] = f"Запис у журнал прогнозів не вдався: {exc}"
    return report


# --- Масовий прогін прогнозів по свічках (0.2.35) ---
# Раніше фронт гнав монети послідовними HTTP-викликами: на сотнях монет
# прогін умирав/зупинявся вручну, а відновлення заново тренувало готові
# монети. Тепер одна фонова задача в backend: прогрес і скасування через
# статус, готові монети (усі 4 моделі в журналі) пропускаються без
# тренування, журнал дописується інкрементно (кеші PredictionLogStore).
_per_bar_bulk_lock = threading.Lock()
_per_bar_bulk_state: dict = {
    "running": False, "interval": None, "horizon": 5, "total": 0, "done": 0,
    "recorded": 0, "skipped_done": 0, "failed": [], "failed_details": [], "current": None,
    "started_at": None, "finished_at": None, "cancelled": False,
    "cancel_requested": False, "error": None,
}


def _per_bar_bulk_snapshot() -> dict:
    with _per_bar_bulk_lock:
        snapshot = dict(_per_bar_bulk_state)
        snapshot["failed"] = list(_per_bar_bulk_state["failed"])
        snapshot["failed_details"] = [dict(item) for item in _per_bar_bulk_state.get("failed_details", [])]
        return snapshot


def _per_bar_bulk_symbols(interval: str) -> list[str]:
    status = _get_history_store().status()
    # 0.2.94: стабільні пари з чорного списку в масове навчання не потрапляють.
    return sorted({
        str(entry["symbol"]) for entry in status["entries"]
        if entry.get("interval") == interval and int(entry.get("candles") or 0) >= 300
        and str(entry["symbol"]) not in EXCLUDED_UNIVERSE_SYMBOLS
    })


# 0.2.46: масове тренування йде «чергами» — до _PER_BAR_BURST_SECONDS
# безперервної роботи, потім пауза, щоб event loop гарантовано отримував
# чисті шматки часу навіть під найважчим прогоном (скарги на тайм-аути цін
# і свічок під час автозапуску на 0.2.45).
_PER_BAR_BURST_SECONDS = 5.0
_PER_BAR_BURST_PAUSE_SECONDS = 1.0


def _run_per_bar_bulk(symbols: list[str], interval: str, horizon: int) -> None:
    burst_started = time.monotonic()
    try:
        for symbol in symbols:
            with _per_bar_bulk_lock:
                if _per_bar_bulk_state["cancel_requested"]:
                    _per_bar_bulk_state["cancelled"] = True
                    break
                _per_bar_bulk_state["current"] = symbol
            recorded = 0
            skipped = False
            failed = False
            failure_error = None
            try:
                existing = _get_prediction_log().prediction_keys(symbol, interval)
                report = _run_heavy(
                    evaluate_parquet_per_bar, _get_parquet_store(), symbol, interval,
                    horizon=horizon, existing_keys=existing, skip_if_complete=True,
                    multi_helper_interval=("5m" if interval == "1m" else None))
                if report.pop("skipped_complete", False):
                    skipped = True
                else:
                    recorded = _append_bar_records(report, symbol, interval)
                    if report.get("prediction_log_error"):
                        failed = True
                        failure_error = str(report.get("prediction_log_error"))[:500]
                    else:
                        try:
                            _get_prediction_journal().append(
                                build_per_bar_record(report, app_version=app.version))
                        except Exception:
                            pass  # журнал прогонів — не єдина копія; арена живе в логу свічок
            except HTTPException as exc:  # RAM-guard тощо: далі йти не можна
                with _per_bar_bulk_lock:
                    _per_bar_bulk_state["error"] = str(exc.detail)
                break
            except Exception as exc:
                failed = True
                failure_error = f"{type(exc).__name__}: {exc}"[:500]
            with _per_bar_bulk_lock:
                _per_bar_bulk_state["done"] += 1
                _per_bar_bulk_state["current"] = None
                if skipped:
                    _per_bar_bulk_state["skipped_done"] += 1
                elif failed:
                    _per_bar_bulk_state["failed"].append(symbol)
                    _per_bar_bulk_state["failed_details"].append({"symbol": symbol, "error": failure_error or "невідома помилка"})
                else:
                    _per_bar_bulk_state["recorded"] += recorded
            # 0.2.37/0.2.46: коротка пауза між монетами + чергова пауза
            # після _PER_BAR_BURST_SECONDS безперервної роботи.
            if time.monotonic() - burst_started >= _PER_BAR_BURST_SECONDS:
                time.sleep(_PER_BAR_BURST_PAUSE_SECONDS)
                burst_started = time.monotonic()
            else:
                time.sleep(0.05)
    finally:
        with _per_bar_bulk_lock:
            _per_bar_bulk_state["running"] = False
            _per_bar_bulk_state["current"] = None
            _per_bar_bulk_state["finished_at"] = datetime.now(timezone.utc).isoformat()


@app.post("/api/lab/race")
async def lab_race(payload: LabRaceRequest):
    """LAB-001 (0.2.64): змагання режимів на однаковому віртуальному бюджеті.

    Ізольовано від справжнього гаманця (in-memory Decimal-портфелі):
    кожен режим торгує на тій самій історії з комісією paper-гаманця.
    """
    symbol = payload.symbol.strip().upper()
    interval = payload.interval.strip()
    if not is_usdt_pair(symbol):
        raise HTTPException(
            status_code=400,
            detail=f"Непідтримуваний символ: {payload.symbol!r}. Потрібна одна USDT-пара (напр. BTCUSDT), не ALL.",
        )
    if interval not in HISTORY_INTERVALS_MS:
        raise HTTPException(
            status_code=422,
            detail="Інтервал історії підтримується лише 1m, 3m, 5m, 15m або 1h (Stage 07 крок 1).",
        )
    if not isinstance(payload.horizon, int) or isinstance(payload.horizon, bool) \
            or not 1 <= payload.horizon <= 60:
        raise HTTPException(status_code=422, detail="Горизонт лабораторії має бути цілим від 1 до 60 барів.")
    budget = payload.budget_usdt
    if isinstance(budget, bool) or not math.isfinite(budget) or not 0 < budget <= 10_000_000:
        raise HTTPException(status_code=422, detail="Бюджет лабораторії має бути додатним числом (до 10 000 000).")
    _enforce_ram_guard()
    try:
        return await asyncio.to_thread(
            _run_heavy, evaluate_parquet_lab_race, _get_parquet_store(), symbol, interval,
            budget_usdt=budget, horizon=payload.horizon)
    except (BaselineError, LabError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ParquetError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.post("/api/signals/top")
async def signals_top(payload: TopSignalsRequest):
    """SIG-001 (0.2.66): обʼєднаний сигнал по топ-монетах «на цю хвилину».

    Кандидати — найбільші за 24h обсягом USDT-пари Binance (кеш універсу);
    кожна монета з достатньою історією в локальному сховищі отримує один
    зважений шанс угору від моделей арени (ваги — доведена точність із
    журналу) плюс міру згоди моделей. Без історії монета не вигадується.
    """
    interval = payload.interval.strip()
    if interval not in HISTORY_INTERVALS_MS:
        raise HTTPException(
            status_code=422,
            detail="Інтервал історії підтримується лише 1m, 3m, 5m, 15m або 1h (Stage 07 крок 1).",
        )
    limit = payload.limit
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 25:
        raise HTTPException(status_code=422, detail="Ліміт топу має бути цілим від 1 до 25 монет.")
    _enforce_ram_guard()
    try:
        tickers_payload = await service.universe_tickers()
        tickers = tickers_payload.get("tickers") or {}
        def _volume(item):
            try:
                return float(item.get("quote_volume_24h") or 0)
            except (TypeError, ValueError):
                return 0.0
        candidates = [
            symbol for symbol, _info in sorted(
                tickers.items(), key=lambda pair: (-_volume(pair[1]), pair[0]))
        ][:limit * 3]
    except Exception:
        candidates = list(SYMBOLS)
    if not candidates:
        candidates = list(SYMBOLS)
    per_model = _get_prediction_log().per_model_stats()
    try:
        return await asyncio.to_thread(
            _run_heavy, scan_top_signals, _get_history_store(), interval,
            candidates, per_model, limit)
    except SignalsError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/api/history/per-bar-all")
async def history_per_bar_all(payload: PerBarBulkRequest):
    """Старт/приєднання до фонового масового прогону прогнозів (0.2.35)."""
    interval = payload.interval.strip()
    if interval not in HISTORY_INTERVALS_MS:
        raise HTTPException(status_code=422, detail=f"Непідтримуваний інтервал: {payload.interval!r}.")
    if isinstance(payload.horizon, bool) or not 1 <= payload.horizon <= 60:
        raise HTTPException(status_code=422, detail="Горизонт має бути цілим від 1 до 60 барів.")
    with _per_bar_bulk_lock:
        if _per_bar_bulk_state["running"]:
            return _per_bar_bulk_snapshot_locked()
    _enforce_ram_guard()
    try:
        symbols = await asyncio.to_thread(_per_bar_bulk_symbols, interval)
    except (HistoryError, OSError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if not symbols:
        raise HTTPException(
            status_code=422,
            detail=(f"Немає монет із щонайменше 300 свічок на інтервалі {interval}: "
                    "спершу зберіть історію в «Стан системи» та експортуйте в Parquet."))
    with _per_bar_bulk_lock:
        if _per_bar_bulk_state["running"]:
            snapshot = dict(_per_bar_bulk_state)
            snapshot["failed"] = list(_per_bar_bulk_state["failed"])
            snapshot["failed_details"] = [dict(item) for item in _per_bar_bulk_state.get("failed_details", [])]
            return snapshot
        _per_bar_bulk_state.update({
            "running": True, "interval": interval, "horizon": payload.horizon,
            "total": len(symbols), "done": 0, "recorded": 0, "skipped_done": 0,
            "failed": [], "failed_details": [], "current": None,
            "started_at": datetime.now(timezone.utc).isoformat(),
            "finished_at": None, "cancelled": False, "cancel_requested": False,
            "error": None,
        })
    threading.Thread(
        target=_run_per_bar_bulk, args=(symbols, interval, payload.horizon),
        daemon=True).start()
    return _per_bar_bulk_snapshot()


def _per_bar_bulk_snapshot_locked() -> dict:
    snapshot = dict(_per_bar_bulk_state)
    snapshot["failed"] = list(_per_bar_bulk_state["failed"])
    snapshot["failed_details"] = [dict(item) for item in _per_bar_bulk_state.get("failed_details", [])]
    return snapshot


@app.get("/api/history/per-bar-all/status")
async def history_per_bar_all_status():
    return _per_bar_bulk_snapshot()


@app.post("/api/history/per-bar-all/cancel")
async def history_per_bar_all_cancel():
    with _per_bar_bulk_lock:
        if _per_bar_bulk_state["running"]:
            _per_bar_bulk_state["cancel_requested"] = True
        return _per_bar_bulk_snapshot_locked()


@app.get("/api/predictions/status")
async def predictions_status():
    """PRED-001/002: стан журналу прогнозів прогонів і журналу по свічках."""
    # DIAG-001b: журнали незалежні — рахуємо паралельно в потоках, стіна =
    # max, а не сума (на холодному старті обидва можуть вперше сканувати/
    # наздоганяти свої кеші під своїми локами).
    journal_status, prediction_log_status = await asyncio.gather(
        asyncio.to_thread(_get_prediction_journal().status),
        asyncio.to_thread(_get_prediction_log().status),
    )
    status = journal_status
    status["prediction_log"] = prediction_log_status
    # RA-21: останній прохід фонового live-циклу з лічильниками пропусків.
    status["live_cycle"] = dict(_live_cycle_last_summary)
    return status


@app.get("/api/predictions/list")
async def predictions_list(limit: int = Query(100, ge=1, le=500)):
    """PRED-002 (0.1.106): newest per-bar predictions with outcomes merged.

    Powers the «Прогнози» page: every forecast the model recorded, newest
    bar first, each with its realised direction (or pending) and whether
    it was right. Totals cover the whole log, not just this page.
    """
    return await asyncio.to_thread(_get_prediction_log().recent_predictions, limit)


@app.get("/api/predictions/arena")
async def predictions_arena():
    """PRED-002 (0.1.110): arena of recorded models — who guesses better.

    Per-strategy accounting over the whole per-bar log (all recorded
    coins), best accuracy first; models without scored predictions sink
    to the bottom honestly instead of hiding.
    """
    prediction_log = _get_prediction_log()
    models, joint = await asyncio.gather(
        asyncio.to_thread(prediction_log.per_model_stats),
        asyncio.to_thread(prediction_log.per_joint_stats),
    )
    fee_pct = _roundtrip_fee_pct()
    rows = []
    for name, entry in models.items():
        row = {"strategy": name, **entry}
        mean_return = row.get("return_mean_pct")
        row["return_net_pct"] = (round(mean_return - fee_pct, 4)
                                 if isinstance(mean_return, (int, float)) and fee_pct is not None else None)
        row["by_interval"] = {}
        rows.append(row)
    # DIAG-001k: розбивка за таймфреймами з joint-клітинок (ready лише).
    if joint.get("ready"):
        by_model_interval: dict[str, dict[str, list[int]]] = {}
        for cell in joint.get("cells", []):
            interval = cell.get("interval")
            if not isinstance(interval, str):
                continue
            agg = by_model_interval.setdefault(cell["strategy"], {}).setdefault(interval, [0, 0])
            agg[0] += int(cell.get("scored") or 0)
            agg[1] += int(cell.get("correct") or 0)
        for row in rows:
            for interval, (scored_i, correct_i) in by_model_interval.get(row["strategy"], {}).items():
                row["by_interval"][interval] = {
                    "scored": scored_i,
                    "accuracy_pct": round(100.0 * correct_i / scored_i, 2) if scored_i else None,
                }
    # DIAG-001q (0.2.87): глобальне лідерство за монетами (спільний набір
    # монет, ранг за Wilson LB) + загальний чемпіон (50% pooled точність
    # за LB + 50% глобальний бал). Обидва рейтинги лишаються окремо.
    global_board = global_coin_leaderboard(
        joint.get("cells", []) if joint.get("ready") else [],
        [row["strategy"] for row in rows])
    global_models = global_board.get("models", {})
    global_ready = bool(global_board.get("ready"))
    for row in rows:
        entry = global_models.get(row["strategy"], {})
        row["global_score"] = entry.get("global_score") if global_ready else None
        row["global_rank"] = entry.get("global_rank") if global_ready else None
        row["global_first_places"] = entry.get("first_places") if global_ready else None
        row["global_top3"] = entry.get("top3") if global_ready else None
        row["global_top5"] = entry.get("top5") if global_ready else None
        row["global_top10"] = entry.get("top10") if global_ready else None
        row["global_coins"] = entry.get("coins_compared") if global_ready else None
        row["global_avg_rank"] = entry.get("avg_rank") if global_ready else None
        row["global_mean_accuracy_pct"] = entry.get("mean_accuracy_pct") if global_ready else None
        row["global_stability"] = entry.get("stability") if global_ready else None
        row["global_stability_cv"] = entry.get("stability_cv") if global_ready else None
        row["first_place_coins"] = entry.get("first_place_coins", []) if global_ready else []
    attach_champion_scores(rows, global_models if global_ready else {})
    rows.sort(key=lambda row: (
        row["accuracy_pct"] is None,
        -(row["accuracy_pct"] or 0.0),
        -row["scored"],
        row["strategy"],
    ))
    champion_leaders = [row["strategy"] for row in rows if row.get("champion_rank") == 1]
    return {"models": rows, "leaders": _arena_leaders(rows),
            "joint_ready": bool(joint.get("ready")),
            "global_summary": {
                "ready": global_ready,
                "common_coins": global_board.get("common_coins", 0),
                "insufficient_coins": global_board.get("insufficient_coins", []),
                "min_scored": global_board.get("min_scored", 100),
                "leaders": global_board.get("leaders", []) if global_ready else [],
                "champion_leaders": champion_leaders,
            },
            "generated_at": datetime.now(timezone.utc).isoformat()}


def _arena_leaders(rows: list[dict]) -> list[str]:
    """DIAG-001k (0.2.82): лідери арени без штучного переможця (§8 завдання).

    Кандидати — лише рівень ≥ «перевірена статистика» (scored ≥ 500).
    Лідер — максимальна нижня межа Wilson ДІ; «нічия» — усі, чиї ДІ
    перетинаються з лідерським (статистично один рівень). Немає
    кандидатів — порожньо: лідера не призначаємо.
    """
    candidates = []
    for row in rows:
        level = row.get("confidence_level") or {}
        ci = row.get("accuracy_ci95")
        if level.get("rank", 0) >= 2 and isinstance(ci, list) and len(ci) == 2 and row.get("scored"):
            candidates.append(row)
    if not candidates:
        return []
    primary = max(candidates, key=lambda r: (float(r["accuracy_ci95"][0]), r["scored"]))
    plo, phi = float(primary["accuracy_ci95"][0]), float(primary["accuracy_ci95"][1])
    return [r["strategy"] for r in candidates
            if float(r["accuracy_ci95"][0]) <= phi and float(r["accuracy_ci95"][1]) >= plo]


@app.get("/api/predictions/joint")
async def predictions_joint():
    """DIAG-001k (0.2.82): матриця «модель × монета» з joint-агрегатів стану.

    ``ready=False`` — стан ще зі старого сайдкара (joint не вівся);
    клітинки порожні чесно, фонова перебудова ввімкне матрицю.
    """
    joint = await asyncio.to_thread(_get_prediction_log().per_joint_stats)
    fee_pct = _roundtrip_fee_pct()
    cells = []
    for cell in joint.get("cells", []):
        row = dict(cell)
        mean_return = row.get("return_mean_pct")
        row["return_net_pct"] = (round(mean_return - fee_pct, 4)
                                 if isinstance(mean_return, (int, float)) and fee_pct is not None else None)
        cells.append(row)
    return {"ready": bool(joint.get("ready")), "cells": cells,
            "generated_at": datetime.now(timezone.utc).isoformat()}


@app.get("/api/predictions/experiments")
async def predictions_experiments():
    """STAT-002 (0.2.12): experiment registry over the whole run journal.

    Every recorded experiment grouped with its runs, best/worst result
    and negative-run count — negative results are stored and shown on
    equal footing, so selective reporting cannot hide them.
    """
    registry = await asyncio.to_thread(_get_prediction_journal().experiment_registry)
    return {**registry, "generated_at": datetime.now(timezone.utc).isoformat()}


@app.get("/api/statistics/coins")
async def coin_statistics():
    """STAT-001 (0.1.93): per-coin candles/parquet/prediction accounting.

    Composed live from the four stores' own aggregates; a coin appears
    only when some source actually holds data for it.

    DIAG-001k: сховища збираються ПАРАЛЕЛЬНО (asyncio.gather), а журнал
    експериментів віддає runs/latest/invalid одним читанням
    (``symbols_snapshot``). Раніше шість послідовних очікувань на
    холодному старті (хеш історії + сайдкар журналу прогнозів + три
    читання журналу експериментів) сумувалися понад 30-с бюджет
    оболонки — сторінка «Статистика монет» висіла на «Збираємо
    статистику…».
    """
    prediction_log = _get_prediction_log()
    prediction_journal = _get_prediction_journal()
    (history_status, parquet_status, prediction_stats,
     journal_snapshot, prediction_status, joint) = await asyncio.gather(
        asyncio.to_thread(_get_history_store().status),
        asyncio.to_thread(_get_parquet_store().status),
        asyncio.to_thread(prediction_log.per_symbol_stats),
        asyncio.to_thread(prediction_journal.symbols_snapshot),
        asyncio.to_thread(prediction_log.status),
        asyncio.to_thread(prediction_log.per_joint_stats),
    )
    journal_runs, last_backtests, journal_invalid = journal_snapshot
    invalid_lines = {
        "predictions": prediction_status["invalid_lines"],
        "journal": journal_invalid,
    }
    report = build_coin_statistics(
        history_status=history_status, parquet_status=parquet_status,
        prediction_stats=prediction_stats, journal_runs=journal_runs,
        invalid_lines=invalid_lines, last_backtests=last_backtests)
    _attach_coin_best_models(report, joint, fee_pct=_roundtrip_fee_pct())
    # DIAG-001m (0.2.83): фронт-поллінг, доки legacy-агрегат не перебудовано.
    report["prediction_fields_ready"] = bool(joint.get("ready"))
    return report


def _attach_coin_best_models(report: dict, joint: dict, *, fee_pct: float | None) -> None:
    """DIAG-001k (0.2.82): найкраща модель/інтервал монети + чистий результат.

    Вибір — за нижньою межею Wilson ДІ серед агрегатів scored ≥ 100
    (рівень ≥ preliminary): коротку вдалу серію на малій вибірці не
    коронуємо. Joint не готовий / кандидатів немає → None чесно.
    """
    ready = bool(joint.get("ready"))
    by_symbol_model: dict[str, dict[str, list[int]]] = {}
    by_symbol_interval: dict[str, dict[str, list[int]]] = {}
    if ready:
        for cell in joint.get("cells", []):
            symbol = cell.get("symbol")
            if not isinstance(symbol, str) or not symbol:
                continue
            scored = int(cell.get("scored") or 0)
            correct = int(cell.get("correct") or 0)
            agg = by_symbol_model.setdefault(symbol, {}).setdefault(
                str(cell.get("strategy")), [0, 0])
            agg[0] += scored
            agg[1] += correct
            interval = cell.get("interval")
            if isinstance(interval, str) and interval:
                agg_i = by_symbol_interval.setdefault(symbol, {}).setdefault(interval, [0, 0])
                agg_i[0] += scored
                agg_i[1] += correct

    def _pick(candidates: dict[str, list[int]]):
        best = None
        for key, (scored, correct) in candidates.items():
            if scored < 100:
                continue
            ci = wilson_ci95_pct(correct, scored)
            lower = float(ci[0]) if ci else 0.0
            rank = (lower, scored)
            if best is None or rank > best[0]:
                best = (rank, key, scored, correct, ci)
        return best

    for coin in report.get("coins", []):
        mean_return = coin.get("return_mean_pct")
        coin["return_net_pct"] = (round(mean_return - fee_pct, 4)
                                  if isinstance(mean_return, (int, float)) and fee_pct is not None else None)
        symbol = coin.get("symbol")
        if not ready or not isinstance(symbol, str):
            coin["best_model"] = None
            coin["best_interval"] = None
            continue
        picked = _pick(by_symbol_model.get(symbol, {}))
        coin["best_model"] = ({"strategy": picked[1], "scored": picked[2], "correct": picked[3],
                               "accuracy_pct": round(100.0 * picked[3] / picked[2], 2),
                               "accuracy_ci95": picked[4]} if picked else None)
        picked_i = _pick(by_symbol_interval.get(symbol, {}))
        coin["best_interval"] = ({"interval": picked_i[1], "scored": picked_i[2], "correct": picked_i[3],
                                  "accuracy_pct": round(100.0 * picked_i[3] / picked_i[2], 2),
                                  "accuracy_ci95": picked_i[4]} if picked_i else None)


def _history_unavailable_reason(exc: httpx.HTTPStatusError) -> str | None:
    """0.2.41: стабільна відмова Binance саме для цієї пари (а не тимчасова
    мережева помилка) — таку пару позначаємо unavailable і не пробуємо
    протягом TTL, замість вічного «failed» на кожному запуску (SNDKBUSDT)."""
    response = exc.response
    if response is None:
        return None
    if response.status_code == 451:
        return "Binance обмежує доступ до історії цієї пари у вашому регіоні."
    if response.status_code == 400:
        try:
            payload = response.json()
        except ValueError:
            payload = None
        if isinstance(payload, dict) and payload.get("code") == -1121:
            return "Цієї пари немає на споті Binance (Binance відхилив символ)."
    return None


async def _backfill_symbol(store: HistoryStore, symbol: str, interval: str) -> dict:
    step = HISTORY_INTERVALS_MS[interval]
    now_ms = await _exchange_now_ms()
    # 0.2.29: читання індексів і запис сторінки — файлові операції, їм у потоки;
    # тут лишилися тільки мережеві await-и, щоб ринок відповідав під час добору.
    watermark = await asyncio.to_thread(store.watermark, symbol, interval)
    initial_start = (now_ms - step * _BACKFILL_INITIAL_CANDLES) // step * step
    first_gap = await asyncio.to_thread(store.first_gap_ms, symbol, interval)
    count: int | None = None
    if watermark is not None:
        count = await asyncio.to_thread(store.candle_count, symbol, interval)
        if first_gap is None and count >= _BACKFILL_INITIAL_CANDLES:
            # 0.2.39: свіжа повна серія — жодного мережевого запиту. Раніше
            # кожен повторний запуск брав щонайменше сторінку на пару, і
            # «автоматика» на сотнях пар качала хвилинами, хоча все давно
            # завантажено («вже всі свічки скачав, воно далі качає»).
            latest_closed_open = (now_ms // step - 1) * step
            if watermark >= latest_closed_open - max(10 * step, 2 * 3600 * 1000):
                return {
                    "symbol": symbol, "added": 0, "duplicates": 0, "conflicts": 0,
                    "skipped_forming": 0, "reached_latest": True,
                    "last_open_time_ms": watermark,
                }
    if watermark is None:
        start = initial_start
    elif count is not None and count >= _BACKFILL_INITIAL_CANDLES:
        start = (watermark + step) // step * step
    else:
        # Менше початкового вікна (напр. перший добір BTC перервався, а
        # свічки графіка вже створили watermark): закриваємо прогалину в
        # минулому від initial_start; дублі перекриття відсіє сховище.
        start = min(initial_start, (watermark + step) // step * step)
    if first_gap is not None:
        # Ремонт внутрішньої прогалини (0.1.72): догружаємо від першої
        # відсутньої свічки; дедуплікація сховища відсіє перекриття.
        start = min(start, first_gap)
    added_total = duplicates_total = conflicts_total = skipped_total = 0
    reached_latest = False
    first_page_empty = False
    for _page_index in range(_BACKFILL_MAX_PAGES):
        if _page_index:
            # Пауза між сторінками однієї пари (0.1.66): фронт викликає
            # backfill по одній парі за раз і показує прогрес; разом із
            # паузою між парами це тримає темп нижче вагових лімітів Binance.
            await asyncio.sleep(0.3)
        page = await service.fetch_history_page(symbol, interval, start, 1000)
        # AUD-06: ще формовану за біржовим годинником свічку не зберігаємо,
        # навіть якщо локальний годинник хоста випереджає біржу.
        page = [c for c in page if int(c["close_time_ms"]) < now_ms]
        if not page:
            if _page_index == 0:
                first_page_empty = True
            reached_latest = True
            break
        report = await asyncio.to_thread(store.append_candles, symbol, interval, page)
        added_total += report.added
        duplicates_total += report.duplicates
        conflicts_total += report.conflicts
        skipped_total += report.skipped_forming
        last_open = int(page[-1]["open_time_ms"])
        start = last_open + step
        if len(page) < 1000 or last_open + step > now_ms - step:
            reached_latest = True
            break
    return {
        "symbol": symbol,
        "added": added_total,
        "duplicates": duplicates_total,
        "conflicts": conflicts_total,
        "skipped_forming": skipped_total,
        "reached_latest": reached_latest,
        # 0.2.41: жодної свічки від Binance і серії локально немає — пара,
        # імовірно, узагалі без спот-історії; викликач позначить її.
        "no_history": bool(first_page_empty and watermark is None and added_total == 0),
        "last_open_time_ms": await asyncio.to_thread(store.watermark, symbol, interval),
    }


@app.post("/api/history/backfill")
async def history_backfill(payload: HistoryBackfillRequest):
    symbol = payload.symbol.strip().upper()
    interval = payload.interval.strip()
    if symbol != "ALL" and not is_usdt_pair(symbol):
        raise HTTPException(
            status_code=400,
            detail=f"Непідтримуваний символ: {payload.symbol!r}. Потрібна USDT-пара у форматі BTCUSDT або ALL.",
        )
    if interval not in HISTORY_INTERVALS_MS:
        raise HTTPException(
            status_code=422,
            detail="Інтервал історії підтримується лише 1m, 3m, 5m, 15m або 1h (Stage 07 крок 1).",
        )
    store = _get_history_store()
    if symbol == "ALL":
        # Entire discovered USDT universe (cached hourly by MarketService);
        # falls back to the featured five when Binance is unreachable.
        targets = list((await _market_service().universe())["symbols"])
    else:
        targets = [symbol]
    # RES-001 (0.2.16): збір історії — фонова задача: слот гейта профілю
    # + RAM-guard; інтерактивні шляхи гейта не чекають.
    _gate = _get_resource_gate()
    await asyncio.to_thread(_gate.acquire)
    try:
        _enforce_ram_guard()
        results: list[dict] = []
        failed: list[dict] = []
        skipped_unavailable: list[dict] = []
        # 0.2.41: пари без історії на Binance пропускаємо одразу (вже
        # позначені попередніми запусками) — без жодного запиту.
        unavailable = (
            await asyncio.to_thread(store.unavailable_pairs, interval)
            if symbol == "ALL" else {}
        )
        for index, target in enumerate(targets):
            if target in unavailable:
                skipped_unavailable.append({"symbol": target, "detail": unavailable[target]})
                continue
            if symbol == "ALL" and index:
                # Пауза між парами (0.1.65): без неї сотні пар миттєво б'ють
                # у вагу запитів Binance — після ~50 пар приходить 429 і всі
                # наступні пари падають у failed (Windows 0.1.64: 50/529).
                await asyncio.sleep(0.3)
            try:
                result = await _backfill_symbol(store, target, interval)
                if not result.get("no_history"):
                    # 0.2.45: успіх скидає лічильник стабільних відмов пари
                    await asyncio.to_thread(store.clear_backfill_failures, target, interval)
                if result.get("no_history"):
                    # 0.2.41: Binance не віддав жодної свічки — позначаємо
                    # пару недоступною, щоб автоматика не пробувала її вічно.
                    reason = "Binance не віддає жодної свічки цієї пари."
                    await asyncio.to_thread(store.mark_unavailable, target, interval, reason)
                    skipped_unavailable.append({"symbol": target, "detail": reason})
                    if symbol == "ALL":
                        continue
                results.append(result)
            except BinanceRateLimitError as exc:
                if symbol != "ALL":
                    raise HTTPException(
                        status_code=503, detail=str(exc),
                        headers={"Retry-After": str(exc.retry_after_seconds)},
                    ) from exc
                failed.append({"symbol": target, "detail": str(exc)})
            except httpx.HTTPStatusError as exc:
                reason = _history_unavailable_reason(exc)
                if reason is None:
                    # 0.2.45: клієнтські HTTP-відмови (4xx, крім 429 вище) для
                    # цієї пари рахуємо до порогу unavailable; 5xx і мережу —
                    # ні, то тимчасово.
                    status_code = exc.response.status_code if exc.response is not None else None
                    if status_code is not None and 400 <= status_code < 500:
                        await asyncio.to_thread(
                            store.note_backfill_failure, target, interval,
                            "Binance стабільно відхиляє запит для цієї пари.")
                    if symbol != "ALL":
                        raise HTTPException(
                            status_code=503,
                            detail="Не вдалося отримати історію свічок із Binance для цієї монети.",
                        ) from exc
                    failed.append({"symbol": target, "detail": "Не вдалося отримати історію свічок із Binance."})
                else:
                    await asyncio.to_thread(store.mark_unavailable, target, interval, reason)
                    skipped_unavailable.append({"symbol": target, "detail": reason})
                    if symbol != "ALL":
                        # 0.2.41: пара без спот-історії — чесний результат
                        # «пропущено», а не 503: фронт не ретраїть її тричі.
                        return {
                            "interval": interval,
                            "results": [],
                            "failed": [],
                            "skipped_unavailable": skipped_unavailable,
                            "source": "Binance Spot public klines",
                        }
            except (HistoryError, OSError) as exc:
                raise HTTPException(status_code=503, detail=str(exc)) from exc
            except (httpx.HTTPError, BinanceAPIError, KeyError, TypeError, ValueError) as exc:
                # 0.2.45: некоректні відповіді Binance для цієї пари (не
                # мережа) рахуємо до порогу unavailable.
                if isinstance(exc, BinanceAPIError):
                    await asyncio.to_thread(
                        store.note_backfill_failure, target, interval,
                        "Binance стабільно повертає некоректну відповідь для цієї пари.")
                if symbol != "ALL":
                    raise HTTPException(
                        status_code=503,
                        detail="Не вдалося отримати історію свічок із Binance для цієї монети.",
                    )
                failed.append({"symbol": target, "detail": "Не вдалося отримати історію свічок із Binance."})
    finally:
        _gate.release()
    return {
        "interval": interval,
        "results": results,
        "failed": failed,
        "skipped_unavailable": skipped_unavailable,
        "source": "Binance Spot public klines",
    }
