"""Per-coin statistics aggregation (STAT-001, 0.1.93).

One honest table answering, for every coin the app knows anything
about: how many candles are stored, how many are exported to Parquet,
how many per-bar predictions were made/resolved/scored and with what
accuracy and Brier score, and how many evaluation runs the journal
holds for it. Pure composition of the four stores' own aggregates —
this module invents no numbers of its own, and coins with no data in
any source simply do not appear.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any

from .stats_math import (
    adjusted_ci95_pct, ci_excludes_pct, confidence_level,
    effective_adjusted_ci95_pct, effective_ci95_pct, wilson_ci95_pct,
)


def _positive_int(value: Any) -> int:
    if isinstance(value, bool):
        return 0
    try:
        number = int(value)
    except (TypeError, ValueError):
        return 0
    return number if number > 0 else 0


def _sum_by_symbol(entries: Any, field: str) -> dict[str, int]:
    totals: dict[str, int] = {}
    for entry in entries or []:
        if not isinstance(entry, dict):
            continue
        symbol = entry.get("symbol")
        count = _positive_int(entry.get(field))
        if isinstance(symbol, str) and symbol and count > 0:
            totals[symbol] = totals.get(symbol, 0) + count
    return totals


def build_coin_statistics(*, history_status: dict, parquet_status: dict,
                          prediction_stats: dict, journal_runs: dict,
                          invalid_lines: dict | None = None,
                          last_backtests: dict | None = None) -> dict:
    """Compose the per-coin table from store aggregates (see module docstring).

    ``last_backtests`` (0.1.105): newest journal backtest summary per symbol,
    attached as ``last_backtest`` (None when the coin was never backtested).
    """
    candles = _sum_by_symbol((history_status or {}).get("entries"), "candles")
    parquet_rows = _sum_by_symbol((parquet_status or {}).get("entries"), "rows")
    prediction_stats = prediction_stats or {}
    journal_runs = journal_runs or {}
    last_backtests = last_backtests or {}

    # STAT-003 completion (0.2.11): the multiple-testing family is every
    # coin with at least one scored forecast — scanning N coins at 95%
    # EXPECTS ~N*0.05 false "significant" coins under a coin-flip null.
    family_size = sum(
        1 for predicted in prediction_stats.values()
        if isinstance(predicted, dict) and _positive_int(predicted.get("scored")) > 0)

    symbols = set(candles) | set(parquet_rows) | set(prediction_stats) | {
        symbol for symbol, runs in journal_runs.items()
        if isinstance(symbol, str) and symbol and _positive_int(runs) > 0
    } | {
        symbol for symbol in last_backtests
        if isinstance(symbol, str) and symbol
    }
    coins = []
    for symbol in symbols:
        predicted = prediction_stats.get(symbol) or {}
        scored_coin = _positive_int(predicted.get("scored"))
        correct_coin = _positive_int(predicted.get("correct"))
        # RA-03 (0.2.49): a coin row pools EVERY strategy's verdicts on
        # the same candles, so both intervals are priced by distinct
        # candles (effective_bars from prediction_log), not by records.
        # Legacy prediction stats without the field keep the old
        # denominator (effective_bars then mirrors scored).
        effective_coin = _positive_int(predicted.get("effective_bars"))
        if effective_coin > 0:
            raw_ci = effective_ci95_pct(correct_coin, scored_coin, effective_coin)
            adjusted_ci = effective_adjusted_ci95_pct(
                correct_coin, scored_coin, effective_coin, family_size)
        else:
            effective_coin = scored_coin
            raw_ci = wilson_ci95_pct(correct_coin, scored_coin)
            adjusted_ci = adjusted_ci95_pct(correct_coin, scored_coin, family_size)
        # COINSTATS-001 (0.2.13): derived rates with EXPLICIT denominators;
        # a rate without data is None (shown «—»), never a silent 0%.
        candles_coin = candles.get(symbol, 0)
        parquet_coin = parquet_rows.get(symbol, 0)
        predictions_coin = _positive_int(predicted.get("predictions"))
        resolved_coin = _positive_int(predicted.get("resolved"))
        coins.append({
            "symbol": symbol,
            "candles": candles_coin,
            "parquet_rows": parquet_coin,
            "parquet_coverage_pct": (
                round(100.0 * parquet_coin / candles_coin, 1) if candles_coin else None),
            "resolved_rate_pct": (
                round(100.0 * resolved_coin / predictions_coin, 1)
                if predictions_coin else None),
            "log_loss": predicted.get("log_loss"),
            "predictions": _positive_int(predicted.get("predictions")),
            "resolved": _positive_int(predicted.get("resolved")),
            "scored": scored_coin,
            "correct": correct_coin,
            # RA-03 (0.2.49): distinct candles behind the pooled scored —
            # the honest denominator of accuracy_ci95 above.
            "effective_bars": effective_coin,
            # STAT-003 (0.1.108): 95% ДІ точності по монеті (None без оцінених).
            "accuracy_ci95": raw_ci,
            # STAT-003 completion (0.2.11): Step 08 family-wise interval +
            # whether either interval clears 50% (the coin-flip line).
            "accuracy_ci95_adjusted": adjusted_ci,
            "significant": ci_excludes_pct(raw_ci),
            "significant_adjusted": ci_excludes_pct(adjusted_ci),
            "accuracy_pct": predicted.get("accuracy_pct"),
            "brier": predicted.get("brier"),
            "pending": _positive_int(predicted.get("pending")),
            # DIAG-001k (0.2.82): помилки, FK-розклад напрямів, впевненість,
            # рівень довіри та сировина чистого результату (net — на ендпоїнті).
            "wrong": scored_coin - correct_coin,
            "flat_actual": _positive_int(predicted.get("flat_actual")),
            "pred_up": predicted.get("pred_up") if isinstance(predicted.get("pred_up"), int) else None,
            "pred_down": predicted.get("pred_down") if isinstance(predicted.get("pred_down"), int) else None,
            "mean_confidence": predicted.get("mean_confidence"),
            "return_mean_pct": predicted.get("return_mean_pct"),
            "return_profit_factor": predicted.get("return_profit_factor"),
            "confidence_level": confidence_level(scored_coin),
            "journal_runs": _positive_int(journal_runs.get(symbol)),
            "last_backtest": last_backtests.get(symbol),
        })
    coins.sort(key=lambda coin: (-coin["predictions"], -coin["candles"], coin["symbol"]))

    scored = sum(coin["scored"] for coin in coins)
    correct = sum(coin["correct"] for coin in coins)
    effective_total = sum(coin["effective_bars"] for coin in coins)
    # COINSTATS-001 (0.2.13): totals-level derived metrics — log-loss is the
    # scored-weighted mean of per-coin values (same denominator discipline).
    log_loss_weighted = sum(
        float(coin["log_loss"]) * coin["scored"] for coin in coins
        if isinstance(coin.get("log_loss"), (int, float))
        and not isinstance(coin.get("log_loss"), bool) and coin["scored"] > 0)
    log_loss_scored = sum(
        coin["scored"] for coin in coins
        if isinstance(coin.get("log_loss"), (int, float))
        and not isinstance(coin.get("log_loss"), bool) and coin["scored"] > 0)
    total_candles = sum(coin["candles"] for coin in coins)
    total_parquet = sum(coin["parquet_rows"] for coin in coins)
    totals = {
        "coins_with_data": len(coins),
        "candles": sum(coin["candles"] for coin in coins),
        "parquet_rows": sum(coin["parquet_rows"] for coin in coins),
        "predictions": sum(coin["predictions"] for coin in coins),
        "resolved": sum(coin["resolved"] for coin in coins),
        "scored": scored,
        "correct": correct,
        "accuracy_pct": round(100.0 * correct / scored, 2) if scored else None,
        # RA-03 (0.2.49): pooled totals interval priced by distinct
        # candles (sum of per-coin effective_bars), not by records.
        "effective_bars": effective_total,
        "accuracy_ci95": (
            effective_ci95_pct(correct, scored, effective_total)
            if effective_total else wilson_ci95_pct(correct, scored)),
        "log_loss": (round(log_loss_weighted / log_loss_scored, 4)
                     if log_loss_scored else None),
        "parquet_coverage_pct": (
            round(100.0 * total_parquet / total_candles, 1) if total_candles else None),
        # STAT-003 completion (0.2.11): how many coins were scanned, how
        # many false positives pure luck expects among them, and how
        # many coins are still significant after the family correction.
        "coins_scored": family_size,
        "expected_false_positives": round(family_size * 0.05, 1),
        "significant_coins": sum(1 for coin in coins if coin["significant"]),
        "significant_adjusted_coins": sum(
            1 for coin in coins if coin["significant_adjusted"]),
        "pending": sum(coin["pending"] for coin in coins),
        "flat_actual": sum(coin["flat_actual"] for coin in coins),
        "journal_runs": sum(coin["journal_runs"] for coin in coins),
    }
    return {
        "coins": coins,
        "totals": totals,
        "invalid_lines": invalid_lines or {},
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }


# DIAG-001q (0.2.87): ваги глобального рейтингу «лідер за монетами» —
# задано користувачем: перші місця 30%, TOP-3 25%, TOP-10 15%,
# середнє місце 15%, стабільність 15%. Показники вкладені (1 місце
# входить у TOP-3/TOP-10) навмисно: вага відображає престижність
# місця, а середнє місце + стабільність врівноважують кілька випадкових
# перемог на поодиноких монетах.
GLOBAL_RATING_WEIGHTS = {"first_places": 0.30, "top3": 0.25, "top10": 0.15,
                         "average_rank": 0.15, "stability": 0.15}


def _minmax_norm(value, values, invert: bool = False):
    """Мінімакс-нормалізація значення в [0, 1] за рядом моделей.

    Однакові значення в усіх (max == min) → нейтральні 0.5: різниці не
    вигадуємо. None у вході → None на виході."""
    if value is None:
        return None
    present = [v for v in values if v is not None]
    if not present:
        return None
    low, high = min(present), max(present)
    if high == low:
        return 0.5
    norm = (float(value) - low) / (high - low)
    return 1.0 - norm if invert else norm


def global_coin_leaderboard(cells, strategies, min_scored: int = 100) -> dict:
    """Глобальне лідерство моделей за монетами (DIAG-001q, 0.2.87).

    Чесне порівняння: для кожної монети вибирається ОДНА когорта
    (інтервал × горизонт), де ВСІ моделі мають ≥ min_scored перевірених
    прогнозів, — когорта з найбільш збалансованою доказовою базою
    (max за мінімальним scored серед моделей). Монети без такої когорти
    — «недостатньо даних», окремим списком. Ранг моделі на монеті — за
    нижньою межею Wilson 95% ДІ точності (статистично достовірна
    перевага, а не сирий відсоток): нічия за межею — спільне місце.
    Кількість прогнозів переваги не дає: кожна монета важить однаково,
    середня точність — невзвешена середня по монетах. Глобальний бал —
    зважена сума мінімакс-нормалізованих компонентів (ваги вище), де
    менше середнє місце та вища стабільність дають вищий бал.
    Стабільність — 1/(1+CV) точностей по монетах (CV = σ/μ)."""
    strategies = [s for s in (strategies or []) if isinstance(s, str) and s]
    strategy_set = set(strategies)
    cohorts: dict = {}
    symbols_seen: set[str] = set()
    for cell in cells or []:
        if not isinstance(cell, dict):
            continue
        symbol = cell.get("symbol")
        strategy = cell.get("strategy")
        if not isinstance(symbol, str) or not symbol or strategy not in strategy_set:
            continue
        symbols_seen.add(symbol)
        scored = _positive_int(cell.get("scored"))
        correct = min(_positive_int(cell.get("correct")), scored)
        key = (symbol, cell.get("interval"), cell.get("horizon_bars"))
        agg = cohorts.setdefault(key, {}).setdefault(strategy, [0, 0])
        agg[0] += scored
        agg[1] += correct
    chosen: dict[str, tuple] = {}
    for (symbol, interval, horizon), by_strategy in sorted(
            cohorts.items(), key=lambda item: (item[0][0], str(item[0][1]),
                                               _positive_int(item[0][2]))):
        if any(s not in by_strategy or by_strategy[s][0] < min_scored
               for s in strategy_set):
            continue
        balanced = (min(by_strategy[s][0] for s in strategies),
                    sum(by_strategy[s][0] for s in strategies))
        current = chosen.get(symbol)
        if current is None or balanced > current[0]:
            chosen[symbol] = (balanced, (interval, horizon), by_strategy)
    common = sorted(chosen)
    insufficient = sorted(symbols_seen - set(common))
    ranks_by: dict[str, list] = {s: [] for s in strategies}
    accuracy_by: dict[str, list] = {s: [] for s in strategies}
    first_coins: dict[str, list] = {s: [] for s in strategies}
    for symbol in common:
        _balanced, (interval, horizon), by_strategy = chosen[symbol]
        entries = []
        for strategy in strategies:
            scored, correct = by_strategy[strategy]
            accuracy = 100.0 * correct / scored
            ci = wilson_ci95_pct(correct, scored)
            entries.append((strategy, accuracy, ci[0] if ci else 0.0))
        for strategy, accuracy, lower in entries:
            rank = 1 + sum(1 for _s, _a, other in entries if other > lower + 1e-9)
            ranks_by[strategy].append(rank)
            accuracy_by[strategy].append(accuracy)
            if rank == 1:
                first_coins[strategy].append({
                    "symbol": symbol, "interval": interval,
                    "horizon_bars": horizon,
                    "accuracy_pct": round(accuracy, 2), "lower95": lower})
    models: dict[str, dict] = {}
    for strategy in strategies:
        ranks = ranks_by[strategy]
        accuracies = accuracy_by[strategy]
        if accuracies:
            mean_accuracy = sum(accuracies) / len(accuracies)
            if len(accuracies) > 1 and mean_accuracy > 0:
                variance = sum((a - mean_accuracy) ** 2 for a in accuracies) / len(accuracies)
                stability_cv = math.sqrt(variance) / mean_accuracy
            else:
                stability_cv = 0.0
            stability = 1.0 / (1.0 + stability_cv)
        else:
            mean_accuracy = stability_cv = stability = None
        models[strategy] = {
            "coins_compared": len(ranks),
            "first_places": sum(1 for r in ranks if r == 1),
            "top3": sum(1 for r in ranks if r <= 3),
            "top5": sum(1 for r in ranks if r <= 5),
            "top10": sum(1 for r in ranks if r <= 10),
            "avg_rank": round(sum(ranks) / len(ranks), 3) if ranks else None,
            "mean_accuracy_pct": (round(mean_accuracy, 2)
                                  if mean_accuracy is not None else None),
            "stability_cv": round(stability_cv, 4) if stability_cv is not None else None,
            "stability": round(stability, 4) if stability is not None else None,
            "first_place_coins": sorted(first_coins[strategy],
                                        key=lambda c: c["symbol"]),
            "global_score": None,
            "global_rank": None,
        }
    leaders: list[str] = []
    if common and strategies:
        series = {
            "first_places": [models[s]["first_places"] for s in strategies],
            "top3": [models[s]["top3"] for s in strategies],
            "top10": [models[s]["top10"] for s in strategies],
            "avg_rank": [models[s]["avg_rank"] for s in strategies],
            "stability": [models[s]["stability"] for s in strategies],
        }
        raw_scores = {}
        for strategy in strategies:
            entry = models[strategy]
            norms = {
                "first_places": _minmax_norm(entry["first_places"], series["first_places"]),
                "top3": _minmax_norm(entry["top3"], series["top3"]),
                "top10": _minmax_norm(entry["top10"], series["top10"]),
                "average_rank": _minmax_norm(entry["avg_rank"], series["avg_rank"], invert=True),
                "stability": _minmax_norm(entry["stability"], series["stability"]),
            }
            if any(v is None for v in norms.values()):
                continue
            raw_scores[strategy] = 100.0 * sum(
                GLOBAL_RATING_WEIGHTS[name] * norms[name] for name in GLOBAL_RATING_WEIGHTS)
        for strategy, score in raw_scores.items():
            models[strategy]["global_score"] = round(score, 2)
        present = [models[s]["global_score"] for s in raw_scores]
        for strategy in raw_scores:
            models[strategy]["global_rank"] = 1 + sum(
                1 for v in present if v > models[strategy]["global_score"] + 1e-9)
        if present:
            best = max(present)
            leaders = [s for s in strategies
                       if models[s]["global_score"] is not None
                       and abs(models[s]["global_score"] - best) <= 1e-9]
    return {
        "ready": bool(common),
        "min_scored": min_scored,
        "weights": dict(GLOBAL_RATING_WEIGHTS),
        "common_coins": len(common),
        "insufficient_coins": insufficient,
        "models": models,
        "leaders": leaders,
    }


def attach_champion_scores(rows, global_models) -> list:
    """«Загальний чемпіон» (DIAG-001q): 50% нормалізованої нижньої межі
    Wilson загальної (pooled) точності моделі + 50% глобального балу.
    Обидва компоненти лишаються видимими окремо в інтерфейсі — чемпіон
    їх не приховує, а лише поєднує. Мутує рядки арени на місці."""
    lowers = {}
    for row in rows or []:
        strategy = row.get("strategy")
        if not isinstance(strategy, str):
            continue
        ci = wilson_ci95_pct(_positive_int(row.get("correct")),
                             _positive_int(row.get("scored")))
        lowers[strategy] = ci[0] if ci else None
    norms = {s: _minmax_norm(v, lowers.values()) for s, v in lowers.items()}
    for row in rows or []:
        strategy = row.get("strategy")
        entry = (global_models or {}).get(strategy, {}) if isinstance(strategy, str) else {}
        global_score = entry.get("global_score")
        accuracy_norm = norms.get(strategy)
        row["champion_score"] = (
            round(50.0 * accuracy_norm + 0.5 * float(global_score), 2)
            if accuracy_norm is not None and global_score is not None else None)
        row["champion_rank"] = None
    present = [r["champion_score"] for r in rows or [] if r.get("champion_score") is not None]
    for row in rows or []:
        if row.get("champion_score") is not None:
            row["champion_rank"] = 1 + sum(
                1 for v in present if v > row["champion_score"] + 1e-9)
    return rows
