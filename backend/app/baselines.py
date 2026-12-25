"""Baseline direction rules + walk-forward evaluation (Stage 08, ML-002/003).

Before any serious ML is allowed near the data, the dumbest possible
rules get measured on the same causal features the later stages will
use, with chronological validation and an embargo: the last
``horizon`` training rows before every test block are dropped so no
training label can see a close that a test feature row already used
(purging in its simplest form).

Two validation modes:

- ``split`` (default): one 70/30 chronological split;
- ``walk_forward`` (``folds >= 1``): expanding-window walk-forward --
  initial train 50%, then ``folds`` consecutive test blocks, the train
  part growing each time and re-purged by ``horizon`` before each
  block. Metrics are pooled over all test blocks and also reported
  per fold (majority and settings never peek at the block they score).

Strategies (predict the sign of the forward ``horizon``-bar return
from features known at bar close, usable from ``received_at``):

- ``always_up`` — always UP (the naïve bar every model must beat);
- ``majority`` — the majority class of the training part, always;
- ``momentum`` — sign of ``ret_1``;
- ``mean_reversion`` — opposite of sign of ``ret_5``;
- ``rsi_rule`` — RSI>70 → DOWN, RSI<30 → UP, else momentum;
- ``logistic`` — the tiny deterministic logistic regression of
  :mod:`backend.app.logreg`, trained per fold on standardised
  features (training statistics only); also reports a Brier score so
  its probabilities, not just its hard calls, are measured.

Metrics are reported on held-out data only: accuracy and balanced
accuracy (so an always-UP rule scores 50% balanced even on a bullish
slice), plus UP/DOWN confusion counts. Rows whose forward return is
exactly zero are excluded and counted — a flat label must never
silently inflate or deflate a score.
"""
from __future__ import annotations

import math

from .dataset import EXPECTED_COLUMNS
from .features import FeatureError, compute_features
from .history import INTERVALS_MS
from .logreg import predict as _logreg_predict
from .logreg import predict_proba as _logreg_proba
from .logreg import train_logistic
from .forest import train_forest
from .forest import predict as _forest_predict
from .forest import predict_proba as _forest_proba
from .parquet_store import ParquetError, ParquetStore, pylist_columns

STRATEGIES = ("always_up", "majority", "momentum", "mean_reversion", "rsi_rule", "logistic", "forest")
_MIN_LABELED = 60
_MIN_FOLD_TEST = 10
_MAX_FOLDS = 12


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


def _fold_pairs(train: list, test: list, majority: int):
    """Score every strategy on one held-out block + per-model probability terms.

    Returns (pairs, prob_data) where prob_data maps each probabilistic
    strategy ("logistic", "forest") to (brier_terms, prob_pairs) for
    Brier + calibration accounting.
    """
    pairs: dict[str, list] = {name: [] for name in STRATEGIES}
    model = train_logistic([(feats, actual) for _i, feats, actual in train])
    forest = train_forest([(feats, actual) for _i, feats, actual in train])
    prob_data: dict[str, tuple[list, list]] = {
        "logistic": ([], []), "forest": ([], []),
    }
    for _i, feats, actual in test:
        for name in STRATEGIES:
            if name == "logistic":
                predicted = _logreg_predict(model, feats)
            elif name == "forest":
                predicted = _forest_predict(forest, feats)
            else:
                predicted = _predict(name, feats, majority)
            if predicted is not None:
                pairs[name].append((predicted, actual))
        for name, prob_fn, mdl in (
            ("logistic", _logreg_proba, model),
            ("forest", _forest_proba, forest),
        ):
            prob = prob_fn(mdl, feats)
            if prob is not None:
                prob_data[name][0].append((prob - (1.0 if actual == 1 else 0.0)) ** 2)
                prob_data[name][1].append((prob, actual))
    return pairs, prob_data


