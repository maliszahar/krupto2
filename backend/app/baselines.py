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
  its probabilities, not just its hard calls, are measured;
- ``boosting`` — gradient-boosted shallow trees on the logistic loss
  (:mod:`backend.app.boosting`, the stronger ML-001 model family),
  same pooled Brier/calibration accounting.

Metrics are reported on held-out data only: accuracy and balanced
accuracy (so an always-UP rule scores 50% balanced even on a bullish
slice), plus UP/DOWN confusion counts. Rows whose forward return is
exactly zero are excluded and counted — a flat label must never
silently inflate or deflate a score.

Every report also carries a pooled ``regime_breakdown`` (0.1.73): the
same held-out predictions split by causal regimes known at decision
time — trend from the sign of ``ema_gap_12_26`` and volatility from
``atr_pct_14`` (<0.001 low, >=0.001 high). Rows missing the regime
feature are counted, never guessed into a regime.

``evaluate_columns_horizons`` (0.1.74) runs the same evaluation over
several forward horizons (1/5/15/30 bars by default) and summarises
the key strategies per horizon, so a model is compared across
forecast distances instead of at one arbitrary horizon.
"""
from __future__ import annotations

import bisect
import math
from datetime import datetime

from .calibration import calibration_correction
from .dataset import EXPECTED_COLUMNS, validate_columns
from .features import FEATURE_NAMES, FeatureError, compute_features
from .history import INTERVALS_MS
from .logreg import predict as _logreg_predict
from .logreg import predict_proba as _logreg_proba
from .logreg import _usable as _usable_features
from .logreg import train_logistic
from .forest import MODEL_VERSION as FOREST_MODEL_VERSION
from .forest import train_forest
from .forest import predict as _forest_predict
from .forest import predict_proba as _forest_proba
from .boosting import MODEL_VERSION as BOOSTING_MODEL_VERSION
from .boosting import predict as _boosting_predict
from .boosting import predict_proba as _boosting_proba
from .boosting import train_boosting
from .agent7 import (
    BOOK_AGENT_MODEL_VERSION, book_feature_maps, expert_signal_maps,
    predict_book_agent_proba, train_book_agent,
)
from .knn import MODEL_VERSION as KNN_MODEL_VERSION
from .knn import predict_proba as _knn_proba
from .knn import train_knn
from .ridge import MODEL_VERSION as REGRESSION_MODEL_VERSION
from .ridge import predict_return_pct, train_ridge
from .prediction_log import MODEL_VERSION as LOGISTIC_MODEL_VERSION, prediction_dedup_key
from .stats_math import adjusted_ci95_pct
from .labels import (
    DEFAULT_SL_MULT,
    DEFAULT_TP_MULT,
    DEFAULT_VERTICAL_BARS,
    LabelError,
    label_columns,
    summarize_triple_barrier,
)
from .parquet_store import ParquetError, ParquetStore, pylist_columns

STRATEGIES = ("always_up", "majority", "momentum", "mean_reversion", "rsi_rule", "logistic", "forest", "boosting", "book_agent")
HORIZON_COMPARISON_HORIZONS = (1, 5, 15, 30)
HORIZON_COMPARISON_STRATEGIES = ("always_up", "momentum", "logistic", "forest", "boosting", "book_agent")
_MIN_LABELED = 60
_MIN_FOLD_TEST = 10
_MAX_FOLDS = 12
_TREND_REGIMES = ("up", "down", "range")
_VOLATILITY_REGIMES = ("low", "high")
_VOLATILITY_THRESHOLD = 0.001
_REGIME_DEFINITIONS = {
    "trend": "знак ema_gap_12_26 у момент рішення: >0 — угору, <0 — униз, 0 — діапазон",
    "volatility": "atr_pct_14 у момент рішення: <0.001 — низька, >=0.001 — висока",
}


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


def _finite_feature(features: dict, name: str) -> float | None:
    value = features.get(name)
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _trend_regime(features: dict) -> str | None:
    """Causal trend regime from the EMA-gap feature known at bar close."""
    value = _finite_feature(features, "ema_gap_12_26")
    if value is None:
        return None
    if value > 0:
        return "up"
    if value < 0:
        return "down"
    return "range"


def _volatility_regime(features: dict) -> str | None:
    """Causal volatility regime from ATR% known at bar close."""
    value = _finite_feature(features, "atr_pct_14")
    if value is None:
        return None
    return "high" if value >= _VOLATILITY_THRESHOLD else "low"


def _empty_regime_pairs() -> dict:
    return {
        "trend": {regime: {name: [] for name in STRATEGIES} for regime in _TREND_REGIMES},
        "volatility": {
            regime: {name: [] for name in STRATEGIES} for regime in _VOLATILITY_REGIMES
        },
    }


def _regime_report(regime_pairs: dict, missing: dict) -> dict:
    report = {
        "definitions": dict(_REGIME_DEFINITIONS),
        "excluded_missing_trend_rows": missing.get("trend", 0),
        "excluded_missing_volatility_rows": missing.get("volatility", 0),
    }
    for dimension in ("trend", "volatility"):
        report[dimension] = {
            regime: {name: _metrics(pairs) for name, pairs in strategies.items()}
            for regime, strategies in regime_pairs[dimension].items()
        }
    return report


def _fold_pairs(train: list, test: list, majority: int, agent7_ctx=None):
    """Score every strategy on one held-out block + per-model probability terms.

    Returns (pairs, prob_data, regime_pairs, missing_regimes): prob_data
    maps each probabilistic strategy ("logistic", "forest") to
    (brier_terms, prob_pairs) for Brier + calibration accounting;
    regime_pairs holds the same (predicted, actual) pairs split by the
    causal trend/volatility regime of each test row.
    """
    pairs: dict[str, list] = {name: [] for name in STRATEGIES}
    regime_pairs = _empty_regime_pairs()
    missing_regimes = {"trend": 0, "volatility": 0}
    model = train_logistic([(feats, actual) for _i, feats, actual in train])
    forest = train_forest([(feats, actual) for _i, feats, actual in train])
    boosting = train_boosting([(feats, actual) for _i, feats, actual in train])
    # AI7 (0.2.65): книжкові ознаки + голос лідера гонки з тренування.
    book_agent = None
    book_agent_leader = None
    book_maps_param: dict = {}
    experts_param: dict = {}
    if agent7_ctx is not None:
        book_maps_param, experts_param = agent7_ctx
        book_agent, book_agent_leader = train_book_agent(train, book_maps_param, experts_param)
    prob_data: dict[str, tuple[list, list]] = {
        "logistic": ([], []), "forest": ([], []), "boosting": ([], []), "book_agent": ([], []),
    }
    for _i, feats, actual in test:
        trend = _trend_regime(feats)
        volatility = _volatility_regime(feats)
        if trend is None:
            missing_regimes["trend"] += 1
        if volatility is None:
            missing_regimes["volatility"] += 1
        for name in STRATEGIES:
            if name == "logistic":
                predicted = _logreg_predict(model, feats)
            elif name == "forest":
                predicted = _forest_predict(forest, feats)
            elif name == "boosting":
                predicted = _boosting_predict(boosting, feats)
            elif name == "book_agent":
                if book_agent is None:
                    predicted = None
                else:
                    prob = predict_book_agent_proba(
                        book_agent, feats, _i, book_maps_param, experts_param, book_agent_leader)
                    predicted = None if prob is None else (1 if prob >= 0.5 else -1)
            else:
                predicted = _predict(name, feats, majority)
            if predicted is not None:
                pair = (predicted, actual)
                pairs[name].append(pair)
                if trend is not None:
                    regime_pairs["trend"][trend][name].append(pair)
                if volatility is not None:
                    regime_pairs["volatility"][volatility][name].append(pair)
        for name, prob_fn, mdl in (
            ("logistic", _logreg_proba, model),
            ("forest", _forest_proba, forest),
            ("boosting", _boosting_proba, boosting),
        ):
            prob = prob_fn(mdl, feats)
            if prob is not None:
                prob_data[name][0].append((prob - (1.0 if actual == 1 else 0.0)) ** 2)
                prob_data[name][1].append((prob, actual))
        if book_agent is not None:
            prob = predict_book_agent_proba(
                book_agent, feats, _i, book_maps_param, experts_param, book_agent_leader)
            if prob is not None:
                prob_data["book_agent"][0].append((prob - (1.0 if actual == 1 else 0.0)) ** 2)
                prob_data["book_agent"][1].append((prob, actual))
    return pairs, prob_data, regime_pairs, missing_regimes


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


# AI5 (0.2.36): спільна модель 1m+5m — ті самі 11 ознак хвилинок плюс ті
# самі 11 ознак останньої ЗАКРИТОЇ 5m свічки (без підглядання в майбутнє).
# Один запис на бар несе і шанс угору (логістика), і очікуваний рух у %
# (ridge): арена показує AI5 одним рядком із точністю, Brier і MAE.
MULTI_STRATEGY = "multi_1m5m"
MULTI_MODEL_VERSION = "multi-1m5m-stdlib-v1"
MULTI_FEATURE_NAMES = FEATURE_NAMES + tuple(f"m5_{name}" for name in FEATURE_NAMES)
_MULTI_MIN_TRAIN_ROWS = 40


def _regression_summary(pairs: list[tuple[float, float]], correct: int) -> dict:
    """AI4 distance accounting over (predicted %, actual %) pairs (0.2.34)."""
    if not pairs:
        return {"scored": 0, "correct": 0, "accuracy_pct": None,
                "mae_return_pct": None, "bias_pct": None, "correlation": None}
    scored = len(pairs)
    mae = sum(abs(p - a) for p, a in pairs) / scored
    bias = sum(p - a for p, a in pairs) / scored
    mean_p = sum(p for p, _a in pairs) / scored
    mean_a = sum(a for _p, a in pairs) / scored
    numerator = sum((p - mean_p) * (a - mean_a) for p, a in pairs)
    denominator = math.sqrt(
        sum((p - mean_p) ** 2 for p, _a in pairs)
        * sum((a - mean_a) ** 2 for _p, a in pairs))
    correlation = round(numerator / denominator, 4) if denominator > 0 else None
    return {
        "scored": scored,
        "correct": correct,
        "accuracy_pct": round(100.0 * correct / scored, 2),
        "mae_return_pct": round(mae, 4),
        "bias_pct": round(bias, 4),
        "correlation": correlation,
    }


def _with_probability_metrics(metrics: dict, brier_terms: list[float], prob_pairs: list) -> dict:
    metrics = dict(metrics)
    metrics["brier_score"] = (
        round(sum(brier_terms) / len(brier_terms), 4) if brier_terms else None
    )
    metrics["calibration"] = _calibration(prob_pairs)
    return metrics


def _bad_step_flags(columns: dict, n: int, step_ms: int | None) -> list[bool]:
    """0.2.48 (RA-02): bad_step[j] — крок сітки перед баром j не дорівнює step_ms.

    Той самий патерн, що bad_step у labels.py (triple-barrier): там ним
    виключають lookahead через прогалину, тут — напрямні мітки. Без
    step_ms або без коректних open_time_ms прогалину довести не можна:
    усі False (ознаки за compute_features при сітці сегментуються чесно
    і без цього фільтра).
    """
    flags = [False] * n
    if step_ms is None:
        return flags
    opens = columns.get("open_time_ms") or []
    if len(opens) != n:
        return flags
    try:
        times = [int(value) for value in opens]
    except (TypeError, ValueError):
        return flags
    for j in range(1, n):
        flags[j] = times[j] - times[j - 1] != step_ms
    return flags


def _span_has_gap(bad_step: list[bool], index: int, horizon: int) -> bool:
    """Чи містить вікно [index, index+horizon] не-step крок сітки (RA-02)."""
    return any(bad_step[index + 1: index + horizon + 1])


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
    bad_step = _bad_step_flags(columns, n, step_ms)
    labeled: list[tuple[int, dict, int]] = []  # (bar index, features, actual ±1)
    excluded_flat = 0
    excluded_gap_rows = 0
    for row in feature_rows:
        i = row["index"]
        if i + horizon >= n:
            continue
        # 0.2.48 (RA-02): горизонт через прогалину сітки — не мітка, а
        # підмінене вікно; виключаємо й рахуємо окремо (як triple-barrier).
        if _span_has_gap(bad_step, i, horizon):
            excluded_gap_rows += 1
            continue
        forward = closes[i + horizon] / closes[i] - 1.0
        if forward == 0:
            excluded_flat += 1
            continue
        labeled.append((i, row["features"], _sign(forward)))
    if len(labeled) < _MIN_LABELED:
        raise BaselineError(f"Замало розмічених рядків ({len(labeled)}); треба ≥ {_MIN_LABELED}.")
    return labeled, excluded_flat, excluded_gap_rows, n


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

    labeled, excluded_flat, excluded_gap_rows, n = _build_labeled(columns, horizon, step_ms)
    # AI7 (0.2.65): причинні книжкові ознаки й експерти гонки за серією.
    agent7_ctx = (book_feature_maps(columns), expert_signal_maps(columns, labeled))

    if folds == 0:
        split = int(len(labeled) * (1 - test_fraction))
        train = labeled[:max(0, split - horizon)]  # embargo: purging в найпростішій формі
        test = labeled[split:]
        if not train or not test:
            raise BaselineError("Не вдалося сформувати навчальну/тестову частини без перетину в часі.")
        majority = _majority(train)
        pairs, prob_data, regime_pairs, missing_regimes = _fold_pairs(train, test, majority, agent7_ctx)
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
            "excluded_gap_rows": excluded_gap_rows,
            "train_rows": len(train),
            "embargo_rows": split - len(train),
            "test_rows": len(test),
            "test_up_rows": test_up,
            "test_down_rows": len(test) - test_up,
            "train_majority": "UP" if majority == 1 else "DOWN",
            "strategies": _add_advantage_verdicts(strategies),
            "regime_breakdown": _regime_report(regime_pairs, missing_regimes),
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
    pooled_regime_pairs = _empty_regime_pairs()
    pooled_missing_regimes = {"trend": 0, "volatility": 0}
    pooled_prob_data: dict[str, tuple[list, list]] = {
        "logistic": ([], []), "forest": ([], []), "boosting": ([], []), "book_agent": ([], []),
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
        pairs, prob_data, regime_pairs, missing_regimes = _fold_pairs(train, test, majority, agent7_ctx)
        for name in STRATEGIES:
            pooled[name].extend(pairs[name])
        for dimension in ("trend", "volatility"):
            pooled_missing_regimes[dimension] += missing_regimes[dimension]
            for regime in pooled_regime_pairs[dimension]:
                for name in STRATEGIES:
                    pooled_regime_pairs[dimension][regime][name].extend(
                        regime_pairs[dimension][regime][name])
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
    # CAL-001 completion (0.2.11): honest split-half Platt correction over
    # the pooled out-of-sample probabilities of each probabilistic model.
    for name in pooled_prob_data:
        correction = calibration_correction(pooled_prob_data[name][1])
        if correction is not None:
            strategies[name]["calibration_correction"] = correction
    pooled_test_rows = remaining
    return {
        "mode": "walk_forward",
        "horizon_bars": horizon,
        "folds_count": folds,
        "rows_total": n,
        "labeled_rows": total,
        "excluded_flat_rows": excluded_flat,
        "excluded_gap_rows": excluded_gap_rows,
        "train_rows": last_train_rows,
        "embargo_rows": horizon,
        "test_rows": pooled_test_rows,
        "test_up_rows": pooled_test_up,
        "test_down_rows": pooled_test_rows - pooled_test_up,
        "train_majority": fold_reports[-1]["train_majority"] if fold_reports else "UP",
        "strategies": _add_advantage_verdicts(strategies),
        "regime_breakdown": _regime_report(pooled_regime_pairs, pooled_missing_regimes),
        "folds": fold_reports,
    }


def _add_advantage_verdicts(strategies: dict) -> dict:
    """ML-004 (0.1.96): чи бʼє кожна ймовірнісна модель наївні правила?

    ``ADVANTAGE_CONFIRMED`` лише коли accuracy моделі СТРОГО вища за
    accuracy «завжди більшість класу» на тих самих held-out рядках,
    Brier < 0.25 (кращі ймовірності, ніж сліпа монета 0.5) І перевага
    статистично значуща (RA-04, 0.2.49): Bonferroni-adjusted 95% ДІ
    Вілсона точності моделі цілком вище за тестову точність majority,
    із сімейством = число протестованих імовірнісних моделей. Без
    цього +0.01 п.п. на 30 рядках називалося б «підтверджено».
    Інакше — чесне ``ADVANTAGE_NOT_CONFIRMED``: цифри можуть бути
    непогані, але перевагу на цих даних не доведено. Разом із вердиктом
    публікуються ``advantage_significant``, ``accuracy_ci95_adjusted``
    і завжди присутні ``scored``/``correct`` метрик моделі — обсяг
    вибірки видно поряд із твердженням. Без підглядання: majority тут —
    train-більшість, порахована на тестових рядках як бейзлайн.
    """
    majority = strategies.get("majority") or {}
    majority_accuracy = majority.get("accuracy_pct")

    def _scored_of(name: str) -> int:
        entry = strategies.get(name)
        value = entry.get("scored") if isinstance(entry, dict) else None
        return (value if isinstance(value, int) and not isinstance(value, bool)
                and value > 0 else 0)

    family_size = max(
        1, sum(1 for name in ("logistic", "forest") if _scored_of(name) > 0))
    for name in ("logistic", "forest"):
        metrics = strategies.get(name)
        if not isinstance(metrics, dict):
            continue
        accuracy = metrics.get("accuracy_pct")
        brier = metrics.get("brier_score")
        margin = (round(accuracy - majority_accuracy, 2)
                  if accuracy is not None and majority_accuracy is not None else None)
        correct = metrics.get("correct")
        scored = metrics.get("scored")
        adjusted_ci = None
        if (isinstance(correct, int) and not isinstance(correct, bool)
                and isinstance(scored, int) and not isinstance(scored, bool)
                and scored > 0):
            adjusted_ci = adjusted_ci95_pct(correct, scored, family_size)
        significant = bool(adjusted_ci is not None
                           and majority_accuracy is not None
                           and adjusted_ci[0] > majority_accuracy)
        confirmed = bool(margin is not None and margin > 0
                         and brier is not None and brier < 0.25 and significant)
        metrics["advantage_verdict"] = (
            "ADVANTAGE_CONFIRMED" if confirmed else "ADVANTAGE_NOT_CONFIRMED")
        metrics["advantage_margin_pct"] = margin
        metrics["advantage_significant"] = significant
        metrics["accuracy_ci95_adjusted"] = adjusted_ci
    return strategies


def _strategy_summary(metrics: dict) -> dict:
    summary = {
        "scored": metrics["scored"],
        "correct": metrics["correct"],
        "accuracy_pct": metrics["accuracy_pct"],
        "balanced_accuracy_pct": metrics["balanced_accuracy_pct"],
    }
    if "brier_score" in metrics:
        summary["brier_score"] = metrics["brier_score"]
    if "advantage_verdict" in metrics:  # ML-004 (0.1.96)
        summary["advantage_verdict"] = metrics["advantage_verdict"]
        summary["advantage_margin_pct"] = metrics.get("advantage_margin_pct")
    calibration = metrics.get("calibration")
    if calibration:
        summary["expected_calibration_error"] = calibration["expected_calibration_error"]
    correction = metrics.get("calibration_correction")  # CAL-001 (0.2.11)
    if correction:
        summary["calibration_platt_a"] = correction["platt_a"]
        summary["calibration_platt_b"] = correction["platt_b"]
        summary["calibration_eval_log_loss_raw"] = correction["eval_log_loss_raw"]
        summary["calibration_eval_log_loss_calibrated"] = correction["eval_log_loss_calibrated"]
    return summary


def _summarize_horizon_report(report: dict) -> dict:
    strategies = {
        name: _strategy_summary(report["strategies"][name])
        for name in HORIZON_COMPARISON_STRATEGIES
    }
    balanced_candidates = {
        name: values["balanced_accuracy_pct"]
        for name, values in strategies.items()
        if values["balanced_accuracy_pct"] is not None
    }
    best = (
        max(balanced_candidates, key=balanced_candidates.get)
        if balanced_candidates else None
    )
    logistic_balanced = strategies["logistic"]["balanced_accuracy_pct"]
    naive_balanced = strategies["always_up"]["balanced_accuracy_pct"]
    delta = (
        round(logistic_balanced - naive_balanced, 2)
        if logistic_balanced is not None and naive_balanced is not None else None
    )
    return {
        "horizon_bars": report["horizon_bars"],
        "mode": report["mode"],
        "rows_total": report["rows_total"],
        "labeled_rows": report["labeled_rows"],
        "test_rows": report["test_rows"],
        "strategies": strategies,
        "best_by_balanced_accuracy": best,
        "logistic_vs_naive_balanced_delta_pp": delta,
    }


def evaluate_columns_horizons(columns: dict, *, horizons=HORIZON_COMPARISON_HORIZONS,
                              folds: int = 5, step_ms: int | None = None) -> dict:
    """Compare the key strategies across several forward horizons.

    Each horizon is evaluated independently with the same chronological
    walk-forward discipline as :func:`evaluate_columns`. A horizon that
    cannot be evaluated honestly (too little data for its embargo) is
    reported with an ``error`` entry instead of failing the whole sweep.
    """
    if not isinstance(folds, int) or isinstance(folds, bool) or not 0 <= folds <= _MAX_FOLDS:
        raise BaselineError(f"Кількість фолдів має бути цілим від 0 до {_MAX_FOLDS}.")
    try:
        horizon_list = list(horizons)
    except TypeError as exc:
        raise BaselineError("Горизонти порівняння мають бути списком цілих барів.") from exc
    if not horizon_list:
        raise BaselineError("Потрібен хоча б один горизонт для порівняння.")
    for horizon in horizon_list:
        if not isinstance(horizon, int) or isinstance(horizon, bool) or not 1 <= horizon <= 60:
            raise BaselineError("Горизонт бейзлайну має бути цілим від 1 до 60 барів.")
    comparisons = []
    for horizon in horizon_list:
        try:
            report = evaluate_columns(
                columns, horizon=horizon, step_ms=step_ms, folds=folds)
        except BaselineError as exc:
            comparisons.append({"horizon_bars": horizon, "error": str(exc)})
        else:
            comparisons.append(_summarize_horizon_report(report))
    return {
        "mode": "walk_forward" if folds else "split",
        "folds_count": folds,
        "horizons": horizon_list,
        "comparisons": comparisons,
    }


def _multi_feature_map(columns: dict, labeled: list, helper_columns: dict,
                       helper_step_ms: int | None) -> dict[int, dict]:
    """AI5 (0.2.36): combined base+helper features per labeled base bar.

    For each base bar we take the features of the LATEST helper bar whose
    ``close_time_ms`` is not after the base bar's own close time — the
    still-forming helper candle is never visible, so there is no lookahead
    (the 5m row used for a 1m bar closing inside that 5m candle is the
    PREVIOUS 5m candle). Missing helper history yields ``None`` helper
    features, which the models treat as "abstain", exactly like warm-up.
    """
    try:
        helper_rows = compute_features(helper_columns, step_ms=helper_step_ms)
    except (FeatureError, KeyError, TypeError, ValueError):
        return {}
    helper_close = helper_columns.get("close_time_ms") or []
    base_close = columns.get("close_time_ms") or []
    entries: list[tuple[int, dict]] = []
    for row in helper_rows:
        j = row["index"]
        if 0 <= j < len(helper_close):
            try:
                entries.append((int(helper_close[j]), row["features"]))
            except (TypeError, ValueError):
                continue
    entries.sort(key=lambda e: e[0])
    times = [e[0] for e in entries]
    combined_map: dict[int, dict] = {}
    for index, feats, _actual in labeled:
        if not (0 <= index < len(base_close)):
            continue
        try:
            base_time = int(base_close[index])
        except (TypeError, ValueError):
            continue
        pos = bisect.bisect_right(times, base_time) - 1
        helper_feats = entries[pos][1] if pos >= 0 else None
        combined = dict(feats)
        for name in FEATURE_NAMES:
            combined[f"m5_{name}"] = helper_feats.get(name) if helper_feats else None
        combined_map[index] = combined
    return combined_map


def evaluate_columns_per_bar(columns: dict, *, horizon: int = 5, test_fraction: float = 0.3,
                           step_ms: int | None = None,
                           existing_keys: set | None = None,
                           skip_if_complete: bool = False,
                           helper_columns: dict | None = None,
                           helper_step_ms: int | None = None) -> dict:
    """PRED-002 core: one prediction per held-out bar per arena model, with outcome.

    AI-арена (0.1.110): the same train/test bars are judged by AI1
    logistic, AI2 forest and AI3 k-NN; the report summary stays AI1's,
    but every model gets its own log records (strategy-tagged).
    AI4 (0.2.34): ridge regression on the same rows answers the other
    question — the expected signed move in percent over the horizon —
    with its own record (predicted/actual return %, no probability).

    Same chronological discipline as the single-split evaluator: the
    model trains only on the train part (embargo ``horizon`` before the
    test part), then predicts every test bar. Each prediction carries
    the realised direction at ``horizon`` bars, so the caller can append
    it to the per-bar prediction log (``prediction_log.py``) as an
    immutable record. The ``predictions`` list is internal transport —
    the API strips it before responding and reports only the summary
    plus how many records were actually stored.
    """
    if not isinstance(horizon, int) or isinstance(horizon, bool) or not 1 <= horizon <= 60:
        raise BaselineError("Горизонт прогнозу має бути цілим від 1 до 60 барів.")
    if not 0.05 < test_fraction < 0.9:
        raise BaselineError("Частка тестової частини має бути між 0.05 і 0.9.")

    labeled, excluded_flat, excluded_gap_rows, n = _build_labeled(columns, horizon, step_ms)
    split = int(len(labeled) * (1 - test_fraction))
    train = labeled[:max(0, split - horizon)]  # embargo, як у спліті
    test = labeled[split:]
    if not train or not test:
        raise BaselineError("Не вдалося сформувати навчальну/тестову частини без перетину в часі.")

    # AI4 (0.2.34): той самий тренувальний шматок, ціль — не знак, а
    # відсоток ходу за горизонт. Закриття беремо з тих самих колонок.
    raw_closes = columns.get("close") or []
    closes: list[float] = []
    closes_ok = True
    for value in raw_closes:
        try:
            closes.append(float(value))
        except (TypeError, ValueError):
            closes_ok = False
            break

    # 0.2.48 (RA-02): фактичний рух через прогалину сітки не рахується.
    bad_step = _bad_step_flags(columns, len(closes), step_ms)

    def _actual_return_pct(bar_index: int) -> float | None:
        if (not closes_ok or bar_index < 0 or bar_index + horizon >= len(closes)
                or closes[bar_index] <= 0
                or _span_has_gap(bad_step, bar_index, horizon)):
            return None
        return (closes[bar_index + horizon] / closes[bar_index] - 1.0) * 100.0

    # AI5 (0.2.36): спільні ознаки за баром основної серії (див.
    # _multi_feature_map): лише закриті 5m свічки, без підглядання.
    multi_map: dict[int, dict] = {}
    multi_active = False
    multi_usable_train: list[tuple[int, dict, int]] = []
    if helper_columns is not None:
        multi_map = _multi_feature_map(columns, labeled, helper_columns, helper_step_ms)
        multi_usable_train = [
            (i, multi_map[i], a) for i, _f, a in train
            if i in multi_map
            and _usable_features(multi_map[i], MULTI_FEATURE_NAMES) is not None
        ]
        _labels = {a for _i, _c, a in multi_usable_train}
        _ret_usable = sum(1 for i, _c, _a in multi_usable_train
                          if _actual_return_pct(i) is not None)
        multi_active = (len(multi_usable_train) >= _MULTI_MIN_TRAIN_ROWS
                        and len(_labels) == 2 and _ret_usable >= 20)

    if skip_if_complete and existing_keys:
        # 0.2.35: масовий прогін по універсу. Якщо всі чотири моделі для
        # цього набору тестових свічок уже записані в журнал — тренувати
        # заново нічого і не треба (поновлення після зупинки на хвилини,
        # а не години). Очікувані бари — ті самі, де ознаки придатні.
        expected = [index for index, feats, _actual in test
                    if _usable_features(feats) is not None]
        strategies = ("logistic", "forest", "knn", "regression", "book_agent")
        open_times = columns.get("open_time_ms") or []

        def _already_recorded(bar_index: int, strategy_name: str) -> bool:
            # RA-10 (0.2.50): ключі журналу ключуються часом свічки
            # (prediction_dedup_key); позиція — лише legacy-fallback.
            recent_open = None
            if 0 <= bar_index < len(open_times):
                try:
                    recent_open = int(open_times[bar_index])
                except (TypeError, ValueError):
                    recent_open = None
            return prediction_dedup_key({
                "bar_open_time_ms": recent_open, "bar_index": bar_index,
                "horizon_bars": horizon, "strategy": strategy_name}) in existing_keys

        complete = bool(expected) and all(
            _already_recorded(index, strategy)
            for index in expected for strategy in strategies)
        if complete and multi_active:
            expected_multi = [index for index, _f, _a in test
                              if index in multi_map
                              and _usable_features(
                                  multi_map[index], MULTI_FEATURE_NAMES) is not None]
            complete = all(_already_recorded(index, MULTI_STRATEGY)
                           for index in expected_multi)
        if complete:
            return {
                "mode": "per_bar_predictions",
                "strategy": "logistic",
                "models": list(strategies) + ([MULTI_STRATEGY] if helper_columns is not None else []),
                "recorded_by_model": ({name: 0 for name in strategies}
                                      | ({MULTI_STRATEGY: 0} if helper_columns is not None else {})),
                "regression": _regression_summary([], 0),
                "multi": ({**_regression_summary([], 0), "brier_score": None}
                          if helper_columns is not None else None),
                "skipped_complete": True,
                "horizon_bars": horizon,
                "rows_total": n,
                "labeled_rows": len(labeled),
                "excluded_flat_rows": excluded_flat,
                "excluded_gap_rows": excluded_gap_rows,
                "train_rows": len(train),
                "embargo_rows": split - len(train),
                "test_rows": len(test),
                "test_up_rows": sum(1 for _i, _f, a in test if a == 1),
                "test_down_rows": sum(1 for _i, _f, a in test if a != 1),
                "scored": len(expected),
                "skipped_unusable": len(test) - len(expected),
                "correct": 0,
                "accuracy_pct": None,
                "brier_score": None,
                "expected_calibration_error": None,
                "calibration_correction": None,
                "predictions": [],
            }

    train_rows = [(feats, actual) for _i, feats, actual in train]
    specs = (
        ("logistic", LOGISTIC_MODEL_VERSION, _logreg_proba, train_logistic(train_rows)),
        ("forest", FOREST_MODEL_VERSION, _forest_proba, train_forest(train_rows)),
        ("knn", KNN_MODEL_VERSION, _knn_proba, train_knn(train_rows)),
        ("boosting", BOOSTING_MODEL_VERSION, _boosting_proba, train_boosting(train_rows)),
    )
    regression_train_rows = [
        (feats, pct) for _i, feats, _a in train
        if (pct := _actual_return_pct(_i)) is not None
    ]
    # AI7 (0.2.65): книжкові ознаки + голос лідера гонки, обраного на тренуванні.
    agent7_book_maps = book_feature_maps(columns)
    agent7_experts = expert_signal_maps(columns, labeled)
    book_agent_model, book_agent_leader = train_book_agent(
        train, agent7_book_maps, agent7_experts)
    regression_model = train_ridge(regression_train_rows)
    # AI5 (0.2.36): та сама тренувальна частина, ширші ознаки 1m+5m.
    multi_logistic_model = None
    multi_ridge_model = None
    if multi_active:
        multi_logistic_model = train_logistic(
            [(c, a) for _i, c, a in multi_usable_train], MULTI_FEATURE_NAMES)
        multi_ridge_model = train_ridge(
            [(c, pct) for i, c, _a in multi_usable_train
             if (pct := _actual_return_pct(i)) is not None],
            MULTI_FEATURE_NAMES)
    regression_pairs: list[tuple[float, float]] = []
    regression_correct = 0
    open_times = columns.get("open_time_ms") or []
    predictions: list[dict] = []
    correct = 0
    brier_terms: list[float] = []
    prob_pairs: list[tuple[float, int]] = []
    skipped = 0
    recorded_by_model: dict[str, int] = {name: 0 for name, _v, _f, _m in specs}
    recorded_by_model["regression"] = 0
    recorded_by_model["book_agent"] = 0
    if helper_columns is not None:
        recorded_by_model[MULTI_STRATEGY] = 0
    multi_scored = 0
    multi_correct = 0
    multi_brier_terms: list[float] = []
    multi_ret_pairs: list[tuple[float, float]] = []
    for index, feats, actual in test:
        open_time = None
        if 0 <= index < len(open_times):
            try:
                open_time = int(open_times[index])
            except (TypeError, ValueError):
                open_time = None
        for strategy, version, prob_fn, model in specs:
            prob = prob_fn(model, feats)
            if prob is None:
                if strategy == "logistic":
                    skipped += 1
                continue
            predicted_up = prob >= 0.5
            is_correct = predicted_up == (actual == 1)
            if strategy == "logistic":
                # Підсумок звіту — як і раніше, за AI1.
                if is_correct:
                    correct += 1
                brier_terms.append((prob - (1.0 if actual == 1 else 0.0)) ** 2)
                prob_pairs.append((prob, actual))
            recorded_by_model[strategy] += 1
            predictions.append({
                "strategy": strategy,
                "model_version": version,
                "bar_index": index,
                "bar_open_time_ms": open_time,
                "predicted_probability_up": round(prob, 6),
                "predicted_direction": "UP" if predicted_up else "DOWN",
                "actual_direction": "UP" if actual == 1 else "DOWN",
                "correct": is_correct,
            })
        # AI7 (0.2.65): розширені ознаки — книга + лідер гонки з тренування.
        book_prob = predict_book_agent_proba(
            book_agent_model, feats, index, agent7_book_maps, agent7_experts, book_agent_leader)
        if book_prob is not None:
            book_up = book_prob >= 0.5
            recorded_by_model["book_agent"] += 1
            predictions.append({
                "strategy": "book_agent",
                "model_version": BOOK_AGENT_MODEL_VERSION,
                "bar_index": index,
                "bar_open_time_ms": open_time,
                "predicted_probability_up": round(book_prob, 6),
                "predicted_direction": "UP" if book_up else "DOWN",
                "actual_direction": "UP" if actual == 1 else "DOWN",
                "correct": book_up == (actual == 1),
            })
        # AI4: очікуваний рух у % (зі знаком). Напрям — знак прогнозу;
        # ймовірності тут немає і вона не вигадується.
        predicted_pct = predict_return_pct(regression_model, feats)
        actual_pct = _actual_return_pct(index)
        if predicted_pct is not None and actual_pct is not None:
            regression_up = predicted_pct >= 0
            regression_is_correct = regression_up == (actual == 1)
            if regression_is_correct:
                regression_correct += 1
            regression_pairs.append((predicted_pct, actual_pct))
            recorded_by_model["regression"] += 1
            predictions.append({
                "strategy": "regression",
                "model_version": REGRESSION_MODEL_VERSION,
                "bar_index": index,
                "bar_open_time_ms": open_time,
                "predicted_probability_up": None,
                "predicted_direction": "UP" if regression_up else "DOWN",
                "predicted_return_pct": round(predicted_pct, 6),
                "actual_direction": "UP" if actual == 1 else "DOWN",
                "actual_return_pct": round(actual_pct, 6),
                "correct": regression_is_correct,
            })
        # AI5 (0.2.36): один запис — і шанс угору (логістика 1m+5m), і
        # очікуваний рух у % (ridge 1m+5m). Напрям — за ймовірністю.
        if multi_active and multi_logistic_model is not None and multi_ridge_model is not None:
            combined = multi_map.get(index)
            if combined is not None:
                multi_prob = _logreg_proba(multi_logistic_model, combined)
                multi_pct = predict_return_pct(multi_ridge_model, combined)
                if multi_prob is not None and multi_pct is not None and actual_pct is not None:
                    multi_up = multi_prob >= 0.5
                    multi_is_correct = multi_up == (actual == 1)
                    multi_scored += 1
                    if multi_is_correct:
                        multi_correct += 1
                    multi_brier_terms.append(
                        (multi_prob - (1.0 if actual == 1 else 0.0)) ** 2)
                    multi_ret_pairs.append((multi_pct, actual_pct))
                    recorded_by_model[MULTI_STRATEGY] += 1
                    predictions.append({
                        "strategy": MULTI_STRATEGY,
                        "model_version": MULTI_MODEL_VERSION,
                        "bar_index": index,
                        "bar_open_time_ms": open_time,
                        "predicted_probability_up": round(multi_prob, 6),
                        "predicted_direction": "UP" if multi_up else "DOWN",
                        "predicted_return_pct": round(multi_pct, 6),
                        "actual_direction": "UP" if actual == 1 else "DOWN",
                        "actual_return_pct": round(actual_pct, 6),
                        "correct": multi_is_correct,
                    })
    calibration = _calibration(prob_pairs)
    # Підсумок звіту — за AI1 (logistic); записи арени ширші на AI4.
    scored = len(prob_pairs)
    return {
        "mode": "per_bar_predictions",
        "strategy": "logistic",
        "models": ([name for name, _v, _f, _m in specs] + ["book_agent", "regression"]
                   + ([MULTI_STRATEGY] if helper_columns is not None else [])),
        "regression": _regression_summary(regression_pairs, regression_correct),
        "multi": ({**_regression_summary(multi_ret_pairs, multi_correct),
                    "brier_score": (round(sum(multi_brier_terms) / len(multi_brier_terms), 4)
                                    if multi_brier_terms else None)}
                   if helper_columns is not None else None),
        "recorded_by_model": recorded_by_model,
        "horizon_bars": horizon,
        "rows_total": n,
        "labeled_rows": len(labeled),
        "excluded_flat_rows": excluded_flat,
        "excluded_gap_rows": excluded_gap_rows,
        "train_rows": len(train),
        "embargo_rows": split - len(train),
        "test_rows": len(test),
        "test_up_rows": sum(1 for _i, _f, a in test if a == 1),
        "test_down_rows": sum(1 for _i, _f, a in test if a != 1),
        "scored": scored,
        "skipped_unusable": skipped,
        "correct": correct,
        "accuracy_pct": round(100.0 * correct / scored, 2) if scored else None,
        "brier_score": round(sum(brier_terms) / len(brier_terms), 4) if brier_terms else None,
        "expected_calibration_error": (
            calibration["expected_calibration_error"] if calibration else None
        ),
        # CAL-001 completion (0.2.11): split-half Platt correction over the
        # AI1 test probabilities (recorded arena rows stay raw).
        "calibration_correction": calibration_correction(prob_pairs),
        "predictions": predictions,
    }


def _build_rows(columns: dict, horizon: int, step_ms: int | None) -> dict:
    """Closes + every computable feature row + labeled subset (for live tails).

    Mirrors ``_build_labeled`` but keeps feature rows whose horizon
    outcome is not observable yet (the last ``horizon`` bars) — those
    are exactly the bars a live prediction is made for.
    """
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
    bad_step = _bad_step_flags(columns, n, step_ms)
    labeled: list[tuple[int, dict, int]] = []
    excluded_flat = 0
    excluded_gap = 0
    known_outcomes: dict[int, str] = {}
    open_times = columns.get("open_time_ms") or []
    for index in range(n):
        if index + horizon >= n:
            break
        # 0.2.48 (RA-02): результат через прогалину невідомий чесно —
        # такий бар не закриває pending-прогнози й не навчає live-модель.
        if _span_has_gap(bad_step, index, horizon):
            excluded_gap += 1
            continue
        forward = closes[index + horizon] / closes[index] - 1.0
        # RA-10 (0.2.50): ключ результату — час відкриття свічки (резолюція
        # pending не зсувається gap-fill'ом); без часу в колонках —
        # legacy-ключ за позицією.
        outcome_key: int = index
        if 0 <= index < len(open_times):
            try:
                outcome_key = int(open_times[index])
            except (TypeError, ValueError):
                outcome_key = index
        if forward == 0:
            excluded_flat += 1
            known_outcomes[outcome_key] = "FLAT"
        else:
            known_outcomes[outcome_key] = "UP" if forward > 0 else "DOWN"
    for row in feature_rows:
        i = row["index"]
        if i + horizon >= n:
            continue
        if _span_has_gap(bad_step, i, horizon):
            continue
        forward = closes[i + horizon] / closes[i] - 1.0
        if forward == 0:
            continue
        labeled.append((i, row["features"], _sign(forward)))
    if len(labeled) < _MIN_LABELED:
        raise BaselineError(f"Замало розмічених рядків ({len(labeled)}); треба ≥ {_MIN_LABELED}.")
    return {
        "closes": closes,
        "n": n,
        "feature_rows": feature_rows,
        "labeled": labeled,
        "excluded_flat": excluded_flat,
        "excluded_gap": excluded_gap,
        "known_outcomes": known_outcomes,
    }


def _logistic_explanation(model, feats) -> dict | None:
    """AI-001 (0.1.96): чому logistic сказав UP/DOWN саме на цій свічці.

    Внески ознак у logit: ``weight_i * standardized_i`` за навченою
    моделлю (тренувальна статистика). Лише реальні ознаки й реальні
    ваги — жодних вигаданих «причин». Константна модель (один клас у
    train) внесків не має → ``None`` чесно.
    """
    if feats is None or getattr(model, "constant", None) is not None \
            or getattr(model, "weights", None) is None:
        return None
    contributions = []
    for name, mean, std, weight in zip(
            FEATURE_NAMES, model.means, model.stds, model.weights):
        value = feats.get(name)
        if value is None:
            return None
        try:
            number = float(value)
        except (TypeError, ValueError):
            return None
        if not math.isfinite(number):
            return None
        standardized = (number - mean) / std if std > 0 else 0.0
        contributions.append({
            "feature": name,
            "value": round(number, 6),
            "standardized": round(standardized, 4),
            "contribution": round(weight * standardized, 4),
        })
    contributions.sort(key=lambda item: abs(item["contribution"]), reverse=True)
    return {"bias": round(model.bias, 4), "top": contributions[:3]}


def evaluate_columns_live_predictions(columns: dict, *, horizon: int = 5,
                                      test_fraction: float = 0.3,
                                      step_ms: int | None = None) -> dict:
    """PRED-002 live layer: predict the newest bars whose outcome is not due yet.

    The logistic model trains on ALL labeled bars minus a tail embargo
    of ``horizon`` bars (RA-21 (0.2.51): training only on the first 70%
    left the live signal blind to the newest 30% of history for months;
    the tail embargo stays because those labels look into the live bars'
    own closes). ``test_fraction`` is accepted for signature compatibility
    and no longer splits the live training set. Live bars are the last
    ``horizon`` bars of the series:
    at their close, the ``horizon``-bars-ahead outcome is genuinely
    unknowable, so predictions are stored pending and resolved later
    by the caller once more bars exist. ``known_outcomes`` (bar_open_time_ms →
    UP/DOWN/FLAT; без часу в колонках — legacy bar_index) lets the caller
    close older pending predictions;
    both ``predictions`` and ``known_outcomes`` are internal transport
    stripped before the API response.
    """
    if not isinstance(horizon, int) or isinstance(horizon, bool) or not 1 <= horizon <= 60:
        raise BaselineError("Горизонт прогнозу має бути цілим від 1 до 60 барів.")
    if not 0.05 < test_fraction < 0.9:
        raise BaselineError("Частка тестової частини має бути між 0.05 і 0.9.")

    built = _build_rows(columns, horizon, step_ms)
    labeled = built["labeled"]
    n = built["n"]
    # RA-21: тренування на всій історії за ембарго від хвоста (усі
    # розмічені мінус horizon) — свіжі розмічені дані реально бачаться.
    train = labeled[:max(0, len(labeled) - horizon)]
    if not train:
        raise BaselineError("Не вдалося сформувати навчальну частину без перетину в часі.")

    model = train_logistic([(feats, actual) for _i, feats, actual in train])
    features_by_index = {row["index"]: row["features"] for row in built["feature_rows"]}
    open_times = columns.get("open_time_ms") or []
    predictions: list[dict] = []
    skipped = 0
    first_live = max(0, n - horizon)
    for index in range(first_live, n):
        feats = features_by_index.get(index)
        prob = _logreg_proba(model, feats) if feats is not None else None
        if prob is None:
            skipped += 1
            continue
        open_time = None
        if 0 <= index < len(open_times):
            try:
                open_time = int(open_times[index])
            except (TypeError, ValueError):
                open_time = None
        predictions.append({
            "kind": "prediction",
            "bar_index": index,
            "bar_open_time_ms": open_time,
            "predicted_probability_up": round(prob, 6),
            "predicted_direction": "UP" if prob >= 0.5 else "DOWN",
            "actual_direction": None,
            "correct": None,
            "resolved": False,
        })
    trained_through = None
    if train:
        last_train_index = train[-1][0]
        if 0 <= last_train_index < len(open_times):
            try:
                trained_through = int(open_times[last_train_index])
            except (TypeError, ValueError):
                trained_through = None
    explanation = None
    if predictions:
        last = predictions[-1]
        detail = _logistic_explanation(model, features_by_index.get(last["bar_index"]))
        if detail is not None:
            explanation = {
                "bar_index": last["bar_index"],
                "probability_up": last["predicted_probability_up"],
                "direction": last["predicted_direction"],
                **detail,
            }
    return {
        "mode": "live_predictions",
        "strategy": "logistic",
        "latest_explanation": explanation,
        "horizon_bars": horizon,
        "rows_total": n,
        "labeled_rows": len(labeled),
        "excluded_flat_rows": built["excluded_flat"],
        "excluded_gap_rows": built["excluded_gap"],
        "train_rows": len(train),
        "embargo_rows": len(labeled) - len(train),
        "live_bars": n - first_live,
        # RA-21: політика тренування + дата (open time) останнього
        # тренувального бару — свіжість live-моделі видно в лозі/звіті.
        "train_policy": "all_labeled_minus_tail_embargo",
        "model_trained_through_open_time_ms": trained_through,
        "skipped_unusable": skipped,
        "predictions": predictions,
        "known_outcomes": {str(k): v for k, v in built["known_outcomes"].items()},
    }


def evaluate_columns_triple_barrier_model(columns: dict, *, tp_mult=DEFAULT_TP_MULT,
                                          sl_mult=DEFAULT_SL_MULT,
                                          vertical_bars=DEFAULT_VERTICAL_BARS,
                                          test_fraction: float = 0.3,
                                          step_ms: int | None = None) -> dict:
    """LABEL-001 model integration: learn to predict TP_FIRST vs SL_FIRST.

    Target rows are bars whose triple-barrier outcome is a definite
    first touch (TP_FIRST → 1, SL_FIRST → -1); TIMEOUT and AMBIGUOUS
    bars are counted honestly and stay out of training/testing — the
    model answers "which barrier came first, when one did". Features
    are the same causal DATA-005 features as everywhere else. The
    chronological split purges ``vertical_bars`` model rows before the
    test part: a label looks up to that many bars ahead, so train rows
    whose lookahead window reaches into the test part are dropped.
    """
    if not 0.05 < test_fraction < 0.9:
        raise BaselineError("Частка тестової частини має бути між 0.05 і 0.9.")
    try:
        feature_rows = compute_features(columns, step_ms=step_ms)
    except (FeatureError, KeyError, TypeError, ValueError) as exc:
        raise BaselineError(f"Не вдалося обчислити ознаки для цієї серії: {exc}") from exc
    try:
        labeled_report = label_columns(
            columns, tp_mult=tp_mult, sl_mult=sl_mult, vertical_bars=vertical_bars,
            step_ms=step_ms, feature_rows=feature_rows)
    except LabelError as exc:
        raise BaselineError(str(exc)) from exc

    features_by_index = {row["index"]: row["features"] for row in feature_rows}
    model_rows: list[tuple[int, dict, int]] = []
    for entry in labeled_report["labels"]:
        if entry["label"] == "TP_FIRST":
            target = 1
        elif entry["label"] == "SL_FIRST":
            target = -1
        else:
            continue
        model_rows.append((entry["index"], features_by_index[entry["index"]], target))
    counts = labeled_report["counts"]
    if len(model_rows) < _MIN_LABELED:
        raise BaselineError(
            f"Замало рядків із визначеним першим дотиком для моделі міток "
            f"({len(model_rows)}); треба ≥ {_MIN_LABELED}. "
            f"Класи міток: {counts}."
        )
    split = int(len(model_rows) * (1 - test_fraction))
    embargo = int(vertical_bars)
    train = model_rows[:max(0, split - embargo)]
    test = model_rows[split:]
    if not train or not test:
        raise BaselineError("Не вдалося сформувати навчальну/тестову частини без перетину в часі.")

    model = train_logistic([(feats, actual) for _i, feats, actual in train])
    majority = _majority(train)
    scored = correct = majority_correct = 0
    brier_terms: list[float] = []
    prob_pairs: list[tuple[float, int]] = []
    for _i, feats, actual in test:
        prob = _logreg_proba(model, feats)
        if prob is None:
            continue
        scored += 1
        if (prob >= 0.5) == (actual == 1):
            correct += 1
        if majority == actual:
            majority_correct += 1
        brier_terms.append((prob - (1.0 if actual == 1 else 0.0)) ** 2)
        prob_pairs.append((prob, actual))
    calibration = _calibration(prob_pairs)

    # 0.1.95 (LABEL-001 strengthening): той самий train/test і target,
    # але детермінований forest — чесне парне порівняння двох моделей
    # міток на однакових даних, включно з majority-орієнтиром угорі.
    forest_model = train_forest([(feats, actual) for _i, feats, actual in train])
    forest_scored = forest_correct = 0
    forest_brier_terms: list[float] = []
    for _i, feats, actual in test:
        forest_prob = _forest_proba(forest_model, feats)
        if forest_prob is None:
            continue
        forest_scored += 1
        if (forest_prob >= 0.5) == (actual == 1):
            forest_correct += 1
        forest_brier_terms.append((forest_prob - (1.0 if actual == 1 else 0.0)) ** 2)
    return {
        "mode": "triple_barrier_model",
        "strategy": "logistic",
        "target": "TP_FIRST_vs_SL_FIRST",
        "labels_version": labeled_report["version"],
        "tp_mult": labeled_report["tp_mult"],
        "sl_mult": labeled_report["sl_mult"],
        "vertical_bars": labeled_report["vertical_bars"],
        "rows_total": labeled_report["rows_total"],
        "labeled_rows": labeled_report["labeled_rows"],
        "counts": counts,
        "counts_pct": labeled_report["counts_pct"],
        "model_rows": len(model_rows),
        # RA-22 (0.2.51): метрики нижче — лише за «вирішальними» барами
        # (перший дотик TP/SL); частка поруч із точністю, щоб не порівнювати
        # її з безумовною напряму (див. accuracy_scope_note).
        "decisive_rows": len(model_rows),
        "decisive_share_pct": (
            round(100.0 * len(model_rows) / labeled_report["labeled_rows"], 2)
            if labeled_report["labeled_rows"] else None),
        "accuracy_scope_note": (
            "accuracy/Brier рахуються лише за «вирішальними» барами (перший "
            "дотик тейку/стопу до вертикалі); TIMEOUT і AMBIGUOUS виключені "
            "з навчання й тесту — частка вирішальних подана поруч (decisive_share_pct)."),
        "excluded_timeout_rows": counts.get("TIMEOUT", 0),
        "excluded_ambiguous_rows": counts.get("AMBIGUOUS", 0),
        "train_rows": len(train),
        "embargo_rows": split - len(train),
        "test_rows": len(test),
        "test_tp_rows": sum(1 for _i, _f, a in test if a == 1),
        "test_sl_rows": sum(1 for _i, _f, a in test if a != 1),
        "train_majority": "TP_FIRST" if majority == 1 else "SL_FIRST",
        "scored": scored,
        "correct": correct,
        "accuracy_pct": round(100.0 * correct / scored, 2) if scored else None,
        "majority_accuracy_pct": round(100.0 * majority_correct / scored, 2) if scored else None,
        "brier_score": round(sum(brier_terms) / len(brier_terms), 4) if brier_terms else None,
        "forest_scored": forest_scored,
        "forest_correct": forest_correct,
        "forest_accuracy_pct": round(100.0 * forest_correct / forest_scored, 2) if forest_scored else None,
        "forest_brier_score": round(sum(forest_brier_terms) / len(forest_brier_terms), 4) if forest_brier_terms else None,
        "expected_calibration_error": (
            calibration["expected_calibration_error"] if calibration else None
        ),
    }


def _load_parquet_columns_checked(parquet_store: ParquetStore, symbol: str,
                                  interval: str) -> tuple[dict, dict]:
    """Parquet loader + DATA-003 валідація сировини (RA-19, 0.2.51).

    Раніше ML/backtest-шляхи брали колонки без перевірок received_at/сітки/
    OHLC-меж (вони робилися лише при збірці датасету): підправлена вручну
    історія з переекспортом мовчки отруювала навчання. Тепер INVALID-серія
    відхиляється з причиною, DEGRADED повертається разом із вердиктом
    якості — виклидач кладе його в звіт як ``data_quality``.
    """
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
    try:
        quality = validate_columns(symbol, interval, columns)
    except Exception as exc:
        raise BaselineError(
            f"Parquet {symbol} {interval} не проходить валідацію сировини: {exc}"
        ) from exc
    if quality["status"] == "INVALID":
        issues = "; ".join(quality["issues"])
        raise BaselineError(
            f"Серія {symbol} {interval} відхилена як INVALID за DATA-003: "
            f"{issues or 'невідома причина'}.")
    return columns, quality


def _data_quality_payload(quality: dict) -> dict:
    return {
        "status": quality["status"],
        "issues": quality["issues"],
        "missing_steps": quality["missing_steps"],
        "coverage_pct": quality["coverage_pct"],
    }


def _load_parquet_columns(parquet_store: ParquetStore, symbol: str, interval: str) -> dict:
    columns, _quality = _load_parquet_columns_checked(parquet_store, symbol, interval)
    return columns


def _parquet_fingerprints(parquet_store: ParquetStore, symbol: str, interval: str) -> dict:
    """Manifest SHA-256 серії (None, якщо маніфест недоступний)."""
    try:
        entry = parquet_store.manifest_entry(symbol, interval) or {}
    except Exception:
        entry = {}
    return {
        "data_sha256": entry.get("sha256"),
        "source_sha256": entry.get("source_sha256"),
    }


def evaluate_parquet(parquet_store: ParquetStore, symbol: str, interval: str,
                     *, horizon: int = 5, folds: int = 0) -> dict:
    """Load one verified Parquet series and evaluate the strategies on it."""
    columns, quality = _load_parquet_columns_checked(parquet_store, symbol, interval)
    report = evaluate_columns(
        columns, horizon=horizon, step_ms=INTERVALS_MS[interval], folds=folds)
    return {
        "symbol": symbol,
        "interval": interval,
        **_parquet_fingerprints(parquet_store, symbol, interval),
        "data_quality": _data_quality_payload(quality),
        **report,
    }


def evaluate_parquet_horizons(parquet_store: ParquetStore, symbol: str, interval: str,
                              *, folds: int = 5) -> dict:
    """Load one verified Parquet series and compare forward horizons on it."""
    columns, quality = _load_parquet_columns_checked(parquet_store, symbol, interval)
    report = evaluate_columns_horizons(
        columns, step_ms=INTERVALS_MS[interval], folds=folds)
    return {
        "symbol": symbol,
        "interval": interval,
        **_parquet_fingerprints(parquet_store, symbol, interval),
        "data_quality": _data_quality_payload(quality),
        **report,
    }


def evaluate_parquet_triple_barrier(parquet_store: ParquetStore, symbol: str, interval: str,
                                    *, tp_mult=DEFAULT_TP_MULT, sl_mult=DEFAULT_SL_MULT,
                                    vertical_bars=DEFAULT_VERTICAL_BARS) -> dict:
    """Load one verified Parquet series and triple-barrier label it (LABEL-001)."""
    columns, quality = _load_parquet_columns_checked(parquet_store, symbol, interval)
    try:
        report = label_columns(
            columns, tp_mult=tp_mult, sl_mult=sl_mult, vertical_bars=vertical_bars,
            step_ms=INTERVALS_MS[interval])
    except LabelError:
        raise  # чесна причина лишається текстом помилки (422 на API)
    return {
        "symbol": symbol,
        "interval": interval,
        **_parquet_fingerprints(parquet_store, symbol, interval),
        "data_quality": _data_quality_payload(quality),
        **summarize_triple_barrier(report),
    }


def evaluate_parquet_per_bar(parquet_store: ParquetStore, symbol: str, interval: str,
                             *, horizon: int = 5,
                             existing_keys: set | None = None,
                             skip_if_complete: bool = False,
                             multi_helper_interval: str | None = None) -> dict:
    """Load one verified Parquet series and predict every held-out bar (PRED-002).

    AI5 (0.2.36): коли ``multi_helper_interval`` задано (для 1m це "5m") і
    серія помічника існує, поруч тренується спільна модель 1m+помічник.
    Відсутня серія помічника — просто без AI5, решта моделей незмінні.
    """
    columns, quality = _load_parquet_columns_checked(parquet_store, symbol, interval)
    helper_columns = None
    helper_step_ms = None
    helper_warning = None
    if multi_helper_interval:
        try:
            helper_columns = _load_parquet_columns(
                parquet_store, symbol, multi_helper_interval)
            helper_step_ms = INTERVALS_MS[multi_helper_interval]
        except ParquetError:
            helper_columns = None  # немає історії помічника — AI5 пропускається
        except BaselineError as exc:
            # RA-19: INVALID-помічник не отруює AI5 мовчки й не вбиває
            # весь прогін — чесне попередження в звіті, AI5 пропускається.
            helper_columns = None
            helper_warning = str(exc)
    report = evaluate_columns_per_bar(
        columns, horizon=horizon, step_ms=INTERVALS_MS[interval],
        existing_keys=existing_keys, skip_if_complete=skip_if_complete,
        helper_columns=helper_columns, helper_step_ms=helper_step_ms)
    return {
        "symbol": symbol,
        "interval": interval,
        **_parquet_fingerprints(parquet_store, symbol, interval),
        "data_quality": _data_quality_payload(quality),
        **({"multi_helper_warning": helper_warning} if helper_warning else {}),
        **report,
    }


def evaluate_parquet_live_predictions(parquet_store: ParquetStore, symbol: str, interval: str,
                                      *, horizon: int = 5) -> dict:
    """Load one verified Parquet series and predict its newest bars (PRED-002 live)."""
    columns, quality = _load_parquet_columns_checked(parquet_store, symbol, interval)
    report = evaluate_columns_live_predictions(
        columns, horizon=horizon, step_ms=INTERVALS_MS[interval])
    return {
        "symbol": symbol,
        "interval": interval,
        "source": "parquet",
        **_parquet_fingerprints(parquet_store, symbol, interval),
        "data_quality": _data_quality_payload(quality),
        **report,
    }


def evaluate_parquet_triple_barrier_model(parquet_store: ParquetStore, symbol: str, interval: str,
                                          *, tp_mult=DEFAULT_TP_MULT, sl_mult=DEFAULT_SL_MULT,
                                          vertical_bars=DEFAULT_VERTICAL_BARS) -> dict:
    """Load one verified Parquet series and train/evaluate the label model."""
    columns, quality = _load_parquet_columns_checked(parquet_store, symbol, interval)
    report = evaluate_columns_triple_barrier_model(
        columns, tp_mult=tp_mult, sl_mult=sl_mult, vertical_bars=vertical_bars,
        step_ms=INTERVALS_MS[interval])
    return {
        "symbol": symbol,
        "interval": interval,
        **_parquet_fingerprints(parquet_store, symbol, interval),
        "data_quality": _data_quality_payload(quality),
        **report,
    }


def _history_received_at(value):
    """ISO-рядок із JSONL-історії → datetime (як у Parquet-експорті); інше — як є."""
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return value
    return value


def _load_history_columns(history_store, symbol: str, interval: str) -> dict:
    """Columns straight from the JSONL history (chart keeps appending there).

    Mirrors the Parquet exporter conversions; rows are sorted by open
    time with first-wins de-duplication, like the store itself.
    """
    if interval not in INTERVALS_MS:
        raise BaselineError(f"Непідтримуваний інтервал: {interval!r}.")
    records = history_store.read_records(symbol, interval)
    if not records:
        raise BaselineError(
            f"Немає збережених свічок {symbol} {interval} в історії (JSONL). "
            "Спершу натисніть «Історія основних 5 монет» або «Оновити історію».")
    by_open: dict[int, dict] = {}
    for record in records:
        try:
            open_time = int(record["open_time_ms"])
        except (KeyError, TypeError, ValueError) as exc:
            raise BaselineError(f"Пошкоджений запис історії {symbol} {interval}: {exc}") from exc
        by_open.setdefault(open_time, record)
    ordered = [by_open[key] for key in sorted(by_open)]

    def numbers(name: str) -> list[float]:
        values = []
        for record in ordered:
            try:
                values.append(float(record[name]))
            except (KeyError, TypeError, ValueError) as exc:
                raise BaselineError(
                    f"Нечислове поле {name} у записі історії {symbol} {interval}: {exc}") from exc
        return values

    def integers(name: str) -> list[int]:
        values = []
        for record in ordered:
            try:
                values.append(int(record[name]))
            except (KeyError, TypeError, ValueError) as exc:
                raise BaselineError(
                    f"Неціле поле {name} у записі історії {symbol} {interval}: {exc}") from exc
        return values

    return {
        "open_time_ms": integers("open_time_ms"),
        "close_time_ms": integers("close_time_ms"),
        "open": numbers("open"),
        "high": numbers("high"),
        "low": numbers("low"),
        "close": numbers("close"),
        "volume": numbers("volume"),
        "received_at": [_history_received_at(r.get("received_at")) for r in ordered],
    }


def evaluate_history_live_predictions(history_store, symbol: str, interval: str,
                                      *, horizon: int = 5) -> dict:
    """Live predictions straight from JSONL history — no Parquet export needed."""
    columns = _load_history_columns(history_store, symbol, interval)
    report = evaluate_columns_live_predictions(
        columns, horizon=horizon, step_ms=INTERVALS_MS[interval])
    try:
        sha256 = history_store.file_sha256(symbol, interval)
    except Exception:
        sha256 = None
    return {
        "symbol": symbol,
        "interval": interval,
        "source": "history",
        "data_sha256": sha256,
        "source_sha256": sha256,
        **report,
    }
