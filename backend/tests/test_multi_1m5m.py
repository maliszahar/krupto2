"""AI5 (0.2.36): спільна 1m+5m модель — шанс угору + очікуваний рух у %.

Головні властивості: (1) запис AI5 несе і ймовірність, і відсоток, і журнал
це приймає, а арена рахує для нього і Brier, і MAE; (2) жодного підглядання:
майбутні 5m свічки не впливають на прогнози минулих хвилинок.
"""
import math

from backend.app.baselines import MULTI_STRATEGY, evaluate_columns_per_bar
from backend.app.prediction_log import PREDICTION_LOG_VERSION, PredictionLogStore

START = 1_700_000_100_000  # кратне 300_000 — межі 5m свічок збігаються з 1m


def _series(n: int, step_ms: int, phase: float) -> dict:
    closes = []
    price = 100.0
    for i in range(n):
        price *= 1.0 + 0.0022 * math.sin(i / 9.0 + phase) + 0.0006 * math.sin(i / 3.7 + phase)
        closes.append(price)
    return {
        "open_time_ms": [START + i * step_ms for i in range(n)],
        "close_time_ms": [START + i * step_ms + step_ms - 1 for i in range(n)],
        "open": list(closes),
        "high": [c * 1.0008 for c in closes],
        "low": [c * 0.9992 for c in closes],
        "close": list(closes),
        "volume": [1000.0 + (i % 13) for i in range(n)],
        "received_at": [START + i * step_ms for i in range(n)],
    }


def _base_and_helper():
    return _series(1200, 60_000, 0.0), _series(240, 300_000, 1.7)


def _multi_records(report: dict) -> list[dict]:
    return [r for r in report["predictions"] if r["strategy"] == MULTI_STRATEGY]


def test_multi_records_carry_probability_and_expected_percent(tmp_path):
    base, helper = _base_and_helper()
    report = evaluate_columns_per_bar(
        base, horizon=5, step_ms=60_000,
        helper_columns=helper, helper_step_ms=300_000)
    assert report["multi"] is not None
    assert report["multi"]["scored"] > 0
    assert report["multi"]["accuracy_pct"] is not None
    assert report["multi"]["brier_score"] is not None
    assert report["multi"]["mae_return_pct"] is not None
    assert "multi_1m5m" in report["models"]
    records = _multi_records(report)
    assert len(records) == report["multi"]["scored"] > 0
    for record in records:
        assert 0.0 <= record["predicted_probability_up"] <= 1.0
        assert isinstance(record["predicted_return_pct"], float)
        assert record["actual_return_pct"] is not None

    enriched = [{
        **record,
        "prediction_version": PREDICTION_LOG_VERSION,
        "symbol": "BTCUSDT",
        "interval": "1m",
        "horizon_bars": 5,
        "data_sha256": "0" * 64,
        "source_sha256": "0" * 64,
        "app_version": "0.2.36-test",
    } for record in records]
    store = PredictionLogStore(tmp_path)
    assert store.append_many(enriched) == len(enriched)
    arena = store.per_model_stats()["multi_1m5m"]
    assert arena["coins"] == 1
    assert arena["accuracy_pct"] is not None
    assert arena["brier"] is not None
    assert arena["log_loss"] is not None
    assert arena["mae_return_pct"] is not None


def test_multi_never_peeks_into_future_helper_candles():
    base, helper = _base_and_helper()
    report_a = evaluate_columns_per_bar(
        base, horizon=5, step_ms=60_000,
        helper_columns=helper, helper_step_ms=300_000)
    indices = sorted(r["bar_index"] for r in _multi_records(report_a))
    assert len(indices) > 60
    cutoff = indices[len(indices) // 2]  # середина тестової частини
    cutoff_time = base["close_time_ms"][cutoff]

    mutated = {k: list(v) for k, v in helper.items()}
    changed = 0
    for j, close_time in enumerate(helper["close_time_ms"]):
        if close_time > cutoff_time:
            for field in ("open", "high", "low", "close"):
                mutated[field][j] *= 1.8
            changed += 1
    assert changed > 0

    report_b = evaluate_columns_per_bar(
        base, horizon=5, step_ms=60_000,
        helper_columns=mutated, helper_step_ms=300_000)
    by_index_a = {r["bar_index"]: r for r in _multi_records(report_a)}
    by_index_b = {r["bar_index"]: r for r in _multi_records(report_b)}
    compared = 0
    for index in indices:
        if index > cutoff:
            break
        assert index in by_index_b
        assert by_index_b[index]["predicted_probability_up"] == \
            by_index_a[index]["predicted_probability_up"]
        assert by_index_b[index]["predicted_return_pct"] == \
            by_index_a[index]["predicted_return_pct"]
        compared += 1
    assert compared >= 20


def test_multi_absent_without_helper_and_with_tiny_helper():
    base, _helper = _base_and_helper()
    plain = evaluate_columns_per_bar(base, horizon=5, step_ms=60_000)
    assert plain["multi"] is None
    assert "multi_1m5m" not in plain["models"]
    assert _multi_records(plain) == []

    tiny_helper = _series(10, 300_000, 1.7)  # замало для прогріву ознак 5m
    tiny = evaluate_columns_per_bar(
        base, horizon=5, step_ms=60_000,
        helper_columns=tiny_helper, helper_step_ms=300_000)
    assert tiny["multi"] is not None
    assert tiny["multi"]["scored"] == 0
    assert _multi_records(tiny) == []
