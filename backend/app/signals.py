"""SIG-001 (0.2.66): обʼєднаний сигнал по монетах — «шанс угору зараз».

Кожна модель арени окремо каже свій шанс угору на останній закритій
свічці, але користувачу потрібна одна цифра на монету. Цей модуль
обʼєднує ймовірності ймовірнісних моделей (Genri, Orest, Kum, Hrom,
Knyha і — за наявності історії 5m — Bliz) у зважене середнє, де вага
кожної моделі — її доведена точність з арени журналу прогнозів
(``max(acc − 50, 0)``; без статистики — рівні ваги, і це названо
чесно в ``weights_basis``). Krok (AI4) прогнозує відсоток ходу, а не
шанс, тому в середнє не входить, а показується поруч своєю цифрою.

Нюанс «модель каже падіння»: незгода не ховається й не усереднюється
мовчки. Поруч із шансом завжди йде міра згоди (зважена частка голосів
«угору»), а мітка сигналу враховує обидва числа: сильний сигнал —
лише коли шанс і згода разом сильні; спір моделей (шанс біля 50% або
голоси навпіл) чесно називається «Суперечка», тобто «сигналу немає».

Чесність дисципліни: моделі тренуються на розмічених барах мінус
хвіст-ембарго = горизонт (як live-прогнози, RA-21), передбачають
остання закрита свічка з історії користувача (запис графіка свіжий),
горизонт — 5 барів. Тренування обмежене останніми ``_MAX_TRAIN_ROWS``
розміченими рядками заради швидкості сканування — кількість названа
в результаті. Дані монети без історії ≥ ``_MIN_BARS`` свічок
пропускаються з явною причиною, а не вигадуються.
"""
from __future__ import annotations

import math

from .agent7 import (
    book_feature_maps, expert_signal_maps, predict_book_agent_proba, train_book_agent,
)
from .baselines import (
    MULTI_FEATURE_NAMES, MULTI_STRATEGY, BaselineError, _bad_step_flags,
    _build_rows, _load_history_columns, _multi_feature_map, _span_has_gap,
)
from .boosting import predict_proba as _boosting_proba
from .boosting import train_boosting
from .forest import predict_proba as _forest_proba
from .forest import train_forest
from .history import INTERVALS_MS
from .knn import predict_proba as _knn_proba
from .knn import train_knn
from .logreg import _usable as _usable_features
from .logreg import predict_proba as _logreg_proba
from .logreg import train_logistic
from .ridge import predict_return_pct, train_ridge

SIGNALS_VERSION = "signals-stdlib-v1"
SIGNAL_HORIZON = 5
_MIN_BARS = 300
_MIN_TRAIN_ROWS = 60
_MAX_TRAIN_ROWS = 2500
_MIN_STATS_SCORED = 30

PROBABILITY_STRATEGIES = ("logistic", "forest", "knn", "boosting", "book_agent", "multi_1m5m")
REGRESSION_STRATEGY = "regression"
ALL_STRATEGIES = PROBABILITY_STRATEGIES + (REGRESSION_STRATEGY,)


class SignalsError(ValueError):
    """Обʼєднаний сигнал не можна чесно порахувати на цих даних."""


def weights_from_arena(per_model: dict) -> tuple[dict[str, float], str]:
    """Вага моделі = її доведена перевага над монеткою на арені.

    ``max(accuracy − 50, 0)`` за щонайменше ``_MIN_STATS_SCORED``
    оцінених прогнозів; модель без статистики ваги не отримує (0),
    доки арена не назбирає даних. Якщо жодна модель не має статистики
    або всі на рівні монетки — рівні ваги всім і чесна мітка бази.
    """
    weights: dict[str, float] = {}
    any_usable = False
    for name in ALL_STRATEGIES:
        entry = (per_model or {}).get(name) or {}
        accuracy = entry.get("accuracy_pct")
        scored = entry.get("scored") or 0
        if accuracy is not None and scored >= _MIN_STATS_SCORED:
            weights[name] = max(float(accuracy) - 50.0, 0.0)
            any_usable = True
        else:
            weights[name] = 0.0
    if any_usable and sum(weights.values()) > 0:
        return weights, "arena_accuracy"
    return {name: 1.0 for name in ALL_STRATEGIES}, "equal_no_stats"


def signal_label(prob_up: float | None, agreement_up_share: float | None) -> tuple[str, str]:
    """Мітка сигналу за шансом і згодою: спір ≠ сигнал."""
    if prob_up is None or agreement_up_share is None:
        return "Немає даних", "flat"
    if prob_up >= 0.62 and agreement_up_share >= 0.65:
        return "Сильний угору", "up"
    if prob_up >= 0.55:
        return "Слабкий угору", "up"
    if prob_up <= 0.38 and agreement_up_share <= 0.35:
        return "Сильний униз", "down"
    if prob_up <= 0.45:
        return "Слабкий униз", "down"
    return "Суперечка моделей", "flat"


