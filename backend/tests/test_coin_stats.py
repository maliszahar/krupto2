"""STAT-001 (0.1.93): per-coin statistics aggregation.

The page must never invent numbers: accuracy/Brier come only from
resolved UP/DOWN predictions (FLAT is closed but unscored), and a coin
appears only when some store actually holds data for it.
"""
import asyncio

import pytest
from httpx import ASGITransport, AsyncClient

from backend.app.coin_stats import (
    attach_champion_scores, build_coin_statistics, global_coin_leaderboard,
)
from backend.app.stats_math import (
    adjusted_ci95_pct, bonferroni_z, ci_excludes_pct, wilson_ci95_pct,
)


def test_wilson_ci95_known_values():
    # STAT-003 (0.1.108): контрольні значення інтервалу Вілсона.
    assert wilson_ci95_pct(213, 258) == [77.5, 86.7]  # LAZIO: 50% далеко поза
    assert wilson_ci95_pct(243, 458) == [48.5, 57.6]  # ZIL: 50% усередині
    assert wilson_ci95_pct(1, 2) == [9.5, 90.5]
    assert wilson_ci95_pct(0, 10) == [0.0, 27.8]
    assert wilson_ci95_pct(99, 99) == [96.3, 100.0]
    assert wilson_ci95_pct(0, 0) is None
    assert wilson_ci95_pct(5, -1) is None


def test_bonferroni_z_and_adjusted_interval_known_values():
    # STAT-003 completion (0.2.11): family-wise pricing of coin scanning.
    assert bonferroni_z(1) == 1.96
    assert bonferroni_z(0) == 1.96
    assert bonferroni_z(529) == pytest.approx(3.896, abs=0.01)
    # Family of one: adjusted == plain 95% interval.
    assert adjusted_ci95_pct(213, 258, 1) == wilson_ci95_pct(213, 258)
    # LAZIO 213/258 survives even a 529-coin family correction…
    lazio_adjusted = adjusted_ci95_pct(213, 258, 529)
    assert lazio_adjusted is not None and lazio_adjusted[0] > 50.0
    assert ci_excludes_pct(lazio_adjusted) is True
    # …while ZIL 243/458 does not clear 50% even uncorrected, and the
    # corrected interval is strictly wider than the plain one.
    zil_plain = wilson_ci95_pct(243, 458)
    zil_adjusted = adjusted_ci95_pct(243, 458, 529)
    assert ci_excludes_pct(zil_plain) is False
    assert zil_adjusted[0] < zil_plain[0] and zil_adjusted[1] > zil_plain[1]
    assert adjusted_ci95_pct(0, 0, 529) is None
    assert ci_excludes_pct(None) is False


def test_coin_statistics_family_accounting():
    report = build_coin_statistics(
        history_status={"entries": []},
        parquet_status={"entries": []},
        prediction_stats={
            "LAZIOUSDT": {"predictions": 258, "resolved": 258, "scored": 258,
                          "correct": 213, "pending": 0,
                          "accuracy_pct": 82.56, "brier": 0.14},
            "ZILUSDT": {"predictions": 458, "resolved": 458, "scored": 458,
                        "correct": 243, "pending": 0,
                        "accuracy_pct": 53.06, "brier": 0.2505},
            "NEWUSDT": {"predictions": 3, "resolved": 0, "scored": 0,
                        "correct": 0, "pending": 3,
                        "accuracy_pct": None, "brier": None},
        },
        journal_runs={},
    )
    totals = report["totals"]
    # Two coins actually scored -> family of 2, luck expects 0.1 false hits.
    assert totals["coins_scored"] == 2
    assert totals["expected_false_positives"] == 0.1
    by_symbol = {coin["symbol"]: coin for coin in report["coins"]}
    lazio, zil, new = by_symbol["LAZIOUSDT"], by_symbol["ZILUSDT"], by_symbol["NEWUSDT"]
    assert lazio["significant"] is True and lazio["significant_adjusted"] is True
    assert zil["significant"] is False and zil["significant_adjusted"] is False
    assert new["accuracy_ci95"] is None and new["accuracy_ci95_adjusted"] is None
    assert new["significant"] is False and new["significant_adjusted"] is False
    assert totals["significant_coins"] == 1
    assert totals["significant_adjusted_coins"] == 1
