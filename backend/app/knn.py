"""Tiny deterministic k-nearest-neighbours direction model (AI3, 0.1.110).

Third model family for the arena next to the stdlib logistic regression
(AI1) and random forest (AI2): a bar is judged by the labelled bars most
similar to it in standardised feature space (train-only mean/std, exactly
like the logistic scaler). Pure Python, no new dependencies, fully
deterministic — the same rows in, the same neighbours out. The
probability is the share of UP among the k nearest train rows, so the
same Brier/log-loss/calibration accounting applies. Rows with any
missing/non-finite feature abstain (``None``), single-class training
degrades to the same constant contract as the other models, and very
large train sets are stride-subsampled (deterministically) so a
full-history coin cannot turn prediction into an O(n²) hang.
"""
from __future__ import annotations

import heapq
import math

from .logreg import _usable

MODEL_VERSION = "knn-stdlib-v1"
_K = 15
_MAX_TRAIN_ROWS = 4000


class KnnModel:
    __slots__ = ("rows", "means", "stds", "k", "constant")

    def __init__(self, rows=(), means=(), stds=(), k=_K, constant=None):
        # rows: tuple of (standardised feature tuple, label 0/1)
        self.rows = rows
        self.means = means
        self.stds = stds
        self.k = k
        self.constant = constant  # +1/-1 when degenerate (mirrors other models)


def _standardize(values: list[float], means, stds) -> tuple[float, ...]:
    return tuple((value - mean) / std
                 for value, mean, std in zip(values, means, stds))


def train_knn(rows: list[tuple[dict, int]], k: int = _K) -> KnnModel:
    """Train on (features, label ±1) rows. Deterministic for fixed rows."""
    usable: list[tuple[list[float], int]] = []
    for features, label in rows:
        values = _usable(features)
        if values is not None:
            usable.append((values, 1 if label > 0 else 0))
    if not usable:
        return KnnModel(constant=1)
    classes = {y for _x, y in usable}
    if len(classes) == 1:
        only = next(iter(classes))
        return KnnModel(constant=1 if only == 1 else -1)
    if len(usable) > _MAX_TRAIN_ROWS:
        # Deterministic stride subsample: same input -> same kept rows.
        step = len(usable) / _MAX_TRAIN_ROWS
        usable = [usable[int(i * step)] for i in range(_MAX_TRAIN_ROWS)]
    width = len(usable[0][0])
    means: list[float] = []
    stds: list[float] = []
    for j in range(width):
        column = [values[j] for values, _y in usable]
        mean = sum(column) / len(column)
        variance = sum((v - mean) ** 2 for v in column) / len(column)
        std = math.sqrt(variance)
        means.append(mean)
        stds.append(std if std > 0.0 else 1.0)
    standardised = tuple(
        (_standardize(values, means, stds), y) for values, y in usable)
    return KnnModel(rows=standardised, means=tuple(means), stds=tuple(stds),
                    k=max(1, min(k, len(standardised))))


def predict_proba(model: KnnModel, features: dict) -> float | None:
    """P(UP) = UP share among the k nearest train rows (None if unusable)."""
    values = _usable(features)
    if values is None:
        return None
    if model.constant is not None:
        return 1.0 if model.constant > 0 else 0.0
    if not model.rows:
        return None
    query = _standardize(values, model.means, model.stds)
    # math.dist (C loop) замість ручного квадратичного циклу: на повному
    # універсу це різниця між секундами й хвилинами (0.2.35). Порядок
    # сусідів той самий — відстань монотонна від квадратичної.
    scored: list[tuple[float, int]] = [
        (math.dist(query, train_values), label) for train_values, label in model.rows
    ]
    neighbours = heapq.nsmallest(model.k, scored, key=lambda item: item[0])
    if not neighbours:
        return None
    return sum(label for _dist, label in neighbours) / len(neighbours)


def predict(model: KnnModel, features: dict) -> int | None:
    prob = predict_proba(model, features)
    if prob is None:
        return None
    return 1 if prob >= 0.5 else -1
