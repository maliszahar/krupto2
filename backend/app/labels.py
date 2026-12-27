"""Triple-barrier labeling (Stage 08, LABEL-001).

For every bar, a hypothetical long entry at that bar's close is scored
against three barriers over the next ``vertical_bars`` bars:

- take-profit barrier at ``close * (1 + tp_mult * atr_pct)``;
- stop-loss barrier at ``close * (1 - sl_mult * atr_pct)``;
- vertical barrier after ``vertical_bars`` bars.

``atr_pct`` is the causal ``atr_pct_14`` feature known at the entry
bar (mean range fraction of the last 14 bars), so barrier widths scale
with the volatility actually observed at decision time.

Outcomes:

- ``TP_FIRST`` — a later bar's high reaches the TP barrier first;
- ``SL_FIRST`` — a later bar's low reaches the SL barrier first;
- ``AMBIGUOUS`` — one bar touches both barriers (OHLC order inside the
  bar is unknowable, so guessing would fabricate an outcome);
- ``TIMEOUT`` — neither barrier is touched within the vertical window;
  the realised return is the close-to-close return at the vertical bar.

Rows that cannot be labeled honestly are excluded and counted, never
guessed: missing/zero ATR at entry, fewer than ``vertical_bars`` future
bars, or a gap in the open-time grid inside the lookahead window (when
``step_ms`` is given). Labels are research annotations computed from
future bars — they must never be used as features for their own row.
"""
from __future__ import annotations

import math

from .features import FeatureError, compute_features

LABEL_NAMES = ("TP_FIRST", "SL_FIRST", "TIMEOUT", "AMBIGUOUS")
LABEL_VERSION = "triple-barrier-v1"
DEFAULT_TP_MULT = 2.0
DEFAULT_SL_MULT = 1.0
DEFAULT_VERTICAL_BARS = 30
_MAX_VERTICAL_BARS = 240
_MAX_MULT = 10.0


class LabelError(ValueError):
    """Triple-barrier labeling cannot run honestly on this series."""


def _valid_multiplier(name: str, value) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise LabelError(f"{name} має бути числом (кратність ATR), не {value!r}.")
    number = float(value)
    if not math.isfinite(number) or not 0 < number <= _MAX_MULT:
        raise LabelError(f"{name} має бути скінченним і в межах (0, {_MAX_MULT}].")
    return number


def _valid_vertical(value) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= _MAX_VERTICAL_BARS:
        raise LabelError(f"Вертикальний бар'єр має бути цілим від 1 до {_MAX_VERTICAL_BARS}.")
    return value


def _series_values(columns: dict, name: str) -> list[float]:
    values: list[float] = []
    for i, value in enumerate(columns.get(name) or []):
        try:
            number = float(value)
        except (TypeError, ValueError) as exc:
            raise LabelError(f"Нечислове значення {name} у рядку {i}.") from exc
        if not math.isfinite(number) or number <= 0:
            raise LabelError(f"Рядок {i}: {name} не скінченне або ≤ 0.")
        values.append(number)
    return values


def empty_label_summary(rows_total: int = 0) -> dict:
    """Zeroed summary for series that cannot/should not be labeled."""
    return {
        "version": LABEL_VERSION,
        "tp_mult": DEFAULT_TP_MULT,
        "sl_mult": DEFAULT_SL_MULT,
        "vertical_bars": DEFAULT_VERTICAL_BARS,
        "rows_total": rows_total,
        "labeled_rows": 0,
        "excluded": {
            "missing_atr": 0,
            "zero_atr": 0,
            "insufficient_future": 0,
            "gap_in_lookahead": 0,
        },
        "counts": {name: 0 for name in LABEL_NAMES},
        "counts_pct": {name: 0.0 for name in LABEL_NAMES},
    }


