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


def test_experiment_registry_groups_runs_and_counts_negatives(tmp_path):
    # STAT-002 (0.2.12): same experiment twice — one confirmed, one honest
    # negative; a rule below 50% and a losing backtest are negative too.
    from backend.app.prediction_journal import build_backtest_record

    store = PredictionJournalStore(tmp_path)

    def baseline(accuracy, verdict):
        report = {
            "symbol": "BTCUSDT", "interval": "1m", "mode": "walk_forward",
            "horizon_bars": 5, "folds_count": 5, "rows_total": 1000,
            "labeled_rows": 995, "test_rows": 497, "train_majority": "UP",
            "strategies": {
                "logistic": {"scored": 497, "correct": 300,
                             "accuracy_pct": accuracy,
                             "balanced_accuracy_pct": 55.0, "brier_score": 0.24,
                             "advantage_verdict": verdict,
                             "advantage_margin_pct": 2.0},
                "momentum": {"scored": 497, "correct": 240,
                             "accuracy_pct": 48.3, "balanced_accuracy_pct": 47.0},
            },
        }
        return build_baseline_record(report, app_version="0.2.12")

    store.append(baseline(60.0, "ADVANTAGE_CONFIRMED"))
    store.append(baseline(51.0, "ADVANTAGE_NOT_CONFIRMED"))
    store.append(build_backtest_record({
        "symbol": "BTCUSDT", "interval": "1m", "strategy": "momentum_walkforward",
        "model": "logistic", "horizon_bars": 5, "total_return_pct": -9.6,
        "final_equity": 9039.82, "trades": 61, "wins": 24,
    }, app_version="0.2.12"))
    store.append(build_backtest_record({
        "symbol": "BTCUSDT", "interval": "1m", "strategy": "momentum_walkforward",
        "model": "logistic", "horizon_bars": 5, "total_return_pct": 11.3,
        "final_equity": 11130.15, "trades": 63, "wins": 38,
    }, app_version="0.2.12"))

    registry = store.experiment_registry()
    by_key = {(r["kind"], r["strategy"]): r for r in registry["experiments"]}
    logistic = by_key[("baseline_run", "logistic")]
    assert logistic["runs"] == 2
    assert logistic["negative_runs"] == 1  # тільки NOT_CONFIRMED
    assert logistic["best_pct"] == 60.0 and logistic["worst_pct"] == 51.0
    assert logistic["metric_label"] == "точність, %"
    momentum = by_key[("baseline_run", "momentum")]
    assert momentum["runs"] == 2 and momentum["negative_runs"] == 2  # 48.3% < 50%
    backtest = by_key[("backtest_run", "momentum_walkforward")]
    assert backtest["runs"] == 2 and backtest["negative_runs"] == 1
    assert backtest["best_pct"] == 11.3 and backtest["worst_pct"] == -9.6
    assert backtest["metric_label"] == "дохідність, %"

    totals = registry["totals"]
    assert totals["experiments"] == 3
    assert totals["journal_records"] == 4
    assert totals["experiment_runs"] == 6  # baseline expands per strategy
    assert totals["negative_runs"] == 4
    assert totals["experiments_with_negatives"] == 3
    assert totals["invalid_lines"] == 0
    # sorted by runs desc, then kind/symbol/strategy
    assert registry["experiments"][0]["runs"] == 2


def test_experiment_registry_empty_journal(tmp_path):
    registry = PredictionJournalStore(tmp_path).experiment_registry()
    assert registry["experiments"] == []
    assert registry["totals"]["experiments"] == 0
    assert registry["totals"]["journal_records"] == 0


