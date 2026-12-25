"""PRED-002 core: append-only per-bar prediction log integrity."""
import json

import pytest

from backend.app.prediction_log import PredictionLogError, PredictionLogStore


def _record(**overrides):
    record = {
        "prediction_version": "per-bar-predictions-v1",
        "symbol": "BTCUSDT",
        "interval": "1m",
        "horizon_bars": 5,
        "strategy": "logistic",
        "model_version": "logistic-stdlib-v1",
        "bar_index": 10,
        "bar_open_time_ms": 600_000,
        "predicted_probability_up": 0.7,
        "predicted_direction": "UP",
        "actual_direction": "UP",
        "correct": True,
        "data_sha256": "a" * 64,
        "source_sha256": "b" * 64,
        "app_version": "0.1.83",
    }
    record.update(overrides)
    return record


def test_append_many_and_status(tmp_path):
    store = PredictionLogStore(tmp_path)
    stored = store.append_many([_record(bar_index=i) for i in range(3)])
    assert stored == 3
    assert store.status() == {"count": 3, "invalid_lines": 0}
    lines = store.path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 3
    first = json.loads(lines[0])
    assert len(first["record_id"]) == 64
    assert first["recorded_at"]
    assert first["correct"] is True


def test_empty_append_is_noop_without_file(tmp_path):
    store = PredictionLogStore(tmp_path)
    assert store.append_many([]) == 0
    assert not store.path.exists()
    assert store.status() == {"count": 0, "invalid_lines": 0}


@pytest.mark.parametrize("overrides", [
    {"predicted_probability_up": 1.5},
    {"predicted_probability_up": "висока"},
    {"predicted_direction": "SIDEWAYS"},
    {"actual_direction": "FLAT"},
    {"correct": "yes"},
    {"bar_index": True},
    {"bar_index": -1},
    {"symbol": ""},
])
def test_malformed_records_are_rejected(tmp_path, overrides):
    store = PredictionLogStore(tmp_path)
    with pytest.raises(PredictionLogError):
        store.append_many([_record(**overrides)])
    assert not store.path.exists()


def test_tampered_line_is_detected_and_blocks_append(tmp_path):
    store = PredictionLogStore(tmp_path)
    store.append_many([_record()])
    lines = store.path.read_text(encoding="utf-8").splitlines()
    tampered = json.loads(lines[0])
    tampered["predicted_probability_up"] = 0.1  # підміна без перерахунку відбитка
    store.path.write_text(json.dumps(tampered, ensure_ascii=False) + "\n", encoding="utf-8")
    status = store.status()
    assert status["count"] == 0
    assert status["invalid_lines"] == 1
    with pytest.raises(PredictionLogError):
        store.append_many([_record(bar_index=11)])


def test_garbage_line_blocks_append(tmp_path):
    store = PredictionLogStore(tmp_path)
    store.path.parent.mkdir(parents=True, exist_ok=True)
    store.path.write_text("{не json\n", encoding="utf-8")
    assert store.status()["invalid_lines"] == 1
    with pytest.raises(PredictionLogError):
        store.append_many([_record()])