def label_columns(columns: dict, *, tp_mult=DEFAULT_TP_MULT, sl_mult=DEFAULT_SL_MULT,
                  vertical_bars=DEFAULT_VERTICAL_BARS, step_ms: int | None = None,
                  feature_rows: list[dict] | None = None) -> dict:
    """Label every row of one series; returns summary counts + the labels.

    ``feature_rows`` may be supplied by callers that already computed the
    causal features for exactly these columns (dataset builds), so the
    features are not computed twice. When supplied, they must be the
    :func:`backend.app.features.compute_features` output for the same
    columns and ``step_ms`` segmentation.
    """
    tp = _valid_multiplier("tp_mult", tp_mult)
    sl = _valid_multiplier("sl_mult", sl_mult)
    vertical = _valid_vertical(vertical_bars)
    closes = _series_values(columns, "close")
    highs = _series_values(columns, "high")
    lows = _series_values(columns, "low")
    opens = columns.get("open_time_ms") or []
    n = len(closes)
    if not (len(highs) == len(lows) == n):
        raise LabelError("Колонки OHLC різної довжини — мітки не рахуються.")
    if step_ms is not None and len(opens) != n:
        raise LabelError("Колонка open_time_ms не відповідає довжині серії — мітки не рахуються.")
    for i in range(n):
        if highs[i] < lows[i]:
            raise LabelError(f"Рядок {i}: high < low — мітки не рахуються.")
    if feature_rows is None:
        try:
            feature_rows = compute_features(columns, step_ms=step_ms)
        except (FeatureError, KeyError, TypeError, ValueError) as exc:
            raise LabelError(f"Не вдалося обчислити ознаки для міток: {exc}") from exc
    elif len(feature_rows) != n:
        raise LabelError("Надані ознаки не відповідають довжині серії — мітки не рахуються.")
    bad_step = [False] * n
    if step_ms is not None:
        for j in range(1, n):
            bad_step[j] = int(opens[j]) - int(opens[j - 1]) != step_ms

    labels: list[dict] = []
    excluded = {
        "missing_atr": 0,
        "zero_atr": 0,
        "insufficient_future": 0,
        "gap_in_lookahead": 0,
    }
    counts = {name: 0 for name in LABEL_NAMES}
    for i, row in enumerate(feature_rows):
        atr = row["features"].get("atr_pct_14")
        if atr is None:
            excluded["missing_atr"] += 1
            continue
        if atr == 0:
            excluded["zero_atr"] += 1
            continue
        if i + vertical >= n:
            excluded["insufficient_future"] += 1
            continue
        entry = closes[i]
        tp_price = entry * (1.0 + tp * atr)
        sl_price = entry * (1.0 - sl * atr)
        outcome = None
        touch_index = None
        gap = False
        for j in range(i + 1, i + vertical + 1):
            if bad_step[j]:
                gap = True
                break
            hit_tp = highs[j] >= tp_price
            hit_sl = lows[j] <= sl_price
            if hit_tp and hit_sl:
                outcome, touch_index = "AMBIGUOUS", j
                break
            if hit_tp:
                outcome, touch_index = "TP_FIRST", j
                break
            if hit_sl:
                outcome, touch_index = "SL_FIRST", j
                break
        if gap:
            excluded["gap_in_lookahead"] += 1
            continue
        if outcome is None:
            outcome, touch_index = "TIMEOUT", i + vertical
        counts[outcome] += 1
        labels.append({
            "index": i,
            "label": outcome,
            "touch_index": touch_index,
            "bars_held": touch_index - i,
            "realized_return_pct": round((closes[touch_index] / entry - 1.0) * 100, 4),
            "atr_pct": atr,
            "tp_price": tp_price,
            "sl_price": sl_price,
        })
    labeled = len(labels)
    return {
        "version": LABEL_VERSION,
        "tp_mult": tp,
        "sl_mult": sl,
        "vertical_bars": vertical,
        "rows_total": n,
        "labeled_rows": labeled,
        "excluded": excluded,
        "counts": counts,
        "counts_pct": {
            name: (round(counts[name] / labeled * 100, 2) if labeled else 0.0)
            for name in LABEL_NAMES
        },
        "labels": labels,
    }


def summarize_triple_barrier(report: dict) -> dict:
    """API summary: the labeling report without the per-row label list."""
    return {key: value for key, value in report.items() if key != "labels"}

