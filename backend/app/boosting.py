"""Gradient-boosted shallow trees for direction (Stage 08, ML-001).

Third model family next to logistic / forest / kNN: classic gradient
boosting on the logistic loss with depth-2 regression trees and
Newton leaf values, shrinkage 0.12 over 60 rounds. Pure Python, no
new dependencies (same constraint as ``forest``: the Windows PC must
not depend on a heavy ML stack), and fully deterministic — there is
no RNG anywhere in training; split thresholds are deterministic
quantile candidates (the same trick as ``forest._best_split``), so
same rows in, same probabilities out.

The ensemble probability is ``sigmoid(F(x))`` where ``F`` starts at
the log-odds of the training base rate and each tree adds a shrunk
Newton step toward the residuals. The same Brier / log-loss /
calibration accounting as the other families therefore applies.

Honest abstention is inherited from the logistic/forest contract:
rows with any missing/non-finite feature are unpredicted (``None``),
and empty, single-class or tiny training sets degrade to a constant
majority model instead of invented trees. If no split beats the
parent SSE at the root, boosting stops immediately — a featureless
or signal-free training set yields the bare prior, honestly.
"""
from __future__ import annotations

import math

from .features import FEATURE_NAMES
from .logreg import _usable

MODEL_VERSION = "boosting-stdlib-v1"

_ROUNDS = 60
_LEARNING_RATE = 0.12
_MAX_DEPTH = 2
_MIN_LEAF = 20
_MAX_THRESHOLDS = 16
_MIN_TRAIN_ROWS = 40
_LEAF_LAMBDA = 1.0     # L2 on Newton leaves: sum_r / (sum_w + lambda)
_MAX_STEP = 4.0        # clip a single leaf step, in log-odds units
_PRIOR_CLIP = 0.01     # keep the log-odds prior finite on lopsided data
_MIN_GAIN = 1e-12
_EPS = 1e-12


class BoostingModel:
    __slots__ = ("init", "trees", "constant")

    def __init__(self, init: float = 0.0, trees=(), constant=None):
        self.init = init          # log-odds prior the rounds start from
        self.trees = trees        # tuple of nested tuples; ("leaf", step) ends a branch
        self.constant = constant  # +1/-1 when degenerate (mirrors ForestModel)


def _sigmoid(z: float) -> float:
    if z >= 0:
        return 1.0 / (1.0 + math.exp(-z))
    exp_z = math.exp(z)
    return exp_z / (1.0 + exp_z)


def _leaf_value(idxs, residuals, weights) -> float:
    """Newton step for one leaf: sum(r) / (sum(p(1-p)) + lambda), clipped."""
    sum_r = 0.0
    sum_w = 0.0
    for i in idxs:
        sum_r += residuals[i]
        sum_w += weights[i]
    value = sum_r / (sum_w + _LEAF_LAMBDA)
    return max(-_MAX_STEP, min(_MAX_STEP, value))


def _best_split(idxs, values, residuals):
    """Best (gain, feature, threshold) by SSE reduction, or None.

    Deterministic: every feature is scanned in order and candidate
    thresholds are boundary midpoints subsampled to quantile positions
    (mirrors forest), so ties always resolve the same way.
    """
    total = len(idxs)
    if total == 0:
        return None
    sum_r = 0.0
    sum_r2 = 0.0
    for i in idxs:
        r = residuals[i]
        sum_r += r
        sum_r2 += r * r
    parent_sse = sum_r2 - sum_r * sum_r / total
    dim = len(values[idxs[0]])
    best = None
    for j in range(dim):
        ordered = sorted(idxs, key=lambda i: values[i][j])
        prefix_r: list[float] = []
        prefix_r2: list[float] = []
        run_r = 0.0
        run_r2 = 0.0
        for i in ordered:
            r = residuals[i]
            run_r += r
            run_r2 += r * r
            prefix_r.append(run_r)
            prefix_r2.append(run_r2)
        boundaries = [
            k for k in range(total - 1)
            if values[ordered[k]][j] < values[ordered[k + 1]][j]
        ]
        if not boundaries:
            continue
        if len(boundaries) > _MAX_THRESHOLDS:
            chosen = {
                round(k * (len(boundaries) - 1) / (_MAX_THRESHOLDS - 1))
                for k in range(_MAX_THRESHOLDS)
            }
            boundaries = [boundaries[k] for k in sorted(chosen)]
        for k in boundaries:
            left_n = k + 1
            right_n = total - left_n
            if left_n < _MIN_LEAF or right_n < _MIN_LEAF:
                continue
            left_r = prefix_r[k]
            right_r = sum_r - left_r
            left_r2 = prefix_r2[k]
            right_r2 = sum_r2 - left_r2
            sse = (left_r2 - left_r * left_r / left_n) + (
                right_r2 - right_r * right_r / right_n)
            gain = parent_sse - sse
            if best is None or gain > best[0]:
                threshold = (values[ordered[k]][j] + values[ordered[k + 1]][j]) / 2.0
                best = (gain, j, threshold)
    return best


