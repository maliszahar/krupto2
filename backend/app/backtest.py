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
    _load_parquet_columns,
    _parquet_fingerprints,
)
from .features import FeatureError, compute_features
from .forest import predict_proba as forest_predict_proba
from .forest import train_forest
from .history import INTERVALS_MS
from .logreg import predict_proba, train_logistic

BACKTEST_VERSION = "backtest-v1"
DEFAULT_FEE_RATE = 0.001  # 0.1% за бік — ті самі параметри, що в paper-гаманці
DEFAULT_INITIAL_CASH = 10_000.0
MIN_SIGNAL_BARS = 60
RULE_STRATEGIES = ("momentum", "mean_reversion", "rsi_rule")
MODEL_KINDS = ("logistic", "forest")
MODEL_STRATEGY = "logistic_walkforward"
FOREST_MODEL_STRATEGY = "forest_walkforward"
DEFAULT_RETRAIN_EVERY = 100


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


def _simulate(opens: list[float], closes: list[float], want_long: dict[int, bool],
              *, start_index: int, fee_rate: float, initial_cash: float) -> dict:
    """All-in long/flat simulation; signals execute at the next bar's open."""
    cash = initial_cash
    qty = 0.0
    entry_cost = 0.0  # gross + entry fee, everything paid to open
    fees_paid = 0.0
    trades = wins = losses = 0
    peak_equity = initial_cash
    max_drawdown = 0.0
    exposed_bars = 0
    pending: bool | None = None

    def sell_all(price: float) -> None:
        nonlocal cash, qty, entry_cost, fees_paid, trades, wins, losses
        gross = qty * price
        fee = gross * fee_rate
        proceeds = gross - fee
        cash += proceeds
        fees_paid += fee
        trades += 1
        if proceeds > entry_cost:
            wins += 1
        else:
            losses += 1
        qty = 0.0
        entry_cost = 0.0

    for i in range(start_index, len(closes)):
        if pending is True and qty == 0.0:
            price = opens[i]
            gross = cash / (1.0 + fee_rate)
            fee = gross * fee_rate
            qty = gross / price
            entry_cost = gross + fee
            fees_paid += fee
            cash = 0.0
        elif pending is False and qty > 0.0:
            sell_all(opens[i])
        pending = None
        if i in want_long:
            pending = want_long[i]
        equity = cash + qty * closes[i]
        if qty > 0.0:
            exposed_bars += 1
        if equity > peak_equity:
            peak_equity = equity
        if peak_equity > 0:
            drawdown = (peak_equity - equity) / peak_equity
            if drawdown > max_drawdown:
                max_drawdown = drawdown

    liquidated_at_end = qty > 0.0
    if liquidated_at_end:
        sell_all(closes[-1])

    bh_gross = initial_cash / (1.0 + fee_rate)
    bh_qty = bh_gross / opens[start_index]
    bh_final = bh_qty * closes[-1] * (1.0 - fee_rate)

    return {
        "initial_cash": round(initial_cash, 2),
        "final_equity": round(cash, 2),
        "total_return_pct": round((cash / initial_cash - 1.0) * 100.0, 2),
        "buy_hold_return_pct": round((bh_final / initial_cash - 1.0) * 100.0, 2),
        "trades": trades,
        "wins": wins,
        "losses": losses,
        "win_rate_pct": round(100.0 * wins / trades, 2) if trades else None,
        "fees_paid": round(fees_paid, 2),
        "max_drawdown_pct": round(max_drawdown * 100.0, 2),
        "exposure_pct": round(
            100.0 * exposed_bars / max(1, len(closes) - start_index), 2),
        "liquidated_at_end": liquidated_at_end,
    }