def test_experiments_endpoint_via_api(tmp_path, monkeypatch):
    import asyncio

    from httpx import ASGITransport, AsyncClient

    import backend.app.main as main_module
    from backend.app.main import app

    store = PredictionJournalStore(tmp_path)
    store.append(_record())
    monkeypatch.setenv("SESSION_TOKEN", "test-secret")
    monkeypatch.setattr(main_module, "_get_prediction_journal", lambda: store)

    async def run():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            ok = await client.get("/api/predictions/experiments",
                                  headers={"x-session-token": "test-secret"})
            anon = await client.get("/api/predictions/experiments")
            return ok, anon

    ok, anon = asyncio.run(run())
    assert ok.status_code == 200, ok.text
    body = ok.json()
    assert body["totals"]["journal_records"] == 1
    assert body["totals"]["experiments"] >= 1
    assert anon.status_code == 401


def test_hash_chain_detects_rewrite_with_recomputed_fingerprints(tmp_path):
    # RA-16 (0.2.51): ланцюг журналу прогонів — переписування із
    # перерахованими відбитками ламає prev_fingerprint наступного запису.
    from backend.app.prediction_journal import _fingerprint

    store = PredictionJournalStore(tmp_path)
    store.append(_record())
    store.append(_record("ETHUSDT"))
    store.append(_record("SOLUSDT"))
    path = tmp_path / "prediction_journal" / "journal.jsonl"
    records = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert records[0]["prev_fingerprint"] == ""
    assert records[1]["prev_fingerprint"] == records[0]["record_id"]

    records[0]["symbol"] = "HAXUSDT"
    body = {k: v for k, v in records[0].items() if k != "record_id"}
    records[0]["record_id"] = _fingerprint(body)
    path.write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records),
        encoding="utf-8")

    fresh = PredictionJournalStore(tmp_path)
    status = fresh.status()
    assert status["invalid_lines"] >= 1
    with pytest.raises(PredictionJournalError, match="пошкоджені рядки"):
        fresh.append(_record("ADAUSDT"))


def test_status_served_from_stat_cache_until_file_changes(tmp_path, monkeypatch):
    # DIAG-001 (27.12): status() перестав перечитувати журнал арени на
    # кожен виклик; зовнішня зміна файлу (stat) мусить ловитися чесно.
    # Доказ кешу: повторний status() не валідує жодного запису заново.
    store = PredictionJournalStore(tmp_path)
    store.append(_record())
    store.append(_record("ETHUSDT"))
    assert store.status()["count"] == 2

    validations = {"count": 0}
    original_valid = PredictionJournalStore._record_valid

    def counting(record):
        validations["count"] += 1
        return original_valid(record)

    monkeypatch.setattr(PredictionJournalStore, "_record_valid", staticmethod(counting))
    assert store.status()["count"] == 2
    assert validations["count"] == 0  # served from stat cache, no re-read

    # External damage changes stat -> honest rescan, append refused.
    path = tmp_path / "prediction_journal" / "journal.jsonl"
    with path.open("a", encoding="utf-8") as handle:
        handle.write("garbage\n")
    status = store.status()
    assert status["count"] == 2 and status["invalid_lines"] == 1
    assert validations["count"] == 2  # both records re-validated
    with pytest.raises(PredictionJournalError, match="пошкоджені рядки"):
        store.append(_record("ADAUSDT"))


def test_status_disk_cache_cold_start_without_validation(tmp_path, monkeypatch):
    # DIAG-001d: свіжий екземпляр віддає status() із дискового кешу
    # (той самий stat) без жодної валідації записів.
    store1 = PredictionJournalStore(tmp_path)
    store1.append(_record())
    store1.append(_record("ETHUSDT"))
    assert store1.status()["count"] == 2  # persist disk cache

    validations = {"count": 0}
    original_valid = PredictionJournalStore._record_valid

    def counting(record):
        validations["count"] += 1
        return original_valid(record)

    monkeypatch.setattr(PredictionJournalStore, "_record_valid", staticmethod(counting))
    store2 = PredictionJournalStore(tmp_path)
    status = store2.status()
    assert status["count"] == 2 and status["invalid_lines"] == 0
    assert status["records"][-1]["symbol"] == "ETHUSDT"
    assert validations["count"] == 0  # disk cache hit, no scan

    # Підправлений кеш (count без перерахунку sha256) ігнорується: чесний скан.
    cache_path = tmp_path / "prediction_journal" / "journal.status.json"
    payload = json.loads(cache_path.read_text(encoding="utf-8"))
    payload["count"] = 999
    cache_path.write_text(json.dumps(payload), encoding="utf-8")
    store3 = PredictionJournalStore(tmp_path)
    assert store3.status()["count"] == 2
    assert validations["count"] == 2


