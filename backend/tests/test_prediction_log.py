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
    # RA-10 (0.2.50): різні bar_index — різні свічки; час відкриття
    # виводиться з індексу (1m-крок), якщо тест не задав явний.
    if "bar_open_time_ms" not in overrides \
            and isinstance(record.get("bar_index"), int) \
            and not isinstance(record.get("bar_index"), bool):
        record["bar_open_time_ms"] = 600_000 + record["bar_index"] * 60_000
    return record


def test_append_many_and_status(tmp_path):
    store = PredictionLogStore(tmp_path)
    stored = store.append_many([_record(bar_index=i) for i in range(3)])
    assert stored == 3
    assert store.status() == {"count": 3, "pending": 0, "invalid_lines": 0}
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
    assert store.status() == {"count": 0, "pending": 0, "invalid_lines": 0}


@pytest.mark.parametrize("overrides", [
    {"predicted_probability_up": 1.5},
    {"predicted_probability_up": "висока"},
    {"predicted_direction": "SIDEWAYS"},
    {"actual_direction": "FLAT"},
    {"correct": "yes"},
    {"bar_index": True},
    {"bar_index": -1},
    {"symbol": ""},
    {"actual_direction": None, "correct": True},
    {"actual_direction": "UP", "correct": None},
])
def test_malformed_records_are_rejected(tmp_path, overrides):
    store = PredictionLogStore(tmp_path)
    with pytest.raises(PredictionLogError):
        store.append_many([_record(**overrides)])
    assert not store.path.exists()


def _regression_record(**overrides):
    record = _record(strategy="regression", model_version="ridge-return-stdlib-v1",
                     predicted_probability_up=None, predicted_direction="UP",
                     actual_direction="UP", correct=True,
                     predicted_return_pct=0.8, actual_return_pct=1.2)
    record.update(overrides)
    # RA-11: різні bar_index — різні свічки (час відкриття за індексом).
    if "bar_open_time_ms" not in overrides and isinstance(record.get("bar_index"), int) \
            and not isinstance(record.get("bar_index"), bool):
        record["bar_open_time_ms"] = 600_000 + record["bar_index"] * 60_000
    return record


def test_regression_record_shape_is_accepted(tmp_path):
    # AI4 (0.2.34): відсоток ходу замість імовірності — валідний запис журналу.
    store = PredictionLogStore(tmp_path)
    stored = store.append_many([_regression_record(bar_index=1)])
    assert stored == 1
    assert store.status() == {"count": 1, "pending": 0, "invalid_lines": 0}


@pytest.mark.parametrize("overrides", [
    {"predicted_probability_up": 0.7},                    # AI4 імовірності не має
    {"predicted_return_pct": None},                       # відсоток обов'язковий
    {"predicted_return_pct": -0.8},                       # мінус суперечить UP
    {"predicted_direction": "DOWN"},                      # плюс суперечить DOWN
    {"actual_return_pct": None},                          # вирішений запис: факт потрібен
    {"actual_return_pct": -1.2},                          # факт суперечить UP
    {"actual_direction": None, "correct": None},          # pending без actual_return нижче окремо
])
def test_malformed_regression_records_are_rejected(tmp_path, overrides):
    store = PredictionLogStore(tmp_path)
    record = _regression_record(**overrides)
    if overrides.get("actual_direction") is None and "actual_return_pct" not in overrides:
        record["actual_return_pct"] = 1.2  # pending не може нести факт
    with pytest.raises(PredictionLogError):
        store.append_many([record])
    assert not store.path.exists()


def test_regression_pending_record_is_accepted(tmp_path):
    store = PredictionLogStore(tmp_path)
    pending = _regression_record(actual_direction=None, correct=None,
                                 actual_return_pct=None)
    # None-поле факту прибираємо так, як це робить live-шлях у майбутньому:
    # запис прийнятний і з відсутнім ключем.
    assert store.append_many([pending]) == 1