from backend.app.history import HistoryStore
from backend.app.main import app
from backend.app.parquet_store import ParquetStore
from backend.app.prediction_journal import PredictionJournalStore
from backend.app.prediction_log import PredictionLogStore


def _prediction(**overrides):
    record = {
        "prediction_version": "per-bar-predictions-v2",
        "symbol": "BTCUSDT",
        "interval": "1m",
        "horizon_bars": 5,
        "strategy": "logistic",
        "model_version": "logistic-stdlib-v1",
        "bar_index": 10,
        "bar_open_time_ms": 600_000,
        "predicted_probability_up": 0.8,
        "predicted_direction": "UP",
        "actual_direction": "UP",
        "correct": True,
        "app_version": "0.1.93",
    }
    record.update(overrides)
    # Real candles: distinct bar_index means a distinct open time
    # (RA-03 keys bar identity by open time first).
    if "bar_open_time_ms" not in overrides and isinstance(record.get("bar_index"), int) \
            and not isinstance(record.get("bar_index"), bool):
        record["bar_open_time_ms"] = 600_000 + record["bar_index"] * 60_000
    return record


def test_per_symbol_stats_scores_only_real_outcomes(tmp_path):
    store = PredictionLogStore(tmp_path)
    store.append_many([
        _prediction(bar_index=0),  # UP, correct, p=0.8
        _prediction(bar_index=1, predicted_probability_up=0.6,
                    actual_direction="DOWN", correct=False),
        _prediction(bar_index=2, actual_direction=None, correct=None),  # pending
        _prediction(bar_index=3, actual_direction=None, correct=None),  # -> FLAT
        _prediction(symbol="ETHUSDT", bar_index=0,
                    actual_direction=None, correct=None),  # pending forever
    ])
    resolved = store.resolve_pending(
        symbol="BTCUSDT", interval="1m", outcomes={780_000: "FLAT"})
    assert resolved == 1

    stats = store.per_symbol_stats()
    btc = stats["BTCUSDT"]
    assert btc["predictions"] == 4
    assert btc["resolved"] == 3  # 2 scored + 1 FLAT
    assert btc["scored"] == 2
    assert btc["correct"] == 1
    assert btc["pending"] == 1
    assert btc["accuracy_pct"] == 50.0
    assert btc["effective_bars"] == 2  # RA-03: дві scored-свічки нарізно
    assert btc["accuracy_ci95"] == [9.5, 90.5]  # 1/2: майже ніякої впевненості
    # ((0.8-1)^2 + (0.6-0)^2) / 2 = 0.2
    assert btc["brier"] == 0.2

    eth = stats["ETHUSDT"]
    assert eth["predictions"] == 1
    assert eth["pending"] == 1
    assert eth["accuracy_pct"] is None
    assert eth["brier"] is None
    assert eth["accuracy_ci95"] is None


def test_journal_per_symbol_runs_counts_whole_journal(tmp_path):
    store = PredictionJournalStore(tmp_path)
    for _index in range(2):
        store.append({"kind": "backtest_run", "symbol": "BTCUSDT", "interval": "1m"})
    store.append({"kind": "baseline_run", "symbol": "ETHUSDT", "interval": "1m"})
    assert store.per_symbol_runs() == {"BTCUSDT": 2, "ETHUSDT": 1}