def test_append_uses_disk_status_cache_without_rescan(tmp_path, monkeypatch):
    # DIAG-001g: append після холодного старту бере seq/prev із дискового
    # кешу (той самий stat) — без перечитування/валідації всього журналу
    # (раніше кожен append масового прогону сканував журнал цілком).
    store1 = PredictionJournalStore(tmp_path)
    first = store1.append(_record())
    second = store1.append(_record("ETHUSDT"))

    validations = {"count": 0}
    original_valid = PredictionJournalStore._record_valid

    def counting(record):
        validations["count"] += 1
        return original_valid(record)

    monkeypatch.setattr(PredictionJournalStore, "_record_valid", staticmethod(counting))
    store2 = PredictionJournalStore(tmp_path)  # холодні пам'ятні кеші
    third = store2.append(_record("SOLUSDT"))
    assert validations["count"] == 0  # disk cache hit: жодного скану
    assert third["seq"] == 3
    assert third["prev_fingerprint"] == second["record_id"]
    assert store2.status()["count"] == 3

    # Нова сесія так само дописує без скану, ланцюг цілий.
    store3 = PredictionJournalStore(tmp_path)
    fourth = store3.append(_record("BNBUSDT"))
    assert fourth["seq"] == 4
    assert fourth["prev_fingerprint"] == third["record_id"]
    assert validations["count"] == 0
    # І чесна валідація всього журналу (без кешів) сходиться.
    monkeypatch.undo()
    store4 = PredictionJournalStore(tmp_path)
    store4._status_cache_path.unlink(missing_ok=True)
    assert store4.status()["count"] == 4
    assert first["seq"] == 1


def test_symbols_snapshot_matches_separate_reads(tmp_path):
    """DIAG-001k: symbols_snapshot (runs/latest/invalid одним читанням)
    тотожний трьом окремим методам."""
    from backend.app.prediction_journal import build_backtest_record

    store = PredictionJournalStore(tmp_path)
    store.append(_record("BTCUSDT"))
    store.append(_record("ETHUSDT"))
    store.append(_record("BTCUSDT"))
    store.append(build_backtest_record({
        "symbol": "BTCUSDT", "interval": "1m", "strategy": "momentum_walkforward",
        "model": "logistic", "horizon_bars": 5, "total_return_pct": -9.6,
        "final_equity": 9039.82, "trades": 61, "wins": 24,
    }, app_version="0.2.81"))
    store.append(build_backtest_record({
        "symbol": "BTCUSDT", "interval": "1m", "strategy": "momentum_walkforward",
        "model": "logistic", "horizon_bars": 5, "total_return_pct": 11.3,
        "final_equity": 11130.15, "trades": 63, "wins": 38,
    }, app_version="0.2.81"))

    runs, latest, invalid = store.symbols_snapshot()
    assert runs == store.per_symbol_runs()
    assert latest == store.latest_backtests_by_symbol()
    assert invalid == store.status()["invalid_lines"] == 0
    assert runs == {"BTCUSDT": 4, "ETHUSDT": 1}
    assert latest["BTCUSDT"]["total_return_pct"] == 11.3
    assert "ETHUSDT" not in latest


def test_experiment_registry_cached_until_journal_changes(tmp_path):
    # DIAG-001r (0.2.88): готовий реєстр не перегруповується, доки stat
    # журналу незмінний; новий запис інвалідує кеш за stat-ключем.
    store = PredictionJournalStore(tmp_path)
    store.append(_record())
    first = store.experiment_registry()
    second = store.experiment_registry()
    assert second is first
    store.append(_record())
    third = store.experiment_registry()
    assert third is not first
    assert third["totals"]["journal_records"] == first["totals"]["journal_records"] + 1