def backtest_columns(columns: dict, *, strategy: str = "momentum",
                     fee_rate: float = DEFAULT_FEE_RATE,
                     initial_cash: float = DEFAULT_INITIAL_CASH,
                     step_ms: int | None = None) -> dict:
    """Simulate one causal rule over a series' columns, fees included."""
    if strategy not in RULE_STRATEGIES:
        raise BacktestError(
            f"Невідома стратегія бектесту: {strategy!r}. Доступні: {', '.join(RULE_STRATEGIES)}.")
    fee_rate, initial_cash = _validate_money(fee_rate, initial_cash)

    opens = _series_numbers(columns, "open")
    closes = _series_numbers(columns, "close")
    n = len(closes)
    if len(opens) != n:
        raise BacktestError("Колонки open/close різної довжини — бектест не рахується.")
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
                       fee_rate=fee_rate, initial_cash=initial_cash)
    # buy&hold у правила — від першої сигнальної свічки (стара поведінка звіту)
    bh_gross = initial_cash / (1.0 + fee_rate)
    bh_qty = bh_gross / opens[min(want_long)]
    bh_final = bh_qty * closes[-1] * (1.0 - fee_rate)
    result["buy_hold_return_pct"] = round((bh_final / initial_cash - 1.0) * 100.0, 2)
    return {
        "mode": "backtest",
        "strategy": strategy,
        "backtest_version": BACKTEST_VERSION,
        "fee_rate_each_side": fee_rate,
        **result,
        "bars": n,
        "signal_bars": len(want_long),
    }


def backtest_model_columns(columns: dict, *, horizon: int = 5,
                           retrain_every: int = DEFAULT_RETRAIN_EVERY,
                           fee_rate: float = DEFAULT_FEE_RATE,
                           initial_cash: float = DEFAULT_INITIAL_CASH,
                           step_ms: int | None = None,
                           model_kind: str = "logistic") -> dict:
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

    opens = _series_numbers(columns, "open")
    closes = _series_numbers(columns, "close")
    n = len(closes)
    if len(opens) != n:
        raise BacktestError("Колонки open/close різної довжини — бектест не рахується.")
    try:
        labeled, excluded_flat, _total = _build_labeled(columns, horizon, step_ms)
    except BaselineError as exc:
        raise BacktestError(str(exc)) from exc

    total = len(labeled)
    initial = int(total * 0.5)
    if initial - horizon < MIN_SIGNAL_BARS or total - initial < 20:
        raise BacktestError(
            f"Замало розмічених рядків для walk-forward бектесту ({total}); "
            f"початкове тренування після ембарго має бути ≥ {MIN_SIGNAL_BARS}, "
            "тестова частина — ≥ 20 рядків.")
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
        else:
            model = train_logistic(train_rows)
            predict = predict_proba
        retrains += 1
        for index, feats, _actual in labeled[cursor:block_end]:
            prob = predict(model, feats)
            if prob is None:
                continue
            want_long[index] = prob >= 0.5
        cursor = block_end

    start_index = labeled[initial][0]
    result = _simulate(opens, closes, want_long, start_index=start_index,
                       fee_rate=fee_rate, initial_cash=initial_cash)
    return {
        "mode": "backtest",
        "strategy": FOREST_MODEL_STRATEGY if model_kind == "forest" else MODEL_STRATEGY,
        "backtest_version": BACKTEST_VERSION,
        "fee_rate_each_side": fee_rate,
        "model": model_kind,
        "horizon_bars": horizon,
        "retrain_every_bars": retrain_every,
        "retrains": retrains,
        "labeled_rows": total,
        "excluded_flat_rows": excluded_flat,
        "train_initial_rows": initial - horizon,
        "test_bars": total - initial,
        **result,
        "bars": n,
        "signal_bars": len(want_long),
    }


def evaluate_parquet_backtest(parquet_store, symbol: str, interval: str,
                              *, strategy: str = "momentum") -> dict:
    """Load one verified Parquet series and simulate the rule over it."""
    columns = _load_parquet_columns(parquet_store, symbol, interval)
    report = backtest_columns(
        columns, strategy=strategy, step_ms=INTERVALS_MS[interval])
    return {
        "symbol": symbol,
        "interval": interval,
        **_parquet_fingerprints(parquet_store, symbol, interval),
        **report,
    }


def evaluate_parquet_backtest_model(parquet_store, symbol: str, interval: str,
                                    *, horizon: int = 5,
                                    model_kind: str = "logistic") -> dict:
    """Load one verified Parquet series and run the walk-forward model backtest."""
    columns = _load_parquet_columns(parquet_store, symbol, interval)
    report = backtest_model_columns(
        columns, horizon=horizon, step_ms=INTERVALS_MS[interval],
        model_kind=model_kind)
    return {
        "symbol": symbol,
        "interval": interval,
        **_parquet_fingerprints(parquet_store, symbol, interval),
        **report,
    }