def test_latest_backtests_by_symbol_keeps_newest_run_only(tmp_path):
    store = PredictionJournalStore(tmp_path)
    store.append({"kind": "backtest_run", "symbol": "BTCUSDT", "interval": "1m",
                  "strategy": "momentum", "total_return_pct": -49.45,
                  "exposure_pct": 88.0})
    store.append({"kind": "baseline_run", "symbol": "BTCUSDT", "interval": "1m"})
    newest = store.append({"kind": "backtest_run", "symbol": "BTCUSDT", "interval": "1m",
                           "strategy": "rsi_rule", "model": None, "horizon_bars": None,
                           "total_return_pct": 3.5, "exposure_pct": 40.0,
                           "trades": 7})
    store.append({"kind": "backtest_run", "symbol": "ETHUSDT", "interval": "1m",
                  "strategy": "forest_walkforward", "model": "forest",
                  "horizon_bars": 15, "total_return_pct": 11.3})
    latest = store.latest_backtests_by_symbol()
    assert latest["BTCUSDT"]["strategy"] == "rsi_rule"
    assert latest["BTCUSDT"]["total_return_pct"] == 3.5
    assert latest["BTCUSDT"]["seq"] == newest["seq"]
    assert latest["ETHUSDT"]["model"] == "forest"
    assert latest["ETHUSDT"]["horizon_bars"] == 15
    assert "DOGEUSDT" not in latest


def test_build_coin_statistics_attaches_last_backtest(tmp_path):
    report = build_coin_statistics(
        history_status={"entries": [{"symbol": "BTCUSDT", "candles": 100}]},
        parquet_status={"entries": []},
        prediction_stats={},
        journal_runs={"BTCUSDT": 2},
        last_backtests={"BTCUSDT": {"strategy": "rsi_rule",
                                    "total_return_pct": 3.5,
                                    "exposure_pct": 40.0}},
    )
    coin = report["coins"][0]
    assert coin["last_backtest"] == {"strategy": "rsi_rule",
                                     "total_return_pct": 3.5,
                                     "exposure_pct": 40.0}

    plain = build_coin_statistics(
        history_status={"entries": [{"symbol": "BTCUSDT", "candles": 100}]},
        parquet_status={"entries": []},
        prediction_stats={},
        journal_runs={"BTCUSDT": 1},
    )
    assert plain["coins"][0]["last_backtest"] is None


def test_build_coin_statistics_composes_and_sorts():
    report = build_coin_statistics(
        history_status={"entries": [
            {"symbol": "BTCUSDT", "candles": 100},
            {"symbol": "ETHUSDT", "candles": 50},
            {"symbol": "EMPTYUSDT", "candles": 0},  # featured zero-row: excluded
        ]},
        parquet_status={"entries": [
            {"symbol": "BTCUSDT", "rows": 90},
            {"symbol": "SOLUSDT", "rows": 0},
        ]},
        prediction_stats={
            "BTCUSDT": {"predictions": 10, "resolved": 8, "scored": 7,
                        "correct": 4, "pending": 2,
                        "accuracy_pct": 57.14, "brier": 0.24},
            "DOGEUSDT": {"predictions": 99, "resolved": 99, "scored": 99,
                         "correct": 99, "pending": 0,
                         "accuracy_pct": 100.0, "brier": 0.0},
        },
        journal_runs={"BTCUSDT": 3, "ETHUSDT": 1},
        invalid_lines={"predictions": 0, "journal": 0},
    )
    symbols = [coin["symbol"] for coin in report["coins"]]
    # DOGE first (most predictions), then BTC; EMPTY/SOL excluded (no data).
    assert symbols == ["DOGEUSDT", "BTCUSDT", "ETHUSDT"]
    btc = report["coins"][1]
    assert btc["candles"] == 100
    assert btc["parquet_rows"] == 90
    assert btc["journal_runs"] == 3
    # STAT-003: DOGE 99/99 — інтервал [96.3, 100.0]; загальний теж присутній.
    assert report["coins"][0]["accuracy_ci95"] == [96.3, 100.0]
    assert report["totals"]["accuracy_ci95"] is not None
    assert len(report["totals"]["accuracy_ci95"]) == 2
    assert report["totals"]["coins_with_data"] == 3
    assert report["totals"]["candles"] == 150
    assert report["totals"]["predictions"] == 109
    assert report["totals"]["pending"] == 2
    # (99 + 4) / (99 + 7) = 97.17%
    assert report["totals"]["accuracy_pct"] == 97.17
    assert report["generated_at"]