def test_regression_stats_mae_and_brier_not_diluted(tmp_path):
    # AI4 не має імовірності: Brier монети/моделі рахується ЛИШЕ за
    # ймовірнісними записами AI1–AI3, а помилка відстані — окремий MAE %.
    store = PredictionLogStore(tmp_path)
    store.append_many([
        _record(bar_index=1, predicted_probability_up=0.7,
                actual_direction="UP", correct=True),
        _regression_record(bar_index=2, predicted_return_pct=0.8, actual_return_pct=1.2),
        _regression_record(bar_index=3, predicted_direction="DOWN",
                           predicted_return_pct=-0.5, actual_direction="UP",
                           actual_return_pct=0.5, correct=False),
    ])
    per_model = store.per_model_stats()["regression"]
    assert per_model["scored"] == 2
    assert per_model["correct"] == 1
    assert per_model["accuracy_pct"] == 50.0
    assert per_model["brier"] is None
    assert per_model["log_loss"] is None
    assert per_model["mae_return_pct"] == 0.7  # (|0.8-1.2| + |-0.5-0.5|) / 2
    per_symbol = store.per_symbol_stats()["BTCUSDT"]
    assert per_symbol["scored"] == 3
    assert per_symbol["brier"] == 0.09  # лише AI1 (0.7 проти UP), без AI4-нуля
    assert per_symbol["mae_return_pct"] == 0.7
    recent = store.recent_predictions(limit=10)
    assert recent["totals"]["scored"] == 3
    assert recent["totals"]["brier"] == 0.09
    regression_rows = [r for r in recent["predictions"] if r["strategy"] == "regression"]
    assert len(regression_rows) == 2
    assert regression_rows[0]["predicted_return_pct"] == -0.5
    assert regression_rows[0]["actual_return_pct"] == 0.5


def test_keys_cache_sees_external_append_and_tamper(tmp_path):
    # 0.2.35: кеш журналу не ховає зовнішні зміни — stat файлу змінився,
    # отже наступне читання повне, а сміттєвий рядок блокує дописування.
    store = PredictionLogStore(tmp_path)
    store.append_many([_record(bar_index=10)])
    assert (1_200_000, 5, "logistic") in store.prediction_keys("BTCUSDT", "1m")  # RA-10
    other = PredictionLogStore(tmp_path)
    other.append_many([_record(bar_index=11)])
    assert (1_260_000, 5, "logistic") in store.prediction_keys("BTCUSDT", "1m")
    # Наш власний швидкий append після кешу працює і одразу видимий у ключах.
    assert store.append_many([_record(bar_index=12)]) == 1
    assert (1_320_000, 5, "logistic") in store.prediction_keys("BTCUSDT", "1m")
    with store.path.open("a", encoding="utf-8") as handle:
        handle.write("{сміття\n")
    with pytest.raises(PredictionLogError):
        store.append_many([_record(bar_index=13)])


def test_stats_cache_reflects_own_append_and_external_damage(tmp_path):
    # 0.2.37: агрегати/записи кешуються за stat файлу — власний append одразу
    # видимий у статистиці (кеш подовжено + stat змінився), а зовнішнє
    # сміття ламає кеш і чесно показується як invalid_lines.
    store = PredictionLogStore(tmp_path)
    store.append_many([_record(bar_index=20)])
    first = store.per_model_stats()
    assert first["logistic"]["scored"] == 1
    # Мутація повернутого об'єкта не отруює кеш.
    first["logistic"]["scored"] = 999
    assert store.per_model_stats()["logistic"]["scored"] == 1
    store.append_many([_record(bar_index=21)])
    assert store.per_model_stats()["logistic"]["scored"] == 2
    assert store.status()["count"] == 2
    assert store.status()["invalid_lines"] == 0
    with store.path.open("a", encoding="utf-8") as handle:
        handle.write("{сміття\n")
    refreshed = store.status()
    assert refreshed["invalid_lines"] == 1
    assert refreshed["count"] == 2


def test_records_cache_cap_drops_cache_but_stats_stay_correct(tmp_path, monkeypatch):
    # 0.2.38: понад стелю кеш записів скидається (пам'ять), але статистика
    # лишається коректною — повне читання за новою версією файлу.
    import backend.app.prediction_log as prediction_log_module
    monkeypatch.setattr(prediction_log_module, "_RECORDS_CACHE_MAX", 3)
    store = PredictionLogStore(tmp_path)
    store.append_many([_record(bar_index=30), _record(bar_index=31)])
    assert store.per_model_stats()["logistic"]["scored"] == 2
    store.append_many([_record(bar_index=32), _record(bar_index=33)])
    assert store._records_cache is None
    assert store.per_model_stats()["logistic"]["scored"] == 4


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


