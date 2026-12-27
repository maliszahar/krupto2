"""Stage 07 step 4 (DATA-005): causal features, online/offline parity.

The load-bearing invariant: computing features on a prefix of a series
must reproduce the full-series values for the shared bars exactly —
that is what "same code online and offline" will mean in practice.
"""
import math

import pytest

from backend.app import features as feat
from backend.app.dataset import EXPECTED_COLUMNS
from backend.app.features import (
    FEATURE_NAMES,
    FeatureError,
    compute_features,
    feature_completeness,
)

STEP = 60_000
BASE = (1_700_000_100_000 // STEP) * STEP


def _columns(n=60, *, start=100.0, drift=0.7):
    closes = [start + drift * i + (3.0 if i % 7 == 3 else 0.0) for i in range(n)]
    return {
        "open_time_ms": [BASE + i * STEP for i in range(n)],
        "close_time_ms": [BASE + i * STEP + STEP - 1 for i in range(n)],
        "open": [c - 0.5 for c in closes],
        "high": [c + 2.0 for c in closes],
        "low": [c - 2.0 for c in closes],
        "close": closes,
        "volume": [10.0 + (i % 5) for i in range(n)],
        "received_at": [BASE + i * STEP + STEP + 500 for i in range(n)],
    }


def test_required_columns_match_dataset_contract():
    assert feat._REQUIRED_COLUMNS == EXPECTED_COLUMNS


def test_feature_rows_shape_and_warmup():
    rows = compute_features(_columns(60))
    assert len(rows) == 60
    first = rows[0]["features"]
    assert set(first) == set(FEATURE_NAMES)
    assert first["ret_1"] is None
    assert first["range_pct"] is not None  # known at first close
    assert rows[14]["features"]["ret_15"] is None
    assert rows[15]["features"]["ret_15"] is not None
    assert rows[14]["features"]["vol_15"] is None
    assert rows[15]["features"]["vol_15"] is not None
    assert rows[18]["features"]["ma_z_20"] is None
    assert rows[19]["features"]["ma_z_20"] is not None
    assert rows[24]["features"]["ema_gap_12_26"] is None
    assert rows[25]["features"]["ema_gap_12_26"] is not None

    comp = feature_completeness(rows)
    assert comp["names"] == list(FEATURE_NAMES)
    assert comp["rows_total"] == 60
    assert comp["rows_complete"] == 35  # повний набір — із бара 25


def test_values_match_hand_computation():
    cols = _columns(60)
    rows = compute_features(cols)
    closes = cols["close"]
    assert rows[10]["features"]["ret_1"] == pytest.approx(closes[10] / closes[9] - 1)
    assert rows[10]["features"]["ret_5"] == pytest.approx(closes[10] / closes[5] - 1)
    assert rows[10]["features"]["range_pct"] == pytest.approx(4.0 / closes[10])
    logrets = [math.log(closes[i] / closes[i - 1]) for i in range(16)]
    window = logrets[1:16]  # останні 15 до бара 15 включно
    mean = sum(window) / len(window)
    std = math.sqrt(sum((v - mean) ** 2 for v in window) / len(window))
    assert rows[15]["features"]["vol_15"] == pytest.approx(std)
    assert rows[20]["features"]["atr_pct_14"] == pytest.approx(
        sum(4.0 / closes[i] for i in range(7, 21)) / 14
    )


def test_prefix_parity_is_exact():
    cols = _columns(60)
    full = compute_features(cols)
    for cut in (10, 26, 40, 59):
        prefix_cols = {name: vals[:cut] for name, vals in cols.items()}
        prefix = compute_features(prefix_cols)
        assert prefix == full[:cut], f"розбіжність на префіксі {cut}"


def test_no_lookahead_from_future_bars():
    cols = _columns(60)
    full = compute_features(cols)
    mutated = {name: list(vals) for name, vals in cols.items()}
    for i in range(45, 60):
        mutated["close"][i] = mutated["close"][i] * 3 + 17
        mutated["volume"][i] = 999.0
    changed = compute_features(mutated)
    assert changed[:45] == full[:45]  # майбутнє не впливає на минулі ознаки


def test_constant_prices_conventions():
    cols = _columns(40, drift=0.0)
    for name in ("open", "high", "low", "close"):
        cols[name] = [100.0] * 40
    cols["high"] = [101.0] * 40
    cols["low"] = [99.0] * 40
    rows = compute_features(cols)
    assert rows[30]["features"]["ma_z_20"] is None  # std == 0
    assert rows[30]["features"]["rsi_14"] == 50.0  # gain == loss == 0
    assert rows[30]["features"]["ema_gap_12_26"] == 0.0
    assert feature_completeness(rows)["rows_complete"] == 0


def _monotone(n=40, *, start=200.0, delta=2.0):
    closes = [start + delta * i for i in range(n)]
    return {
        "open_time_ms": [BASE + i * STEP for i in range(n)],
        "close_time_ms": [BASE + i * STEP + STEP - 1 for i in range(n)],
        "open": closes, "high": [c + 1 for c in closes], "low": [c - 1 for c in closes],
        "close": closes, "volume": [10.0] * n,
        "received_at": [BASE + i * STEP + STEP for i in range(n)],
    }


def test_rsi_bounds_on_monotone_trends():
    up = compute_features(_monotone(delta=2.0))
    assert up[39]["features"]["rsi_14"] == 100.0
    down = compute_features(_monotone(delta=-2.0))
    assert down[39]["features"]["rsi_14"] == 0.0


def test_received_at_ms_carried_per_row():
    cols = _columns(3)
    cols["received_at"] = [BASE + 1000, None, BASE + 3000]
    rows = compute_features(cols)
    assert [r["received_at_ms"] for r in rows] == [BASE + 1000, None, BASE + 3000]


def test_malformed_input_rejected():
    cols = _columns(10)
    cols["close"] = cols["close"][:9]
    with pytest.raises(FeatureError, match="різної довжини"):
        compute_features(cols)

    cols = _columns(10)
    cols["close"][3] = 0.0
    with pytest.raises(FeatureError, match="Рядок 3"):
        compute_features(cols)

    cols = _columns(10)
    del cols["volume"]
    with pytest.raises(FeatureError, match="volume"):
        compute_features(cols)

    cols = _columns(10)
    cols["close"][0] = float("inf")
    with pytest.raises(FeatureError):
        compute_features(cols)


def test_gap_segments_restart_windows():
    # AUD-07: після прогалини ret_1 на шві = None, вікна стартують заново;
    # без step_ms стара поведінка (сліпа до прогалини) лишається доступною.
    opens = [BASE + i * STEP for i in range(30)] + [BASE + i * STEP for i in range(40, 70)]
    cols = _columns_for(opens)
    rows = compute_features(cols, step_ms=STEP)
    assert rows[30]["features"]["ret_1"] is None
    assert rows[30]["features"]["range_pct"] is not None  # однобарна ознака доступна
    assert feature_completeness(rows)["rows_complete"] == 10  # по 5 у кожному сегменті

    blind = compute_features(cols)
    assert blind[30]["features"]["ret_1"] is not None


def _columns_for(opens):
    n = len(opens)
    closes = [100.0 + i for i in range(n)]
    return {
        "open_time_ms": opens,
        "close_time_ms": [o + STEP - 1 for o in opens],
        "open": [c - 0.5 for c in closes],
        "high": [c + 2.0 for c in closes],
        "low": [c - 2.0 for c in closes],
        "close": closes,
        "volume": [10.0 + (i % 5) for i in range(n)],
        "received_at": [o + STEP + 500 for o in opens],
    }
