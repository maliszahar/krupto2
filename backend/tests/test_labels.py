"""Stage 08 (LABEL-001): triple-barrier labels TP_FIRST/SL_FIRST/TIMEOUT/AMBIGUOUS."""
import pytest

from backend.app.features import compute_features
from backend.app.labels import LabelError, label_columns

STEP = 60_000
BASE = (1_700_000_100_000 // STEP) * STEP


def _columns(n=80, *, high=101.0, low=99.0, close=100.0):
    return {
        "open_time_ms": [BASE + i * STEP for i in range(n)],
        "close_time_ms": [BASE + i * STEP + STEP - 1 for i in range(n)],
        "open": [close] * n,
        "high": [high] * n,
        "low": [low] * n,
        "close": [close] * n,
        "volume": [10.0] * n,
        "received_at": [BASE + i * STEP + STEP + 500 for i in range(n)],
    }


def _label_at(report, index):
    return next((item for item in report["labels"] if item["index"] == index), None)


def test_timeout_when_no_barrier_is_touched():
    # range = 2/100 = 0.02 → ATR 0.02; barriers at 102/98 never touched.
    report = label_columns(_columns(), tp_mult=1.0, sl_mult=1.0, vertical_bars=5, step_ms=STEP)
    assert report["version"] == "triple-barrier-v1"
    item = _label_at(report, 20)
    assert item is not None
    assert item["label"] == "TIMEOUT"
    assert item["touch_index"] == 25
    assert item["bars_held"] == 5
    assert item["realized_return_pct"] == 0.0
    assert report["counts"]["TIMEOUT"] == report["labeled_rows"] == 62
    assert report["excluded"]["missing_atr"] == 13
    assert report["excluded"]["insufficient_future"] == 5
    total = report["labeled_rows"] + sum(report["excluded"].values())
    assert total == report["rows_total"] == 80


def test_tp_first_sl_first_and_ambiguous_same_bar():
    columns = _columns()
    columns["high"][35] = 103.0   # TP only for entries 30..34 (barrier 102)
    columns["low"][35] = 99.5
    columns["high"][45] = 100.5   # SL only for entries 40..44
    columns["low"][45] = 97.0
    columns["high"][55] = 103.0   # both barriers in one bar for entries 50..54
    columns["low"][55] = 97.0
    report = label_columns(columns, tp_mult=1.0, sl_mult=1.0, vertical_bars=5, step_ms=STEP)

    tp = _label_at(report, 30)
    assert tp["label"] == "TP_FIRST" and tp["touch_index"] == 35 and tp["bars_held"] == 5
    sl = _label_at(report, 40)
    assert sl["label"] == "SL_FIRST" and sl["touch_index"] == 45
    amb = _label_at(report, 50)
    assert amb["label"] == "AMBIGUOUS" and amb["touch_index"] == 55
    assert report["counts"]["TP_FIRST"] >= 1
    assert report["counts"]["SL_FIRST"] >= 1
    assert report["counts"]["AMBIGUOUS"] >= 1
    assert sum(report["counts"].values()) == report["labeled_rows"]


def test_gap_inside_lookahead_is_excluded_not_guessed():
    columns = _columns()
    # One missing timestamp between bars 30 and 31.
    columns["open_time_ms"] = [BASE + i * STEP + (STEP if i >= 31 else 0) for i in range(80)]
    columns["close_time_ms"] = [v + STEP - 1 for v in columns["open_time_ms"]]
    report = label_columns(columns, tp_mult=1.0, sl_mult=1.0, vertical_bars=5, step_ms=STEP)
    assert _label_at(report, 28) is None
    assert _label_at(report, 30) is None
    assert report["excluded"]["gap_in_lookahead"] >= 1


def test_zero_atr_rows_are_excluded():
    report = label_columns(
        _columns(high=100.0, low=100.0), tp_mult=1.0, sl_mult=1.0,
        vertical_bars=5, step_ms=STEP)
    assert report["labeled_rows"] == 0
    assert report["excluded"]["zero_atr"] == 67  # усі рядки з ATR (із бара 13), включно з хвостом
    assert all(value == 0 for value in report["counts"].values())
    assert all(value == 0.0 for value in report["counts_pct"].values())


def test_label_parameter_validation():
    columns = _columns()
    with pytest.raises(LabelError, match="tp_mult"):
        label_columns(columns, tp_mult=0)
    with pytest.raises(LabelError, match="sl_mult"):
        label_columns(columns, sl_mult=-1)
    with pytest.raises(LabelError, match="Вертикальний"):
        label_columns(columns, vertical_bars=0)
    with pytest.raises(LabelError, match="Вертикальний"):
        label_columns(columns, vertical_bars=True)
    bad = _columns()
    bad["high"][10] = 90.0  # high < low
    with pytest.raises(LabelError, match="high < low"):
        label_columns(bad, vertical_bars=5, step_ms=STEP)


def test_provided_feature_rows_are_reused_and_validated():
    columns = _columns()
    rows = compute_features(columns, step_ms=STEP)
    direct = label_columns(columns, tp_mult=1.0, sl_mult=1.0, vertical_bars=5, step_ms=STEP)
    supplied = label_columns(
        columns, tp_mult=1.0, sl_mult=1.0, vertical_bars=5, step_ms=STEP, feature_rows=rows)
    assert supplied == direct
    with pytest.raises(LabelError, match="Надані ознаки"):
        label_columns(columns, vertical_bars=5, step_ms=STEP, feature_rows=rows[:-1])