def _pending_record(**overrides):
    return _record(kind="prediction", actual_direction=None, correct=None,
                   resolved=False, **overrides)


def test_pending_prediction_and_resolution(tmp_path):
    store = PredictionLogStore(tmp_path)
    assert store.append_many([_pending_record(bar_index=295), _pending_record(bar_index=296)]) == 2
    assert store.status() == {"count": 2, "pending": 2, "invalid_lines": 0}
    resolved = store.resolve_pending(symbol="BTCUSDT", interval="1m",
                                     outcomes={18_300_000: "UP", 18_360_000: "DOWN"}, app_version="0.1.84")
    assert resolved == 2
    assert store.status() == {"count": 2, "pending": 0, "invalid_lines": 0}
    # повторне закриття нічого не дописує
    assert store.resolve_pending(symbol="BTCUSDT", interval="1m",
                                 outcomes={18_300_000: "UP"}, app_version="0.1.84") == 0
    lines = store.path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 4  # 2 прогнози + 2 resolution
    resolution = json.loads(lines[2])
    assert resolution["kind"] == "resolution"
    assert resolution["actual_direction"] == "UP"
    assert resolution["correct"] is True


def test_flat_resolution_has_no_correct_value(tmp_path):
    store = PredictionLogStore(tmp_path)
    store.append_many([_pending_record(bar_index=10)])
    assert store.resolve_pending(symbol="BTCUSDT", interval="1m",
                                 outcomes={1_200_000: "FLAT"}) == 1
    assert store.status()["pending"] == 0
    resolution = json.loads(store.path.read_text(encoding="utf-8").splitlines()[1])
    assert resolution["actual_direction"] == "FLAT"
    assert resolution["correct"] is None


def test_resolution_for_other_series_is_ignored(tmp_path):
    store = PredictionLogStore(tmp_path)
    store.append_many([_pending_record(bar_index=10)])
    assert store.resolve_pending(symbol="ETHUSDT", interval="1m",
                                 outcomes={1_200_000: "UP"}) == 0
    assert store.resolve_pending(symbol="BTCUSDT", interval="1m",
                                 outcomes={1_260_000: "UP"}) == 0
    assert store.status()["pending"] == 1


def test_prediction_keys_dedup_source(tmp_path):
    store = PredictionLogStore(tmp_path)
    store.append_many([_pending_record(bar_index=10)])
    keys = store.prediction_keys("BTCUSDT", "1m")
    assert (1_200_000, 5, "logistic") in keys
    assert store.prediction_keys("ETHUSDT", "1m") == set()


def test_recent_predictions_merges_resolutions_and_totals(tmp_path):
    store = PredictionLogStore(tmp_path)
    store.append_many([
        _record(bar_index=10, bar_open_time_ms=600_000,
                predicted_probability_up=0.7),  # UP, correct (inline)
        _pending_record(bar_index=11, bar_open_time_ms=660_000,
                        predicted_probability_up=0.6),  # UP, resolves DOWN -> wrong
        _pending_record(bar_index=12, bar_open_time_ms=720_000,
                        predicted_probability_up=0.4,
                        predicted_direction="DOWN"),  # still pending
    ])
    assert store.resolve_pending(symbol="BTCUSDT", interval="1m",
                                 outcomes={660_000: "DOWN"}) == 1

    report = store.recent_predictions(limit=2)
    rows = report["predictions"]
    assert [row["bar_index"] for row in rows] == [12, 11]  # newest bar first
    assert rows[0]["resolved"] is False
    assert rows[0]["actual_direction"] is None
    assert rows[0]["correct"] is None
    assert rows[1]["resolved"] is True
    assert rows[1]["actual_direction"] == "DOWN"
    assert rows[1]["correct"] is False
    totals = report["totals"]
    assert totals["count"] == 3
    assert totals["pending"] == 1
    assert totals["resolved"] == 2
    assert totals["scored"] == 2
    assert totals["correct"] == 1
    assert totals["accuracy_pct"] == 50.0
    assert totals["accuracy_ci95"] == [9.5, 90.5]
    # ((0.7-1)^2 + (0.6-0)^2) / 2 = 0.225
    assert totals["brier"] == 0.225
    # CAL-001 (0.1.109): log-loss і біни надійності по тих самих прогнозах.
    assert totals["log_loss"] == 0.6365
    bins = {b["bin"]: b for b in report["reliability"]}
    assert bins[7]["count"] == 1
    assert bins[7]["predicted_pct"] == 70.0
    assert bins[7]["actual_pct"] == 100.0
    assert bins[6]["count"] == 1
    assert bins[6]["actual_pct"] == 0.0
    assert bins[0]["count"] == 0
    assert bins[0]["actual_pct"] is None
    assert report["invalid_lines"] == 0

    full = store.recent_predictions(limit=100)
    assert [row["bar_index"] for row in full["predictions"]] == [12, 11, 10]
    assert full["predictions"][2]["correct"] is True