def _calibration(prob_pairs: list, bins: int = 10) -> dict | None:
    """Reliability table for logistic probabilities (Stage 08, ML-001).

    Ten equal-width probability bins over out-of-sample predictions:
    per bin the count, mean predicted probability and empirical UP
    rate, plus the expected calibration error (ECE) — the count-weighted
    mean gap between the two. ECE near 0 means "when the model says
    70%, it really happens ~70% of the time"; it says nothing about
    accuracy itself, which is why both are always reported together.
    """
    if not prob_pairs:
        return None
    buckets: list[list] = [[] for _ in range(bins)]
    for prob, actual in prob_pairs:
        index = min(bins - 1, max(0, int(prob * bins)))
        buckets[index].append((prob, actual))
    rows: list[dict] = []
    ece = 0.0
    total = len(prob_pairs)
    for index, bucket in enumerate(buckets):
        if not bucket:
            continue
        mean_prob = sum(prob for prob, _a in bucket) / len(bucket)
        rate = sum(actual for _p, actual in bucket) / len(bucket)
        ece += (len(bucket) / total) * abs(mean_prob - rate)
        rows.append({
            "bin_low": round(index / bins, 2),
            "bin_high": round((index + 1) / bins, 2),
            "count": len(bucket),
            "mean_prob": round(mean_prob, 4),
            "empirical_rate": round(rate, 4),
        })
    return {
        "bins_count": len(rows),
        "expected_calibration_error": round(ece, 4),
        "bins": rows,
    }


def _with_probability_metrics(metrics: dict, brier_terms: list[float], prob_pairs: list) -> dict:
    metrics = dict(metrics)
    metrics["brier_score"] = (
        round(sum(brier_terms) / len(brier_terms), 4) if brier_terms else None
    )
    metrics["calibration"] = _calibration(prob_pairs)
    return metrics


def _build_labeled(columns: dict, horizon: int, step_ms: int | None):
    closes: list[float] = []
    for i, value in enumerate(columns.get("close") or []):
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
    try:
        feature_rows = compute_features(columns, step_ms=step_ms)
    except (FeatureError, KeyError, TypeError, ValueError) as exc:
        raise BaselineError(f"Не вдалося обчислити ознаки для цієї серії: {exc}") from exc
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
    return labeled, excluded_flat, n


def _majority(rows: list) -> int:
    up = sum(1 for _i, _f, a in rows if a == 1)
    return 1 if up * 2 >= len(rows) else -1


