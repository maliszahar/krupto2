"""Stage 08 step 1 (ML-003) API: baseline evaluation over seeded Parquet."""
import asyncio
import time
from datetime import datetime, timezone

import pytest
from httpx import ASGITransport, AsyncClient

from backend.app import main as main_module
from backend.app.main import app

AUTH = {"x-session-token": "test-secret"}
STEP = 60_000
NOW_MS = int(time.time() * 1000)
BASE = (NOW_MS // STEP) * STEP - 400 * STEP
RECEIVED = datetime.fromtimestamp((BASE + 420 * STEP) / 1000, tz=timezone.utc)


def _raw_candle(open_time: int, close: str) -> dict:
    return {
        "open_time_ms": open_time,
        "close_time_ms": open_time + STEP - 1,
        "open": "99", "high": "100000", "low": "1", "close": close, "volume": "10",
    }


@pytest.fixture()
def baselines_client(tmp_path, monkeypatch):
    monkeypatch.setenv("SESSION_TOKEN", "test-secret")
    monkeypatch.setenv("CRYPTO_AI_SCALPER_DATA_DIR", str(tmp_path / "user-data"))
    monkeypatch.setattr(main_module, "_history_store", None)
    monkeypatch.setattr(main_module, "_parquet_store", None)
    monkeypatch.setattr(main_module, "_dataset_store", None)
    monkeypatch.setattr(main_module, "_prediction_journal", None)
    monkeypatch.setattr(main_module, "_prediction_log", None)

    async def run(actions):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            results = []
            for method, route, kwargs in actions:
                results.append(await client.request(method, route, **kwargs))
            return results

    yield lambda actions: asyncio.run(run(actions))
    monkeypatch.setattr(main_module, "_history_store", None)
    monkeypatch.setattr(main_module, "_parquet_store", None)
    monkeypatch.setattr(main_module, "_dataset_store", None)
    monkeypatch.setattr(main_module, "_prediction_journal", None)
    monkeypatch.setattr(main_module, "_prediction_log", None)


def _seed_and_export(n=250):
    store = main_module._get_history_store()
    candles = []
    for i in range(n):
        close = str(100 + i)
        candles.append({
            "open_time_ms": BASE + i * STEP,
            "close_time_ms": BASE + i * STEP + STEP - 1,
            "open": "99", "high": str(101 + i), "low": "95",
            "close": close, "volume": str(10 + (i % 5)),
        })
    store.append_candles("BTCUSDT", "1m", candles, received_at=RECEIVED)
    main_module._get_parquet_store().export("BTCUSDT", "1m")


def _seed_and_export_multi(base_n=900, helper_n=180):
    # 0.2.36: осцилюючі ряди 1m + 5m (обидва напрями в мітках) для AI5.
    import math as _math
    store = main_module._get_history_store()
    for interval, step, count, phase in (("1m", STEP, base_n, 0.0),
                                         ("5m", STEP * 5, helper_n, 1.7)):
        start = BASE - (BASE % step)  # історія вимагає свічок на часовій сітці
        candles = []
        for i in range(count):
            close = 100.0 + 8.0 * _math.sin(i / 11.0 + phase) + 0.02 * i
            candles.append({
                "open_time_ms": start + i * step,
                "close_time_ms": start + i * step + step - 1,
                "open": str(close - 0.05), "high": str(close + 0.08),
                "low": str(close - 0.08), "close": str(close),
                "volume": str(10 + (i % 5)),
            })
        store.append_candles("BTCUSDT", interval, candles, received_at=RECEIVED)
        main_module._get_parquet_store().export("BTCUSDT", interval)


def _post(body, headers=AUTH):
    return ("POST", "/api/history/baselines", {"headers": headers, "json": body})


def test_baselines_on_uptrend_series(baselines_client):
    _seed_and_export()
    (report,) = baselines_client([_post({"symbol": "BTCUSDT", "interval": "1m", "horizon": 5})])
    assert report.status_code == 200, report.text
    body = report.json()
    assert body["symbol"] == "BTCUSDT"
    assert body["horizon_bars"] == 5
    assert body["strategies"]["always_up"]["accuracy_pct"] == 100.0
    assert body["strategies"]["momentum"]["accuracy_pct"] == 100.0
    assert body["test_rows"] > 0
    assert body["embargo_rows"] == 5
    assert body["regime_breakdown"]["trend"]["up"]["momentum"]["accuracy_pct"] == 100.0
    assert set(body["regime_breakdown"]["volatility"]) == {"low", "high"}


def test_baselines_validation_and_auth(baselines_client):
    _seed_and_export(n=30)  # замало для чесної оцінки
    too_small, bad_horizon, bad_symbol, all_symbol, no_token = baselines_client([
        _post({"symbol": "BTCUSDT", "interval": "1m", "horizon": 5}),
        _post({"symbol": "BTCUSDT", "interval": "1m", "horizon": 0}),
        _post({"symbol": "PEPE", "interval": "1m", "horizon": 5}),
        _post({"symbol": "ALL", "interval": "1m", "horizon": 5}),
        _post({"symbol": "BTCUSDT", "interval": "1m", "horizon": 5}, headers={}),
    ])
    assert too_small.status_code == 422
    assert bad_horizon.status_code == 422
    assert bad_symbol.status_code == 400
    assert all_symbol.status_code == 400
    assert no_token.status_code == 401


def test_baselines_missing_parquet_is_honest_422(baselines_client):
    (report,) = baselines_client([_post({"symbol": "ETHUSDT", "interval": "1m", "horizon": 5})])
    assert report.status_code == 422
    assert "Parquet" in report.json()["detail"]


def test_baselines_walk_forward_via_api(baselines_client):
    _seed_and_export(n=300)
    (report,) = baselines_client([
        _post({"symbol": "BTCUSDT", "interval": "1m", "horizon": 5, "folds": 3})])
    assert report.status_code == 200, report.text
    body = report.json()
    assert body["mode"] == "walk_forward"
    assert body["folds_count"] == 3
    assert len(body["folds"]) == 3
    assert body["strategies"]["always_up"]["accuracy_pct"] == 100.0
    assert body["strategies"]["logistic"]["scored"] > 0
    assert body["strategies"]["logistic"]["brier_score"] is not None
    assert body["regime_breakdown"]["trend"]["up"]["always_up"]["accuracy_pct"] == 100.0
    # CAL-001 completion (0.2.11): this seed is all-UP in the test part
    # (single class) — the honest outcome is NO correction, not a number.
    # Presence on two-class data is covered in test_baselines.py.
    assert body["strategies"]["logistic"].get("calibration_correction") is None
    assert body["strategies"]["forest"].get("calibration_correction") is None


def test_baselines_bad_folds_rejected(baselines_client):
    _seed_and_export(n=300)
    bad_folds, bool_folds = baselines_client([
        _post({"symbol": "BTCUSDT", "interval": "1m", "horizon": 5, "folds": 13}),
        _post({"symbol": "BTCUSDT", "interval": "1m", "horizon": 5, "folds": True}),
    ])
    assert bad_folds.status_code == 422
    assert bool_folds.status_code == 422


def test_baselines_horizon_comparison_via_api(baselines_client):
    _seed_and_export(n=300)
    (report,) = baselines_client([
        _post({"symbol": "BTCUSDT", "interval": "1m", "horizon": 5,
               "folds": 3, "compare_horizons": True})])
    assert report.status_code == 200, report.text
    body = report.json()
    assert body["symbol"] == "BTCUSDT"
    assert body["mode"] == "walk_forward"
    assert body["folds_count"] == 3
    assert body["horizons"] == [1, 5, 15, 30]
    assert [item["horizon_bars"] for item in body["comparisons"]] == [1, 5, 15, 30]
    assert body["comparisons"][0]["strategies"]["always_up"]["accuracy_pct"] == 100.0
    assert body["comparisons"][1]["strategies"]["logistic"]["scored"] > 0


def test_baselines_compare_horizons_must_be_bool(baselines_client):
    _seed_and_export(n=300)
    (report,) = baselines_client([
        _post({"symbol": "BTCUSDT", "interval": "1m", "horizon": 5,
               "compare_horizons": "true"})])
    assert report.status_code == 422


def test_triple_barrier_labels_via_api(baselines_client):
    _seed_and_export(n=300)
    (report,) = baselines_client([
        _post({"symbol": "BTCUSDT", "interval": "1m", "horizon": 5, "triple_barrier": True})])
    assert report.status_code == 200, report.text
    body = report.json()
    assert body["symbol"] == "BTCUSDT"
    assert body["version"] == "triple-barrier-v1"
    assert body["tp_mult"] == 2.0 and body["sl_mult"] == 1.0 and body["vertical_bars"] == 30
    assert set(body["counts"]) == {"TP_FIRST", "SL_FIRST", "TIMEOUT", "AMBIGUOUS"}
    assert sum(body["counts"].values()) == body["labeled_rows"]
    assert body["labeled_rows"] + sum(body["excluded"].values()) == body["rows_total"]
    assert "labels" not in body  # API повертає підсумок, не погоровий список


def test_triple_barrier_must_be_bool(baselines_client):
    _seed_and_export(n=300)
    (report,) = baselines_client([
        _post({"symbol": "BTCUSDT", "interval": "1m", "horizon": 5, "triple_barrier": "yes"})])
    assert report.status_code == 422


def test_baseline_run_is_journaled_and_status_lists_it(baselines_client):
    _seed_and_export(n=300)
    (report, status) = baselines_client([
        _post({"symbol": "BTCUSDT", "interval": "1m", "horizon": 5, "folds": 3}),
        ("GET", "/api/predictions/status", {"headers": AUTH}),
    ])
    assert report.status_code == 200, report.text
    body = report.json()
    assert body["journal"]["seq"] == 1
    assert len(body["journal"]["record_id"]) == 64
    assert body["data_sha256"] and body["source_sha256"]

    assert status.status_code == 200, status.text
    journal = status.json()
    assert journal["count"] == 1
    assert journal["invalid_lines"] == 0
    record = journal["records"][0]
    assert record["kind"] == "baseline_run"
    assert record["symbol"] == "BTCUSDT" and record["interval"] == "1m"
    assert record["mode"] == "walk_forward" and record["folds_count"] == 3
    assert record["data_sha256"] == body["data_sha256"]
    assert record["strategies"]["logistic"]["accuracy_pct"] == body["strategies"]["logistic"]["accuracy_pct"]
    assert "record_id" in record and record["seq"] == 1


def test_triple_barrier_run_is_journaled_with_label_counts(baselines_client):
    _seed_and_export(n=300)
    (report,) = baselines_client([
        _post({"symbol": "BTCUSDT", "interval": "1m", "horizon": 5, "triple_barrier": True})])
    assert report.status_code == 200, report.text
    body = report.json()
    assert body["journal"]["seq"] == 1
    (status,) = baselines_client([("GET", "/api/predictions/status", {"headers": AUTH})])
    record = status.json()["records"][0]
    assert record["kind"] == "triple_barrier_labels"
    assert record["counts"] == body["counts"]
    assert record["labels_version"] == "triple-barrier-v1"


def test_per_bar_predictions_are_recorded_and_journaled(baselines_client):
    _seed_and_export(n=300)
    (report, status) = baselines_client([
        _post({"symbol": "BTCUSDT", "interval": "1m", "horizon": 5, "per_bar_predictions": True}),
        ("GET", "/api/predictions/status", {"headers": AUTH}),
    ])
    assert report.status_code == 200, report.text
    body = report.json()
    assert body["mode"] == "per_bar_predictions"
    assert body["strategy"] == "logistic"
    assert body["scored"] > 0
    # AI-арена (0.1.110 + AI4 у 0.2.34): запис кожної моделі на тих самих барах.
    assert body["models"] == ["logistic", "forest", "knn", "boosting", "book_agent", "regression"]
    assert body["recorded_by_model"] == {
        "logistic": body["scored"], "forest": body["scored"],
        "knn": body["scored"], "boosting": body["scored"],
        "book_agent": body["scored"], "regression": body["scored"]}
    assert body["predictions_recorded"] == 6 * body["scored"]
    # AI4: відсоток ходу замість імовірності — свій підсумок у звіті.
    assert body["regression"]["scored"] == body["scored"]
    assert body["regression"]["accuracy_pct"] == 100.0  # суцільно висхідний ряд
    assert body["regression"]["mae_return_pct"] is not None
    assert body["accuracy_pct"] == 100.0  # суцільний висхідний ряд (підсумок AI1)
    assert "predictions" not in body  # погорові записи не їдуть у відповідь
    assert body["journal"]["seq"] == 1

    journal = status.json()
    record = journal["records"][0]
    assert record["kind"] == "per_bar_predictions"
    assert record["predictions_recorded"] == 6 * body["scored"]
    assert record["recorded_by_model"]["knn"] == body["scored"]
    assert record["recorded_by_model"]["boosting"] == body["scored"]
    assert record["recorded_by_model"]["regression"] == body["scored"]
    assert record["regression"]["mae_return_pct"] == body["regression"]["mae_return_pct"]
    assert record["correct"] == body["correct"]
    assert journal["prediction_log"] == {"count": 6 * body["scored"], "pending": 0, "invalid_lines": 0}


def test_per_bar_predictions_rerun_is_deduped(baselines_client):
    # 0.1.110: повторний прогін не дублює записи (дедуплікація за трійкою).
    _seed_and_export(n=300)
    (first, second, status) = baselines_client([
        _post({"symbol": "BTCUSDT", "interval": "1m", "horizon": 5, "per_bar_predictions": True}),
        _post({"symbol": "BTCUSDT", "interval": "1m", "horizon": 5, "per_bar_predictions": True}),
        ("GET", "/api/predictions/status", {"headers": AUTH}),
    ])
    assert first.json()["predictions_recorded"] > 0
    assert second.status_code == 200, second.text
    assert second.json()["predictions_recorded"] == 0
    assert status.json()["prediction_log"]["count"] == first.json()["predictions_recorded"]


def _wait_per_bar_bulk_done(baselines_client):
    for _ in range(200):
        (status,) = baselines_client([
            ("GET", "/api/history/per-bar-all/status", {"headers": AUTH})])
        assert status.status_code == 200, status.text
        body = status.json()
        if not body["running"]:
            return body
        time.sleep(0.05)
    raise AssertionError("bulk per-bar job did not finish in time")


def test_per_bar_bulk_all_completes_and_rerun_skips_done(baselines_client):
    # 0.2.35: фоновий прогін по всіх монетах (>=300 свічок) пише всі моделі,
    # повторний прогін готову монету пропускає без тренування.
    _seed_and_export(n=300)
    (start,) = baselines_client([
        ("POST", "/api/history/per-bar-all",
         {"headers": AUTH, "json": {"interval": "1m", "horizon": 5}})])
    assert start.status_code == 200, start.text
    assert start.json()["total"] == 1
    done = _wait_per_bar_bulk_done(baselines_client)
    assert done["done"] == 1
    assert done["recorded"] > 0
    assert done["skipped_done"] == 0
    assert done["failed"] == []
    assert done["failed_details"] == []
    assert done["error"] is None
    (arena,) = baselines_client([
        ("GET", "/api/predictions/arena", {"headers": AUTH})])
    assert arena.status_code == 200, arena.text
    by_strategy = {row["strategy"]: row for row in arena.json()["models"]}
    assert set(by_strategy) == {"logistic", "forest", "knn", "boosting", "book_agent", "regression"}
    assert by_strategy["regression"]["coins"] == 1
    assert by_strategy["regression"]["mae_return_pct"] is not None

    (rerun,) = baselines_client([
        ("POST", "/api/history/per-bar-all",
         {"headers": AUTH, "json": {"interval": "1m", "horizon": 5}})])
    assert rerun.status_code == 200, rerun.text
    done2 = _wait_per_bar_bulk_done(baselines_client)
    assert done2["skipped_done"] == 1
    assert done2["recorded"] == 0
    assert done2["failed"] == []


def test_per_bar_bulk_validation_and_idle_cancel(baselines_client):
    _seed_and_export(n=300)
    bad_interval, bad_horizon, cancel_idle, no_token = baselines_client([
        ("POST", "/api/history/per-bar-all",
         {"headers": AUTH, "json": {"interval": "30m", "horizon": 5}}),
        ("POST", "/api/history/per-bar-all",
         {"headers": AUTH, "json": {"interval": "1m", "horizon": 0}}),
        ("POST", "/api/history/per-bar-all/cancel", {"headers": AUTH, "json": {}}),
        ("POST", "/api/history/per-bar-all",
         {"json": {"interval": "1m", "horizon": 5}}),
    ])
    assert bad_interval.status_code == 422
    assert bad_horizon.status_code == 422
    assert cancel_idle.status_code == 200
    assert cancel_idle.json()["running"] is False
    assert no_token.status_code == 401


def test_per_bar_bulk_failed_symbol_records_error_detail(baselines_client, monkeypatch):
    # 0.2.90: помилка окремої монети масового прогону не губиться — статус
    # несе символ і текст помилки для червоного індикатора в UI.
    _seed_and_export(n=300)

    def _boom(*args, **kwargs):
        raise ValueError("boom for test")

    monkeypatch.setattr(main_module, "evaluate_parquet_per_bar", _boom)
    (start,) = baselines_client([
        ("POST", "/api/history/per-bar-all",
         {"headers": AUTH, "json": {"interval": "1m", "horizon": 5}})])
    assert start.status_code == 200, start.text
    done = _wait_per_bar_bulk_done(baselines_client)
    assert done["failed"] == ["BTCUSDT"]
    assert done["failed_details"] == [
        {"symbol": "BTCUSDT", "error": "ValueError: boom for test"}]
    assert done["error"] is None


def test_per_bar_bulk_symbols_exclude_stablecoin_pairs(monkeypatch):
    # 0.2.94: стабільні пари проти USDT не потрапляють у масове навчання;
    # BTCUSDT та інші крипто-USDT лишаються, фільтр інтервалу як раніше.
    class _Store:
        def status(self):
            return {"entries": [
                {"symbol": "BTCUSDT", "interval": "1m", "candles": 500},
                {"symbol": "USDCUSDT", "interval": "1m", "candles": 500},
                {"symbol": "FDUSDUSDT", "interval": "1m", "candles": 500},
                {"symbol": "TUSDUSDT", "interval": "1m", "candles": 500},
                {"symbol": "USDPUSDT", "interval": "1m", "candles": 500},
                {"symbol": "DAIUSDT", "interval": "1m", "candles": 500},
                {"symbol": "ETHUSDT", "interval": "3m", "candles": 500},
            ]}
    monkeypatch.setattr(main_module, "_get_history_store", lambda: _Store())
    assert main_module._per_bar_bulk_symbols("1m") == ["BTCUSDT"]
    excluded = main_module.EXCLUDED_UNIVERSE_SYMBOLS
    for symbol in ("USDCUSDT", "FDUSDUSDT", "TUSDUSDT", "USDPUSDT", "DAIUSDT", "SNDKBUSDT"):
        assert symbol in excluded
    assert "BTCUSDT" not in excluded and "ETHUSDT" not in excluded


def test_per_bar_multi_1m5m_in_report_and_arena(baselines_client):
    # 0.2.36: на 1m за наявної історії 5m звіт має multi, а арена — рядок
    # AI5 із точністю, Brier та MAE одним записом на бар.
    _seed_and_export_multi()
    (report,) = baselines_client([
        _post({"symbol": "BTCUSDT", "interval": "1m", "horizon": 5,
               "per_bar_predictions": True})])
    assert report.status_code == 200, report.text
    body = report.json()
    assert "multi_1m5m" in body["models"]
    assert body["multi"] is not None
    assert body["multi"]["scored"] > 0
    assert body["multi"]["mae_return_pct"] is not None
    assert body["multi"]["brier_score"] is not None
    assert body["predictions_recorded"] > 0
    (arena,) = baselines_client([
        ("GET", "/api/predictions/arena", {"headers": AUTH})])
    assert arena.status_code == 200, arena.text
    by_strategy = {row["strategy"]: row for row in arena.json()["models"]}
    assert "multi_1m5m" in by_strategy
    multi_row = by_strategy["multi_1m5m"]
    assert multi_row["coins"] == 1
    assert multi_row["accuracy_pct"] is not None
    assert multi_row["brier"] is not None
    assert multi_row["mae_return_pct"] is not None


def test_per_bar_predictions_must_be_bool(baselines_client):
    _seed_and_export(n=300)
    (report,) = baselines_client([
        _post({"symbol": "BTCUSDT", "interval": "1m", "horizon": 5, "per_bar_predictions": "yes"})])
    assert report.status_code == 422


def test_per_bar_predictions_survive_damaged_log(baselines_client, tmp_path):
    _seed_and_export(n=300)
    log_path = tmp_path / "user-data" / "prediction_journal" / "predictions.jsonl"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.write_text("{битий рядок\n", encoding="utf-8")
    (report,) = baselines_client([
        _post({"symbol": "BTCUSDT", "interval": "1m", "horizon": 5, "per_bar_predictions": True})])
    assert report.status_code == 200, report.text
    body = report.json()
    assert body["scored"] > 0  # підсумок збережено
    assert body["predictions_recorded"] == 0
    assert "prediction_log_error" in body
    assert body["journal"]["seq"] == 1  # журнал прогонів усе одно дописано


def _extend_series(n_from=300, n_to=312):
    store = main_module._get_history_store()
    candles = [{
        "open_time_ms": BASE + i * STEP,
        "close_time_ms": BASE + i * STEP + STEP - 1,
        "open": "99", "high": str(101 + i), "low": "95",
        "close": str(100 + i), "volume": str(10 + (i % 5)),
    } for i in range(n_from, n_to)]
    store.append_candles("BTCUSDT", "1m", candles, received_at=RECEIVED)
    main_module._get_parquet_store().export("BTCUSDT", "1m")


def test_live_predictions_pending_then_resolved(baselines_client):
    _seed_and_export(n=300)
    (report, status) = baselines_client([
        _post({"symbol": "BTCUSDT", "interval": "1m", "horizon": 5, "live_predictions": True}),
        ("GET", "/api/predictions/status", {"headers": AUTH}),
    ])
    assert report.status_code == 200, report.text
    body = report.json()
    assert body["mode"] == "live_predictions"
    assert body["predicted_new"] == 5  # останні 5 свічок, результат ще не настав
    assert body["resolved"] == 0
    assert body["pending_total"] == 5
    assert "predictions" not in body and "known_outcomes" not in body
    journal = status.json()
    assert journal["prediction_log"] == {"count": 5, "pending": 5, "invalid_lines": 0}
    assert journal["records"][0]["kind"] == "live_predictions"

    _extend_series()  # дані доростають: результати перших п'ятьох уже відомі
    (report2, status2) = baselines_client([
        _post({"symbol": "BTCUSDT", "interval": "1m", "horizon": 5, "live_predictions": True}),
        ("GET", "/api/predictions/status", {"headers": AUTH}),
    ])
    body2 = report2.json()
    assert body2["resolved"] == 5
    assert body2["predicted_new"] == 5  # новий хвіст із 5 свічок
    assert body2["pending_total"] == 5
    assert status2.json()["prediction_log"] == {"count": 10, "pending": 5, "invalid_lines": 0}


def test_live_predictions_repeat_call_is_idempotent(baselines_client):
    _seed_and_export(n=300)
    (first, second) = baselines_client([
        _post({"symbol": "BTCUSDT", "interval": "1m", "horizon": 5, "live_predictions": True}),
        _post({"symbol": "BTCUSDT", "interval": "1m", "horizon": 5, "live_predictions": True}),
    ])
    assert first.json()["predicted_new"] == 5
    second_body = second.json()
    assert second_body["predicted_new"] == 0
    assert second_body["resolved"] == 0
    assert second_body["pending_total"] == 5


def test_live_predictions_must_be_bool(baselines_client):
    _seed_and_export(n=300)
    (report,) = baselines_client([
        _post({"symbol": "BTCUSDT", "interval": "1m", "horizon": 5, "live_predictions": "yes"})])
    assert report.status_code == 422


def test_triple_barrier_model_run_is_journaled(baselines_client):
    _seed_and_export(n=300)
    (report, status) = baselines_client([
        _post({"symbol": "BTCUSDT", "interval": "1m", "horizon": 5, "triple_barrier_model": True}),
        ("GET", "/api/predictions/status", {"headers": AUTH}),
    ])
    assert report.status_code == 200, report.text
    body = report.json()
    assert body["mode"] == "triple_barrier_model"
    assert body["target"] == "TP_FIRST_vs_SL_FIRST"
    assert body["scored"] > 0
    assert 0 <= body["correct"] <= body["scored"]
    assert body["accuracy_pct"] == round(100.0 * body["correct"] / body["scored"], 2)
    # 0.1.95: forest на тих самих train/test — парне порівняння моделей.
    assert body["forest_scored"] > 0
    assert 0 <= body["forest_correct"] <= body["forest_scored"]
    assert body["forest_accuracy_pct"] == round(
        100.0 * body["forest_correct"] / body["forest_scored"], 2)
    assert body["forest_brier_score"] is not None
    assert body["embargo_rows"] == body["vertical_bars"]
    assert body["excluded_timeout_rows"] + body["excluded_ambiguous_rows"] >= 0
    # RA-22 (0.2.51): частка вирішальних барів поруч із точністю.
    assert body["decisive_rows"] == body["model_rows"]
    assert body["decisive_share_pct"] == round(
        100.0 * body["decisive_rows"] / body["labeled_rows"], 2)
    assert 0 < body["decisive_share_pct"] <= 100
    assert "вирішальними" in body["accuracy_scope_note"]
    assert body["journal"]["seq"] == 1
    record = status.json()["records"][0]
    assert record["kind"] == "triple_barrier_model"
    assert record["target"] == "TP_FIRST_vs_SL_FIRST"
    assert record["accuracy_pct"] == body["accuracy_pct"]
    assert record["forest_accuracy_pct"] == body["forest_accuracy_pct"]
    assert record["forest_scored"] == body["forest_scored"]
    assert record["decisive_rows"] == body["decisive_rows"]
    assert record["decisive_share_pct"] == body["decisive_share_pct"]


def test_triple_barrier_model_must_be_bool(baselines_client):
    _seed_and_export(n=300)
    (report,) = baselines_client([
        _post({"symbol": "BTCUSDT", "interval": "1m", "horizon": 5, "triple_barrier_model": "yes"})])
    assert report.status_code == 422


def _seed_history_only(n=300):
    store = main_module._get_history_store()
    candles = [{
        "open_time_ms": BASE + i * STEP,
        "close_time_ms": BASE + i * STEP + STEP - 1,
        "open": "99", "high": str(101 + i), "low": "95",
        "close": str(100 + i), "volume": str(10 + (i % 5)),
    } for i in range(n)]
    store.append_candles("BTCUSDT", "1m", candles, received_at=RECEIVED)


def _extend_history_only(n_from=300, n_to=312):
    store = main_module._get_history_store()
    candles = [{
        "open_time_ms": BASE + i * STEP,
        "close_time_ms": BASE + i * STEP + STEP - 1,
        "open": "99", "high": str(101 + i), "low": "95",
        "close": str(100 + i), "volume": str(10 + (i % 5)),
    } for i in range(n_from, n_to)]
    store.append_candles("BTCUSDT", "1m", candles, received_at=RECEIVED)


def test_live_from_history_without_parquet_export(baselines_client):
    _seed_history_only(n=300)  # жодного експорту в Parquet
    (report, status) = baselines_client([
        _post({"symbol": "BTCUSDT", "interval": "1m", "horizon": 5, "live_history": True}),
        ("GET", "/api/predictions/status", {"headers": AUTH}),
    ])
    assert report.status_code == 200, report.text
    body = report.json()
    assert body["mode"] == "live_predictions"
    assert body["source"] == "history"
    assert body["predicted_new"] == 5
    assert body["pending_total"] == 5
    assert body["data_sha256"]  # відбиток JSONL-файлу історії
    record = status.json()["records"][0]
    assert record["kind"] == "live_predictions"
    assert record["source"] == "history"

    _extend_history_only()  # нові свічки лише в історії, без експорту
    (report2,) = baselines_client([
        _post({"symbol": "BTCUSDT", "interval": "1m", "horizon": 5, "live_history": True})])
    body2 = report2.json()
    assert body2["resolved"] == 5
    assert body2["predicted_new"] == 5
    assert body2["pending_total"] == 5


def test_live_history_must_be_bool(baselines_client):
    _seed_history_only(n=300)
    (report,) = baselines_client([
        _post({"symbol": "BTCUSDT", "interval": "1m", "horizon": 5, "live_history": "yes"})])
    assert report.status_code == 422


def test_background_live_cycle_resolves_and_predicts(baselines_client):
    _seed_history_only(n=300)
    (report,) = baselines_client([
        _post({"symbol": "BTCUSDT", "interval": "1m", "horizon": 5, "live_history": True})])
    assert report.json()["pending_total"] == 5

    _extend_history_only()  # нові свічки лише в історії
    summary = asyncio.run(main_module._live_cycle_once())
    assert summary["series"] == 1
    assert summary["resolved"] == 5
    assert summary["predicted_new"] == 5
    status = main_module._get_prediction_log().status()
    assert status == {"count": 10, "pending": 5, "invalid_lines": 0}

    summary2 = asyncio.run(main_module._live_cycle_once())
    assert summary2["resolved"] == 0
    assert summary2["predicted_new"] == 0


def test_background_live_cycle_without_series_is_noop(baselines_client):
    _seed_history_only(n=300)
    summary = asyncio.run(main_module._live_cycle_once())
    assert summary == {"series": 0, "resolved": 0, "predicted_new": 0,
                       "series_total": 0, "skipped": 0, "deferred": 0, "failed": 0}


def test_backtest_run_is_journaled(baselines_client):
    _seed_and_export(n=300)
    (report, status) = baselines_client([
        _post({"symbol": "BTCUSDT", "interval": "1m", "horizon": 5, "backtest": True}),
        ("GET", "/api/predictions/status", {"headers": AUTH}),
    ])
    assert report.status_code == 200, report.text
    body = report.json()
    assert body["mode"] == "backtest"
    assert body["strategy"] == "momentum"
    assert body["fee_rate_each_side"] == 0.001
    assert body["trades"] >= 1  # висхідний ряд: правило купує і тримає
    assert body["final_equity"] > body["initial_cash"]
    assert body["journal"]["seq"] == 1
    record = status.json()["records"][0]
    assert record["kind"] == "backtest_run"
    assert record["total_return_pct"] == body["total_return_pct"]
    assert record["buy_hold_return_pct"] == body["buy_hold_return_pct"]
    # BACKTEST-002 (0.1.107): відбиток даних у звіті та в журналі збігається.
    assert body["data_sha256"]
    assert record["data_sha256"] == body["data_sha256"]
    assert record["source_sha256"] == body["source_sha256"]


def test_backtest_must_be_bool(baselines_client):
    _seed_and_export(n=300)
    (report,) = baselines_client([
        _post({"symbol": "BTCUSDT", "interval": "1m", "horizon": 5, "backtest": "yes"})])
    assert report.status_code == 422


def test_backtest_model_run_is_journaled(baselines_client):
    _seed_and_export(n=300)
    (report, status) = baselines_client([
        _post({"symbol": "BTCUSDT", "interval": "1m", "horizon": 5, "backtest_model": True}),
        ("GET", "/api/predictions/status", {"headers": AUTH}),
    ])
    assert report.status_code == 200, report.text
    body = report.json()
    assert body["strategy"] == "logistic_walkforward"
    assert body["retrains"] >= 1
    assert body["trades"] >= 1
    assert body["final_equity"] > body["initial_cash"]
    assert body["journal"]["seq"] == 1
    record = status.json()["records"][0]
    assert record["kind"] == "backtest_run"
    assert record["strategy"] == "logistic_walkforward"
    assert record["retrains"] == body["retrains"]
    assert record["horizon_bars"] == 5  # 0.1.105: горизонт моделі в журналі


def test_backtest_model_must_be_bool(baselines_client):
    _seed_and_export(n=300)
    (report,) = baselines_client([
        _post({"symbol": "BTCUSDT", "interval": "1m", "horizon": 5, "backtest_model": "yes"})])
    assert report.status_code == 422


def test_backtest_rsi_strategy_is_accepted_and_journaled(baselines_client):
    _seed_and_export(n=300)
    (report, status) = baselines_client([
        _post({"symbol": "BTCUSDT", "interval": "1m", "horizon": 5, "backtest": True,
               "backtest_strategy": "rsi_rule"}),
        ("GET", "/api/predictions/status", {"headers": AUTH}),
    ])
    assert report.status_code == 200, report.text
    body = report.json()
    assert body["strategy"] == "rsi_rule"
    assert "exposure_pct" in body
    record = status.json()["records"][0]
    assert record["kind"] == "backtest_run"
    assert record["strategy"] == "rsi_rule"
    assert record["exposure_pct"] == body["exposure_pct"]


def test_backtest_unknown_strategy_is_422(baselines_client):
    _seed_and_export(n=300)
    (report,) = baselines_client([
        _post({"symbol": "BTCUSDT", "interval": "1m", "horizon": 5, "backtest": True,
               "backtest_strategy": "crystal_ball"})])
    assert report.status_code == 422


def test_backtest_forest_model_is_accepted_and_journaled(baselines_client):
    _seed_and_export(n=300)
    (report, status) = baselines_client([
        _post({"symbol": "BTCUSDT", "interval": "1m", "horizon": 5,
               "backtest_model": True, "backtest_model_kind": "forest"}),
        ("GET", "/api/predictions/status", {"headers": AUTH}),
    ])
    assert report.status_code == 200, report.text
    body = report.json()
    assert body["strategy"] == "forest_walkforward"
    assert body["model"] == "forest"
    assert body["trades"] >= 1
    record = status.json()["records"][0]
    assert record["kind"] == "backtest_run"
    assert record["strategy"] == "forest_walkforward"
    assert record["model"] == "forest"


def test_backtest_barriers_accepted_and_journaled(baselines_client):
    # BACKTEST-003 (0.1.111): стоп/тейк у % проходять крізь API в журнал.
    _seed_and_export(n=300)
    (report, status) = baselines_client([
        _post({"symbol": "BTCUSDT", "interval": "1m", "horizon": 5, "backtest": True,
               "backtest_strategy": "momentum",
               "backtest_stop_loss_pct": 0.5, "backtest_take_profit_pct": 2.0}),
        ("GET", "/api/predictions/status", {"headers": AUTH}),
    ])
    assert report.status_code == 200, report.text
    body = report.json()
    assert body["stop_loss_pct"] == 0.5
    assert body["take_profit_pct"] == 2.0
    assert "barrier_exits" in body
    assert "ambiguous_exits" in body
    record = status.json()["records"][0]
    assert record["kind"] == "backtest_run"
    assert record["stop_loss_pct"] == 0.5
    assert record["take_profit_pct"] == 2.0
    assert record["barrier_exits"] == body["barrier_exits"]
    assert record["ambiguous_exits"] == body["ambiguous_exits"]


def test_backtest_barrier_out_of_range_is_422(baselines_client):
    _seed_and_export(n=300)
    (report,) = baselines_client([
        _post({"symbol": "BTCUSDT", "interval": "1m", "horizon": 5, "backtest": True,
               "backtest_stop_loss_pct": 60})])
    assert report.status_code == 422


def test_backtest_unknown_model_kind_is_422(baselines_client):
    _seed_and_export(n=300)
    (report,) = baselines_client([
        _post({"symbol": "BTCUSDT", "interval": "1m", "horizon": 5,
               "backtest_model": True, "backtest_model_kind": "neural"})])
    assert report.status_code == 422


def test_background_live_cycle_budget_rotates_series(baselines_client, monkeypatch):
    # 0.2.46: один прохід live-циклу обмежено бюджетом; наступний прохід
    # починає з місця зупинки (ротація), а не з першої серії.
    processed: list[str] = []

    class FakeLog:
        def watched_series(self):
            return [("BTCUSDT", "1m", 5), ("ETHUSDT", "1m", 5), ("SOLUSDT", "1m", 5)]

    class FakeStore:
        def candle_count(self, symbol, interval):
            return 1000

    def fake_evaluate(store, symbol, interval, horizon=5):
        processed.append(symbol)
        return {"resolved": 1, "predicted_new": 2}

    async def fake_apply(report, symbol, interval):
        return None

    monkeypatch.setattr(main_module, "_get_prediction_log", lambda: FakeLog())
    monkeypatch.setattr(main_module, "_get_history_store", lambda: FakeStore())
    monkeypatch.setattr(main_module, "evaluate_history_live_predictions", fake_evaluate)
    monkeypatch.setattr(main_module, "_apply_live_predictions", fake_apply)
    monkeypatch.setattr(main_module, "_LIVE_CYCLE_MAX_SERIES", 1)
    monkeypatch.setitem(main_module._live_cycle_cursor, "index", 0)

    first = asyncio.run(main_module._live_cycle_once())
    assert first == {"series": 1, "resolved": 1, "predicted_new": 2,
                     "series_total": 3, "skipped": 0, "deferred": 2, "failed": 0}
    assert main_module._live_cycle_last_summary["deferred"] == 2
    second = asyncio.run(main_module._live_cycle_once())
    assert second["series"] == 1
    third = asyncio.run(main_module._live_cycle_once())
    assert third["series"] == 1
    # Бюджет 1 серія/прохід із 3 watched: решта кожен прохід явно deferred.
    assert third["deferred"] == 2
    assert processed == ["BTCUSDT", "ETHUSDT", "SOLUSDT"]