def test_reliability_bins_edge_probabilities_and_log_loss_clip(tmp_path):
    # CAL-001: p=1.0 потрапляє в останній бін; log-loss кліпиться (не inf).
    store = PredictionLogStore(tmp_path)
    store.append_many([
        _record(bar_index=1, predicted_probability_up=0.05,
                predicted_direction="DOWN", actual_direction="DOWN", correct=True),
        _record(bar_index=2, predicted_probability_up=0.15,
                predicted_direction="DOWN", actual_direction="UP", correct=False),
        _record(bar_index=3, predicted_probability_up=0.95,
                actual_direction="UP", correct=True),
        _record(bar_index=4, predicted_probability_up=1.0,
                actual_direction="DOWN", correct=False),
    ])
    report = store.recent_predictions(limit=10)
    bins = {b["bin"]: b for b in report["reliability"]}
    assert bins[0]["count"] == 1 and bins[0]["actual_pct"] == 0.0
    assert bins[1]["actual_pct"] == 100.0
    assert bins[9]["count"] == 2
    assert bins[9]["predicted_pct"] == 97.5
    assert bins[9]["actual_pct"] == 50.0
    assert bins[5]["count"] == 0 and bins[5]["predicted_pct"] is None
    # (-ln(0.95) + -ln(0.15) + -ln(0.95) + -ln(1e-15)) / 4 = 9.1348
    assert report["totals"]["log_loss"] == 9.1348


def test_per_model_stats_groups_by_strategy_across_coins(tmp_path):
    store = PredictionLogStore(tmp_path)
    store.append_many([
        _record(bar_index=1, strategy="logistic", predicted_probability_up=0.7,
                actual_direction="UP", correct=True),
        _record(bar_index=2, strategy="logistic", predicted_probability_up=0.6,
                actual_direction="DOWN", correct=False),
        _record(bar_index=3, strategy="forest", model_version="forest-stdlib-v1",
                predicted_probability_up=0.9, actual_direction="UP", correct=True),
        _record(bar_index=4, symbol="ETHUSDT", strategy="forest",
                model_version="forest-stdlib-v1", predicted_probability_up=0.2,
                predicted_direction="DOWN", actual_direction="DOWN", correct=True),
        _pending_record(bar_index=5, strategy="knn", model_version="knn-stdlib-v1"),
    ])
    stats = store.per_model_stats()
    logistic = stats["logistic"]
    assert logistic["predictions"] == 2
    assert logistic["scored"] == 2
    assert logistic["correct"] == 1
    assert logistic["accuracy_pct"] == 50.0
    assert logistic["coins"] == 1
    assert logistic["log_loss"] == 0.6365
    forest = stats["forest"]
    assert forest["accuracy_pct"] == 100.0
    assert forest["correct"] == 2
    assert forest["coins"] == 2
    assert forest["model_version"] == "forest-stdlib-v1"
    knn = stats["knn"]
    assert knn["predictions"] == 1
    assert knn["pending"] == 1
    assert knn["scored"] == 0
    assert knn["accuracy_pct"] is None
    assert knn["accuracy_ci95"] is None


