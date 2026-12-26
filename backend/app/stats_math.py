"""Small honest-statistics helpers (STAT-003).

A bare accuracy percentage hides how much evidence stands behind it:
53% on 458 scored forecasts and 53% on 20 are very different claims.
The Wilson score interval keeps that visible without any statistics
library — ``prediction_log`` and ``coin_stats`` both use it.
"""
from __future__ import annotations

import math

_Z_95 = 1.96


def wilson_ci95_pct(correct: int, scored: int) -> list[float] | None:
    """95% Wilson score interval for ``correct/scored``, in percent.

    Rounded to one decimal. ``None`` when nothing was scored yet — an
    interval needs data; a missing interval must stay visibly missing.
    """
    if scored <= 0:
        return None
    n = float(scored)
    p = correct / n
    denom = 1.0 + _Z_95 * _Z_95 / n
    center = (p + _Z_95 * _Z_95 / (2.0 * n)) / denom
    half = _Z_95 * math.sqrt(
        max(0.0, p * (1.0 - p) / n + _Z_95 * _Z_95 / (4.0 * n * n))) / denom
    low = max(0.0, center - half) * 100.0
    high = min(1.0, center + half) * 100.0
    return [round(low, 1), round(high, 1)]