def test_coin_statistics_route_composes_stores(monkeypatch, tmp_path):
    from backend.app import main as main_module

    monkeypatch.setenv("SESSION_TOKEN", "test-secret")
    predictions = PredictionLogStore(tmp_path)
    predictions.append_many([
        _prediction(bar_index=0),
        _prediction(bar_index=1, actual_direction=None, correct=None),
    ])
    journal = PredictionJournalStore(tmp_path)
    journal.append({"kind": "backtest_run", "symbol": "BTCUSDT", "interval": "1m",
                    "strategy": "momentum", "total_return_pct": -49.45})
    journal.append({"kind": "backtest_run", "symbol": "BTCUSDT", "interval": "1m",
                    "strategy": "rsi_rule", "total_return_pct": 3.5,
                    "exposure_pct": 40.0})
    history = HistoryStore(tmp_path)
    parquet = ParquetStore(history, tmp_path)

    monkeypatch.setattr(main_module, "_get_history_store", lambda: history)
    monkeypatch.setattr(main_module, "_get_parquet_store", lambda: parquet)
    monkeypatch.setattr(main_module, "_get_prediction_log", lambda: predictions)
    monkeypatch.setattr(main_module, "_get_prediction_journal", lambda: journal)

    async def run():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            return await client.get(
                "/api/statistics/coins", headers={"x-session-token": "test-secret"})

    response = asyncio.run(run())
    assert response.status_code == 200, response.text
    body = response.json()
    assert [coin["symbol"] for coin in body["coins"]] == ["BTCUSDT"]
    coin = body["coins"][0]
    assert coin["predictions"] == 2
    assert coin["resolved"] == 1
    assert coin["pending"] == 1
    assert coin["accuracy_pct"] == 100.0
    assert coin["journal_runs"] == 2
    assert coin["last_backtest"]["strategy"] == "rsi_rule"
    assert coin["last_backtest"]["total_return_pct"] == 3.5
    assert coin["last_backtest"]["exposure_pct"] == 40.0
    assert body["totals"]["coins_with_data"] == 1
    assert body["invalid_lines"] == {"predictions": 0, "journal": 0}
    assert body["prediction_fields_ready"] is True


def test_coin_statistics_derived_metrics_and_unknowns():
    # COINSTATS-001 (0.2.13): coverage/resolved-rate/log-loss with explicit
    # denominators; no-data rates are None (shown «—»), never silent 0%.
    report = build_coin_statistics(
        history_status={"entries": [
            {"symbol": "BTCUSDT", "candles": 1000},
            {"symbol": "ETHUSDT", "candles": 500},
        ]},
        parquet_status={"entries": [
            {"symbol": "BTCUSDT", "rows": 900},
            {"symbol": "ETHUSDT", "rows": 500},
        ]},
        prediction_stats={
            "BTCUSDT": {"predictions": 100, "resolved": 80, "scored": 70,
                        "correct": 40, "pending": 20,
                        "accuracy_pct": 57.14, "brier": 0.24, "log_loss": 0.65},
            "ETHUSDT": {"predictions": 0, "resolved": 0, "scored": 0,
                        "correct": 0, "pending": 0,
                        "accuracy_pct": None, "brier": None, "log_loss": None},
        },
        journal_runs={},
    )
    by_symbol = {coin["symbol"]: coin for coin in report["coins"]}
    btc, eth = by_symbol["BTCUSDT"], by_symbol["ETHUSDT"]
    assert btc["parquet_coverage_pct"] == 90.0        # 900 / 1000
    assert btc["resolved_rate_pct"] == 80.0           # 80 / 100
    assert btc["log_loss"] == 0.65
    assert eth["parquet_coverage_pct"] == 100.0       # 500 / 500
    assert eth["resolved_rate_pct"] is None           # 0 прогнозів — невідомо
    assert eth["log_loss"] is None                    # без scored — невідомо
    totals = report["totals"]
    assert totals["log_loss"] == 0.65                 # only BTC scored
    assert totals["parquet_coverage_pct"] == 93.3     # 1400 / 1500


