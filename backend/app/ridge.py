"""AI4 — ridge regression for the expected forward move, in percent.

The three direction models (logistic / forest / k-NN) answer only
"up or down, and with what probability". AI4 answers the other half of
the question the user actually asks: *how far*, at least roughly. It
trains on exactly the same causal features and the same chronological
train part, but its target is the signed forward return over the
horizon, in percent (``+0.8`` means "expected about +0.8% in ``horizon``
bars", ``-0.5`` means "expected about -0.5%"). The sign of the
prediction is also its direction call, so it can sit in the same arena
and journal as AI1–AI3 — as its own record kind: no probability (it
never claimed one), but ``predicted_return_pct`` / ``actual_return_pct``.

Pure stdlib, deterministic closed form: standardise features with
train-only statistics (same leakage rule as the logistic model), centre
the target on its train mean, then solve the ridge normal equations
with Gaussian elimination. No RNG anywhere: same rows in, same weights
out. Rows with any missing/non-finite feature abstain (``None``), and
tiny/empty training sets degrade to predicting the train mean return
(or 0.0 when there is nothing at all) — an honest "about average".
"""
from __future__ import annotations

import math

from .features import FEATURE_NAMES
from .logreg import _usable

MODEL_VERSION = "ridge-return-stdlib-v1"
_RIDGE_LAMBDA = 0.01  # on the XTX/n scale; shrinks collinear feature weights
_MIN_TRAIN_ROWS = 20


class RidgeModel:
    __slots__ = ("means", "stds", "weights", "bias", "constant", "feature_names")

    def __init__(self, means, stds, weights, bias, constant=None,
                 feature_names=FEATURE_NAMES) -> None:
        # ``bias`` is the train target mean (intercept); ``constant`` is
        # the degenerate prediction in percent when weights are unusable.
        self.means = means
        self.stds = stds
        self.weights = weights
        self.bias = bias
        self.constant = constant
        # 0.2.36: AI5 тренується на 1m+5m ознаках; AI4 — стандартні.
        self.feature_names = tuple(feature_names)


def _solve_linear(matrix: list[list[float]], vector: list[float]) -> list[float] | None:
    """Solve ``matrix @ x = vector`` by Gauss-Jordan with partial pivoting."""
    n = len(vector)
    aug = [list(matrix[i]) + [vector[i]] for i in range(n)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(aug[r][col]))
        if abs(aug[pivot][col]) < 1e-12:
            return None
        aug[col], aug[pivot] = aug[pivot], aug[col]
        pivot_value = aug[col][col]
        for j in range(col, n + 1):
            aug[col][j] /= pivot_value
        for row in range(n):
            if row == col:
                continue
            factor = aug[row][col]
            if factor:
                for j in range(col, n + 1):
                    aug[row][j] -= factor * aug[col][j]
    return [aug[i][n] for i in range(n)]


def train_ridge(rows: list[tuple[dict, float]], feature_names=FEATURE_NAMES) -> RidgeModel:
    """Train on (features, forward return in percent) rows. Deterministic."""
    feature_names = tuple(feature_names)
    usable: list[tuple[list[float], float]] = []
    for features, target in rows:
        values = _usable(features, feature_names)
        if values is None:
            continue
        try:
            pct = float(target)
        except (TypeError, ValueError):
            continue
        if math.isfinite(pct):
            usable.append((values, pct))
    if not usable:
        return RidgeModel((), (), None, 0.0, constant=0.0, feature_names=feature_names)
    target_mean = sum(y for _x, y in usable) / len(usable)
    if len(usable) < _MIN_TRAIN_ROWS:
        return RidgeModel((), (), None, target_mean, constant=target_mean,
                          feature_names=feature_names)

    dim = len(feature_names)
    n = len(usable)
    means = [sum(x[j] for x, _y in usable) / n for j in range(dim)]
    stds = []
    for j in range(dim):
        var = sum((x[j] - means[j]) ** 2 for x, _y in usable) / n
        stds.append(math.sqrt(var))
    matrix_xtx = [[0.0] * dim for _ in range(dim)]
    vector_xty = [0.0] * dim
    for values, pct in usable:
        centred = [(values[j] - means[j]) / stds[j] if stds[j] > 0 else 0.0
                   for j in range(dim)]
        error = pct - target_mean
        for j in range(dim):
            vector_xty[j] += centred[j] * error
            for k in range(dim):
                matrix_xtx[j][k] += centred[j] * centred[k]
    for j in range(dim):
        matrix_xtx[j][j] += _RIDGE_LAMBDA * n
    weights = _solve_linear(matrix_xtx, vector_xty)
    if weights is None:
        return RidgeModel((), (), None, target_mean, constant=target_mean,
                          feature_names=feature_names)
    return RidgeModel(tuple(means), tuple(stds), tuple(weights), target_mean,
                      feature_names=feature_names)


def predict_return_pct(model: RidgeModel, features: dict) -> float | None:
    """Expected forward return in percent, or None for unusable features."""
    values = _usable(features, model.feature_names)
    if values is None:
        return None
    if model.constant is not None:
        return float(model.constant)
    assert model.weights is not None
    prediction = model.bias
    for j, value in enumerate(values):
        if model.stds[j] > 0:
            prediction += model.weights[j] * ((value - model.means[j]) / model.stds[j])
    return prediction if math.isfinite(prediction) else None