def evaluate_columns(columns: dict, *, horizon: int = 5, test_fraction: float = 0.3,
                     step_ms: int | None = None, folds: int = 0) -> dict:
    """Evaluate every strategy on one series' columns.

    ``folds=0`` → single chronological split; ``folds>=1`` → expanding
    walk-forward with that many test blocks (initial train 50%).

    """
    if not isinstance(horizon, int) or isinstance(horizon, bool) or not 1 <= horizon <= 60:
        raise BaselineError("Горизонт бейзлайну має бути цілим від 1 до 60 барів.")
    if not isinstance(folds, int) or isinstance(folds, bool) or not 0 <= folds <= _MAX_FOLDS:
        raise BaselineError(f"Кількість фолдів має бути цілим від 0 до {_MAX_FOLDS}.")
    if folds == 0 and not 0.05 < test_fraction < 0.9:
        raise BaselineError("Частка тестової частини має бути між 0.05 і 0.9.")

    labeled, excluded_flat, n = _build_labeled(columns, horizon, step_ms)

    if folds == 0:
        split = int(len(labeled) * (1 - test_fraction))
        train = labeled[:max(0, split - horizon)]  # embargo: purging в найпростішій формі
        test = labeled[split:]
        if not train or not test:
            raise BaselineError("Не вдалося сформувати навчальну/тестову частини без перетину в часі.")
        majority = _majority(train)
        pairs, prob_data = _fold_pairs(train, test, majority)
        strategies = {}
        for name in STRATEGIES:
            metrics = _metrics(pairs[name])
            strategies[name] = (
                _with_probability_metrics(metrics, *prob_data[name])
                if name in prob_data else metrics
            )
        test_up = sum(1 for _i, _f, a in test if a == 1)
        return {
            "mode": "split",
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

    # Walk-forward: expanding train, consecutive folds, purge before each.
    total = len(labeled)
    initial = int(total * 0.5)
    if initial - horizon < _MIN_LABELED:
        raise BaselineError(
            f"Замало розмічених рядків для walk-forward ({total}); "
            f"початкове тренування після ембарго має бути ≥ {_MIN_LABELED}."
        )
    remaining = total - initial
    if remaining < folds * _MIN_FOLD_TEST:
        raise BaselineError(
            f"Замало рядків на тестовий фолд ({remaining} на {folds} фолдів); "
            f"треба щонайменше {_MIN_FOLD_TEST} на фолд."
        )
    base_size, extra = divmod(remaining, folds)

    pooled: dict[str, list] = {name: [] for name in STRATEGIES}
    pooled_prob_data: dict[str, tuple[list, list]] = {
        "logistic": ([], []), "forest": ([], []),
    }
    fold_reports: list[dict] = []
    cursor = initial
    pooled_test_up = 0
    last_train_rows = 0
    for fold_index in range(folds):
        size = base_size + (1 if fold_index < extra else 0)
        test = labeled[cursor:cursor + size]
        train = labeled[:cursor - horizon]
        majority = _majority(train)
        pairs, prob_data = _fold_pairs(train, test, majority)
        for name in STRATEGIES:
            pooled[name].extend(pairs[name])
        for name in prob_data:
            pooled_prob_data[name][0].extend(prob_data[name][0])
            pooled_prob_data[name][1].extend(prob_data[name][1])
        fold_strategies = {}
        for name in STRATEGIES:
            metrics = _metrics(pairs[name])
            if name in prob_data:
                metrics = _with_probability_metrics(metrics, *prob_data[name])
            fold_strategies[name] = {
                "accuracy_pct": metrics["accuracy_pct"],
                "balanced_accuracy_pct": metrics["balanced_accuracy_pct"],
                "scored": metrics["scored"],
                **({"expected_calibration_error":
                    metrics["calibration"]["expected_calibration_error"]
                    if metrics.get("calibration") else None}
                   if name in prob_data else {}),
            }
        test_up = sum(1 for _i, _f, a in test if a == 1)
        pooled_test_up += test_up
        last_train_rows = len(train)
        fold_reports.append({
            "fold": fold_index + 1,
            "train_rows": len(train),
            "embargo_rows": horizon,
            "test_rows": len(test),
            "test_up_rows": test_up,
            "test_down_rows": len(test) - test_up,
            "train_majority": "UP" if majority == 1 else "DOWN",
            "strategies": fold_strategies,
        })
        cursor += size

    strategies = {}
    for name in STRATEGIES:
        metrics = _metrics(pooled[name])
        strategies[name] = (
            _with_probability_metrics(metrics, *pooled_prob_data[name])
            if name in pooled_prob_data else metrics
        )
    pooled_test_rows = remaining
    return {
        "mode": "walk_forward",
        "horizon_bars": horizon,
        "folds_count": folds,
        "rows_total": n,
        "labeled_rows": total,
        "excluded_flat_rows": excluded_flat,
        "train_rows": last_train_rows,
        "embargo_rows": horizon,
        "test_rows": pooled_test_rows,
        "test_up_rows": pooled_test_up,
        "test_down_rows": pooled_test_rows - pooled_test_up,
        "train_majority": fold_reports[-1]["train_majority"] if fold_reports else "UP",
        "strategies": strategies,
        "folds": fold_reports,
    }


def evaluate_parquet(parquet_store: ParquetStore, symbol: str, interval: str,
                     *, horizon: int = 5, folds: int = 0) -> dict:
    """Load one verified Parquet series and evaluate the strategies on it."""
    if interval not in INTERVALS_MS:
        raise BaselineError(f"Непідтримуваний інтервал: {interval!r}.")
    try:
        table = parquet_store.load(symbol, interval)
    except ParquetError:
        raise  # відсутній pyarrow (503 на API) або контрольна сума — чесно нагору
    try:
        all_columns = pylist_columns(table)
        columns = {name: all_columns[name] for name in EXPECTED_COLUMNS}
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise BaselineError(
            f"Parquet {symbol} {interval} не має очікуваної схеми колонок: {exc}"
        ) from exc
    report = evaluate_columns(
        columns, horizon=horizon, step_ms=INTERVALS_MS[interval], folds=folds)
    return {
        "symbol": symbol,
        "interval": interval,
        **report,
    }
