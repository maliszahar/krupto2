"""Tiny deterministic random forest for direction (Stage 08, ML-001).

Second model family next to the stdlib logistic regression: an ensemble
of shallow CART trees over bootstrap samples with a random feature
subset per split. Pure Python, no new dependencies (the Windows PC must
not depend on a heavy ML stack), and fully deterministic for a fixed
seed — same rows in, same forest out. The ensemble probability is the
mean leaf probability across trees, so the same Brier/calibration
accounting as the logistic model applies.

Honest abstention is inherited from the logistic contract: rows with
any missing/non-finite feature are unpredicted (``None``), and tiny or
single-class training sets degrade to a constant majority model.
"""
from __future__ import annotations

import random

from .features import FEATURE_NAMES
from .logreg import _usable

MODEL_VERSION = "forest-stdlib-v1"

_TREES = 25
_MAX_DEPTH = 6
_MIN_LEAF = 15
_FEATURES_PER_SPLIT = 3
_MAX_THRESHOLDS = 24
_MIN_TRAIN_ROWS = 40
_SEED = 12345


class ForestModel:
    __slots__ = ("trees", "constant")

    def __init__(self, trees=(), constant=None):
        self.trees = trees  # tuple of nested tuples; ("leaf", prob) ends a branch
        self.constant = constant  # +1/-1 when degenerate (mirrors LogisticModel)


def _gini(pos: int, total: int) -> float:
    if total == 0:
        return 0.0
    p = pos / total
    return 2.0 * p * (1.0 - p)


def _best_split(rows: list, rng: random.Random):
    """Best (gain, feature, threshold) over a random feature subset, or None."""
    total = len(rows)
    pos_total = sum(y for _x, y in rows)
    parent = _gini(pos_total, total) * total
    dim = len(FEATURE_NAMES)
    best = None
    for j in rng.sample(range(dim), min(_FEATURES_PER_SPLIT, dim)):
        ordered = sorted(rows, key=lambda r: r[0][j])
        prefix_pos: list[int] = []
        running = 0
        for _x, y in ordered:
            running += y
            prefix_pos.append(running)
        boundaries = [
            i for i in range(total - 1)
            if ordered[i][0][j] < ordered[i + 1][0][j]
        ]
        if not boundaries:
            continue
        if len(boundaries) > _MAX_THRESHOLDS:
            chosen = {
                round(k * (len(boundaries) - 1) / (_MAX_THRESHOLDS - 1))
                for k in range(_MAX_THRESHOLDS)
            }
            boundaries = [boundaries[i] for i in sorted(chosen)]
        for i in boundaries:
            left_total = i + 1
            right_total = total - left_total
            if left_total < _MIN_LEAF or right_total < _MIN_LEAF:
                continue
            left_pos = prefix_pos[i]
            right_pos = pos_total - left_pos
            weighted = (
                left_total * _gini(left_pos, left_total)
                + right_total * _gini(right_pos, right_total)
            )
            gain = parent - weighted
            if best is None or gain > best[0]:
                threshold = (ordered[i][0][j] + ordered[i + 1][0][j]) / 2.0
                best = (gain, j, threshold)
    return best


def _build_tree(rows: list, rng: random.Random, depth: int):
    total = len(rows)
    pos = sum(y for _x, y in rows)
    prob = pos / total if total else 0.0
    if depth >= _MAX_DEPTH or total < 2 * _MIN_LEAF or pos == 0 or pos == total:
        return ("leaf", prob)
    split = _best_split(rows, rng)
    if split is None or split[0] <= 1e-12:
        return ("leaf", prob)
    _gain, feature, threshold = split
    left = [(x, y) for x, y in rows if x[feature] <= threshold]
    right = [(x, y) for x, y in rows if x[feature] > threshold]
    if not left or not right:
        return ("leaf", prob)
    return (
        "node", feature, threshold,
        _build_tree(left, rng, depth + 1),
        _build_tree(right, rng, depth + 1),
    )


def train_forest(rows: list[tuple[dict, int]], seed: int = _SEED) -> ForestModel:
    """Train on (features, label ±1) rows. Deterministic for a fixed seed."""
    usable: list[tuple[list[float], int]] = []
    for features, label in rows:
        values = _usable(features)
        if values is not None:
            usable.append((values, 1 if label > 0 else 0))
    if not usable:
        return ForestModel(constant=1)
    classes = {y for _x, y in usable}
    if len(classes) == 1:
        only = next(iter(classes))
        return ForestModel(constant=1 if only == 1 else -1)
    if len(usable) < _MIN_TRAIN_ROWS:
        majority = 1 if sum(y for _x, y in usable) * 2 >= len(usable) else -1
        return ForestModel(constant=majority)
    rng = random.Random(seed)
    trees = []
    for _ in range(_TREES):
        sample = [usable[rng.randrange(len(usable))] for _ in range(len(usable))]
        trees.append(_build_tree(sample, rng, 0))
    return ForestModel(trees=tuple(trees))


def _tree_probability(tree, values: list[float]) -> float:
    node = tree
    while node[0] == "node":
        _tag, feature, threshold, left, right = node
        node = left if values[feature] <= threshold else right
    return node[1]


def predict_proba(model: ForestModel, features: dict) -> float | None:
    """P(UP) as the mean leaf probability, or None when features are unusable."""
    values = _usable(features)
    if values is None:
        return None
    if model.constant is not None:
        return 1.0 if model.constant > 0 else 0.0
    if not model.trees:
        return None
    return sum(_tree_probability(tree, values) for tree in model.trees) / len(model.trees)


def predict(model: ForestModel, features: dict) -> int | None:
    prob = predict_proba(model, features)
    if prob is None:
        return None
    return 1 if prob >= 0.5 else -1
