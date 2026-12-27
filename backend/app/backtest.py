"""BACKTEST-001: rule/model simulation over historical bars, with fees.

One honest question this answers: *after commissions, does the rule (or
the model) beat doing nothing fancy (buy & hold) on this exact series?*
The simulation is causal: a signal computed at a bar's close executes
at the **next bar's open**, never at the signal bar's own prices. Fees
use the same taker rate as the paper wallet (0.1% per side, spec
section 17 conditional parameters) — a backtest with free trades would
lie about the only thing that matters.

Two layers share one simulation core:

* rule strategies (``momentum`` / ``mean_reversion`` on the causal
  ``ret_5`` feature, and ``rsi_rule`` from 0.1.104) over the whole series;
* ``logistic_walkforward`` (0.1.91) and ``forest_walkforward`` (0.1.104):
  an expanding-window model retrained every ``retrain_every`` labelled
  bars, trading only where its out-of-sample probability says long.
  The embargo before each test block is the label horizon, exactly
  like the ML evaluators.

Everything is long/flat, all-in, no leverage, liquidated at the final
close. This is a measurement tool over past bars, not a trading signal
and not a promise about any future bar.
"""
from __future__ import annotations

import math

from .baselines import (
    BaselineError,
    _build_labeled,
    _data_quality_payload,
    _load_parquet_columns_checked,
    _parquet_fingerprints,
)
from .features import FeatureError, compute_features
from .forest import predict_proba as forest_predict_proba
from .forest import train_forest
from .boosting import predict_proba as boosting_predict_proba
from .boosting import train_boosting
from .agent7 import (
    book_feature_maps, expert_signal_maps, predict_book_agent_proba, train_book_agent,
)
from .history import INTERVALS_MS
from .fee_engine import FeePolicy
from .logreg import predict_proba, train_logistic
from .simulation import Bar, InMemoryVenue, run_simulation

BACKTEST_VERSION = "backtest-v1"
DEFAULT_FEE_RATE = 0.001  # 0.1% за бік — ті самі параметри, що в paper-гаманці
DEFAULT_INITIAL_CASH = 10_000.0
MIN_SIGNAL_BARS = 60
RULE_STRATEGIES = ("momentum", "mean_reversion", "rsi_rule")
MODEL_KINDS = ("logistic", "forest", "boosting", "book_agent")
MODEL_STRATEGY = "logistic_walkforward"
FOREST_MODEL_STRATEGY = "forest_walkforward"
BOOSTING_MODEL_STRATEGY = "boosting_walkforward"
BOOK_AGENT_MODEL_STRATEGY = "book_agent_walkforward"
DEFAULT_RETRAIN_EVERY = 100
# RA-20 (0.2.51): симуляція рахує у float64 (Parquet-ціни — float64), тоді
# як paper-гаманець веде Decimal-еталони. Всередині застосунку rerun
# детермінований, але довгі симуляції можуть розходитися з Decimal-
# еталонами на одиниці центів — межу називаємо чесно в кожному звіті.
PRECISION_NOTE = (
    "Decimal-арифметика спільного ядра simulation-v1 (BACKTEST-001, 0.9.0): "
    "обчислення звірювані з wallet-Decimal еталонами включно з квантуванням "
    "комісій до 8 знаків активу; float64 лишається лише джерелом вхідних цін "
    "Parquet (конверсія через найкоротший repr, відносна похибка входу ~1e-16).")


class BacktestError(ValueError):
    """The backtest cannot be run honestly on this series/parameters."""


def _series_numbers(columns: dict, name: str) -> list[float]:
    values: list[float] = []
    for i, value in enumerate(columns.get(name) or []):
        try:
            number = float(value)
        except (TypeError, ValueError) as exc:
            raise BacktestError(f"Нечислове значення {name} у рядку {i}.") from exc
        if not math.isfinite(number) or number <= 0:
            raise BacktestError(f"Рядок {i}: {name} не скінченне або ≤ 0.")
        values.append(number)
    return values


def _validate_money(fee_rate: float, initial_cash: float) -> tuple[float, float]:
    if isinstance(fee_rate, bool) or not 0.0 <= float(fee_rate) < 0.1:
        raise BacktestError("Комісія бектесту має бути від 0 до 10% за бік.")
    if isinstance(initial_cash, bool) or float(initial_cash) <= 0:
        raise BacktestError("Стартовий капітал бектесту має бути додатним.")
    return float(fee_rate), float(initial_cash)


