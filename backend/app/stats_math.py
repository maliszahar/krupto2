"""Small honest-statistics helpers (STAT-003).

A bare accuracy percentage hides how much evidence stands behind it:
53% on 458 scored forecasts and 53% on 20 are very different claims.
The Wilson score interval keeps that visible without any statistics
library — ``prediction_log`` and ``coin_stats`` both use it.
"""
from __future__ import annotations

import math
from statistics import NormalDist

_Z_95 = 1.96

# STAT-003 completion (0.2.11): family-wise (multiple-testing) accounting.
# Scanning hundreds of coins and then admiring the best-looking ones
# guarantees false "discoveries": at alpha=0.05 a pure coin-flip coin
# looks significant 5% of the time, so 529 scanned coins EXPECT ~26
# false positives. The Bonferroni correction prices that in by testing
# each coin at alpha/family instead of alpha.
ALPHA = 0.05
_NORMAL = NormalDist()


def _wilson_interval(p: float, n: float, z: float) -> list[float] | None:
    """Wilson score interval for proportion ``p`` over ``n`` trials, in %."""
    if n <= 0:
        return None
    denom = 1.0 + z * z / n
    center = (p + z * z / (2.0 * n)) / denom
    half = z * math.sqrt(
        max(0.0, p * (1.0 - p) / n + z * z / (4.0 * n * n))) / denom
    low = max(0.0, center - half) * 100.0
    high = min(1.0, center + half) * 100.0
    return [round(low, 1), round(high, 1)]


def wilson_ci_pct(correct: int, scored: int, z: float) -> list[float] | None:
    """Wilson score interval for ``correct/scored`` at critical value ``z``."""
    if scored <= 0:
        return None
    return _wilson_interval(correct / scored, float(scored), z)


def wilson_ci95_pct(correct: int, scored: int) -> list[float] | None:
    """95% Wilson score interval for ``correct/scored``, in percent.

    Rounded to one decimal. ``None`` when nothing was scored yet — an
    interval needs data; a missing interval must stay visibly missing.
    """
    return wilson_ci_pct(correct, scored, _Z_95)


def bonferroni_z(family_size: int, alpha: float = ALPHA) -> float:
    """Two-sided critical value for ``alpha / family_size`` per test.

    ``family_size`` counts how many hypotheses are being scanned at
    once (e.g. coins with scored forecasts). One test → the usual
    1.96; 529 tests → z ≈ 3.90, a much wider interval to clear.
    """
    if family_size <= 1:
        return _Z_95
    tail = alpha / (2.0 * float(family_size))
    return round(_NORMAL.inv_cdf(1.0 - tail), 4)


def adjusted_ci95_pct(correct: int, scored: int,
                      family_size: int) -> list[float] | None:
    """95% Wilson interval after Bonferroni correction for ``family_size`` tests."""
    if scored <= 0:
        return None
    return wilson_ci_pct(correct, scored, bonferroni_z(family_size))


def effective_ci95_pct(correct: int, scored: int, effective_n: int,
                       z: float = _Z_95) -> list[float] | None:
    """95% Wilson interval priced at the EFFECTIVE sample size (RA-03).

    Pooled per-coin accuracy sums every strategy's verdict on the same
    candles: 160 scored records can be 40 bars x 4 models whose errors
    are strongly correlated, so the honest denominator is the number of
    distinct bars, not the number of records. The interval keeps the
    observed rate ``correct/scored`` but prices its uncertainty at
    ``effective_n`` trials. ``effective_n`` above ``scored`` collapses
    to the plain interval; non-positive inputs stay ``None``.
    """
    if scored <= 0 or effective_n <= 0:
        return None
    n_eff = min(float(effective_n), float(scored))
    return _wilson_interval(correct / scored, n_eff, z)


def effective_adjusted_ci95_pct(correct: int, scored: int, effective_n: int,
                                family_size: int) -> list[float] | None:
    """Bonferroni-adjusted interval at the effective sample size (RA-03)."""
    if scored <= 0 or effective_n <= 0:
        return None
    return effective_ci95_pct(correct, scored, effective_n,
                              bonferroni_z(family_size))


def ci_excludes_pct(interval: list[float] | None, pct: float = 50.0) -> bool:
    """True when the interval lies entirely on one side of ``pct``."""
    if not interval:
        return False
    return interval[0] > pct or interval[1] < pct


def confidence_level(scored: int) -> dict:
    """Рівень статистичної довіри за кількістю ОЦІНЕНИХ прогнозів (0.2.82).

    <100 — недостатньо даних (заборонено коронувати «надійних»);
    100–499 — попередній результат; 500–1999 — перевірена статистика;
    ≥2000 — висока статистична довіра. ``rank`` — для сортування/фільтрів.
    """
    n = int(scored or 0)
    if n >= 2000:
        key, label, rank = "high", "Висока довіра", 3
    elif n >= 500:
        key, label, rank = "verified", "Перевірена статистика", 2
    elif n >= 100:
        key, label, rank = "preliminary", "Попередній результат", 1
    else:
        key, label, rank = "insufficient", "Недостатньо даних", 0
    return {"key": key, "label": label, "rank": rank, "scored": n}