def test_coin_intervals_priced_by_effective_bars():
    # RA-03 (0.2.49): 160 pooled records over 40 distinct bars — coin and
    # totals intervals follow n=40 ([91.2, 100.0]), not n=160 ([97.7, ...]).
    report = build_coin_statistics(
        history_status={"entries": []},
        parquet_status={"entries": []},
        prediction_stats={
            "BTCUSDT": {"predictions": 160, "resolved": 160, "scored": 160,
                        "correct": 160, "effective_bars": 40, "pending": 0,
                        "accuracy_pct": 100.0, "brier": 0.09},
        },
        journal_runs={})
    coin = report["coins"][0]
    assert coin["effective_bars"] == 40
    assert coin["accuracy_ci95"] == [91.2, 100.0]
    # family of one coin: adjusted == plain interval, still n=40-priced
    assert coin["accuracy_ci95_adjusted"] == [91.2, 100.0]
    assert report["totals"]["effective_bars"] == 40
    assert report["totals"]["accuracy_ci95"] == [91.2, 100.0]


def test_coin_row_extended_fields_and_confidence_levels():
    # DIAG-001k (0.2.82): хибні/напрями/FLAT/впевненість проходять у рядок
    # монети; рівень довіри — за scored (не за точністю!).
    report = build_coin_statistics(
        history_status={"entries": [{"symbol": "BTCUSDT", "candles": 100}]},
        parquet_status={"entries": []},
        prediction_stats={
            "BTCUSDT": {"predictions": 3000, "resolved": 2500, "scored": 2000,
                        "correct": 1100, "pending": 500, "accuracy_pct": 55.0,
                        "brier": 0.24, "log_loss": 0.68, "flat_actual": 500,
                        "pred_up": 1800, "pred_down": 1200, "mean_confidence": 0.61,
                        "return_mean_pct": 0.05, "return_profit_factor": 1.1,
                        "effective_bars": 2000},
            "ETHUSDT": {"predictions": 60, "resolved": 55, "scored": 50,
                        "correct": 46, "pending": 5, "accuracy_pct": 92.0,
                        "brier": 0.1, "log_loss": 0.4, "flat_actual": 5,
                        "pred_up": 40, "pred_down": 20, "mean_confidence": 0.8,
                        "effective_bars": 50},
        },
        journal_runs={},
    )
    coins = {coin["symbol"]: coin for coin in report["coins"]}
    btc = coins["BTCUSDT"]
    assert btc["wrong"] == 900
    assert (btc["pred_up"], btc["pred_down"], btc["flat_actual"]) == (1800, 1200, 500)
    assert btc["mean_confidence"] == 0.61
    assert btc["confidence_level"]["key"] == "high"
    eth = coins["ETHUSDT"]
    # 92% на 50 прогнозах — досі «недостатньо даних»: не коронуємо малі вибірки.
    assert eth["accuracy_pct"] == 92.0
    assert eth["confidence_level"]["key"] == "insufficient"
    assert report["totals"]["flat_actual"] == 505


def _cell(symbol, strategy, correct, scored, interval="1m", horizon=5):
    return {"symbol": symbol, "strategy": strategy, "interval": interval,
            "horizon_bars": horizon, "scored": scored, "correct": correct}


def test_global_leaderboard_stable_model_beats_lucky_one():
    # DIAG-001q (0.2.87): модель, що стабільно займає високі місця на
    # багатьох монетах, має випереджати модель із однією щасливою перемогою.
    cells = []
    for i in range(10):
        symbol = f"COIN{i}USDT"
        cells.append(_cell(symbol, "stable", 60, 100))            # 60% всюди
        cells.append(_cell(symbol, "lucky", 90 if i == 0 else 40, 100))
    board = global_coin_leaderboard(cells, ["stable", "lucky"])
    assert board["ready"] and board["common_coins"] == 10
    stable, lucky = board["models"]["stable"], board["models"]["lucky"]
    assert stable["first_places"] == 9 and lucky["first_places"] == 1
    assert stable["top3"] == lucky["top3"] == 10
    assert stable["avg_rank"] < lucky["avg_rank"]
    assert stable["stability_cv"] == 0.0 and lucky["stability_cv"] > 0.2
    assert stable["global_score"] > lucky["global_score"]
    assert stable["global_rank"] == 1 and board["leaders"] == ["stable"]
    assert len(stable["first_place_coins"]) == 9
    assert all(c["symbol"] != "COIN0USDT" for c in stable["first_place_coins"])


