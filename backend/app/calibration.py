"""Probability calibration correction — Platt scaling (CAL-001 completion).

0.1.109 measured calibration honestly (reliability bins, log-loss) but
never *corrected* anything. This module fits the classic two-parameter
Platt map

    p' = sigmoid(a * logit(p) + b)

on out-of-sample (probability, actual) pairs and reports its effect the
only honest way available here: chronologically split the pairs, fit on
the FIRST half, and measure log-loss / Brier / ECE on the SECOND half
before vs after. Params fitted on the first half are the ones with a
provenance; params fitted on ALL pairs are reported separately as a
``suggested`` correction for future predictions, never silently mixed
into the evaluation.

Dependency-free and deterministic, same style as ``logreg``: full-batch
gradient descent from the identity (a=1, b=0), no RNG — same pairs in,
same correction out. Degenerate inputs (too few pairs, single-class
outcomes) yield ``None`` rather than invented numbers.
"""
from __future__ import annotations

import math

_EPOCHS = 300
_LEARNING_RATE = 0.5
_L2 = 0.0001          # shrinks `a` toward the identity (a=1), not toward 0
_MIN_FIT_ROWS = 10
MIN_TOTAL_ROWS = 60   # 30 to fit + 30 to judge, minimum for a split-half claim
_CLIP = 1e-6


def _sigmoid(z: float) -> float:
    if z >= 0:
        return 1.0 / (1.0 + math.exp(-z))
    exp_z = math.exp(z)
    return exp_z / (1.0 + exp_z)


def _logit(p: float) -> float:
    clipped = min(max(p, _CLIP), 1.0 - _CLIP)
    return math.log(clipped / (1.0 - clipped))


def fit_platt(pairs: list[tuple[float, int]], *,
              epochs: int = _EPOCHS, learning_rate: float = _LEARNING_RATE,
              l2: float = _L2) -> tuple[float, float] | None:
    """Fit (a, b) of ``sigmoid(a*logit(p) + b)`` on (prob, actual01) pairs."""
    usable = [(float(p), 1 if actual > 0 else 0) for p, actual in pairs
              if isinstance(p, (int, float)) and math.isfinite(float(p))]
    if len(usable) < _MIN_FIT_ROWS:
        return None
    if len({actual for _p, actual in usable}) < 2:
        return None  # single-class outcomes: nothing to calibrate against
    xs = [_logit(p) for p, _a in usable]
    ys = [actual for _p, actual in usable]
    n = len(usable)
    a, b = 1.0, 0.0  # identity start: little data -> stays near "no correction"
    for _epoch in range(epochs):
        grad_a = grad_b = 0.0
        for x, y in zip(xs, ys):
            err = _sigmoid(a * x + b) - y
            grad_a += err * x
            grad_b += err
        a -= learning_rate * (grad_a / n + l2 * (a - 1.0))
        b -= learning_rate * (grad_b / n)
    return (round(a, 4), round(b, 4))


def apply_platt(params: tuple[float, float], probability: float) -> float:
    """Map a raw P(UP) through fitted Platt params."""
    a, b = params
    return _sigmoid(a * _logit(float(probability)) + b)


def probability_metrics(pairs: list[tuple[float, int]]) -> dict:
    """Log-loss / Brier / ECE for (prob, actual01) pairs (empty-safe)."""
    if not pairs:
        return {"log_loss": None, "brier": None, "ece": None, "rows": 0}
    log_loss_sum = 0.0
    brier_sum = 0.0
    buckets: list[list[tuple[float, int]]] = [[] for _ in range(10)]
    for prob, raw_actual in pairs:
        actual = 1 if raw_actual > 0 else 0
        clipped = min(max(float(prob), 1e-15), 1.0 - 1e-15)
        log_loss_sum += -(math.log(clipped) if actual else math.log(1.0 - clipped))
        brier_sum += (float(prob) - actual) ** 2
        buckets[min(9, max(0, int(float(prob) * 10)))].append((float(prob), actual))
    ece = 0.0
    total = len(pairs)
    for bucket in buckets:
        if not bucket:
            continue
        mean_prob = sum(p for p, _a in bucket) / len(bucket)
        rate = sum(a for _p, a in bucket) / len(bucket)
        ece += (len(bucket) / total) * abs(mean_prob - rate)
    return {
        "log_loss": round(log_loss_sum / total, 4),
        "brier": round(brier_sum / total, 4),
        "ece": round(ece, 4),
        "rows": total,
    }


def calibration_correction(pairs: list[tuple[float, int]]) -> dict | None:
    """Honest split-half Platt report over chronological (prob, actual) pairs.

    Fits on the first half, judges on the second; also returns params
    fitted on all pairs as ``suggested_*`` for future live use. ``None``
    when there is not enough evidence for either claim.
    """
    usable = [(float(p), 1 if actual > 0 else 0) for p, actual in pairs
              if isinstance(p, (int, float)) and math.isfinite(float(p))]
    if len(usable) < MIN_TOTAL_ROWS:
        return None
    if len({actual for _p, actual in usable}) < 2:
        return None
    midpoint = len(usable) // 2
    fit_half, eval_half = usable[:midpoint], usable[midpoint:]
    params = fit_platt(fit_half)
    if params is None:
        return None
    suggested = fit_platt(usable) or params
    raw = probability_metrics(eval_half)
    calibrated = probability_metrics(
        [(apply_platt(params, p), actual) for p, actual in eval_half])
    return {
        "method": "platt_split_half",
        "fit_rows": len(fit_half),
        "eval_rows": len(eval_half),
        "eval_log_loss_raw": raw["log_loss"],
        "eval_log_loss_calibrated": calibrated["log_loss"],
        "eval_brier_raw": raw["brier"],
        "eval_brier_calibrated": calibrated["brier"],
        "eval_ece_raw": raw["ece"],
        "eval_ece_calibrated": calibrated["ece"],
        "platt_a": params[0],
        "platt_b": params[1],
        "suggested_a": suggested[0],
        "suggested_b": suggested[1],
    }
