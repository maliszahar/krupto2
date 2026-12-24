"""Baseline direction rules measured honestly (Stage 08 step 1, ML-003).

Before any ML model is allowed near the data, the dumbest possible
rules get measured on the same causal features the later stages will
use, with a chronological split and an embargo: the last ``horizon``
training rows are dropped so no training label can see a close that a
test feature row already used (purging in its simplest form).

Strategies (all predict the sign of the forward ``horizon``-bar return
from features known at bar close, usable from ``received_at``):

- ``always_up`` — always UP (the naïve bar every model must beat);
- ``majority`` — the majority class of the training part, always;
- ``momentum`` — sign of ``ret_1``;
- ``mean_reversion`` — opposite of sign of ``ret_5``;
- ``rsi_rule`` — RSI>70 → DOWN, RSI<30 → UP, else momentum.

Metrics are reported on the held-out test part only: accuracy and
balanced accuracy (so an always-UP rule scores 50% balanced even on a
bullish test slice), plus the UP/DOWN confusion counts. Rows whose
forward return is exactly zero are excluded and counted — a flat
label must never silently inflate or deflate a score.
"""
from __future__ import annotations

import math

from .dataset import EXPECTED_COLUMNS
from .features import compute_features
from .history import INTERVALS_MS
from .parquet_store import ParquetError, ParquetStore

STRATEGIES = ("always_up", "majority", "momentum", "mean_reversion", "rsi_rule")
_MIN_LABELED = 60


class BaselineError(ValueError):
    """Baseline evaluation cannot run honestly on this series."""


def _sign(value: float) -> int:
    return 1 if value > 0 else -1 if value < 0 else 0


def _predict(strategy: str, features: dict, majority: int) -> int | None:
    if strategy == "always_up":
        return 1
    if strategy == "majority":
        return majority
    if strategy == "momentum":
        ret = features.get("ret_1")
        return None if ret is None else _sign(ret) or None
    if strategy == "mean_reversion":
        ret = features.get("ret_5")
        return None if ret is None else (-_sign(ret) or None)
    if strategy == "rsi_rule":
        rsi = features.get("rsi_14")
        if rsi is None:
            return None
        if rsi > 70:
            return -1
        if rsi < 30:
            return 1
        ret = features.get("ret_1")
        return None if ret is None else _sign(ret) or None
    raise BaselineError(f"Невідома бейзлайн-стратегія: {strategy!r}.")


def _metrics(pairs: list[tuple[int, int]]) -> dict:
    """(predicted, actual) pairs → accuracy/confusion. UP is positive."""
    tp = sum(1 for p, a in pairs if p == 1 and a == 1)
    tn = sum(1 for p, a in pairs if p == -1 and a == -1)
    fp = sum(1 for p, a in pairs if p == 1 and a == -1)
    fn = sum(1 for p, a in pairs if p == -1 and a == 1)
    scored = len(pairs)
    accuracy = (tp + tn) / scored * 100 if scored else 0.0
    recall_up = tp / (tp + fn) if (tp + fn) else None
    recall_down = tn / (tn + fp) if (tn + fp) else None
    balanced = None
    if recall_up is not None and recall_down is not None:
        balanced = (recall_up + recall_down) / 2 * 100
    return {
        "scored": scored,
        "correct": tp + tn,
        "accuracy_pct": round(accuracy, 2),
        "balanced_accuracy_pct": round(balanced, 2) if balanced is not None else None,
        "confusion": {"tp": tp, "tn": tn, "fp": fp, "fn": fn},
    }


def evaluate_columns(columns: dict, *, horizon: int = 5, test_fraction: float = 0.3,
                     step_ms: int | None = None) -> dict:
    """Evaluate every baseline strategy on one series' columns."""
    if not isinstance(horizon, int) or isinstance(horizon, bool) or not 1 <= horizon <= 60:
        raise BaselineError("Горизонт бейзлайну має бути цілим від 1 до 60 барів.")
    if not 0.05 < test_fraction < 0.9:
        raise BaselineError("Частка тестової частини має бути між 0.05 і 0.9.")
    closes_raw = columns.get("close") or []
    closes: list[float] = []
    for i, value in enumerate(closes_raw):
        try:
            close = float(value)
        except (TypeError, ValueError) as exc:
            raise BaselineError(f"Нечислове закриття у рядку {i}.") from exc
        if not math.isfinite(close) or close <= 0:
            raise BaselineError(f"Рядок {i}: закриття не скінченне або ≤ 0.")
        closes.append(close)
    n = len(closes)
    if n < _MIN_LABELED + horizon + 30:
        raise BaselineError(
            f"Замало свічок для чесної оцінки ({n}); треба щонайменше "
            f"{_MIN_LABELED + horizon + 30}."
        )

    feature_rows = compute_features(columns, step_ms=step_ms)
    labeled: list[tuple[int, dict, int]] = []  # (bar index, features, actual ±1)
    excluded_flat = 0
    for row in feature_rows:
        i = row["index"]
        if i + horizon >= n:
            continue
        forward = closes[i + horizon] / closes[i] - 1.0
        if forward == 0:
            excluded_flat += 1
            continue
        labeled.append((i, row["features"], _sign(forward)))
    if len(labeled) < _MIN_LABELED:
        raise BaselineError(f"Замало розмічених рядків ({len(labeled)}); треба ≥ {_MIN_LABELED}.")

    split = int(len(labeled) * (1 - test_fraction))
    train = labeled[:max(0, split - horizon)]  # embargo: purging в найпростішій формі
    test = labeled[split:]
    if not train or not test:
        raise BaselineError("Не вдалося сформувати навчальну/тестову частини без перетину в часі.")

    train_up = sum(1 for _i, _f, a in train if a == 1)
    majority = 1 if train_up * 2 >= len(train) else -1

    strategies: dict[str, dict] = {}
    for name in STRATEGIES:
        pairs = []
        for _i, feats, actual in test:
            predicted = _predict(name, feats, majority)
            if predicted is not None:
                pairs.append((predicted, actual))
        strategies[name] = _metrics(pairs)

    test_up = sum(1 for _i, _f, a in test if a == 1)
    return {
        "horizon_bars": horizon,
        "rows_total": n,
        "labeled_rows": len(labeled),
        "excluded_flat_rows": excluded_flat,
        "train_rows": len(train),
        "embargo_rows": split - len(train),
        "test_rows": len(test),
        "test_up_rows": test_up,
        "test_down_rows": len(test) - test_up,
        "train_majority": "UP" if majority == 1 else "DOWN",
        "strategies": strategies,
    }


def evaluate_parquet(parquet_store: ParquetStore, symbol: str, interval: str,
                     *, horizon: int = 5) -> dict:
    """Load one verified Parquet series and evaluate the baselines on it."""
    if interval not in INTERVALS_MS:
        raise BaselineError(f"Непідтримуваний інтервал: {interval!r}.")
    try:
        table = parquet_store.load(symbol, interval)
    except ParquetError:
        raise  # відсутній pyarrow (503 на API) або контрольна сума — чесно нагору
    columns = {name: table.column(name).to_pylist() for name in EXPECTED_COLUMNS}
    report = evaluate_columns(columns, horizon=horizon, step_ms=INTERVALS_MS[interval])
    return {
        "symbol": symbol,
        "interval": interval,
        **report,
    }