def _validate_barrier_pct(name: str, value) -> float | None:
    """Optional SL/TP distance in percent (BACKTEST-003): None = off."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise BacktestError(f"{name} має бути числом (відсотки) або порожнім полем.")
    pct = float(value)
    if not math.isfinite(pct) or not 0.0 < pct <= 50.0:
        raise BacktestError(f"{name} має бути від 0% (не рахуючи) до 50%: зараз {value!r}.")
    return pct


def _simulate(opens: list[float], closes: list[float], want_long: dict[int, bool],
              *, start_index: int, fee_rate: float, initial_cash: float,
              highs: list[float] | None = None, lows: list[float] | None = None,
              stop_loss_pct: float | None = None,
              take_profit_pct: float | None = None) -> dict:
    """Float-вхідні дані Parquet -> спільне Decimal-ядро (BACKTEST-001, 0.9.0).

    Семантика циклу, бар'єрів і звіту — у `simulation.run_simulation`;
    тут лише конверсія float -> Decimal через найкоротший repr та збирання
    in-memory venue з тією самою taker-ставкою, що в paper-гаманці.
    """
    from datetime import datetime, timezone

    from decimal import Decimal

    bars = [
        Bar(index=i,
            open=Decimal(str(opens[i])),
            high=Decimal(str(highs[i])) if highs is not None else Decimal(str(closes[i])),
            low=Decimal(str(lows[i])) if lows is not None else Decimal(str(closes[i])),
            close=Decimal(str(closes[i])))
        for i in range(len(closes))
    ]
    fee_dec = Decimal(str(fee_rate))
    policy = FeePolicy(
        maker_rate=fee_dec, taker_rate=fee_dec, bnb_discount=Decimal("0"),
        assumption_source="BACKTEST-001 simulation assumption (paper wallet taker rate)",
        as_of=datetime.now(timezone.utc).date().isoformat())
    venue = InMemoryVenue(initial_cash=Decimal(str(initial_cash)), fee_policy=policy)
    return run_simulation(
        venue, bars, want_long,
        start_index=start_index,
        fee_rate=fee_dec,
        initial_cash=Decimal(str(initial_cash)),
        stop_loss_pct=Decimal(str(stop_loss_pct)) if stop_loss_pct is not None else None,
        take_profit_pct=Decimal(str(take_profit_pct)) if take_profit_pct is not None else None)

def backtest_columns(columns: dict, *, strategy: str = "momentum",
                     fee_rate: float = DEFAULT_FEE_RATE,
                     initial_cash: float = DEFAULT_INITIAL_CASH,
                     step_ms: int | None = None,
                     stop_loss_pct: float | None = None,
                     take_profit_pct: float | None = None) -> dict:
    """Simulate one causal rule over a series' columns, fees included."""
    if strategy not in RULE_STRATEGIES:
        raise BacktestError(
            f"Невідома стратегія бектесту: {strategy!r}. Доступні: {', '.join(RULE_STRATEGIES)}.")
    fee_rate, initial_cash = _validate_money(fee_rate, initial_cash)
    stop_loss_pct = _validate_barrier_pct("Stop-loss бектесту", stop_loss_pct)
    take_profit_pct = _validate_barrier_pct("Take-profit бектесту", take_profit_pct)

    opens = _series_numbers(columns, "open")
    closes = _series_numbers(columns, "close")
    n = len(closes)
    if len(opens) != n:
        raise BacktestError("Колонки open/close різної довжини — бектест не рахується.")
    highs = lows = None
    if stop_loss_pct is not None or take_profit_pct is not None:
        highs = _series_numbers(columns, "high")
        lows = _series_numbers(columns, "low")
        if len(highs) != n or len(lows) != n:
            raise BacktestError("Колонки high/low різної довжини — бар'єри не рахуються.")
    if n < MIN_SIGNAL_BARS + 30:
        raise BacktestError(
            f"Замало свічок для бектесту ({n}); треба щонайменше {MIN_SIGNAL_BARS + 30}.")
    try:
        feature_rows = compute_features(columns, step_ms=step_ms)
    except (FeatureError, KeyError, TypeError, ValueError) as exc:
        raise BacktestError(f"Не вдалося обчислити ознаки для цієї серії: {exc}") from exc

    want_long: dict[int, bool] = {}
    for row in feature_rows:
        features = row["features"]
        if strategy in ("momentum", "mean_reversion"):
            ret5 = features.get("ret_5")
            if ret5 is None:
                continue
            want_long[row["index"]] = ret5 > 0 if strategy == "momentum" else ret5 < 0
        else:  # rsi_rule (0.1.104): як у бейзлайнах — RSI>70 flat, RSI<30 long,
            # інакше знак ret_1 (momentum fallback); як у _predict baselines.
            rsi = features.get("rsi_14")
            if rsi is None:
                continue
            if rsi > 70:
                want_long[row["index"]] = False
            elif rsi < 30:
                want_long[row["index"]] = True
            else:
                ret1 = features.get("ret_1")
                if ret1 is None or ret1 == 0:
                    continue
                want_long[row["index"]] = ret1 > 0
    if len(want_long) < MIN_SIGNAL_BARS:
        raise BacktestError(
            f"Замало свічок із сигналом ({strategy}): {len(want_long)}; "
            f"треба ≥ {MIN_SIGNAL_BARS}.")

    result = _simulate(opens, closes, want_long, start_index=0,
                       fee_rate=fee_rate, initial_cash=initial_cash,
                       highs=highs, lows=lows,
                       stop_loss_pct=stop_loss_pct, take_profit_pct=take_profit_pct)
    # buy&hold у правила — від першої сигнальної свічки (стара поведінка звіту)
    bh_gross = initial_cash / (1.0 + fee_rate)
    bh_qty = bh_gross / opens[min(want_long)]
    bh_final = bh_qty * closes[-1] * (1.0 - fee_rate)
    result["buy_hold_return_pct"] = round((bh_final / initial_cash - 1.0) * 100.0, 2)
    return {
        "mode": "backtest",
        "strategy": strategy,
        "backtest_version": BACKTEST_VERSION,
        "arithmetic": "decimal",
        "precision_note": PRECISION_NOTE,
        "fee_rate_each_side": fee_rate,
        "stop_loss_pct": stop_loss_pct,
        "take_profit_pct": take_profit_pct,
        **result,
        "bars": n,
        "signal_bars": len(want_long),
    }