def test_arena_route_sorts_best_first_and_requires_auth(tmp_path, monkeypatch):
    import asyncio

    from httpx import ASGITransport, AsyncClient

    from backend.app import main as main_module
    from backend.app.main import app

    store = PredictionLogStore(tmp_path)
    store.append_many([
        _record(bar_index=1, strategy="logistic", predicted_probability_up=0.7,
                actual_direction="UP", correct=True),
        _record(bar_index=2, strategy="logistic", predicted_probability_up=0.6,
                actual_direction="DOWN", correct=False),
        _record(bar_index=3, strategy="forest", model_version="forest-stdlib-v1",
                predicted_probability_up=0.9, actual_direction="UP", correct=True),
    ])
    monkeypatch.setenv("SESSION_TOKEN", "test-secret")
    monkeypatch.setattr(main_module, "_get_prediction_log", lambda: store)

    async def run():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            ok = await client.get("/api/predictions/arena",
                                  headers={"x-session-token": "test-secret"})
            anon = await client.get("/api/predictions/arena")
            return ok, anon

    ok, anon = asyncio.run(run())
    assert ok.status_code == 200, ok.text
    names = [row["strategy"] for row in ok.json()["models"]]
    assert names == ["forest", "logistic"]  # 100% попереду 50%
    assert ok.json()["models"][0]["accuracy_ci95"] is not None
    assert ok.json()["generated_at"]
    assert anon.status_code == 401


def test_predictions_list_route_and_validation(tmp_path, monkeypatch):
    import asyncio

    from httpx import ASGITransport, AsyncClient

    from backend.app import main as main_module
    from backend.app.main import app

    store = PredictionLogStore(tmp_path)
    store.append_many([_pending_record(bar_index=295), _pending_record(bar_index=296)])
    monkeypatch.setenv("SESSION_TOKEN", "test-secret")
    monkeypatch.setattr(main_module, "_get_prediction_log", lambda: store)

    async def run():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            ok = await client.get("/api/predictions/list?limit=1",
                                  headers={"x-session-token": "test-secret"})
            bad = await client.get("/api/predictions/list?limit=0",
                                   headers={"x-session-token": "test-secret"})
            anon = await client.get("/api/predictions/list?limit=1")
            return ok, bad, anon

    ok, bad, anon = asyncio.run(run())
    assert ok.status_code == 200, ok.text
    body = ok.json()
    assert len(body["predictions"]) == 1
    assert body["totals"]["count"] == 2
    assert body["totals"]["pending"] == 2
    assert bad.status_code == 422
    assert anon.status_code == 401


def test_watched_series_are_distinct_series_from_predictions(tmp_path):
    store = PredictionLogStore(tmp_path)
    assert store.watched_series() == []
    store.append_many([_record(bar_index=1), _record(bar_index=2)])
    store.append_many([_record(bar_index=3, interval="5m", horizon_bars=15)])
    store.append_many([_pending_record(symbol="ETHUSDT", bar_index=1)])
    store.resolve_pending(symbol="ETHUSDT", interval="1m", outcomes={660_000: "UP"})
    watched = store.watched_series()
    assert watched == [("BTCUSDT", "1m", 5), ("BTCUSDT", "5m", 15), ("ETHUSDT", "1m", 5)]


def test_recent_predictions_calibration_correction_and_family(tmp_path):
    # CAL-001 completion (0.2.11) + STAT-003: 80 scored pairs, model says
    # 90% up while reality rises 80% — the split-half Platt report must
    # show a real second-half log-loss improvement; family of one coin
    # keeps the adjusted interval equal to the plain one.
    store = PredictionLogStore(tmp_path)
    store.append_many([
        _pending_record(bar_index=i, predicted_probability_up=0.9)
        for i in range(80)])
    outcomes = {600_000 + i * 60_000: ("DOWN" if i % 5 == 0 else "UP") for i in range(80)}
    assert store.resolve_pending(
        symbol="BTCUSDT", interval="1m", outcomes=outcomes) == 80

    report = store.recent_predictions(limit=5)
    correction = report["calibration_correction"]
    assert correction is not None
    assert correction["fit_rows"] == 40 and correction["eval_rows"] == 40
    assert correction["eval_log_loss_calibrated"] < correction["eval_log_loss_raw"]
    totals = report["totals"]
    assert totals["symbols_scored"] == 1
    assert totals["accuracy_ci95_adjusted"] == totals["accuracy_ci95"]