def combine_probabilities(models_out: list[dict], weights: dict) -> dict:
    """Зважене середнє шансів і згода з уже зібраних відповідей моделей.

    ``models_out``: ``{strategy, prob_up}`` (prob None = модель
    утрималась на цій конкретиці). Моделі з вагою 0 у середнє й згоду
    не входять, але лишаються у видачі для прозорості.
    """
    total_weight = 0.0
    weighted_prob = 0.0
    up_weight = 0.0
    for entry in models_out:
        prob = entry.get("prob_up")
        weight = float(weights.get(entry["strategy"], 0.0))
        entry["weight"] = round(weight, 4)
        entry["direction"] = (
            None if prob is None else ("UP" if prob >= 0.5 else "DOWN"))
        if prob is None or weight <= 0:
            continue
        total_weight += weight
        weighted_prob += weight * float(prob)
        if prob >= 0.5:
            up_weight += weight
    if total_weight <= 0:
        return {"combined_prob_up": None, "agreement_up_pct": None,
                "signal_label": "Немає даних", "direction": "flat", "score": 0.0}
    combined = weighted_prob / total_weight
    agreement = up_weight / total_weight
    label, direction = signal_label(combined, agreement)
    if combined >= 0.5:
        score = (combined - 0.5) * agreement
    else:
        score = -(0.5 - combined) * (1.0 - agreement)
    return {
        "combined_prob_up": round(combined, 4),
        "agreement_up_pct": round(agreement * 100.0, 1),
        "signal_label": label,
        "direction": direction,
        "score": round(score, 4),
    }


def _closes(columns: dict) -> list[float]:
    closes: list[float] = []
    for value in columns.get("close") or []:
        try:
            closes.append(float(value))
        except (TypeError, ValueError):
            closes.append(float("nan"))
    return closes


def combined_signal_columns(columns: dict, *, weights: dict,
                            step_ms: int | None,
                            helper_columns: dict | None = None,
                            helper_step_ms: int | None = None) -> dict:
    """Обʼєднаний сигнал монети на її останній закритій свічці."""
    horizon = SIGNAL_HORIZON
    built = _build_rows(columns, horizon, step_ms)
    labeled = built["labeled"]
    n = built["n"]
    train_full = labeled[:max(0, len(labeled) - horizon)]  # ембарго хвоста, як live
    if len(train_full) < _MIN_TRAIN_ROWS:
        raise BaselineError(
            f"Замало розмічених свічок для сигналу ({len(train_full)}); "
            f"треба щонайменше {_MIN_TRAIN_ROWS} після ембарго.")
    train = train_full[-_MAX_TRAIN_ROWS:]
    train_rows = [(feats, actual) for _i, feats, actual in train]
    features_by_index = {row["index"]: row["features"] for row in built["feature_rows"]}
    target_index = max(features_by_index) if features_by_index else None
    if target_index is None:
        raise BaselineError("Немає обчислюваних ознак на останній свічці.")
    target_feats = features_by_index[target_index]

    models_out: list[dict] = []

    def add(strategy: str, prob: float | None) -> None:
        models_out.append({
            "strategy": strategy,
            "prob_up": None if prob is None else round(float(prob), 4),
        })

    add("logistic", _logreg_proba(train_logistic(train_rows), target_feats))
    add("forest", _forest_proba(train_forest(train_rows), target_feats))
    add("knn", _knn_proba(train_knn(train_rows), target_feats))
    add("boosting", _boosting_proba(train_boosting(train_rows), target_feats))

    book_maps = book_feature_maps(columns)
    experts = expert_signal_maps(columns, labeled)
    book_model, book_leader = train_book_agent(train, book_maps, experts)
    add("book_agent", predict_book_agent_proba(
        book_model, target_feats, target_index, book_maps, experts, book_leader))

    if helper_columns is not None:
        pseudo = labeled + [(target_index, target_feats, 1)]
        multi_map = _multi_feature_map(columns, pseudo, helper_columns, helper_step_ms)
        multi_train = [
            (multi_map[i], actual) for i, _f, actual in train
            if i in multi_map and _usable_features(multi_map[i], MULTI_FEATURE_NAMES) is not None
        ]
        multi_prob = None
        if len(multi_train) >= _MIN_TRAIN_ROWS and len({a for _c, a in multi_train}) == 2:
            combined_target = multi_map.get(target_index)
            if combined_target is not None:
                multi_prob = _logreg_proba(
                    train_logistic(multi_train, MULTI_FEATURE_NAMES), combined_target)
        add(MULTI_STRATEGY, multi_prob)

    combined = combine_probabilities(models_out, weights)

    # AI4 Krok: відсоток ходу поруч, у шанс не входить (це не ймовірність).
    closes = _closes(columns)
    bad_step = _bad_step_flags(columns, n, step_ms)

    def actual_return_pct(bar_index: int) -> float | None:
        if (bar_index < 0 or bar_index + horizon >= len(closes)
                or not math.isfinite(closes[bar_index]) or closes[bar_index] <= 0
                or _span_has_gap(bad_step, bar_index, horizon)):
            return None
        return (closes[bar_index + horizon] / closes[bar_index] - 1.0) * 100.0

    regression_train = [
        (feats, pct) for i, feats, _a in train
        if (pct := actual_return_pct(i)) is not None
    ]
    regression: dict | None = None
    if regression_train:
        predicted_pct = predict_return_pct(train_ridge(regression_train), target_feats)
        if predicted_pct is not None:
            regression = {
                "predicted_return_pct": round(float(predicted_pct), 4),
                "direction": "UP" if predicted_pct >= 0 else "DOWN",
                "weight": round(float(weights.get(REGRESSION_STRATEGY, 0.0)), 4),
            }

    open_times = columns.get("open_time_ms") or []
    open_time = None
    if 0 <= target_index < len(open_times):
        try:
            open_time = int(open_times[target_index])
        except (TypeError, ValueError):
            open_time = None
    return {
        **combined,
        "models": models_out,
        "regression": regression,
        "bar_index": target_index,
        "bar_open_time_ms": open_time,
        "horizon_bars": horizon,
        "train_rows": len(train),
        "bars": n,
    }