def _build_tree(idxs, values, residuals, weights, depth: int):
    if depth >= _MAX_DEPTH or len(idxs) < 2 * _MIN_LEAF:
        return ("leaf", _leaf_value(idxs, residuals, weights))
    split = _best_split(idxs, values, residuals)
    if split is None or split[0] <= _MIN_GAIN:
        return ("leaf", _leaf_value(idxs, residuals, weights))
    _gain, feature, threshold = split
    left = [i for i in idxs if values[i][feature] <= threshold]
    right = [i for i in idxs if values[i][feature] > threshold]
    if not left or not right:
        return ("leaf", _leaf_value(idxs, residuals, weights))
    return (
        "node", feature, threshold,
        _build_tree(left, values, residuals, weights, depth + 1),
        _build_tree(right, values, residuals, weights, depth + 1),
    )


def _tree_value(tree, values: list[float]) -> float:
    node = tree
    while node[0] == "node":
        _tag, feature, threshold, left, right = node
        node = left if values[feature] <= threshold else right
    return node[1]


def train_boosting(rows: list[tuple[dict, int]]) -> BoostingModel:
    """Train on (features, label ±1) rows. Deterministic; no RNG."""
    values: list[list[float]] = []
    targets: list[int] = []
    for features, label in rows:
        usable = _usable(features)
        if usable is not None:
            values.append(usable)
            targets.append(1 if label > 0 else 0)
    if not values:
        return BoostingModel(constant=1)
    classes = set(targets)
    if len(classes) == 1:
        only = next(iter(classes))
        return BoostingModel(constant=1 if only == 1 else -1)
    if len(values) < _MIN_TRAIN_ROWS:
        majority = 1 if sum(targets) * 2 >= len(values) else -1
        return BoostingModel(constant=majority)

    n = len(values)
    prior = min(max(sum(targets) / n, _PRIOR_CLIP), 1.0 - _PRIOR_CLIP)
    init = math.log(prior / (1.0 - prior))
    scores = [init] * n
    idxs = list(range(n))
    trees = []
    for _round in range(_ROUNDS):
        residuals: list[float] = []
        weights: list[float] = []
        for i in range(n):
            p = _sigmoid(scores[i])
            residuals.append(targets[i] - p)
            weights.append(max(p * (1.0 - p), _EPS))
        tree = _build_tree(idxs, values, residuals, weights, 0)
        if tree[0] == "leaf":
            break  # no split beats the parent: keep the bare prior, honestly
        trees.append(tree)
        for i in range(n):
            scores[i] += _LEARNING_RATE * _tree_value(tree, values[i])
    return BoostingModel(init=init, trees=tuple(trees))


def predict_proba(model: BoostingModel, features: dict) -> float | None:
    """P(UP) = sigmoid(init + lr * sum of tree steps), or None if unusable."""
    values = _usable(features)
    if values is None:
        return None
    if model.constant is not None:
        return 1.0 if model.constant > 0 else 0.0
    score = model.init
    for tree in model.trees:
        score += _LEARNING_RATE * _tree_value(tree, values)
    return _sigmoid(score)


def predict(model: BoostingModel, features: dict) -> int | None:
    prob = predict_proba(model, features)
    if prob is None:
        return None
    return 1 if prob >= 0.5 else -1
