"""Stage 08 step 1 (ML-003): baseline rules on a chronological split."""
import pytest

from backend.app.baselines import BaselineError, evaluate_columns

STEP = 60_000
BASE = (1_700_000_100_000 // STEP) * STEP


def _columns(closes):
    n = len(closes)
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


def test_uptrend_always_up_and_momentum_perfect_majority_balanced_none():
    closes = [100.0 + 0.5 * i for i in range(300)]
    report = evaluate_columns(_columns(closes), horizon=5, step_ms=STEP)
    assert report["test_down_rows"] == 0
    assert report["strategies"]["always_up"]["accuracy_pct"] == 100.0
    assert report["strategies"]["momentum"]["accuracy_pct"] == 100.0
    # Немає DOWN у тесті → balanced accuracy не визначений (чесний None).
    assert report["strategies"]["always_up"]["balanced_accuracy_pct"] is None
    assert report["train_majority"] == "UP"


def test_sawtooth_mean_reversion_beats_momentum():
    closes = [100.0 if i % 2 == 0 else 110.0 for i in range(300)]
    report = evaluate_columns(_columns(closes), horizon=5, step_ms=STEP)
    assert report["strategies"]["mean_reversion"]["accuracy_pct"] == 100.0
    assert report["strategies"]["momentum"]["accuracy_pct"] == 0.0
    # Збалансована точність ловить різницю навіть на рівних класах.
    assert report["strategies"]["mean_reversion"]["balanced_accuracy_pct"] == 100.0


def test_walk_forward_calibration_correction_present_on_two_class_data():
    # CAL-001 completion (0.2.11): sawtooth gives both classes out-of-sample;
    # each probabilistic strategy must carry a split-half Platt report whose
    # eval metrics are real numbers, and the journal summary must flatten it.
    from backend.app.prediction_journal import _strategy_summary
    closes = [100.0 if i % 2 == 0 else 110.0 for i in range(400)]
    report = evaluate_columns(_columns(closes), horizon=5, step_ms=STEP, folds=3)
    for name in ("logistic", "forest"):
        correction = report["strategies"][name].get("calibration_correction")
        assert correction is not None, name
        assert correction["method"] == "platt_split_half"
        assert correction["fit_rows"] > 0 and correction["eval_rows"] > 0
        assert correction["eval_log_loss_raw"] is not None
        assert correction["eval_log_loss_calibrated"] is not None
        summary = _strategy_summary(report["strategies"][name])
        assert summary["calibration_platt_a"] == correction["platt_a"]
        assert summary["calibration_eval_log_loss_raw"] == correction["eval_log_loss_raw"]
        assert summary["calibration_eval_log_loss_calibrated"] == \
            correction["eval_log_loss_calibrated"]


def test_split_is_chronological_with_embargo():
    closes = [100.0 + (i % 9) for i in range(400)]
    report = evaluate_columns(_columns(closes), horizon=5, test_fraction=0.3, step_ms=STEP)
    assert report["embargo_rows"] == 5
    assert report["train_rows"] + report["embargo_rows"] + report["test_rows"] \
        == report["labeled_rows"]
    assert report["train_rows"] > 0 and report["test_rows"] > 0
    assert set(report["strategies"]) == {
        "always_up", "majority", "momentum", "mean_reversion", "rsi_rule", "logistic", "forest", "boosting", "book_agent"}


def test_flat_forward_returns_are_excluded_and_counted():
    closes = [100.0] * 150 + [100.0 + i for i in range(150)]
    report = evaluate_columns(_columns(closes), horizon=5, step_ms=STEP)
    assert report["excluded_flat_rows"] > 0
    total_scored = report["strategies"]["always_up"]["scored"]
    assert total_scored <= report["test_rows"]


def test_insufficient_data_and_bad_horizon_rejected():
    with pytest.raises(BaselineError, match="Замало свічок"):
        evaluate_columns(_columns([100.0] * 20), horizon=5)
    with pytest.raises(BaselineError, match="Горизонт"):
        evaluate_columns(_columns([100.0 + i for i in range(200)]), horizon=0)
    with pytest.raises(BaselineError, match="Горизонт"):
        evaluate_columns(_columns([100.0 + i for i in range(200)]), horizon=61)


def test_walk_forward_uptrend_pooled_and_per_fold():
    closes = [100.0 + 0.5 * i for i in range(400)]
    report = evaluate_columns(_columns(closes), horizon=5, step_ms=STEP, folds=3)
    assert report["mode"] == "walk_forward"
    assert report["folds_count"] == 3
    assert len(report["folds"]) == 3
    assert report["strategies"]["always_up"]["accuracy_pct"] == 100.0
    assert report["strategies"]["momentum"]["accuracy_pct"] == 100.0
    assert sum(f["test_rows"] for f in report["folds"]) == report["test_rows"]
    for fold in report["folds"]:
        assert fold["embargo_rows"] == 5
        assert fold["strategies"]["always_up"]["accuracy_pct"] == 100.0
    logistic = report["strategies"]["logistic"]
    assert logistic["scored"] > 0
    assert logistic["brier_score"] is not None


def test_walk_forward_sawtooth_mean_reversion_pooled():
    closes = [100.0 if i % 2 == 0 else 110.0 for i in range(400)]
    report = evaluate_columns(_columns(closes), horizon=5, step_ms=STEP, folds=4)
    assert report["strategies"]["mean_reversion"]["accuracy_pct"] == 100.0
    assert report["strategies"]["momentum"]["accuracy_pct"] == 0.0


def test_walk_forward_validation():
    closes = [100.0 + 0.25 * i for i in range(400)]
    with pytest.raises(BaselineError, match="фолдів"):
        evaluate_columns(_columns(closes), horizon=5, folds=13)
    with pytest.raises(BaselineError, match="walk-forward"):
        evaluate_columns(_columns([100.0 + i for i in range(120)]), horizon=5, folds=3)


def test_evaluate_parquet_missing_column_is_honest_baseline_error():
    """0.1.45: schema mismatch must surface as 422 text, never a bare 500."""
    from backend.app.baselines import BaselineError, evaluate_parquet

    class _FakeTable:
        def column(self, name):
            raise KeyError(name)

    class _FakeStore:
        def load(self, symbol, interval):
            return _FakeTable()

    with pytest.raises(BaselineError, match="схеми колонок"):
        evaluate_parquet(_FakeStore(), "BTCUSDT", "1m")


def test_calibration_perfect_and_worst_cases():
    from backend.app.baselines import _calibration

    perfect = [(0.05, 0)] * 19 + [(0.05, 1)] + [(0.95, 1)] * 19 + [(0.95, 0)]
    cal = _calibration(perfect)
    assert cal["expected_calibration_error"] == 0.0
    assert cal["bins_count"] == 2
    worst = _calibration([(0.9, 0)] * 10)
    assert worst["expected_calibration_error"] == 0.9
    assert _calibration([]) is None


def test_logistic_report_includes_calibration_split_and_walk_forward():
    closes = [100.0 + (i % 9) for i in range(400)]
    report = evaluate_columns(_columns(closes), horizon=5, step_ms=STEP)
    cal = report["strategies"]["logistic"]["calibration"]
    assert cal is not None and 0 <= cal["expected_calibration_error"] <= 1
    assert sum(b["count"] for b in cal["bins"]) == report["strategies"]["logistic"]["scored"]

    closes = [100.0 + (i % 9) for i in range(600)]
    report = evaluate_columns(_columns(closes), horizon=5, step_ms=STEP, folds=5)
    cal = report["strategies"]["logistic"]["calibration"]
    assert cal is not None
    assert sum(b["count"] for b in cal["bins"]) == report["strategies"]["logistic"]["scored"]
    assert all(0 <= f["strategies"]["logistic"]["expected_calibration_error"] <= 1
               for f in report["folds"])


def test_forest_learns_inverted_momentum_sawtooth_with_calibration():
    """Sawtooth: horizon-5 label = opposite of ret_1 sign. Momentum scores
    0% here; the forest splits on ret_1 and should learn the inversion."""
    closes = [100.0 if i % 2 == 0 else 110.0 for i in range(400)]
    report = evaluate_columns(_columns(closes), horizon=5, step_ms=STEP)
    forest = report["strategies"]["forest"]
    assert forest["accuracy_pct"] >= 90.0
    cal = forest["calibration"]
    assert cal is not None and 0 <= cal["expected_calibration_error"] <= 1
    assert sum(b["count"] for b in cal["bins"]) == forest["scored"]
    assert forest["brier_score"] is not None


def test_walk_forward_forest_pooled_calibration():
    closes = [100.0 + (i % 9) for i in range(600)]
    report = evaluate_columns(_columns(closes), horizon=5, step_ms=STEP, folds=5)
    cal = report["strategies"]["forest"]["calibration"]
    assert cal is not None
    assert sum(b["count"] for b in cal["bins"]) == report["strategies"]["forest"]["scored"]
    assert all(0 <= f["strategies"]["forest"]["expected_calibration_error"] <= 1
               for f in report["folds"])


def test_regime_helpers_never_guess_missing_or_nonfinite_values():
    from backend.app.baselines import _trend_regime, _volatility_regime

    assert _trend_regime({"ema_gap_12_26": 0.01}) == "up"
    assert _trend_regime({"ema_gap_12_26": -0.01}) == "down"
    assert _trend_regime({"ema_gap_12_26": 0.0}) == "range"
    assert _trend_regime({"ema_gap_12_26": None}) is None
    assert _trend_regime({"ema_gap_12_26": float("inf")}) is None
    assert _volatility_regime({"atr_pct_14": 0.002}) == "high"
    assert _volatility_regime({"atr_pct_14": 0.001}) == "high"
    assert _volatility_regime({"atr_pct_14": 0.0005}) == "low"
    assert _volatility_regime({}) is None


def test_regime_breakdown_accounts_split_and_walk_forward_rows():
    closes = [100.0 + 0.5 * i for i in range(300)]
    split = evaluate_columns(_columns(closes), horizon=5, step_ms=STEP)
    regimes = split["regime_breakdown"]
    assert set(regimes["trend"]) == {"up", "down", "range"}
    assert set(regimes["volatility"]) == {"low", "high"}
    assert "ema_gap_12_26" in regimes["definitions"]["trend"]
    assert regimes["trend"]["up"]["always_up"]["accuracy_pct"] == 100.0
    assert regimes["trend"]["up"]["momentum"]["accuracy_pct"] == 100.0
    assert set(regimes["trend"]["up"]) == set(split["strategies"])
    trend_scored = sum(item["always_up"]["scored"] for item in regimes["trend"].values())
    assert trend_scored + regimes["excluded_missing_trend_rows"] == split["test_rows"]
    vol_scored = sum(item["always_up"]["scored"] for item in regimes["volatility"].values())
    assert vol_scored + regimes["excluded_missing_volatility_rows"] == split["test_rows"]

    closes = [100.0 if i % 2 == 0 else 110.0 for i in range(400)]
    walk = evaluate_columns(_columns(closes), horizon=5, step_ms=STEP, folds=4)
    walk_regimes = walk["regime_breakdown"]
    trend_scored = sum(item["always_up"]["scored"] for item in walk_regimes["trend"].values())
    assert trend_scored + walk_regimes["excluded_missing_trend_rows"] == walk["test_rows"]
    assert walk_regimes["trend"]["up"]["mean_reversion"]["scored"] >= 0
    assert walk_regimes["volatility"]["high"]["always_up"]["scored"] + \
        walk_regimes["volatility"]["low"]["always_up"]["scored"] + \
        walk_regimes["excluded_missing_volatility_rows"] == walk["test_rows"]


def test_horizon_comparison_summarizes_each_horizon():
    from backend.app.baselines import evaluate_columns_horizons

    closes = [100.0 + 0.5 * i for i in range(400)]
    report = evaluate_columns_horizons(
        _columns(closes), horizons=(1, 5, 15), folds=3, step_ms=STEP)
    assert report["mode"] == "walk_forward"
    assert report["folds_count"] == 3
    assert report["horizons"] == [1, 5, 15]
    assert [item["horizon_bars"] for item in report["comparisons"]] == [1, 5, 15]
    first = report["comparisons"][0]
    assert set(first["strategies"]) == {"always_up", "momentum", "logistic", "forest", "boosting", "book_agent"}
    assert first["strategies"]["always_up"]["accuracy_pct"] == 100.0
    assert first["strategies"]["momentum"]["accuracy_pct"] == 100.0
    assert first["strategies"]["logistic"]["scored"] > 0
    assert first["strategies"]["logistic"]["brier_score"] is not None
    # Чистий висхідний тренд: DOWN-класу в тесті немає → balanced не визначений чесно.
    assert first["best_by_balanced_accuracy"] is None
    assert first["logistic_vs_naive_balanced_delta_pp"] is None


def test_horizon_comparison_reports_per_horizon_errors_and_validates_input():
    from backend.app.baselines import evaluate_columns_horizons

    closes = [100.0 + 0.25 * i for i in range(120)]
    report = evaluate_columns_horizons(
        _columns(closes), horizons=(5, 30), folds=3, step_ms=STEP)
    assert [item["horizon_bars"] for item in report["comparisons"]] == [5, 30]
    assert all("error" in item and "strategies" not in item for item in report["comparisons"])

    with pytest.raises(BaselineError, match="Горизонт"):
        evaluate_columns_horizons(_columns(closes), horizons=(0,), folds=3)
    with pytest.raises(BaselineError, match="фолдів"):
        evaluate_columns_horizons(_columns(closes), horizons=(5,), folds=13)


def _trend_closes(segments=5, per_segment=60):
    closes = []
    price = 1000.0
    for segment in range(segments):
        step = 1.0 if segment % 2 == 0 else -1.0
        for _ in range(per_segment):
            price += step
            closes.append(price)
    return closes


def test_advantage_verdict_not_confirmed_when_majority_ties():
    # Монотонний ряд: majority = 100%, моделі ніде взяти перевагу —
    # чесний вердикт "не підтверджено", навіть за accuracy 100%.
    from backend.app.baselines import evaluate_columns as _evaluate

    report = _evaluate(_columns([100.0 + i for i in range(300)]), horizon=5, step_ms=STEP)
    logistic = report["strategies"]["logistic"]
    assert logistic["advantage_verdict"] == "ADVANTAGE_NOT_CONFIRMED"
    assert logistic["advantage_margin_pct"] == 0.0


def test_advantage_verdict_confirmed_on_learnable_trend():
    from backend.app.baselines import evaluate_columns as _evaluate

    report = _evaluate(_columns(_trend_closes()), horizon=5, step_ms=STEP)
    logistic = report["strategies"]["logistic"]
    assert logistic["advantage_verdict"] == "ADVANTAGE_CONFIRMED"
    assert logistic["advantage_margin_pct"] > 0
    assert logistic["brier_score"] < 0.25
    # walk-forward шлях теж несе вердикт (пул по фолдах)
    wf = _evaluate(_columns(_trend_closes()), horizon=5, step_ms=STEP, folds=3)
    assert wf["strategies"]["logistic"]["advantage_verdict"] in (
        "ADVANTAGE_CONFIRMED", "ADVANTAGE_NOT_CONFIRMED")
    assert wf["strategies"]["forest"]["advantage_verdict"] in (
        "ADVANTAGE_CONFIRMED", "ADVANTAGE_NOT_CONFIRMED")


def test_live_explanation_uses_real_contributions():
    from backend.app.baselines import evaluate_columns_live_predictions
    from backend.app.features import FEATURE_NAMES

    report = evaluate_columns_live_predictions(
        _columns(_trend_closes()), horizon=5, step_ms=STEP)
    explanation = report["latest_explanation"]
    assert explanation is not None
    assert explanation["direction"] in ("UP", "DOWN")
    assert explanation["probability_up"] == report["predictions"][-1]["predicted_probability_up"]
    top = explanation["top"]
    assert 1 <= len(top) <= 3
    magnitudes = [abs(item["contribution"]) for item in top]
    assert magnitudes == sorted(magnitudes, reverse=True)
    assert all(item["feature"] in FEATURE_NAMES for item in top)

    # Константна модель (один клас у train) пояснення не має — чесно None.
    constant = evaluate_columns_live_predictions(
        _columns([100.0 + i for i in range(300)]), horizon=5, step_ms=STEP)
    assert constant["latest_explanation"] is None


def test_journal_baseline_record_carries_verdict():
    from backend.app.prediction_journal import build_baseline_record

    metrics = {
        "scored": 10, "correct": 8, "accuracy_pct": 80.0,
        "balanced_accuracy_pct": 79.0, "brier_score": 0.16,
        "advantage_verdict": "ADVANTAGE_CONFIRMED", "advantage_margin_pct": 20.0,
    }
    report = {
        "symbol": "BTCUSDT", "interval": "1m", "mode": "split", "horizon_bars": 5,
        "strategies": {"logistic": dict(metrics), "majority": dict(metrics)},
    }
    record = build_baseline_record(report, app_version="0.1.96")
    assert record["strategies"]["logistic"]["advantage_verdict"] == "ADVANTAGE_CONFIRMED"
    assert record["strategies"]["logistic"]["advantage_margin_pct"] == 20.0


def _columns_with_hole(closes, hole_after=149, missing_bars=59):
    """Серія з дірою: після бара hole_after бракує missing_bars свічок."""
    cols = _columns(closes)
    cols["open_time_ms"] = [
        t if i <= hole_after else t + missing_bars * STEP
        for i, t in enumerate(cols["open_time_ms"])
    ]
    return cols


def _hole_closes():
    # До діри ціна зростає, після — різко нижча: наївна мітка барів
    # 145..149 (горизонт 5 через діру) була б DOWN за закриттям ~65 хв потому.
    return ([100.0 + 0.5 * i for i in range(150)]
            + [50.0 + 0.5 * (i - 150) for i in range(150, 300)])


def test_direction_labels_exclude_gap_crossing_rows():
    # 0.2.48 (RA-02): бари, чиє lookahead-вікно містить не-step крок,
    # виключаються з окремим лічильником; без діри поведінка незмінна.
    from backend.app.baselines import _build_labeled

    closes = _hole_closes()
    labeled, _flat, gap_rows, _n = _build_labeled(
        _columns_with_hole(closes), horizon=5, step_ms=STEP)
    assert gap_rows == 5
    labeled_indexes = {i for i, _f, _a in labeled}
    assert labeled_indexes.isdisjoint(range(145, 150))

    _l2, _f2, gap_rows_clean, _n2 = _build_labeled(
        _columns(closes), horizon=5, step_ms=STEP)
    assert gap_rows_clean == 0

    report = evaluate_columns(_columns_with_hole(closes), horizon=5, step_ms=STEP)
    assert report["excluded_gap_rows"] == 5
    assert report["excluded_flat_rows"] == 0


def test_live_and_per_bar_reports_count_gap_rows():
    from backend.app.baselines import (
        evaluate_columns_live_predictions,
        evaluate_columns_per_bar,
    )

    closes = _hole_closes()
    live = evaluate_columns_live_predictions(
        _columns_with_hole(closes), horizon=5, step_ms=STEP)
    assert live["excluded_gap_rows"] == 5
    # RA-10: ключі known_outcomes — часи відкриття свічок, не позиції.
    assert all(str(BASE + i * STEP) not in live["known_outcomes"] for i in range(145, 150))
    assert str(BASE + 100 * STEP) in live["known_outcomes"]

    per_bar = evaluate_columns_per_bar(
        _columns_with_hole(closes), horizon=5, step_ms=STEP)
    assert per_bar["excluded_gap_rows"] == 5


def test_advantage_verdict_requires_significance():
    # RA-04 (0.2.49): +0.01 п.п. на 30 рядках — шум, не підтвердження;
    # велика перевага на великій вибірці — підтвердження (відтворення аудитора).
    from backend.app.baselines import _add_advantage_verdicts

    strategies = {
        "majority": {"accuracy_pct": 50.0, "scored": 500, "correct": 250},
        "logistic": {"accuracy_pct": 50.01, "correct": 15, "scored": 30,
                     "brier_score": 0.2499},
        "forest": {"accuracy_pct": 95.0, "correct": 475, "scored": 500,
                   "brier_score": 0.2},
    }
    _add_advantage_verdicts(strategies)
    logistic = strategies["logistic"]
    assert logistic["advantage_margin_pct"] == 0.01
    assert logistic["advantage_significant"] is False
    assert logistic["advantage_verdict"] == "ADVANTAGE_NOT_CONFIRMED"
    # обсяг вибірки й інтервал публічні поряд із вердиктом
    assert logistic["scored"] == 30
    assert logistic["accuracy_ci95_adjusted"] is not None
    assert logistic["accuracy_ci95_adjusted"][0] < 50.0
    forest = strategies["forest"]
    assert forest["advantage_significant"] is True
    assert forest["advantage_verdict"] == "ADVANTAGE_CONFIRMED"


class _FakeParquetStore:
    def load(self, symbol, interval):
        return object()

    def manifest_entry(self, symbol, interval):
        return {}


def test_parquet_loader_rejects_received_before_close(monkeypatch):
    # RA-19 (0.2.51): received_at раніше за закриття свічки (look-ahead)
    # у Parquet — ML-шлях відхиляє серію з причиною, а не рахує на ній.
    import backend.app.baselines as baselines_module
    from backend.app.baselines import evaluate_parquet

    columns = _columns([100.0 + 0.5 * i for i in range(300)])
    columns["received_at"] = [c - 1000 for c in columns["close_time_ms"]]
    monkeypatch.setattr(baselines_module, "pylist_columns", lambda table: dict(columns))
    with pytest.raises(BaselineError, match="received_at"):
        evaluate_parquet(_FakeParquetStore(), "BTCUSDT", "1m")


def test_parquet_loader_warns_degraded_series_in_report(monkeypatch):
    # RA-19 (0.2.51): серія з пропущеною свічкою (DEGRADED) рахується,
    # але звіт несе data_quality із missing_steps — мовчазного приховування
    # прогалин на ML-шляхах більше немає.
    import backend.app.baselines as baselines_module
    from backend.app.baselines import evaluate_parquet

    columns = _columns([100.0 + 0.5 * i for i in range(300)])
    for key in columns:
        columns[key] = [v for j, v in enumerate(columns[key]) if j != 150]
    monkeypatch.setattr(baselines_module, "pylist_columns", lambda table: dict(columns))
    report = evaluate_parquet(_FakeParquetStore(), "BTCUSDT", "1m")
    assert report["data_quality"]["status"] == "DEGRADED"
    assert report["data_quality"]["missing_steps"] >= 1


def test_live_model_trains_on_all_labeled_with_tail_embargo():
    # RA-21 (0.2.51): live-модель бачить усю історію, а не лише перші 70%:
    # навчальна частина — усі розмічені мінус хвостове ембарго horizon, а
    # дата останнього тренувального бару лежить після 70%-межі ряду.
    from backend.app.baselines import evaluate_columns_live_predictions

    columns = _columns(_trend_closes())
    report = evaluate_columns_live_predictions(columns, horizon=5, step_ms=STEP)
    assert report["train_policy"] == "all_labeled_minus_tail_embargo"
    assert report["train_rows"] == report["labeled_rows"] - 5
    assert report["embargo_rows"] == 5
    n = len(columns["open_time_ms"])
    assert report["model_trained_through_open_time_ms"] > columns["open_time_ms"][int(n * 0.7)]


def test_live_signal_follows_freshest_segment_after_trend_inversion():
    # RA-21 (0.2.51): після розвороту тренду (довгий підйом → круте падіння)
    # останні live-прогнози відповідають свіжим (низхідним) даним, бо
    # модель навчалася і на них, а не лише на перших 70% історії.
    from backend.app.baselines import evaluate_columns_live_predictions

    closes = [100.0 + 0.3 * i for i in range(450)] + [235.0 - 0.9 * i for i in range(150)]
    report = evaluate_columns_live_predictions(_columns(closes), horizon=5, step_ms=STEP)
    assert report["predictions"]
    assert report["predictions"][-1]["predicted_direction"] == "DOWN"