def backtest_model_columns(columns: dict, *, horizon: int = 5,
                           retrain_every: int = DEFAULT_RETRAIN_EVERY,
                           fee_rate: float = DEFAULT_FEE_RATE,
                           initial_cash: float = DEFAULT_INITIAL_CASH,
                           step_ms: int | None = None,
                           model_kind: str = "logistic",
                           stop_loss_pct: float | None = None,
                           take_profit_pct: float | None = None) -> dict:
    """Expanding-window model walk-forward traded with fees (0.1.91 logistic,
    0.1.104 forest choice — same blocks, embargo and simulation core).

    Same discipline as the ML evaluators: the first half of labelled
    bars is the initial train part; each following block of
    ``retrain_every`` labelled bars is predicted by a model trained on
    everything before the block minus an embargo of ``horizon`` rows.
    Trading starts at the first test bar; buy&hold is measured from
    the same bar, so the comparison has one clock.
    """
    fee_rate, initial_cash = _validate_money(fee_rate, initial_cash)
    if not isinstance(horizon, int) or isinstance(horizon, bool) or not 1 <= horizon <= 60:
        raise BacktestError("Горизонт моделі бектесту має бути цілим від 1 до 60 барів.")
    if not isinstance(retrain_every, int) or isinstance(retrain_every, bool) \
            or not 10 <= retrain_every <= 5000:
        raise BacktestError("Період перетренування має бути цілим від 10 до 5000 барів.")
    if model_kind not in MODEL_KINDS:
        raise BacktestError(
            f"Невідома модель бектесту: {model_kind!r}. Доступні: {', '.join(MODEL_KINDS)}.")
    stop_loss_pct = _validate_barrier_pct("Stop-loss бектесту", stop_loss_pct)
    take_profit_pct = _validate_barrier_pct("Take-profit бектесту", take_profit_pct)

    opens = _series_numbers(columns, "open")
    closes = _series_numbers(columns, "close")
    n = len(closes)
    if len(opens) != n:
        raise BacktestError("Колонки open/close різної довжини — бектест не рахується.")
    highs = lows = None
    if stop_loss_pct is not None or take_profit_pct is not None:
        highs = _series_numbers(columns, "high")
        lows = _series_numbers(columns, "low")
        if len(highs) != n or len(lows) != n:
            raise BacktestError("Колонки high/low різної довжини — бар'єри не рахуються.")
    try:
        labeled, excluded_flat, excluded_gap_rows, _total = _build_labeled(columns, horizon, step_ms)
    except BaselineError as exc:
        raise BacktestError(str(exc)) from exc

    total = len(labeled)
    initial = int(total * 0.5)
    if initial - horizon < MIN_SIGNAL_BARS or total - initial < 20:
        raise BacktestError(
            f"Замало розмічених рядків для walk-forward бектесту ({total}); "
            f"початкове тренування після ембарго має бути ≥ {MIN_SIGNAL_BARS}, "
            "тестова частина — ≥ 20 рядків.")
    # AI7 (0.2.65): книжкові карти й експерти гонки — раз на серію;
    # лідер переобирається на кожному перетренуванні лише за тренуванням.
    agent7_ctx = None
    if model_kind == "book_agent":
        agent7_ctx = (book_feature_maps(columns), expert_signal_maps(columns, labeled))
    want_long: dict[int, bool] = {}
    retrains = 0
    cursor = initial
    while cursor < total:
        block_end = min(total, cursor + retrain_every)
        train = labeled[:cursor - horizon]
        train_rows = [(feats, actual) for _i, feats, actual in train]
        if model_kind == "forest":
            model = train_forest(train_rows)
            predict = forest_predict_proba
        elif model_kind == "boosting":
            model = train_boosting(train_rows)
            predict = boosting_predict_proba
        elif model_kind == "book_agent":
            assert agent7_ctx is not None
            model, book_leader = train_book_agent(train, agent7_ctx[0], agent7_ctx[1])
            predict = None  # AI7 передбачає збагаченими ознаками нижче
        else:
            model = train_logistic(train_rows)
            predict = predict_proba
        retrains += 1
        for index, feats, _actual in labeled[cursor:block_end]:
            if predict is None:
                assert agent7_ctx is not None
                prob = predict_book_agent_proba(
                    model, feats, index, agent7_ctx[0], agent7_ctx[1], book_leader)
            else:
                prob = predict(model, feats)
            if prob is None:
                continue
            want_long[index] = prob >= 0.5
        cursor = block_end

    start_index = labeled[initial][0]
    result = _simulate(opens, closes, want_long, start_index=start_index,
                       fee_rate=fee_rate, initial_cash=initial_cash,
                       highs=highs, lows=lows,
                       stop_loss_pct=stop_loss_pct, take_profit_pct=take_profit_pct)
    return {
        "mode": "backtest",
        "strategy": (FOREST_MODEL_STRATEGY if model_kind == "forest"
                      else BOOSTING_MODEL_STRATEGY if model_kind == "boosting"
                      else BOOK_AGENT_MODEL_STRATEGY if model_kind == "book_agent"
                      else MODEL_STRATEGY),
        "backtest_version": BACKTEST_VERSION,
        "arithmetic": "decimal",
        "precision_note": PRECISION_NOTE,
        "fee_rate_each_side": fee_rate,
        "stop_loss_pct": stop_loss_pct,
        "take_profit_pct": take_profit_pct,
        "model": model_kind,
        "horizon_bars": horizon,
        "retrain_every_bars": retrain_every,
        "retrains": retrains,
        "labeled_rows": total,
        "excluded_flat_rows": excluded_flat,
        "excluded_gap_rows": excluded_gap_rows,
        "train_initial_rows": initial - horizon,
        "test_bars": total - initial,
        **result,
        "bars": n,
        "signal_bars": len(want_long),
    }