def test_recent_predictions_no_correction_below_evidence_floor(tmp_path):
    store = PredictionLogStore(tmp_path)
    store.append_many([_pending_record(bar_index=i) for i in range(10)])
    assert store.resolve_pending(
        symbol="BTCUSDT", interval="1m",
        outcomes={600_000 + i * 60_000: "UP" for i in range(10)}) == 10
    report = store.recent_predictions(limit=5)
    assert report["calibration_correction"] is None
    assert report["totals"]["symbols_scored"] == 1


def test_per_symbol_stats_log_loss_known_value(tmp_path):
    # COINSTATS-001 (0.2.13): per-coin log-loss with the same clipping as totals.
    # -(ln 0.7 + ln(1-0.6)) / 2 = 0.6365 (той самий контрольний випадок, що й у totals).
    store = PredictionLogStore(tmp_path)
    store.append_many([
        _record(bar_index=10, predicted_probability_up=0.7),  # UP, correct
        _record(bar_index=11, bar_open_time_ms=660_000,
                predicted_probability_up=0.6, actual_direction="DOWN",
                correct=False),  # wrong
    ])
    stats = store.per_symbol_stats()
    assert stats["BTCUSDT"]["log_loss"] == 0.6365
    assert stats["BTCUSDT"]["scored"] == 2
    assert stats["BTCUSDT"]["correct"] == 1


# 0.2.40: персистентні агрегати переживають рестарт — status/arena/latest
# беруться з сайдкара, журнал жодного разу не перечитують.
def test_agg_sidecar_survives_restart_without_rereading(tmp_path, monkeypatch):
    store = PredictionLogStore(tmp_path)
    store.append_many([
        _record(bar_index=10, actual_direction=None, correct=None),
        _record(bar_index=11, actual_direction=None, correct=None),
        _record(bar_index=12, symbol="ETHUSDT", actual_direction=None, correct=None),
    ])
    store.resolve_pending(symbol="BTCUSDT", interval="1m", outcomes={1_200_000: "UP"})
    before = (store.status(), store.per_model_stats(), store.per_symbol_stats(),
              store.latest_predictions())
    # Імітуємо протікання >2 с троттлінгу (або graceful flush перед рестартом).
    store._persist_agg_state(force=True)
    assert store._agg_path.exists()

    reads = {"count": 0}
    original = PredictionLogStore._read_records

    def counting(self):
        reads["count"] += 1
        return original(self)

    monkeypatch.setattr(PredictionLogStore, "_read_records", counting)
    fresh = PredictionLogStore(tmp_path)  # == рестарт backend
    after = (fresh.status(), fresh.per_model_stats(), fresh.per_symbol_stats(),
             fresh.latest_predictions())
    assert after == before
    assert reads["count"] == 0


# 0.2.40: перший append після рестарту (до будь-якого status) підхоплює
# сайдкар і оновлює його інкрементно — без повного перерахунку.
def test_first_append_after_restart_stays_incremental(tmp_path, monkeypatch):
    store = PredictionLogStore(tmp_path)
    store.append_many([_record(bar_index=10, actual_direction=None, correct=None)])

    reads = {"count": 0}
    original = PredictionLogStore._read_records

    def counting(self):
        reads["count"] += 1
        return original(self)

    monkeypatch.setattr(PredictionLogStore, "_read_records", counting)
    fresh = PredictionLogStore(tmp_path)
    fresh.append_many([_record(bar_index=11, actual_direction=None, correct=None)])
    reads["count"] = 0
    assert fresh.status() == {"count": 2, "pending": 2, "invalid_lines": 0}
    assert reads["count"] == 0


