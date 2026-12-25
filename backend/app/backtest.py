"""BACKTEST-001 core: rule simulation over historical bars, with fees.

One honest question this answers: *after commissions, does the simplest
rule beat doing nothing fancy (buy & hold) on this exact series?*
The simulation is causal: the signal at a bar's close (DATA-005
feature ``ret_5``) executes at the **next bar's open**, never at the
signal bar's own prices. Fees use the same taker rate as the paper
wallet (0.1% per side, spec section 17 conditional parameters) — a
backtest with free trades would lie about the only thing that matters.

Core scope (0.1.89): a single all-in long/flat rule (``momentum``:
long while ``ret_5 > 0``; ``mean_reversion``: long while ``ret_5 < 0``),
no leverage, no partial fills, liquidation at the final close. This is
a measurement tool over past bars, not a trading signal and not a
promise about any future bar.
"""
from __future__ import annotations

import math

from .baselines import _load_parquet_columns, _parquet_fingerprints
from .features import FeatureError, compute_features
from .history import INTERVALS_MS

BACKTEST_VERSION = "backtest-v1"
DEFAULT_FEE_RATE = 0.001  # 0.1% за бік — ті самі параметри, що в paper-гаманці
DEFAULT_INITIAL_CASH = 10_000.0
MIN_SIGNAL_BARS = 60
STRATEGIES = ("momentum", "mean_reversion")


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


def backtest_columns(columns: dict, *, strategy: str = "momentum",
                     fee_rate: float = DEFAULT_FEE_RATE,
                     initial_cash: float = DEFAULT_INITIAL_CASH,
                     step_ms: int | None = None) -> dict:
    """Simulate one long/flat rule over a series' columns, fees included."""
    if strategy not in STRATEGIES:
        raise BacktestError(
            f"Невідома стратегія бектесту: {strategy!r}. Доступні: {', '.join(STRATEGIES)}.")
    if isinstance(fee_rate, bool) or not 0.0 <= float(fee_rate) < 0.1:
        raise BacktestError("Комісія бектесту має бути від 0 до 10% за бік.")
    if isinstance(initial_cash, bool) or float(initial_cash) <= 0:
        raise BacktestError("Стартовий капітал бектесту має бути додатним.")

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
        ret5 = row["features"].get("ret_5")
        if ret5 is None:
            continue
        want_long[row["index"]] = ret5 > 0 if strategy == "momentum" else ret5 < 0
    if len(want_long) < MIN_SIGNAL_BARS:
        raise BacktestError(
            f"Замало свічок із сигналом (ret_5): {len(want_long)}; треба ≥ {MIN_SIGNAL_BARS}.")

    fee_rate = float(fee_rate)
    initial_cash = float(initial_cash)
    cash = initial_cash
    qty = 0.0
    entry_cost = 0.0  # gross + entry fee, everything paid to open
    fees_paid = 0.0
    trades = wins = losses = 0
    peak_equity = initial_cash
    max_drawdown = 0.0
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

    for i in range(n):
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
        if equity > peak_equity:
            peak_equity = equity
        if peak_equity > 0:
            drawdown = (peak_equity - equity) / peak_equity
            if drawdown > max_drawdown:
                max_drawdown = drawdown

    liquidated_at_end = qty > 0.0
    if liquidated_at_end:
        sell_all(closes[-1])

    first_signal_bar = min(want_long)
    bh_gross = initial_cash / (1.0 + fee_rate)
    bh_qty = bh_gross / opens[first_signal_bar]
    bh_final = bh_qty * closes[-1] * (1.0 - fee_rate)

    return {
        "mode": "backtest",
        "strategy": strategy,
        "backtest_version": BACKTEST_VERSION,
        "fee_rate_each_side": fee_rate,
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
        "bars": n,
        "signal_bars": len(want_long),
        "liquidated_at_end": liquidated_at_end,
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
