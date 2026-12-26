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
# RA-20 (0.2.51): симуляція рахує у float64 (Parquet-ціни — float64), тоді
# як paper-гаманець веде Decimal-еталони. Всередині застосунку rerun
# детермінований, але довгі симуляції можуть розходитися з Decimal-
# еталонами на одиниці центів — межу називаємо чесно в кожному звіті.
PRECISION_NOTE = (
    "float64-арифметика (ціни Parquet — float64): відносна похибка ~1e-9 на бар; "
    "довгі симуляції можуть розходитися з Decimal-еталонами paper-гаманця на одиниці "
    "центів. Звірка з wallet-Decimal не виконується.")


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
    """All-in long/flat simulation; signals execute at the next bar's open.

    Optional SL/TP barriers (BACKTEST-003, 0.1.111) are checked against
    each open position's entry price using the bar's own high/low —
    never a future bar. A bar touching BOTH barriers is ambiguous: it
    resolves conservatively at the stop (counted in ``ambiguous_exits``),
    because intrabar order is unknowable from OHLC alone. Gaps through
    a barrier fill at the bar's open (worse than the barrier price).
    """
    cash = initial_cash
    qty = 0.0
    entry_cost = 0.0  # gross + entry fee, everything paid to open
    entry_price = 0.0
    fees_paid = 0.0
    trades = wins = losses = 0
    barrier_exits = 0
    ambiguous_exits = 0
    peak_equity = initial_cash
    max_drawdown = 0.0
    exposed_bars = 0
    pending: bool | None = None

    def sell_all(price: float) -> None:
        nonlocal cash, qty, entry_cost, entry_price, fees_paid, trades, wins, losses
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
        entry_price = 0.0

    for i in range(start_index, len(closes)):
        if pending is True and qty == 0.0:
            price = opens[i]
            gross = cash / (1.0 + fee_rate)
            fee = gross * fee_rate
            qty = gross / price
            entry_cost = gross + fee
            entry_price = price
            fees_paid += fee
            cash = 0.0
        elif pending is False and qty > 0.0:
            sell_all(opens[i])
        pending = None
        if qty > 0.0 and entry_price > 0.0 \
                and (stop_loss_pct is not None or take_profit_pct is not None):
            high = highs[i] if highs is not None else closes[i]
            low = lows[i] if lows is not None else closes[i]
            sl_price = entry_price * (1.0 - stop_loss_pct / 100.0) \
                if stop_loss_pct is not None else None
            tp_price = entry_price * (1.0 + take_profit_pct / 100.0) \
                if take_profit_pct is not None else None
            hit_sl = sl_price is not None and low <= sl_price
            hit_tp = tp_price is not None and high >= tp_price
            if hit_sl and hit_tp:
                # Неоднозначна свічка: порядок усередині невідомий — стоп першим.
                ambiguous_exits += 1
                barrier_exits += 1
                sell_all(opens[i] if opens[i] < sl_price else sl_price)
            elif hit_sl:
                barrier_exits += 1
                sell_all(opens[i] if opens[i] < sl_price else sl_price)
            elif hit_tp:
                barrier_exits += 1
                sell_all(opens[i] if opens[i] > tp_price else tp_price)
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
        "barrier_exits": barrier_exits,
        "ambiguous_exits": ambiguous_exits,
        "liquidated_at_end": liquidated_at_end,
    }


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
        "arithmetic": "float64",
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
                       fee_rate=fee_rate, initial_cash=initial_cash,
                       highs=highs, lows=lows,
                       stop_loss_pct=stop_loss_pct, take_profit_pct=take_profit_pct)
    return {
        "mode": "backtest",
        "strategy": FOREST_MODEL_STRATEGY if model_kind == "forest" else MODEL_STRATEGY,
        "backtest_version": BACKTEST_VERSION,
        "arithmetic": "float64",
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