# 0.2.40: сайдкар, чий stat не збігається з файлом, ігнорується —
# status робить чесний перерахунок і переписує сайдкар.
def test_stale_sidecar_is_ignored_and_rebuilt(tmp_path):
    store = PredictionLogStore(tmp_path)
    store.append_many([_record(bar_index=10)])
    agg_path = store._agg_path
    payload = json.loads(agg_path.read_text(encoding="utf-8"))
    payload["size"] = 123
    payload["status_count"] = 999
    agg_path.write_text(json.dumps(payload), encoding="utf-8")

    fresh = PredictionLogStore(tmp_path)
    assert fresh.status()["count"] == 1
    # DIAG-001p (0.2.86): status() віддає лічильники з counts-кешу й
    # сайдкар не чіпає; перебудова битого сайдкара — на stats-шляху.
    fresh.per_symbol_stats()
    payload = json.loads(agg_path.read_text(encoding="utf-8"))
    assert payload["status_count"] == 1


# RA-03 (0.2.49): pooled per-symbol/totals intervals must be priced by
# distinct candles, not by records: 40 bars x 4 strategies, all correct,
# is scored=160 evidence over 40 independent bars — CI [91.2, 100.0],
# never the record-priced [97.7, 100.0] (auditor repro).
def test_pooled_intervals_priced_by_distinct_bars(tmp_path):
    strategies = ("logistic", "forest", "knn", "multi_1m5m")
    store = PredictionLogStore(tmp_path)
    store.append_many([
        _record(bar_index=i, bar_open_time_ms=600_000 + i * 60_000, strategy=name)
        for i in range(40) for name in strategies
    ])
    per_symbol = store.per_symbol_stats()["BTCUSDT"]
    assert per_symbol["scored"] == 160
    assert per_symbol["effective_bars"] == 40
    assert per_symbol["accuracy_ci95"] == [91.2, 100.0]
    # per-strategy rows stay honest on their own: 40 bars each.
    model = store.per_model_stats()["logistic"]
    assert model["scored"] == 40
    assert model["accuracy_ci95"] == [91.2, 100.0]
    totals = store.recent_predictions(limit=3)["totals"]
    assert totals["scored"] == 160
    assert totals["effective_bars"] == 40
    assert totals["accuracy_ci95"] == [91.2, 100.0]
    assert totals["accuracy_ci95_adjusted"][0] == 91.2  # family of one coin
    # sidecar v3 round-trip keeps the distinct-bar set across restarts
    fresh = PredictionLogStore(tmp_path)
    assert fresh.per_symbol_stats()["BTCUSDT"]["effective_bars"] == 40
    assert fresh.per_symbol_stats()["BTCUSDT"]["accuracy_ci95"] == [91.2, 100.0]


def test_pooled_effective_bars_via_pending_resolution(tmp_path):
    # RA-03: a candle resolved later through the pending path counts
    # once, however many strategies predicted on it.
    strategies = ("logistic", "forest", "knn", "multi_1m5m")
    store = PredictionLogStore(tmp_path)
    store.append_many([
        _pending_record(bar_index=10, bar_open_time_ms=600_000, strategy=name)
        for name in strategies
    ])
    assert store.resolve_pending(symbol="BTCUSDT", interval="1m",
                                 outcomes={600_000: "UP"}) == 4
    per_symbol = store.per_symbol_stats()["BTCUSDT"]
    assert per_symbol["scored"] == 4
    assert per_symbol["effective_bars"] == 1
    assert per_symbol["accuracy_ci95"] == [20.7, 100.0]  # n=1 bar, not n=4 records


def test_resolution_survives_gap_fill_index_shift(tmp_path):
    # RA-10 (0.2.50): pending-прогноз на свічці з часом T; потім історія
    # "доліковує" прогалину ПЕРЕД нею — позиційний bar_index зсувається,
    # а резолюція за bar_open_time_ms причеплюється до правильної свічки.
    # Старий ключ за індексом більше не матчиться (міграція свідома).
    store = PredictionLogStore(tmp_path)
    store.append_many([_pending_record(bar_index=10, bar_open_time_ms=1_200_000)])
    assert store.resolve_pending(symbol="BTCUSDT", interval="1m",
                                 outcomes={10: "UP"}) == 0
    assert store.resolve_pending(symbol="BTCUSDT", interval="1m",
                                 outcomes={1_200_000: "UP"}) == 1
    stats = store.per_symbol_stats()["BTCUSDT"]
    assert stats["scored"] == 1 and stats["correct"] == 1
    # dedup-ключ теж часовий: той самий бар під іншим позиційним номером —
    # та сама ідентичність (gap-fill не породжує дубль).
    from backend.app.prediction_log import prediction_dedup_key
    shifted = _pending_record(bar_index=42, bar_open_time_ms=1_200_000)
    assert prediction_dedup_key(shifted) == prediction_dedup_key(
        _pending_record(bar_index=10, bar_open_time_ms=1_200_000))
    assert store.prediction_keys("BTCUSDT", "1m") == {(1_200_000, 5, "logistic")}


