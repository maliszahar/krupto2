"""Stage 08 (PRED-001 core): append-only prediction journal integrity."""
import json

import pytest

from backend.app.prediction_journal import (
    PredictionJournalError,
    PredictionJournalStore,
    build_baseline_record,
)


def _record(symbol="BTCUSDT"):
    report = {
        "symbol": symbol, "interval": "1m", "mode": "walk_forward",
        "horizon_bars": 5, "folds_count": 5, "rows_total": 1000,
        "labeled_rows": 995, "test_rows": 497, "train_majority": "UP",
        "data_sha256": "abc", "source_sha256": "def",
        "strategies": {
            "logistic": {"scored": 497, "correct": 260, "accuracy_pct": 52.3,
                         "balanced_accuracy_pct": 51.0, "brier_score": 0.25,
                         "calibration": {"expected_calibration_error": 0.04}},
            "momentum": {"scored": 497, "correct": 240, "accuracy_pct": 48.3,
                         "balanced_accuracy_pct": 47.0},
        },
    }
    return build_baseline_record(report, app_version="0.1.81")


def test_append_assigns_sequence_and_fingerprint(tmp_path):
    store = PredictionJournalStore(tmp_path)
    assert store.status()["count"] == 0
    first = store.append(_record())
    second = store.append(_record("ETHUSDT"))
    assert (first["seq"], second["seq"]) == (1, 2)
    assert len(first["record_id"]) == 64 and first["record_id"] != second["record_id"]
    assert first["recorded_at"].endswith("+00:00") or first["recorded_at"].endswith("Z")

    status = store.status()
    assert status["count"] == 2 and status["invalid_lines"] == 0
    assert status["records"][0]["strategies"]["logistic"]["brier_score"] == 0.25
    assert status["records"][0]["strategies"]["logistic"]["expected_calibration_error"] == 0.04
    assert "calibration" not in status["records"][0]["strategies"]["logistic"]


def test_tampered_line_is_detected_and_append_refused(tmp_path):
    store = PredictionJournalStore(tmp_path)
    store.append(_record())
    path = tmp_path / "prediction_journal" / "journal.jsonl"
    lines = path.read_text(encoding="utf-8").splitlines()
    tampered = json.loads(lines[0])
    tampered["symbol"] = "HAXUSDT"
    path.write_text(json.dumps(tampered, ensure_ascii=False) + "\n", encoding="utf-8")

    status = store.status()
    assert status["count"] == 0 and status["invalid_lines"] == 1
    with pytest.raises(PredictionJournalError, match="пошкоджені рядки"):
        store.append(_record())


def test_malformed_record_rejected(tmp_path):
    store = PredictionJournalStore(tmp_path)
    with pytest.raises(PredictionJournalError, match="обов’язкове поле"):
        store.append({"kind": "baseline_run"})
    with pytest.raises(PredictionJournalError, match="серіалізується"):
        store.append({"kind": "baseline_run", "symbol": "BTCUSDT",
                      "interval": "1m", "payload": object()})
