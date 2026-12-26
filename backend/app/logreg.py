"""Tiny deterministic logistic regression for direction (Stage 08, ML-001 start).

Deliberately dependency-free pure Python: the project must run on the
user's Windows PC without a heavy ML stack, and a 11-feature linear
model trains in seconds either way. Zero weight initialisation plus
full-batch gradient descent make training perfectly reproducible --
same rows in, same weights out, no RNG anywhere.

Standardisation (mean/std) is computed on the TRAINING rows only and
stored in the model; applying training statistics to test rows is the
only leakage-free option. Rows with any missing feature are unusable
for training and unpredicted (``None``) rather than imputed -- an
honest model says "I don't know" during feature warm-up.
"""
from __future__ import annotations

import math

from .features import FEATURE_NAMES

_EPOCHS = 150
_LEARNING_RATE = 0.3
_L2 = 0.001
_MIN_TRAIN_ROWS = 20


class LogisticModel:
    __slots__ = ("means", "stds", "weights", "bias", "constant", "feature_names")

    def __init__(self, means, stds, weights, bias, constant=None,
                 feature_names=FEATURE_NAMES):
        self.means = means        # tuple[float] per feature_names
        self.stds = stds          # tuple[float]; 0.0 means feature was constant
        self.weights = weights    # tuple[float] | None when constant model
        self.bias = bias
        self.constant = constant  # +1/-1 when training data had a single class
        # 0.2.36: AI5 (1m+5m) тренується на розширеному наборі ознак; моделі
        # AI1 зберігають стандартні FEATURE_NAMES (поведінка незмінна).
        self.feature_names = tuple(feature_names)


def _usable(features: dict, feature_names=FEATURE_NAMES) -> list[float] | None:
    values: list[float] = []
    for name in feature_names:
        value = features.get(name)
        if value is None:
            return None
        try:
            number = float(value)
        except (TypeError, ValueError):
            return None
        if not math.isfinite(number):
            return None
        values.append(number)
    return values


def _sigmoid(z: float) -> float:
    if z >= 0:
        return 1.0 / (1.0 + math.exp(-z))
    exp_z = math.exp(z)
    return exp_z / (1.0 + exp_z)


def train_logistic(rows: list[tuple[dict, int]], feature_names=FEATURE_NAMES) -> LogisticModel:
    """Train on (features, label ±1) rows. Deterministic; no RNG."""
    feature_names = tuple(feature_names)
    usable: list[tuple[list[float], int]] = []
    for features, label in rows:
        values = _usable(features, feature_names)
        if values is not None:
            usable.append((values, 1 if label > 0 else 0))
    if not usable:
        return LogisticModel((), (), None, 0.0, constant=1, feature_names=feature_names)
    classes = {y for _x, y in usable}
    if len(classes) == 1:
        only = next(iter(classes))
        return LogisticModel((), (), None, 0.0,
                             constant=1 if only == 1 else -1,
                             feature_names=feature_names)
    if len(usable) < _MIN_TRAIN_ROWS:
        majority = 1 if sum(y for _x, y in usable) * 2 >= len(usable) else -1
        return LogisticModel((), (), None, 0.0, constant=majority,
                             feature_names=feature_names)

    dim = len(feature_names)
    n = len(usable)
    means = [sum(x[j] for x, _y in usable) / n for j in range(dim)]
    stds = []
    for j in range(dim):
        var = sum((x[j] - means[j]) ** 2 for x, _y in usable) / n
        stds.append(math.sqrt(var))

    matrix = [
        [(x[j] - means[j]) / stds[j] if stds[j] > 0 else 0.0 for j in range(dim)]
        for x, _y in usable
    ]
    targets = [y for _x, y in usable]
    weights = [0.0] * dim
    bias = 0.0
    for _epoch in range(_EPOCHS):
        grad_w = [0.0] * dim
        grad_b = 0.0
        for xi, yi in zip(matrix, targets):
            z = bias + sum(w * v for w, v in zip(weights, xi))
            err = _sigmoid(z) - yi
            grad_b += err
            for j in range(dim):
                grad_w[j] += err * xi[j]
        for j in range(dim):
            weights[j] -= _LEARNING_RATE * (grad_w[j] / n + _L2 * weights[j])
        bias -= _LEARNING_RATE * (grad_b / n)
    return LogisticModel(tuple(means), tuple(stds), tuple(weights), bias,
                         feature_names=feature_names)


def predict_proba(model: LogisticModel, features: dict) -> float | None:
    """P(UP) or None when any feature is missing/non-finite."""
    values = _usable(features, model.feature_names)
    if values is None:
        return None
    if model.constant is not None:
        return 1.0 if model.constant > 0 else 0.0
    assert model.weights is not None
    z = model.bias
    for j, value in enumerate(values):
        if model.stds[j] > 0:
            z += model.weights[j] * ((value - model.means[j]) / model.stds[j])
    return _sigmoid(z)


def predict(model: LogisticModel, features: dict) -> int | None:
    prob = predict_proba(model, features)
    if prob is None:
        return None
    return 1 if prob >= 0.5 else -1