def test_append_many_dedupes_under_lock(tmp_path):
    # RA-11 (0.2.51): повторний батч в append_many не пише дублів —
    # дедуп під локом сховища, а не лише попередній fetch ключів у main.
    # Дублі всередині одного батчу теж згортаються до одного запису.
    store = PredictionLogStore(tmp_path)
    batch = [_record(bar_index=i) for i in range(4)]
    assert store.append_many(batch) == 4
    assert store.append_many(batch) == 0
    assert store.status()["count"] == 4
    assert store.append_many([_record(bar_index=9), _record(bar_index=9)]) == 1
    assert store.status()["count"] == 5
    # Той самий бар під іншим позиційним номером (gap-fill зсув, RA-10) —
    # теж дубль за часом свічки.
    assert store.append_many([_record(bar_index=77, bar_open_time_ms=600_000 + 9 * 60_000)]) == 0
    assert store.status()["count"] == 5


def test_hash_chain_detects_rewrite_with_recomputed_fingerprints(tmp_path):
    # RA-16 (0.2.51): переписування історії журналу з перерахованими
    # відбитками (prev_fingerprint лишено як є) ламає ланцюг на
    # наступному записі — журнал стає пошкодженим, append відмовляє.
    from backend.app.prediction_journal import _fingerprint

    store = PredictionLogStore(tmp_path)
    store.append_many([_record(bar_index=i) for i in range(4)])
    records = [json.loads(line) for line in store.path.read_text(encoding="utf-8").splitlines()]
    assert records[0]["prev_fingerprint"] == ""
    assert records[1]["prev_fingerprint"] == records[0]["record_id"]
    assert records[2]["prev_fingerprint"] == records[1]["record_id"]

    records[1]["predicted_probability_up"] = 0.99
    body = {k: v for k, v in records[1].items() if k != "record_id"}
    records[1]["record_id"] = _fingerprint(body)
    store.path.write_text(
        "".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for r in records),
        encoding="utf-8")

    fresh = PredictionLogStore(tmp_path)
    status = fresh.status()
    assert status["invalid_lines"] >= 1
    with pytest.raises(PredictionLogError, match="пошкоджені рядки"):
        fresh.append_many([_record(bar_index=99)])


def test_tampered_sidecar_same_size_and_mtime_is_rejected(tmp_path):
    # RA-16 (0.2.51): підміна сайдкара зі збереженим size/mtime_ns
    # (старий ключ довіри) виявляється хешем вмісту — статистика
    # перебудовується з журналу, а не береться фальшива.
    import os

    store = PredictionLogStore(tmp_path)
    store.append_many([_record(bar_index=i) for i in range(3)])
    store._persist_agg_state(force=True)
    agg_path = store._agg_path
    text = agg_path.read_text(encoding="utf-8")
    assert '"status_count":3' in text
    stat = agg_path.stat()
    agg_path.write_text(text.replace('"status_count":3', '"status_count":9'), encoding="utf-8")
    os.utime(agg_path, ns=(stat.st_atime_ns, stat.st_mtime_ns))

    fresh = PredictionLogStore(tmp_path)
    assert fresh.status()["count"] == 3
    # DIAG-001p (0.2.86): як і вище — status із counts-кешу, tamper-evidence
    # сайдкара доводиться stats-шляхом (фальшиві 9 ніколи не віддаються).
    fresh.per_symbol_stats()
    payload = json.loads(agg_path.read_text(encoding="utf-8"))
    assert payload["status_count"] == 3
    assert payload["chain_head"]
