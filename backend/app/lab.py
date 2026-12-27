"""Лабораторія змагань режимів на віртуальних коштах (LAB-001).

Усі режими — книжкові правила (`book_rules`), класичні правила напряму
та ML-моделі (Genri/Orest/Hrom), AI7 «Knyha» (книжкові ознаки + лідер гонки),
а також COMBO (голосування всіх
джерел) — торгують ОДНОЧАСНО на однаковому віртуальному бюджеті через
спільне Decimal-ядро simulation-v1, кожен на своєму ізольованому
in-memory портфелі. Справжній гаманець лабораторія не чіпає ніколи:
кожна стратегія спочатку перевіряється саме тут, на віртуальних коштах.

Чесність понад усе: сигнали причинні (ML перетреновується лише на
минулому з ембарго = горизонт), комісія як у paper-гаманці,
періоди день/тиждень/місяць рахуються з кривої equity за часом свічок,
а «очікуваний результат» COMBO — це лише його виміряний лабораторією
результат на цих даних, ніколи обіцянка майбутнього.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone
from decimal import Decimal

from .baselines import (
    BaselineError, _build_labeled, _load_parquet_columns_checked,
    _majority, _predict,
)
from .book_rules import _ohlcv, book_signals
from .boosting import predict_proba as _boosting_proba
from .boosting import train_boosting
from .fee_engine import FeePolicy
from .forest import predict_proba as _forest_proba
from .forest import train_forest
from .history import INTERVALS_MS
from .logreg import predict_proba as _logreg_proba
from .logreg import train_logistic
from .agent7 import (
    book_feature_maps, expert_signal_maps, predict_book_agent_proba, train_book_agent,
)
from .parquet_store import ParquetStore
from .simulation import Bar, InMemoryVenue, run_simulation

LAB_VERSION = "lab-stdlib-v1"

RULE_MODES = ("momentum", "mean_reversion", "rsi_rule")
BOOK_MODES = ("sr_bounce", "candle_pattern", "volume_breakout", "whale_flow")
ML_MODES = ("logistic", "forest", "boosting")
MODES = (
    "combo", "logistic", "forest", "boosting", "book_agent",
    "momentum", "mean_reversion", "rsi_rule",
    "sr_bounce", "candle_pattern", "volume_breakout", "whale_flow",
    "always_up",
)

_MIN_LABELED = 160
_DEFAULT_BUDGET = 10000.0
_DEFAULT_FEE_RATE = 0.001
_DEFAULT_RETRAIN_EVERY = 100


class LabError(ValueError):
    """Лабораторія не може чесно погнати змагання на цих даних."""


def _as_vote(predicted) -> int:
    if predicted == 1:
        return 1
    if predicted == -1:
        return -1
    return 0


def _ml_probabilities(labeled, train_fn, proba_fn, horizon, retrain_every):
    """Причинні ймовірності ML: expanding train, перетренування блоком.

    Як бектест моделі: перша половина — початкове тренування (мінус
    ембарго), далі модель перетреновується кожні `retrain_every`
    розмічених рядків лише на минулому. Рядки до першого блоку моделей
    не отримують (порожні сигнали — лабораторія стартує для всіх
    режимів з одного бару, чесно).
    """
    total = len(labeled)
    initial = total // 2
    probs: dict[int, float | None] = {}
    if initial - horizon < 40:
        return probs
    model = None
    next_retrain = initial
    for pos in range(initial, total):
        if model is None or pos >= next_retrain:
            model = train_fn([(feats, actual) for _i, feats, actual in labeled[:pos - horizon]])
            next_retrain = pos + retrain_every
        index, feats, _actual = labeled[pos]
        probs[index] = proba_fn(model, feats)
    return probs


def _book_agent_probabilities(labeled, book_maps, experts, horizon, retrain_every):
    """AI7 (0.2.65): як _ml_probabilities, але лідер гонки переобирається
    на кожному перетренуванні лише за тренувальним вікном."""
    total = len(labeled)
    initial = total // 2
    probs: dict[int, float | None] = {}
    if initial - horizon < 40:
        return probs
    model = None
    leader = None
    next_retrain = initial
    for pos in range(initial, total):
        if model is None or pos >= next_retrain:
            model, leader = train_book_agent(
                labeled[:pos - horizon], book_maps, experts)
            next_retrain = pos + retrain_every
        index, feats, _actual = labeled[pos]
        probs[index] = predict_book_agent_proba(
            model, feats, index, book_maps, experts, leader)
    return probs


def _bucket_keys(ms: int) -> dict[str, str]:
    moment = datetime.fromtimestamp(ms / 1000, tz=timezone.utc)
    iso = moment.isocalendar()
    return {
        "day": moment.date().isoformat(),
        "week": f"{iso.year}-W{iso.week:02d}",
        "month": f"{moment.year:04d}-{moment.month:02d}",
    }


def _period_bests(curve, times_ms, initial_cash: float) -> dict[str, float]:
    """Найкращі зміни equity за окремий день / тиждень / місяць (UTC).

    Дельта бакета — equity наприкінці бакета мінус equity перед ним
    (для першого бакета — від стартового бюджету): чесна адитивна
    зміна в USDT, без прихованої компаундації всередині бакета.
    """
    bests = {"day": 0.0, "week": 0.0, "month": 0.0}
    points: list[tuple[int, float]] = []
    for entry in curve:
        index, equity = int(entry[0]), float(entry[1])
        ms = times_ms[index] if 0 <= index < len(times_ms) else 0
        points.append((ms, equity))
    if not points:
        return bests
    for kind in ("day", "week", "month"):
        bucket_start = initial_cash
        prev_equity = initial_cash
        prev_key: str | None = None
        best: float | None = None
        for ms, equity in points:
            key = _bucket_keys(ms)[kind]
            if prev_key is not None and key != prev_key:
                delta = prev_equity - bucket_start
                best = delta if best is None else max(best, delta)
                bucket_start = prev_equity
            prev_key = key
            prev_equity = equity
        if prev_key is not None:
            delta = prev_equity - bucket_start
            best = delta if best is None else max(best, delta)
        bests[kind] = round(best or 0.0, 2)
    return bests


def _leader(modes: list[dict], key: str):
    best = None
    for mode in modes:
        if best is None or mode[key] > best[key]:
            best = mode
    return best["name"] if best is not None else None


def race_lab_columns(columns: dict, *, budget_usdt: float = _DEFAULT_BUDGET,
                     horizon: int = 5, fee_rate: float = _DEFAULT_FEE_RATE,
                     step_ms: int | None = None,
                     retrain_every: int = _DEFAULT_RETRAIN_EVERY) -> dict:
    """Погнати всі режими на однаковому віртуальному бюджеті (LAB-001)."""
    if isinstance(budget_usdt, bool) or not isinstance(budget_usdt, (int, float)) \
            or not math.isfinite(float(budget_usdt)) or float(budget_usdt) <= 0:
        raise LabError("Бюджет лабораторії має бути додатним числом.")
    if isinstance(horizon, bool) or not isinstance(horizon, int) or not 1 <= horizon <= 60:
        raise LabError("Горизонт лабораторії має бути цілим від 1 до 60 барів.")
    if isinstance(fee_rate, bool) or not isinstance(fee_rate, (int, float)) \
            or not math.isfinite(float(fee_rate)) or not 0 <= float(fee_rate) <= 0.1:
        raise LabError("Комісія лабораторії має бути скінченним числом від 0 до 0.1.")

    opens, highs, lows, closes, _volumes = _ohlcv(columns)
    n = len(closes)
    try:
        labeled, excluded_flat, excluded_gap, _total = _build_labeled(columns, horizon, step_ms)
    except BaselineError as exc:
        raise LabError(str(exc)) from exc
    if len(labeled) < _MIN_LABELED:
        raise LabError(
            f"Замало розмічених свічок для лабораторії ({len(labeled)}); "
            "зберіть щонайменше ~300 свічок, експортуйте в Parquet і спробуйте ще раз.")

    times_ms: list[int] = []
    for value in columns.get("open_time_ms") or []:
        try:
            times_ms.append(int(float(value)))
        except (TypeError, ValueError):
            times_ms.append(0)

    initial = len(labeled) // 2
    start_bar = labeled[initial][0]
    majority = _majority(labeled[:initial])

    bars = [
        Bar(index=i,
            open=Decimal(str(opens[i])),
            high=Decimal(str(highs[i])),
            low=Decimal(str(lows[i])),
            close=Decimal(str(closes[i])))
        for i in range(n)
    ]

    book = book_signals(columns)
    signals: dict[str, dict[int, bool]] = {}
    for name in RULE_MODES:
        signals[name] = {
            index: _predict(name, feats, majority) == 1
            for index, feats, _actual in labeled
        }
    for name in BOOK_MODES:
        series = book[name]
        signals[name] = {
            index: series[index] == 1
            for index, _feats, _actual in labeled
        }
    signals["always_up"] = {index: True for index, _f, _a in labeled}

    ml_probs: dict[str, dict[int, float | None]] = {}
    for name, train_fn, proba_fn in (
        ("logistic", train_logistic, _logreg_proba),
        ("forest", train_forest, _forest_proba),
        ("boosting", train_boosting, _boosting_proba),
    ):
        probs = _ml_probabilities(labeled, train_fn, proba_fn, horizon, retrain_every)
        ml_probs[name] = probs
        signals[name] = {
            index: probs.get(index) is not None and (probs.get(index) or 0.0) >= 0.5
            for index, _f, _a in labeled
        }

    # AI7 (0.2.65): окрема гонка; у голосуванні COMBO не бере участі
    # (його голос — лише довідкова інформація в combo_votes).
    agent7_book_maps = book_feature_maps(columns)
    agent7_experts = expert_signal_maps(columns, labeled)
    book_probs = _book_agent_probabilities(
        labeled, agent7_book_maps, agent7_experts, horizon, retrain_every)
    signals["book_agent"] = {
        index: book_probs.get(index) is not None and (book_probs.get(index) or 0.0) >= 0.5
        for index, _f, _a in labeled
    }

    # COMBO: голосування всіх джерел; нічия/тиша — поза ринком (flat).
    combo: dict[int, bool] = {}
    combo_votes = None
    for pos, (index, feats, _actual) in enumerate(labeled):
        if pos < initial:
            continue
        gap = feats.get("ema_gap_12_26")
        votes: dict[str, int] = {
            "trend": 1 if gap is not None and gap > 0 else -1 if gap is not None and gap < 0 else 0,
            "momentum": _as_vote(_predict("momentum", feats, majority)),
            "rsi_rule": _as_vote(_predict("rsi_rule", feats, majority)),
        }
        for book_name in BOOK_MODES:
            votes[book_name] = book[book_name][index] or 0
        for ml_name in ML_MODES:
            prob = ml_probs[ml_name].get(index)
            votes[ml_name] = 0 if prob is None else (1 if prob >= 0.5 else -1)
        total_vote = sum(votes.values())
        combo[index] = total_vote > 0
        if pos == len(labeled) - 1:
            combo_votes = {
                **votes,
                "combo": 1 if total_vote > 0 else -1 if total_vote < 0 else 0,
                "book_agent": (0 if book_probs.get(index) is None
                               else (1 if (book_probs.get(index) or 0.0) >= 0.5 else -1)),
                "bar_index": index,
                "open_time_ms": times_ms[index] if index < len(times_ms) else None,
            }
    signals["combo"] = combo

    budget_dec = Decimal(str(float(budget_usdt)))
    fee_dec = Decimal(str(float(fee_rate)))
    policy = FeePolicy(
        maker_rate=fee_dec, taker_rate=fee_dec, bnb_discount=Decimal("0"),
        assumption_source="LAB-001 simulation assumption (paper wallet taker rate)",
        as_of=datetime.now(timezone.utc).date().isoformat())

    modes_out: list[dict] = []
    for name in MODES:
        venue = InMemoryVenue(initial_cash=budget_dec, fee_policy=policy)
        report = run_simulation(
            venue, bars, signals[name],
            start_index=start_bar,
            fee_rate=fee_dec,
            initial_cash=budget_dec,
            collect_equity=True)
        curve = report.pop("equity_curve", [])
        bests = _period_bests(curve, times_ms, float(budget_dec))
        modes_out.append({
            "name": name,
            "final_equity": report["final_equity"],
            "net_pct": report["total_return_pct"],
            "fees_paid": report["fees_paid"],
            "trades": report["trades"],
            "wins": report["wins"],
            "losses": report["losses"],
            "win_rate_pct": report["win_rate_pct"],
            "max_drawdown_pct": report["max_drawdown_pct"],
            "exposure_pct": report["exposure_pct"],
            "best_day_usdt": bests["day"],
            "best_week_usdt": bests["week"],
            "best_month_usdt": bests["month"],
        })

    return {
        "mode": "lab_race",
        "lab_version": LAB_VERSION,
        "budget_usdt": round(float(budget_usdt), 2),
        "horizon_bars": horizon,
        "fee_rate_each_side": float(fee_rate),
        "bars": n,
        "labeled_rows": len(labeled),
        "excluded_flat": excluded_flat,
        "excluded_gap_rows": excluded_gap,
        "start_bar": start_bar,
        "modes": modes_out,
        "leaders": {
            "total": _leader(modes_out, "net_pct"),
            "day": _leader(modes_out, "best_day_usdt"),
            "week": _leader(modes_out, "best_week_usdt"),
            "month": _leader(modes_out, "best_month_usdt"),
        },
        "combo_votes": combo_votes,
    }


def evaluate_parquet_lab_race(parquet_store: ParquetStore, symbol: str, interval: str,
                              *, budget_usdt: float = _DEFAULT_BUDGET,
                              horizon: int = 5,
                              fee_rate: float = _DEFAULT_FEE_RATE) -> dict:
    """Завантажити перевірену Parquet-серію та погнати лабораторію (LAB-001)."""
    columns, _quality = _load_parquet_columns_checked(parquet_store, symbol, interval)
    report = race_lab_columns(
        columns, budget_usdt=budget_usdt, horizon=horizon, fee_rate=fee_rate,
        step_ms=INTERVALS_MS[interval])
    return {"symbol": symbol, "interval": interval, **report}