def test_global_leaderboard_ranks_by_wilson_lower_bound():
    # Сира точність вища в малої вибірки (60/100=60% > 58%), але нижня
    # межа Wilson вища у великої (580/1000) — ранг за статистикою, не за %.
    cells = [
        _cell("AAAUSDT", "small", 60, 100),
        _cell("AAAUSDT", "big", 580, 1000),
        _cell("BBBUSDT", "small", 55, 100),
        _cell("BBBUSDT", "big", 55, 100),  # тотожні: спільне перше місце
    ]
    board = global_coin_leaderboard(cells, ["small", "big"])
    assert board["models"]["big"]["first_places"] == 2
    assert board["models"]["small"]["first_places"] == 1  # лише нічия BBB
    aaa = [c for c in board["models"]["big"]["first_place_coins"]
           if c["symbol"] == "AAAUSDT"]
    assert aaa and aaa[0]["accuracy_pct"] == 58.0


def test_global_leaderboard_excludes_insufficient_coins():
    cells = [
        _cell("OKUSDT", "a", 60, 200), _cell("OKUSDT", "b", 50, 200),
        _cell("THINUSDT", "a", 90, 200), _cell("THINUSDT", "b", 9, 10),
    ]
    board = global_coin_leaderboard(cells, ["a", "b"])
    assert board["common_coins"] == 1
    assert board["insufficient_coins"] == ["THINUSDT"]
    assert board["models"]["a"]["coins_compared"] == 1


def test_global_leaderboard_picks_balanced_cohort_per_coin():
    # Одна монета — один контекст: когорта з найбільшим мінімальним
    # scored серед моделей (3m: 500/500), а не роз unbalanced 1m (100/1000).
    cells = [
        _cell("XYZUSDT", "a", 90, 100, interval="1m"),
        _cell("XYZUSDT", "b", 400, 1000, interval="1m"),
        _cell("XYZUSDT", "a", 300, 500, interval="3m"),
        _cell("XYZUSDT", "b", 250, 500, interval="3m"),
    ]
    board = global_coin_leaderboard(cells, ["a", "b"])
    firsts_a = board["models"]["a"]["first_place_coins"]
    assert len(firsts_a) == 1 and firsts_a[0]["interval"] == "3m"


def test_global_leaderboard_no_common_coins_is_honest_not_ready():
    cells = [_cell("ONLYUSDT", "a", 60, 200)]
    board = global_coin_leaderboard(cells, ["a", "b"])
    assert board["ready"] is False and board["common_coins"] == 0
    assert board["insufficient_coins"] == ["ONLYUSDT"]
    assert board["models"]["a"]["global_score"] is None
    assert board["models"]["b"]["mean_accuracy_pct"] is None


def test_champion_score_blends_pooled_lb_and_global():
    # a: найкраща pooled-точність, слабке глобальне лідерство;
    # b: сильне глобальне лідерство, середня pooled; c: найгірша pooled.
    rows = [
        {"strategy": "a", "correct": 900, "scored": 1000},
        {"strategy": "b", "correct": 600, "scored": 1000},
        {"strategy": "c", "correct": 400, "scored": 1000},
    ]
    global_models = {"a": {"global_score": 0.0}, "b": {"global_score": 100.0},
                     "c": {"global_score": 50.0}}
    attach_champion_scores(rows, global_models)
    by_strategy = {row["strategy"]: row for row in rows}
    # Норми pooled LB: a=1, c=0, b між ними (~0.45) → чемпіон b (~72) > a (50) > c (25).
    assert by_strategy["b"]["champion_rank"] == 1
    assert by_strategy["a"]["champion_score"] == 50.0
    assert by_strategy["c"]["champion_score"] == 25.0
    assert by_strategy["b"]["champion_score"] > 60.0