def scan_top_signals(history_store, interval: str, candidates: list[str],
                     per_model: dict, limit: int) -> dict:
    """Прогнати обʼєднаний сигнал по кандидатах (за порядком обсягу) до ліміту.

    Монети без історії чи з хибними даними пропускаються з причиною —
    топ ніколи не показує вигаданих монет.
    """
    if interval not in INTERVALS_MS:
        raise SignalsError(f"Невідомий інтервал історії: {interval!r}.")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 25:
        raise SignalsError("Ліміт топу має бути цілим від 1 до 25 монет.")
    weights, weights_basis = weights_from_arena(per_model)
    step_ms = INTERVALS_MS[interval]
    coins: list[dict] = []
    skipped: list[dict] = []
    considered = 0
    for symbol in candidates:
        if len(coins) >= limit:
            break
        considered += 1
        symbol = str(symbol).upper()
        try:
            columns = _load_history_columns(history_store, symbol, interval)
        except Exception as exc:  # пропуск монети, а не всього скану
            skipped.append({"symbol": symbol, "reason": f"{type(exc).__name__}: {exc}"[:200]})
            continue
        bars = len(columns.get("close") or [])
        if bars < _MIN_BARS:
            skipped.append({"symbol": symbol,
                            "reason": f"мало історії: {bars} свічок (треба ≥ {_MIN_BARS})"})
            continue
        helper_columns = None
        helper_step_ms = None
        if interval == "1m":
            try:
                candidate_5m = _load_history_columns(history_store, symbol, "5m")
                if len(candidate_5m.get("close") or []) >= _MIN_BARS:
                    helper_columns = candidate_5m
                    helper_step_ms = INTERVALS_MS["5m"]
            except Exception:
                helper_columns = None
        try:
            signal = combined_signal_columns(
                columns, weights=weights, step_ms=step_ms,
                helper_columns=helper_columns, helper_step_ms=helper_step_ms)
        except BaselineError as exc:
            skipped.append({"symbol": symbol, "reason": str(exc)[:200]})
            continue
        coins.append({"symbol": symbol, **signal})
    coins.sort(key=lambda coin: (-coin["score"], coin["symbol"]))
    return {
        "mode": "top_signals",
        "signals_version": SIGNALS_VERSION,
        "interval": interval,
        "horizon_bars": SIGNAL_HORIZON,
        "weights_basis": weights_basis,
        "weights": {name: round(weights[name], 4) for name in ALL_STRATEGIES},
        "coins": coins,
        "skipped": skipped,
        "considered": considered,
        "candidates_total": len(candidates),
        "note": ("Обʼєднаний шанс угору — зважене середнє ймовірностей моделей арени "
                 "(ваги за доведеною точністю); Krok показує очікуваний % ходу поруч. "
                 "Горизонт 5 свічок, тренування на останніх розмічених даних з ембарго. "
                 "Це довідка за минулими свічами, не фінансова порада."),
    }
