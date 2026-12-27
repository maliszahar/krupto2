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