def evaluate_parquet_backtest(parquet_store, symbol: str, interval: str,
                              *, strategy: str = "momentum",
                              stop_loss_pct: float | None = None,
                              take_profit_pct: float | None = None) -> dict:
    """Load one verified Parquet series and simulate the rule over it."""
    columns, quality = _load_parquet_columns_checked(parquet_store, symbol, interval)
    report = backtest_columns(
        columns, strategy=strategy, step_ms=INTERVALS_MS[interval],
        stop_loss_pct=stop_loss_pct, take_profit_pct=take_profit_pct)
    return {
        "symbol": symbol,
        "interval": interval,
        **_parquet_fingerprints(parquet_store, symbol, interval),
        "data_quality": _data_quality_payload(quality),
        **report,
    }


def evaluate_parquet_backtest_model(parquet_store, symbol: str, interval: str,
                                    *, horizon: int = 5,
                                    model_kind: str = "logistic",
                                    stop_loss_pct: float | None = None,
                                    take_profit_pct: float | None = None) -> dict:
    """Load one verified Parquet series and run the walk-forward model backtest."""
    columns, quality = _load_parquet_columns_checked(parquet_store, symbol, interval)
    report = backtest_model_columns(
        columns, horizon=horizon, step_ms=INTERVALS_MS[interval],
        model_kind=model_kind,
        stop_loss_pct=stop_loss_pct, take_profit_pct=take_profit_pct)
    return {
        "symbol": symbol,
        "interval": interval,
        **_parquet_fingerprints(parquet_store, symbol, interval),
        "data_quality": _data_quality_payload(quality),
        **report,
    }
