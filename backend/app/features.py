"""Causal feature engineering shared by offline datasets and the future
online path (Stage 07 step 4, DATA-005).

One implementation (:func:`compute_features`) serves both callers the
spec demands parity between:

- *offline*: dataset builds over verified Parquet columns;
- *online* (later stages): the still-forming candle is never an input —
  only closed candles enter, exactly like the history store accepts.

Causality invariant: the feature row for bar ``i`` depends only on bars
``0..i``. Computing features on a prefix of the series must reproduce
the same values for the shared indices bit-for-bit — the test suite
pins this, which is what makes online/offline parity more than a
promise. Each row also carries ``received_at_ms`` (``available_at``):
features are *computed* at bar close but may only be *used* from the
moment the candle was received.

Warm-up: a feature is ``None`` until its window has enough closed bars
(no partial-window values pretending to be the real thing).
Conventions: standard deviations are population (ddof=0); RSI-14 uses
Wilder smoothing with avg_gain == avg_loss == 0 → 50.0 and
avg_loss == 0 < avg_gain → 100.0; EMA gap is reported from bar 25 even
though the EMAs themselves are seeded at bar 0.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone

# Same eight columns the dataset validator requires (dataset.EXPECTED_COLUMNS);
# duplicated here to avoid a circular import — a unit test pins them equal.
_REQUIRED_COLUMNS = (
    "open_time_ms", "close_time_ms", "open", "high", "low", "close",
    "volume", "received_at",
)

FEATURE_NAMES = (
    "ret_1", "ret_3", "ret_5", "ret_15",
    "vol_15", "ma_z_20", "range_pct", "atr_pct_14", "vol_z_20",
    "rsi_14", "ema_gap_12_26",
)


class FeatureError(ValueError):
    """Feature input columns are malformed for computation."""


def _received_at_ms(value) -> int | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return int(value.timestamp() * 1000)
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _mean(values: list[float]) -> float:
    return sum(values) / len(values)


def _pstd(values: list[float], mean: float) -> float:
    return math.sqrt(sum((v - mean) ** 2 for v in values) / len(values))


def compute_features(columns: dict, *, step_ms: int | None = None) -> list[dict]:
    """Compute causal features for every bar of one series.

    ``columns`` maps the eight dataset column names to equal-length
    lists (ints/floats/datetimes — the same shapes the Parquet loader
    and the dataset validator use). Returns one dict per bar:
    ``{index, open_time_ms, close_time_ms, received_at_ms, features}``
    where ``features`` maps every name in :data:`FEATURE_NAMES` to a
    float or ``None`` (warm-up / zero-variance window).

    AUD-07: when ``step_ms`` is given (dataset builds pass the interval
    grid), the series is split into contiguous segments wherever the
    open-time diff differs from the step; every rolling/EMA/RSI window
    restarts per segment, so features never silently span a gap.
    Single-bar features (range_pct) are still reported at seams.
    """
    missing = [c for c in _REQUIRED_COLUMNS if c not in columns]
    if missing:
        raise FeatureError(f"Відсутні колонки для ознак: {', '.join(missing)}")
    lengths = {len(columns[c]) for c in _REQUIRED_COLUMNS}
    if len(lengths) > 1:
        raise FeatureError("Колонки різної довжини — ознаки не рахуються.")
    rows = lengths.pop() if lengths else 0

    closes: list[float] = []
    highs: list[float] = []
    lows: list[float] = []
    volumes: list[float] = []
    for i in range(rows):
        try:
            close = float(columns["close"][i])
            high = float(columns["high"][i])
            low = float(columns["low"][i])
            volume = float(columns["volume"][i])
        except (TypeError, ValueError) as exc:
            raise FeatureError(f"Нечислове значення у рядку {i}.") from exc
        if not all(math.isfinite(v) for v in (close, high, low, volume)) or close <= 0:
            raise FeatureError(
                f"Рядок {i}: ціна/обсяг не скінченні або ціна ≤ 0 — ознаки не рахуються; "
                "спочатку виправте/переекспортуйте серію."
            )
        closes.append(close)
        highs.append(high)
        lows.append(low)
        volumes.append(volume)

    log_returns: list[float | None] = [None] * rows
    for i in range(1, rows):
        log_returns[i] = math.log(closes[i] / closes[i - 1])

    range_pcts = [(highs[i] - lows[i]) / closes[i] for i in range(rows)]

    # EMA seeds at bar 0 with the first close (standard, documented above).
    alpha_fast = 2.0 / 13.0
    alpha_slow = 2.0 / 27.0
    ema_fast: list[float] = []
    ema_slow: list[float] = []
    for i in range(rows):
        if i == 0:
            ema_fast.append(closes[0])
            ema_slow.append(closes[0])
        else:
            ema_fast.append(alpha_fast * closes[i] + (1 - alpha_fast) * ema_fast[-1])
            ema_slow.append(alpha_slow * closes[i] + (1 - alpha_slow) * ema_slow[-1])

    # Wilder RSI-14: SMA seed over diffs 1..14, then Wilder smoothing.
    rsi_values: list[float | None] = [None] * rows
    if rows > 14:
        gains = [max(closes[i] - closes[i - 1], 0.0) for i in range(1, 15)]
        losses = [max(closes[i - 1] - closes[i], 0.0) for i in range(1, 15)]
        avg_gain = _mean(gains)
        avg_loss = _mean(losses)

        def _rsi(g: float, l: float) -> float:
            if l == 0:
                return 50.0 if g == 0 else 100.0
            return 100.0 - 100.0 / (1.0 + g / l)

        rsi_values[14] = _rsi(avg_gain, avg_loss)
        for i in range(15, rows):
            diff = closes[i] - closes[i - 1]
            avg_gain = (avg_gain * 13 + max(diff, 0.0)) / 14
            avg_loss = (avg_loss * 13 + max(-diff, 0.0)) / 14
            rsi_values[i] = _rsi(avg_gain, avg_loss)

    out: list[dict] = []
    for i in range(rows):
        feats: dict[str, float | None] = {name: None for name in FEATURE_NAMES}
        for k in (1, 3, 5, 15):
            if i >= k:
                feats[f"ret_{k}"] = closes[i] / closes[i - k] - 1.0
        if i >= 15:
            window = log_returns[i - 14:i + 1]
            feats["vol_15"] = _pstd(window, _mean(window))
        if i >= 19:
            mean20 = _mean(closes[i - 19:i + 1])
            std20 = _pstd(closes[i - 19:i + 1], mean20)
            feats["ma_z_20"] = None if std20 == 0 else (closes[i] - mean20) / std20
            vmean = _mean(volumes[i - 19:i + 1])
            vstd = _pstd(volumes[i - 19:i + 1], vmean)
            feats["vol_z_20"] = None if vstd == 0 else (volumes[i] - vmean) / vstd
        feats["range_pct"] = range_pcts[i]
        if i >= 13:
            feats["atr_pct_14"] = _mean(range_pcts[i - 13:i + 1])
        feats["rsi_14"] = rsi_values[i]
        if i >= 25:
            feats["ema_gap_12_26"] = (ema_fast[i] - ema_slow[i]) / closes[i]
        out.append({
            "index": i,
            "open_time_ms": columns["open_time_ms"][i],
            "close_time_ms": columns["close_time_ms"][i],
            "received_at_ms": _received_at_ms(columns["received_at"][i]),
            "features": feats,
        })
    if step_ms is not None and rows:
        # AUD-07: сегментація за сіткою — вікна не перетинають прогалин.
        opens_col = columns["open_time_ms"]
        segments: list[tuple[int, int]] = []
        seg_start = 0
        for i in range(1, rows):
            if opens_col[i] - opens_col[i - 1] != step_ms:
                segments.append((seg_start, i))
                seg_start = i
        segments.append((seg_start, rows))
        if len(segments) > 1:
            merged: list[dict] = []
            for seg_a, seg_b in segments:
                sub_columns = {name: vals[seg_a:seg_b] for name, vals in columns.items()}
                for j, sub_row in enumerate(compute_features(sub_columns)):
                    merged.append({
                        "index": seg_a + j,
                        "open_time_ms": sub_row["open_time_ms"],
                        "close_time_ms": sub_row["close_time_ms"],
                        "received_at_ms": sub_row["received_at_ms"],
                        "features": sub_row["features"],
                    })
            return merged
    return out


def feature_completeness(feature_rows: list[dict]) -> dict:
    """How many rows carry the full feature set (post warm-up)."""
    complete = sum(
        1 for row in feature_rows
        if all(row["features"][name] is not None for name in FEATURE_NAMES)
    )
    return {
        "names": list(FEATURE_NAMES),
        "rows_total": len(feature_rows),
        "rows_complete": complete,
    }
