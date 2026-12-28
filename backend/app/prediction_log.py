"""Append-only per-bar prediction log (Stage 08, PRED-002).

Where the PRED-001 journal (``prediction_journal.py``) keeps one record
per *evaluation run*, this log keeps one record per *bar prediction*:
the model, its probability and direction for that bar, and — once the
horizon has passed — the realised outcome.

Two record kinds live in the same append-only JSONL file
(``<data_dir>/prediction_journal/predictions.jsonl``):

* ``prediction`` — a forecast for one bar. Retrospective evaluations
  (0.1.83) store the already-known outcome inline
  (``actual_direction``/``correct`` set, ``resolved`` true). Live
  predictions (0.1.84) for the most recent closed bars are stored
  pending (``actual_direction``/``correct`` null, ``resolved`` false)
  because their horizon has not elapsed yet.
* ``resolution`` — appended later when the outcome for a pending
  prediction becomes observable; it references the prediction by its
  ``record_id`` and carries the actual direction (or ``FLAT`` when the
  horizon close equals the entry close) and whether the forecast was
  correct. Resolutions never edit the original prediction record.

Records are immutable and fingerprinted (SHA-256 over the canonical
record, same scheme as the run journal) and hash-chained (RA-16
(0.2.51): every stored body carries ``prev_fingerprint`` of the
previous record), so a rewrite with recomputed fingerprints breaks
the chain. The aggregates sidecar (``predictions.agg.json``) is pinned
to the journal content — a self-hash over its payload plus the chain
head (last record id) — instead of ``(size, mtime_ns)`` alone, so a
patched sidecar of the same size/mtime is rejected and rebuilt.
Appending refuses to continue on a log with damaged lines instead of
extending a broken history. There is deliberately no update/delete
API. Nothing here is a trading signal. Boundary: tamper-evidence
against accidental damage and naive edits, not authenticity against a
local writer who recomputes fingerprints, chain and sidecar hashes
together (single-user app, no signing key).
"""
from __future__ import annotations

import copy
import hashlib
import heapq
import json
import math
import os
import random
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from .calibration import calibration_correction
from .prediction_journal import _canonical, _fingerprint
from .stats_math import (
    adjusted_ci95_pct, confidence_level, effective_adjusted_ci95_pct,
    effective_ci95_pct, wilson_ci95_pct,
)

PREDICTION_LOG_VERSION = "per-bar-predictions-v2"
# 0.2.38: стеля кешу розпарсованих записів. На журналі в мільйони записів
# тримати все в RAM небезпечно; понад стелю працюють лише кеші ключів і
# агрегатів (повне читання — раз на зміну stat файлу).
# DIAG-001f (27.12): 400 тис. dict-записів утримувалися постійно (плюс
# піки сканів) — процес бекенду сягав 14,2 ГБ RAM; стелю знижено до
# 100 тис., а гарячі шляхи (status/stats/recent) ідуть потоково.
_RECORDS_CACHE_MAX = 100_000
# DIAG-001j (27.12): recent_predictions із інкрементного стану — межі
# утримуваних агрегатів сторінки «Битва AI»: вибірка пар для калібрування
# (reservoir; на журналі користувача повний fit на ~3 млн пар — хвилини
# чистого Python на кожен запит) і останні рядки прогнозів для видачі.
_PAIR_SAMPLE_CAP = 30_000
_RECENT_ROWS_CAP = 2_000
# DIAG-001g (27.12): поріг потокового хешування префікса в persist —
# до цього розміру відсутній інкрементний хешер добудовується одним
# проходом без парсингу (bounded вартість під локом); на гігантському
# журналі користувача (2,6 ГБ) це секунди під _lock на перших
# append/status після рестарту — там сайдкар пишеться без хешу, а
# точний пін (size+mtime+chain_head) і chain catch-up працюють без нього.
_PREFIX_HASH_MAX_BYTES = 128 * 1024 * 1024
MODEL_VERSION = "logistic-stdlib-v1"


class PredictionLogError(ValueError):
    """The per-bar prediction log cannot be written or verified honestly."""


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _prediction_shape_valid(record: dict) -> bool:
    for field in ("symbol", "interval", "strategy"):
        if not isinstance(record.get(field), str) or not record.get(field):
            return False
    if not _is_int(record.get("bar_index")) or record["bar_index"] < 0:
        return False
    if record.get("predicted_direction") not in ("UP", "DOWN"):
        return False
    actual = record.get("actual_direction")
    correct = record.get("correct")

    def _finite_number(value) -> bool:
        return (isinstance(value, (int, float)) and not isinstance(value, bool)
                and math.isfinite(float(value)))

    if record.get("strategy") == "regression":
        # AI4 (0.2.34): відсоток ходу замість імовірності — чесно і без неї.
        if record.get("predicted_probability_up") is not None:
            return False
        predicted_return = record.get("predicted_return_pct")
        if not _finite_number(predicted_return):
            return False
        if (float(predicted_return) >= 0) != (record["predicted_direction"] == "UP"):
            return False
        actual_return = record.get("actual_return_pct")
        if actual is None and correct is None:
            return actual_return is None  # pending (resolved later)
        if actual in ("UP", "DOWN") and isinstance(correct, bool):
            if not _finite_number(actual_return) or float(actual_return) == 0.0:
                return False
            return (float(actual_return) > 0) == (actual == "UP")
        return False
    probability = record.get("predicted_probability_up")
    if isinstance(probability, bool) or not isinstance(probability, (int, float)):
        return False
    if not 0.0 <= float(probability) <= 1.0:
        return False
    if actual is None and correct is None:
        return True  # pending live prediction (resolved later)
    if actual in ("UP", "DOWN") and isinstance(correct, bool):
        return True  # resolved inline (retrospective evaluation)
    return False


def _resolution_shape_valid(record: dict) -> bool:
    if not isinstance(record.get("prediction_record_id"), str) or not record.get("prediction_record_id"):
        return False
    for field in ("symbol", "interval"):
        if not isinstance(record.get(field), str) or not record.get(field):
            return False
    if not _is_int(record.get("bar_index")) or record["bar_index"] < 0:
        return False
    if record.get("actual_direction") not in ("UP", "DOWN", "FLAT"):
        return False
    correct = record.get("correct")
    if record["actual_direction"] == "FLAT":
        return correct is None
    return isinstance(correct, bool)


def _shape_valid(record: dict) -> bool:
    open_time = record.get("bar_open_time_ms")
    if open_time is not None and not _is_int(open_time):
        return False
    if record.get("kind") == "resolution":
        return _resolution_shape_valid(record)
    return _prediction_shape_valid(record)


def prediction_dedup_key(record: dict) -> tuple:
    """Dedup identity of a prediction record (RA-10, 0.2.50).

    Primary identity is the candle's ``bar_open_time_ms``: history can
    later be gap-filled inside a series (backfill), which shifts every
    positional ``bar_index`` after the hole, while open times stay
    attached to their candles. Records without a usable open time fall
    back to ``("idx", bar_index)`` so legacy journals still dedupe
    against themselves — never against time-keyed records.
    """
    open_time = record.get("bar_open_time_ms")
    if isinstance(open_time, bool) or not isinstance(open_time, (int, float)):
        bar_id: tuple | int = ("idx", record.get("bar_index"))
    elif isinstance(open_time, float) and open_time.is_integer():
        bar_id = int(open_time)
    else:
        bar_id = open_time
    return (bar_id, record.get("horizon_bars"), record.get("strategy"))


class PredictionLogStore:
    """Append-only JSONL per-bar prediction log under ``<data_dir>/prediction_journal/``."""

    def __init__(self, data_dir: str | Path) -> None:
        self._path = Path(data_dir).expanduser() / "prediction_journal" / "predictions.jsonl"
        self._lock = threading.Lock()
        # 0.2.35: повна перевірка журналу на кожен append/keys робила масовий
        # прогін квадратичним. Кеш за (розмір, mtime_ns) файлу: валідність і
        # ключі прогнозів; оновлюється інкрементно при наших же дописах.
        self._cache_stat: tuple[int, int] | None = None
        self._cache_invalid: int = 0
        self._cache_valid: bool = False
        self._keys_cache: dict[tuple[str, str], set[tuple]] | None = None
        # 0.2.37: кеш розпарсених записів і агрегатів за stat файлу. Раніше
        # status/arena/list при КОЖНОМУ виклику перечитували весь журнал
        # (парсинг + SHA-256 на запис) — на журналі після масового прогону
        # це секунди під навантаженням, і оболонка рвала запити за 8 с
        # («market:get» тайм-аути, heartbeat міг рестартувати backend
        # просто під час прогону). Власна дозаписування подовжує кеш
        # інкрементно; зовнішня зміна файлу ловиться зміною stat.
        self._records_cache: list[dict] | None = None
        self._agg_cache: dict = {}
        self._agg_lock = threading.Lock()
        # 0.2.40: персистентні агрегати на диску (predictions.agg.json).
        # Холодне перечитування/хешування журналу на мільйони записів після
        # рестарту backend займало >30 с і душило весь event loop; тепер
        # status/arena/per-symbol/latest рахуються з інкрементних лічильників,
        # які переживають рестарт (стаття звіряється за stat файлу).
        self._agg_path = self._path.with_suffix(".agg.json")
        # DIAG-001d: дисковий кеш fallback-status() (лише для несумісного
        # журналу): після рестарту статус віддається O(1) без скану.
        self._status_cache_path = self._path.with_suffix(".status.json")
        # DIAG-001o (0.2.85): крихітний кеш лічильників status() поруч із
        # великим сайдкаром: холодний status() не парсить гігантський
        # predictions.agg.json (per_symbol scored_bars — мільйони рядків),
        # а віддає точні count/pending за stat файлу або дораховує хвіст.
        self._counts_cache_path = self._path.with_suffix(".counts.json")
        self._agg_state: dict | None = None
        self._agg_state_stat: tuple[int, int] | None = None
        self._agg_last_persist = 0.0  # монотонний час останнього запису сайдкара
        # DIAG-001: інкрементний SHA-256 префікса журналу, який покриває
        # _agg_state (digest == sha256(журнал[0:_agg_hasher_size])). Живить
        # сайдкар v5 (prefix_sha256) для catch-up після рестарту без
        # повного перечитування; оновлюється на кожен наш append.
        self._agg_hasher = None
        self._agg_hasher_size = 0
        # DIAG-001b (27.12): негативний кеш несумісного журналу. Якщо
        # агрегат для конкретного stat не будується (resolution без
        # prediction), повторні status()/stats() НЕ сканують журнал знову
        # і НЕ ганяють дорогий catch-up, а віддають кешований чесний
        # fallback-результат для того самого stat файла.
        self._agg_failed_stat: tuple[int, int] | None = None
        self._agg_failed_sidecar_stat: tuple[int, int] | None = None
        self._fallback_cache: dict[str, tuple[tuple[int, int], object]] = {}
        # DIAG-001j: memo калібрування recent за лічильником пар (fit — секунди).
        self._calibration_memo: tuple[int, object] | None = None
        # DIAG-001l: фонова перебудова legacy-полів стану (single-flight).
        self._rebuild_thread: threading.Thread | None = None
        # DIAG-001p (0.2.86): single-flight замок холодної побудови кешу
        # ключів БЕЗ _lock (інакше перший append після рестарту тримав
        # головний лок на повний прохід журналу).
        self._keys_build_lock = threading.Lock()
        self._rebuild_failed_stat: tuple[int, int] | None = None

    def _agg_get(self, key, stat_key):
        with self._agg_lock:
            entry = self._agg_cache.get(key)
            if entry is not None and entry[0] == stat_key:
                return copy.deepcopy(entry[1])
        return None

    def _agg_put(self, key, stat_key, value) -> None:
        if self._file_stat_key() != stat_key:
            return  # файл змінився під час обчислення — не кешуємо застаріле
        with self._agg_lock:
            self._agg_cache[key] = (stat_key, copy.deepcopy(value))

    def _file_stat_key(self) -> tuple[int, int]:
        try:
            stat = self._path.stat()
        except OSError:
            return (-1, -1)
        return (stat.st_size, stat.st_mtime_ns)

    @property
    def path(self) -> Path:
        return self._path

    @staticmethod
    def _agg_empty_state(invalid: int = 0) -> dict:
        return {"invalid": invalid, "status_count": 0, "status_pending": 0,
                # DIAG-001o (0.2.85): stat (size, mtime_ns), на який саме
                # припадають status_count/status_pending/invalid стану.
                # None — лічильники не піняться (старий сайдкар/частковий).
                "status_stat": None,
                "per_model": {}, "per_symbol": {}, "latest": {}, "latest_by_strategy": {}, "pending_index": {},
                # DIAG-001k (0.2.82): joint-агрегати (монета×модель×інтервал×
                # горизонт) для матриці «Модель+Монета»; agg_version 5 у стані
                # зі старого сайдкара (нових полів немає → чесне None).
                "per_joint": {}, "agg_version": 6,
                # DIAG-001: усі серії (symbol, interval, horizon) — watched_series
                # без скану журналу. None у стані з v4-сайдкару (невідомо).
                "series": set(),
                # RA-16: record_id останнього застосованого запису (голова
                # хеш-ланцюга); сайдкар пінить її разом із хешем вмісту.
                "chain_head": "",
                # DIAG-001j: інкрементні агрегати сторінки recent —
                # bins надійності, reservoir вибірка пар для калібрування,
                # останні рядки (dict за record_id + купа для витіснення),
                # seq — позиція в журналі серед валідних записів.
                # None у стані зі старого сайдкара (невідомо → rebuild).
                "seq": 0, "pair_seen": 0,
                "reliability_bins": [{"count": 0, "predicted_sum": 0.0, "up_count": 0} for _ in range(10)],
                "pair_sample": [], "recent_rows": {}, "_recent_heap": []}

    @staticmethod
    def _agg_entry_model() -> dict:
        return {"predictions": 0, "resolved": 0, "scored": 0, "correct": 0, "pending": 0,
                "brier_sum": 0.0, "log_loss_sum": 0.0, "prob_scored": 0,
                "return_scored": 0, "return_abs_error_sum": 0.0,
                "symbols": set(), "model_version": None,
                "confidence_sum": 0.0, "pred_up": 0, "pred_down": 0, "flat_actual": 0,
                "return_signed_sum": 0.0, "return_win_sum": 0.0, "return_loss_sum": 0.0}

    @staticmethod
    def _agg_entry_symbol() -> dict:
        return {"predictions": 0, "resolved": 0, "scored": 0, "correct": 0, "pending": 0,
                "brier_sum": 0.0, "log_loss_sum": 0.0, "prob_scored": 0,
                "return_scored": 0, "return_abs_error_sum": 0.0, "scored_bars": set(),
                "confidence_sum": 0.0, "pred_up": 0, "pred_down": 0, "flat_actual": 0,
                "return_signed_sum": 0.0, "return_win_sum": 0.0, "return_loss_sum": 0.0}

    @staticmethod
    def _agg_entry_joint() -> dict:
        # DIAG-001k: клітинка (монета×модель×інтервал×горизонт). scored_bars
        # набору немає: дедуп (бар, горизонт, стратегія) гарантує ≤1 запис
        # клітинки на свічку — scored == різні свічки, Wilson чесний.
        return {"predictions": 0, "resolved": 0, "scored": 0, "correct": 0, "pending": 0,
                "brier_sum": 0.0, "log_loss_sum": 0.0, "prob_scored": 0,
                "return_scored": 0, "return_abs_error_sum": 0.0,
                "confidence_sum": 0.0, "pred_up": 0, "pred_down": 0, "flat_actual": 0,
                "return_signed_sum": 0.0, "return_win_sum": 0.0, "return_loss_sum": 0.0}

    @staticmethod
    def _agg_entry_extras(entry: dict, extended: bool) -> dict:
        """DIAG-001k (0.2.82): похідні поля entry (впевненість/напрями/P&L).

        extended=False (стан зі старого сайдкара) — чесне None, а не нулі:
        суми просто невідомі до фонової перебудови. Чистий результат
        (net комісій) рахує ендпоїнт за чинними налаштуваннями.
        """
        prob_scored = entry.get("prob_scored", 0)
        return_scored = entry.get("return_scored", 0)
        loss = entry.get("return_loss_sum", 0.0)
        return {
            "mean_confidence": (round(entry.get("confidence_sum", 0.0) / prob_scored, 4)
                                if extended and prob_scored else None),
            "pred_up": entry.get("pred_up", 0) if extended else None,
            "pred_down": entry.get("pred_down", 0) if extended else None,
            "flat_actual": entry.get("flat_actual", 0) if extended else None,
            "return_mean_pct": (round(entry.get("return_signed_sum", 0.0) / return_scored, 4)
                                if extended and return_scored else None),
            "return_profit_factor": (round(entry.get("return_win_sum", 0.0) / loss, 4)
                                     if extended and loss > 0 else None),
        }

    @staticmethod
    def _bar_key(record: dict) -> str:
        """Identity of the candle a prediction was made on (RA-03, 0.2.49).

        Every strategy predicts the same candle; pooling their verdicts
        into one accuracy must price uncertainty by distinct candles
        (``effective_bars``), not by records — errors of models on one
        candle are strongly correlated. Legacy records without a bar
        identity fall back to their own record id, so each still counts
        as its own bar instead of collapsing into one.
        """
        bar_time = record.get("bar_open_time_ms")
        if isinstance(bar_time, bool) or not isinstance(bar_time, (int, float)):
            bar_time = record.get("bar_index")
        if isinstance(bar_time, bool) or not isinstance(bar_time, (int, float)):
            bar_time = record.get("record_id")
        if isinstance(bar_time, float) and bar_time.is_integer():
            bar_time = int(bar_time)
        return "{}|{}|{}|{}".format(
            record.get("symbol"), record.get("interval"),
            record.get("horizon_bars"), bar_time)

    @staticmethod
    def _agg_apply_outcome(entry: dict, probability_raw, predicted_return_raw,
                           actual_return_raw, actual, correct, bar_key=None,
                           predicted_direction=None) -> None:
        """Mirror of the scored-tail in per_model/per_symbol from-records."""
        entry["resolved"] += 1
        if actual not in ("UP", "DOWN"):
            if "flat_actual" in entry:
                entry["flat_actual"] += 1
            return  # FLAT: закрито, але не оцінено
        entry["scored"] += 1
        bars = entry.get("scored_bars")
        if bars is not None and bar_key is not None:
            bars.add(bar_key)
        if correct is True:
            entry["correct"] += 1
        if isinstance(probability_raw, (int, float)) and not isinstance(probability_raw, bool):
            probability = float(probability_raw)
            entry["prob_scored"] += 1
            entry["brier_sum"] += (probability - (1.0 if actual == "UP" else 0.0)) ** 2
            if "confidence_sum" in entry:
                entry["confidence_sum"] += max(probability, 1.0 - probability)
            clipped = min(max(probability, 1e-15), 1.0 - 1e-15)
            entry["log_loss_sum"] += -(
                math.log(clipped) if actual == "UP" else math.log(1.0 - clipped))
        if (isinstance(predicted_return_raw, (int, float)) and not isinstance(predicted_return_raw, bool)
                and isinstance(actual_return_raw, (int, float)) and not isinstance(actual_return_raw, bool)):
            entry["return_scored"] += 1
            entry["return_abs_error_sum"] += abs(float(predicted_return_raw) - float(actual_return_raw))
            # DIAG-001k: знакова фактична зміна ціни в напрямі прогнозу —
            # сировина для чистого результату/PF (комісія — на ендпоїнті).
            if predicted_direction in ("UP", "DOWN") and "return_signed_sum" in entry:
                signed = float(actual_return_raw) if predicted_direction == "UP" else -float(actual_return_raw)
                entry["return_signed_sum"] += signed
                if signed > 0:
                    entry["return_win_sum"] += signed
                elif signed < 0:
                    entry["return_loss_sum"] += -signed

    @staticmethod
    def _bar_sort_float(bar_open) -> float:
        """Ключ сортування recent за часом свічки (як у _recent_streaming)."""
        return float(bar_open) if isinstance(bar_open, (int, float)) else -1.0

    def _agg_record_outcome(self, state: dict, probability_raw, actual) -> None:
        """DIAG-001j: один scored-результат — у bins і вибірку пар recent.

        Викликається РОВНО раз на результат (не на entry): inline у
        _agg_apply_prediction та resolution у _agg_apply_resolution.
        None-агрегати старого стану — тихо пропускаємо (rebuild дасть повні)."""
        if actual not in ("UP", "DOWN"):
            return
        if isinstance(probability_raw, bool) or not isinstance(probability_raw, (int, float)):
            return
        probability = float(probability_raw)
        bins = state.get("reliability_bins")
        if bins is not None:
            bucket = bins[min(9, max(0, int(probability * 10)))]
            bucket["count"] += 1
            bucket["predicted_sum"] += probability
            if actual == "UP":
                bucket["up_count"] += 1
        sample = state.get("pair_sample")
        if sample is not None:
            pair_seen = int(state.get("pair_seen", 0)) + 1
            state["pair_seen"] = pair_seen
            pair = (probability, 1 if actual == "UP" else 0)
            if len(sample) < _PAIR_SAMPLE_CAP:
                sample.append(pair)
            else:
                rng = state.get("_pair_rng")
                if rng is None:
                    rng = random.Random(987654321 + pair_seen)
                    state["_pair_rng"] = rng
                j = rng.randrange(pair_seen)
                if j < len(sample):
                    sample[j] = pair

    def _agg_remember_recent_row(self, state: dict, record: dict) -> None:
        """DIAG-001j: рядок прогнозу в обмежений recent-буфер стану.

        Витіснення — найменший (bar_time, seq) через купу; резолюція
        пізніше патчить actual/correct/resolved на місці."""
        rows = state.get("recent_rows")
        if rows is None:
            return
        record_id = record.get("record_id")
        if not isinstance(record_id, str):
            return
        actual = record.get("actual_direction")
        position = int(state.get("seq", 0))
        rows[record_id] = {
            "record_id": record_id,
            "symbol": record.get("symbol"),
            "interval": record.get("interval"),
            "horizon_bars": record.get("horizon_bars"),
            "bar_index": record.get("bar_index"),
            "bar_open_time_ms": record.get("bar_open_time_ms"),
            "predicted_direction": record.get("predicted_direction"),
            "predicted_probability_up": record.get("predicted_probability_up"),
            "predicted_return_pct": record.get("predicted_return_pct"),
            "actual_return_pct": record.get("actual_return_pct"),
            "actual_direction": actual,
            "correct": record.get("correct") if actual is not None else None,
            "resolved": actual is not None,
            "strategy": record.get("strategy"),
            "model_version": record.get("model_version"),
            "recorded_at": record.get("recorded_at"),
            "_pos": position,
        }
        heap = state.get("_recent_heap")
        if heap is None:
            heap = state["_recent_heap"] = []
        heapq.heappush(heap, (self._bar_sort_float(record.get("bar_open_time_ms")), position, record_id))
        while len(rows) > _RECENT_ROWS_CAP and heap:
            _bar, old_position, old_id = heapq.heappop(heap)
            current = rows.get(old_id)
            if current is not None and current.get("_pos") == old_position:
                del rows[old_id]

    def _agg_apply_prediction(self, state: dict, record: dict) -> None:
        state["seq"] = int(state.get("seq", 0)) + 1
        state["status_count"] += 1
        if state.get("series") is not None:
            series_symbol = record.get("symbol")
            series_interval = record.get("interval")
            if isinstance(series_symbol, str) and isinstance(series_interval, str):
                horizon = record.get("horizon_bars")
                state["series"].add(
                    (series_symbol, series_interval, horizon if _is_int(horizon) else 5))
        strategy = record.get("strategy")
        if not (isinstance(strategy, str) and strategy):
            strategy = "unknown"
        model_entry = state["per_model"].setdefault(strategy, self._agg_entry_model())
        model_entry["predictions"] += 1
        model_entry["model_version"] = record.get("model_version")
        symbol = record.get("symbol")
        if isinstance(symbol, str) and symbol:
            model_entry["symbols"].add(symbol)
        symbol_entry = None
        if isinstance(symbol, str) and symbol:
            symbol_entry = state["per_symbol"].setdefault(symbol, self._agg_entry_symbol())
            symbol_entry["predictions"] += 1
        # DIAG-001k (0.2.82): напрям прогнозу + joint-агрегат
        # (монета×модель×інтервал×горизонт). У legacy-стані (per_joint
        # None) joint свідомо не ведеться до фонової перебудови.
        predicted_direction = record.get("predicted_direction")
        joint_entry = None
        per_joint = state.get("per_joint")
        if isinstance(symbol, str) and symbol and per_joint is not None:
            interval_value = record.get("interval")
            horizon_value = record.get("horizon_bars")
            joint_entry = per_joint.setdefault(
                (symbol, strategy,
                 interval_value if isinstance(interval_value, str) else None,
                 horizon_value if _is_int(horizon_value) else 5),
                self._agg_entry_joint())
            joint_entry["predictions"] += 1
        for counted_entry in (model_entry, symbol_entry, joint_entry):
            if counted_entry is not None:
                if predicted_direction == "UP":
                    counted_entry["pred_up"] += 1
                elif predicted_direction == "DOWN":
                    counted_entry["pred_down"] += 1
        actual = record.get("actual_direction")
        if actual is None:
            model_entry["pending"] += 1
            if symbol_entry is not None:
                symbol_entry["pending"] += 1
            if joint_entry is not None:
                joint_entry["pending"] += 1
            state["status_pending"] += 1
            state["pending_index"][record.get("record_id")] = {
                "symbol": symbol, "strategy": strategy,
                # DIAG-001: сирі поля запису для побудови resolution-тіла без
                # скану журналу (resolve_pending через агрегат). strategy тут
                # нормалізована («unknown»), тому поруч record_strategy.
                "interval": record.get("interval"),
                "horizon_bars": record.get("horizon_bars"),
                "model_version": record.get("model_version"),
                "bar_index": record.get("bar_index"),
                "bar_open_time_ms": record.get("bar_open_time_ms"),
                "predicted_direction": record.get("predicted_direction"),
                "record_strategy": record.get("strategy"),
                "probability": record.get("predicted_probability_up"),
                "predicted_return_pct": record.get("predicted_return_pct"),
                "actual_return_pct": record.get("actual_return_pct"),
                "bar_key": self._bar_key(record),
            }
        else:
            self._agg_record_outcome(
                state, record.get("predicted_probability_up"), actual)
            self._agg_apply_outcome(
                model_entry, record.get("predicted_probability_up"),
                record.get("predicted_return_pct"), record.get("actual_return_pct"),
                actual, record.get("correct"), bar_key=self._bar_key(record),
                predicted_direction=predicted_direction)
            if symbol_entry is not None:
                self._agg_apply_outcome(
                    symbol_entry, record.get("predicted_probability_up"),
                    record.get("predicted_return_pct"), record.get("actual_return_pct"),
                    actual, record.get("correct"), bar_key=self._bar_key(record),
                    predicted_direction=predicted_direction)
            if joint_entry is not None:
                self._agg_apply_outcome(
                    joint_entry, record.get("predicted_probability_up"),
                    record.get("predicted_return_pct"), record.get("actual_return_pct"),
                    actual, record.get("correct"), bar_key=self._bar_key(record),
                    predicted_direction=predicted_direction)
        try:
            probability = float(record.get("predicted_probability_up"))
        except (TypeError, ValueError):
            probability = None
        if probability is not None:
            horizon = record.get("horizon_bars")
            key = (symbol, record.get("interval"), horizon if _is_int(horizon) else 5)
            latest_entry = {
                "probability_up": probability,
                "direction": record.get("predicted_direction"),
                "bar_index": record.get("bar_index"),
                "bar_open_time_ms": record.get("bar_open_time_ms"),
                "recorded_at": record.get("recorded_at"),
                "strategy": record.get("strategy") if isinstance(record.get("strategy"), str) else None,
            }
            state["latest"][key] = latest_entry
            # 0.2.47 (RA-01): newest per (series, strategy) — paper-цикл
            # читає сигнал лише закріпленої стратегії, а не останнього
            # доданого запису будь-якої моделі арени.
            strategy_name = record.get("strategy")
            if isinstance(strategy_name, str) and strategy_name:
                state["latest_by_strategy"][(key[0], key[1], key[2], strategy_name)] = latest_entry
        self._agg_remember_recent_row(state, record)
        state["chain_head"] = record.get("record_id") or state.get("chain_head", "")

    def _agg_apply_resolution(self, state: dict, record: dict) -> bool:
        """Apply one resolution delta; False = state inconsistent, drop it."""
        state["seq"] = int(state.get("seq", 0)) + 1
        pid = record.get("prediction_record_id")
        ess = state["pending_index"].pop(pid, None)
        if ess is None or state["status_pending"] <= 0:
            return False
        state["status_pending"] -= 1
        actual = record.get("actual_direction")
        correct = record.get("correct")
        model_entry = state["per_model"].get(ess["strategy"])
        if model_entry is None:
            return False
        model_entry["pending"] -= 1
        self._agg_record_outcome(state, ess.get("probability"), actual)
        self._agg_apply_outcome(model_entry, ess["probability"], ess["predicted_return_pct"],
                                ess["actual_return_pct"], actual, correct,
                                bar_key=ess.get("bar_key"),
                                predicted_direction=ess.get("predicted_direction"))
        symbol = ess["symbol"]
        if isinstance(symbol, str) and symbol:
            symbol_entry = state["per_symbol"].get(symbol)
            if symbol_entry is not None:
                symbol_entry["pending"] -= 1
                self._agg_apply_outcome(symbol_entry, ess["probability"],
                                        ess["predicted_return_pct"], ess["actual_return_pct"],
                                        actual, correct, bar_key=ess.get("bar_key"),
                                        predicted_direction=ess.get("predicted_direction"))
        per_joint = state.get("per_joint")
        if per_joint is not None and isinstance(symbol, str) and symbol:
            interval_value = ess.get("interval")
            horizon_value = ess.get("horizon_bars")
            joint_entry = per_joint.get(
                (symbol, ess["strategy"],
                 interval_value if isinstance(interval_value, str) else None,
                 horizon_value if _is_int(horizon_value) else 5))
            if joint_entry is not None:
                joint_entry["pending"] -= 1
                self._agg_apply_outcome(joint_entry, ess["probability"],
                                        ess["predicted_return_pct"], ess["actual_return_pct"],
                                        actual, correct, bar_key=ess.get("bar_key"),
                                        predicted_direction=ess.get("predicted_direction"))
        # DIAG-001j: рядок recent (якщо ще в буфері) отримує результат.
        rows = state.get("recent_rows")
        if rows is not None:
            row = rows.get(pid)
            if row is not None:
                row["actual_direction"] = actual
                row["correct"] = correct
                row["resolved"] = True
        state["chain_head"] = record.get("record_id") or state.get("chain_head", "")
        return True

    def _finalize_per_model(self) -> dict[str, dict]:
        extended = int(self._agg_state.get("agg_version", 5)) >= 6
        out: dict[str, dict] = {}
        for strategy, e in self._agg_state["per_model"].items():
            scored = e["scored"]
            out[strategy] = {
                "predictions": e["predictions"], "resolved": e["resolved"],
                "scored": scored, "correct": e["correct"], "pending": e["pending"],
                "wrong": scored - e["correct"],
                "model_version": e["model_version"],
                "accuracy_pct": round(100.0 * e["correct"] / scored, 2) if scored else None,
                "accuracy_ci95": wilson_ci95_pct(e["correct"], scored),
                "brier": round(e["brier_sum"] / e["prob_scored"], 4) if e["prob_scored"] else None,
                "log_loss": round(e["log_loss_sum"] / e["prob_scored"], 4) if e["prob_scored"] else None,
                "mae_return_pct": (round(e["return_abs_error_sum"] / e["return_scored"], 4)
                                   if e["return_scored"] else None),
                "return_scored": e["return_scored"],
                "coins": len(e["symbols"]),
                **self._agg_entry_extras(e, extended),
                "confidence_level": confidence_level(scored),
            }
        return out

    def _finalize_joint_cells(self, per_joint: dict) -> list[dict]:
        """DIAG-001k (0.2.82): клітинки матриці «модель × монета»."""
        cells = []
        for (symbol, strategy, interval, horizon), e in per_joint.items():
            scored = e["scored"]
            cells.append({
                "symbol": symbol, "strategy": strategy,
                "interval": interval, "horizon_bars": horizon,
                "predictions": e["predictions"], "resolved": e["resolved"],
                "scored": scored, "correct": e["correct"],
                "wrong": scored - e["correct"], "pending": e["pending"],
                "accuracy_pct": round(100.0 * e["correct"] / scored, 2) if scored else None,
                # Клітинка дедуплікована за (бар, горизонт, стратегія):
                # scored == різні свічки, Wilson чесний без effective-поправки.
                "accuracy_ci95": wilson_ci95_pct(e["correct"], scored),
                "brier": round(e["brier_sum"] / e["prob_scored"], 4) if e["prob_scored"] else None,
                "log_loss": round(e["log_loss_sum"] / e["prob_scored"], 4) if e["prob_scored"] else None,
                "mae_return_pct": (round(e["return_abs_error_sum"] / e["return_scored"], 4)
                                   if e["return_scored"] else None),
                "return_scored": e["return_scored"],
                **self._agg_entry_extras(e, True),
                "confidence_level": confidence_level(scored),
            })
        return cells

    def _finalize_per_symbol(self) -> dict[str, dict]:
        out: dict[str, dict] = {}
        for symbol, e in self._agg_state["per_symbol"].items():
            scored = e["scored"]
            # RA-03 (0.2.49): pooled across strategies — the interval is
            # priced by distinct candles (effective_bars), not records.
            scored_bars = e["scored_bars"]
            out[symbol] = {
                "predictions": e["predictions"], "resolved": e["resolved"],
                "scored": scored, "correct": e["correct"], "pending": e["pending"],
                "effective_bars": len(scored_bars),
                "accuracy_pct": round(100.0 * e["correct"] / scored, 2) if scored else None,
                "brier": round(e["brier_sum"] / e["prob_scored"], 4) if e["prob_scored"] else None,
                "log_loss": round(e["log_loss_sum"] / e["prob_scored"], 4) if e["prob_scored"] else None,
                "mae_return_pct": (round(e["return_abs_error_sum"] / e["return_scored"], 4)
                                   if e["return_scored"] else None),
                "return_scored": e["return_scored"],
                "wrong": scored - e["correct"],
                **self._agg_entry_extras(
                    e, int(self._agg_state.get("agg_version", 5)) >= 6),
                "confidence_level": confidence_level(scored),
                "accuracy_ci95": (
                    effective_ci95_pct(e["correct"], scored, len(scored_bars))
                    if scored_bars else wilson_ci95_pct(e["correct"], scored)),
            }
        return out

    def _agg_state_to_payload(self, state: dict, stat_key: tuple[int, int],
                              prefix_sha256: str | None = None) -> dict:
        payload = {
            # RA-16 (0.2.51): v4 — додано chain_head + sidecar_sha256 (хеш
            # від вмісту), бо (size, mtime_ns) дозволяв підмінити статистику
            # сайдкара без зміни журналу. Старі версії перебудує читання.
            # DIAG-001: v5 — prefix_sha256 (SHA-256 журналу[0:size]) для
            # інкрементного catch-up після рестарту та series для
            # watched_series без перечитування журналу.
            "version": (6 if int(state.get("agg_version", 5)) >= 6 else 5), "size": stat_key[0], "mtime_ns": stat_key[1],
            "chain_head": state.get("chain_head", ""),
            "invalid": state["invalid"],
            "status_count": state["status_count"], "status_pending": state["status_pending"],
            "per_model": {
                name: {**{k: v for k, v in e.items() if k != "symbols"},
                       "symbols": sorted(e["symbols"])}
                for name, e in state["per_model"].items()},
            "per_symbol": {
                symbol: {**entry, "scored_bars": sorted(entry["scored_bars"])}
                for symbol, entry in state["per_symbol"].items()},
            "latest": [[k[0], k[1], k[2], v] for k, v in state["latest"].items()],
            "latest_by_strategy": [[k[0], k[1], k[2], k[3], v] for k, v in state["latest_by_strategy"].items()],
            "pending_index": state["pending_index"],
            "series": (sorted([list(series) for series in state["series"]])
                       if state.get("series") is not None else None),
            # DIAG-001j: інкрементні агрегати recent (bins/вибірка/рядки).
            # None у payload = старий сайдкар без полів → rebuild наживо.
            "seq": int(state.get("seq", 0)),
            "pair_seen": int(state.get("pair_seen", 0)),
            "reliability_bins": ([dict(b) for b in state["reliability_bins"]]
                                 if state.get("reliability_bins") is not None else None),
            "pair_sample": ([[p, y] for p, y in state["pair_sample"]]
                            if state.get("pair_sample") is not None else None),
            "recent_rows": ([dict(r) for r in state["recent_rows"].values()]
                            if state.get("recent_rows") is not None else None),
            # DIAG-001k (0.2.82): joint-агрегати (монета×модель×інтервал×
            # горизонт) для матриці «Модель+Монета». None = старий сайдкар
            # без поля → матриця недоступна до фонової перебудови.
            "per_joint": ([[s, name, iv, hz, dict(e)] for (s, name, iv, hz), e in state["per_joint"].items()]
                          if state.get("per_joint") is not None else None),
        }
        if prefix_sha256 is not None:
            payload["prefix_sha256"] = prefix_sha256
        return payload

    def _agg_state_from_payload(self, payload: dict) -> dict | None:
        # 0.2.47: формат сайдкара 2 (додано latest_by_strategy); 0.2.49
        # (RA-03): версія 3 (scored_bars для effective_bars); 0.2.51
        # (RA-16): версія 4 (chain_head + sidecar_sha256 від вмісту); старі
        # формати не доганяються на око — _ensure_agg_state перебудує їх
        # з журналу при наступному читанні. DIAG-001: версія 5 додає
        # prefix_sha256 + series; v4 лишається читабельною лише точним
        # піном (size+mtime+chain_head), без catch-up і без series.
        if payload.get("version") not in (4, 5, 6):
            return None
        try:
            body = {key: value for key, value in payload.items() if key != "sidecar_sha256"}
            if _fingerprint(body) != payload.get("sidecar_sha256"):
                return None  # вміст сайдкара підправлено — не довіряємо
        except (TypeError, ValueError):
            return None
        if not isinstance(payload.get("chain_head"), str):
            return None
        try:
            state = self._agg_empty_state(int(payload["invalid"]))
            state["status_count"] = int(payload["status_count"])
            state["status_pending"] = int(payload["status_pending"])
            _sz, _mt = payload.get("size"), payload.get("mtime_ns")
            state["status_stat"] = ([int(_sz), int(_mt)]
                                    if isinstance(_sz, int) and not isinstance(_sz, bool)
                                    and isinstance(_mt, int) and not isinstance(_mt, bool)
                                    else None)
            for name, e in payload["per_model"].items():
                entry = self._agg_entry_model()
                for field in ("predictions", "resolved", "scored", "correct", "pending",
                              "prob_scored", "return_scored"):
                    entry[field] = int(e[field])
                for field in ("brier_sum", "log_loss_sum", "return_abs_error_sum"):
                    entry[field] = float(e[field])
                for field in ("pred_up", "pred_down", "flat_actual"):
                    entry[field] = int(e.get(field, 0))
                for field in ("confidence_sum", "return_signed_sum", "return_win_sum", "return_loss_sum"):
                    entry[field] = float(e.get(field, 0.0))
                entry["symbols"] = {str(s) for s in e["symbols"]}
                entry["model_version"] = e["model_version"]
                state["per_model"][str(name)] = entry
            for symbol, e in payload["per_symbol"].items():
                entry = self._agg_entry_symbol()
                for field in ("predictions", "resolved", "scored", "correct", "pending",
                              "prob_scored", "return_scored"):
                    entry[field] = int(e[field])
                for field in ("brier_sum", "log_loss_sum", "return_abs_error_sum"):
                    entry[field] = float(e[field])
                for field in ("pred_up", "pred_down", "flat_actual"):
                    entry[field] = int(e.get(field, 0))
                for field in ("confidence_sum", "return_signed_sum", "return_win_sum", "return_loss_sum"):
                    entry[field] = float(e.get(field, 0.0))
                entry["scored_bars"] = {str(bar) for bar in e["scored_bars"]}
                state["per_symbol"][str(symbol)] = entry
            for symbol, interval, horizon, latest_entry in payload["latest"]:
                state["latest"][(symbol, interval, int(horizon))] = latest_entry
            for symbol, interval, horizon, strategy_name, latest_entry in payload.get("latest_by_strategy") or []:
                state["latest_by_strategy"][(symbol, interval, int(horizon), str(strategy_name))] = latest_entry
            state["pending_index"] = dict(payload["pending_index"])
            state["chain_head"] = payload.get("chain_head", "")
            if payload.get("version") in (5, 6) and isinstance(payload.get("series"), list):
                state["series"] = {
                    (str(symbol), str(interval), int(horizon))
                    for symbol, interval, horizon in payload["series"]
                }
            else:
                # v4 або v5 без series: серії невідомі — watched_series
                # перерахує їх з журналу і встановить повний стан.
                state["series"] = None
            # DIAG-001j: інкрементні агрегати recent із сайдкара.
            # Відсутні поля (старий сайдкар) — None: recent один раз
            # перебудує стан потоковим сканом.
            state["seq"] = int(payload.get("seq", 0))
            state["pair_seen"] = int(payload.get("pair_seen", 0))
            bins_payload = payload.get("reliability_bins")
            if isinstance(bins_payload, list) and len(bins_payload) == 10:
                state["reliability_bins"] = [
                    {"count": int(b.get("count", 0)),
                     "predicted_sum": float(b.get("predicted_sum", 0.0)),
                     "up_count": int(b.get("up_count", 0))}
                    for b in bins_payload
                ]
            else:
                state["reliability_bins"] = None
            sample_payload = payload.get("pair_sample")
            if isinstance(sample_payload, list) and len(sample_payload) <= _PAIR_SAMPLE_CAP:
                state["pair_sample"] = [(float(p), int(y)) for p, y in sample_payload]
            else:
                state["pair_sample"] = None
            rows_payload = payload.get("recent_rows")
            if isinstance(rows_payload, list) and len(rows_payload) <= _RECENT_ROWS_CAP:
                restored_rows = {}
                for row in rows_payload:
                    if isinstance(row, dict) and isinstance(row.get("record_id"), str):
                        restored_rows[row["record_id"]] = row
                state["recent_rows"] = restored_rows
                state["_recent_heap"] = [
                    (self._bar_sort_float(row.get("bar_open_time_ms")),
                     int(row.get("_pos", 0)) if isinstance(row.get("_pos"), int) else 0,
                     record_id)
                    for record_id, row in restored_rows.items()
                ]
                heapq.heapify(state["_recent_heap"])
            else:
                state["recent_rows"] = None
            # DIAG-001k: joint із v6; старі версії — None (матриця
            # недоступна, доки фонова перебудова не встановить v6-стан).
            joint_payload = payload.get("per_joint")
            if payload.get("version") == 6 and isinstance(joint_payload, list):
                state["agg_version"] = 6
                restored_joint = {}
                for joint_symbol, joint_strategy, joint_interval, joint_horizon, joint_e in joint_payload:
                    joint_entry = self._agg_entry_joint()
                    for field in ("predictions", "resolved", "scored", "correct", "pending",
                                  "prob_scored", "return_scored", "pred_up", "pred_down", "flat_actual"):
                        joint_entry[field] = int(joint_e.get(field, 0))
                    for field in ("brier_sum", "log_loss_sum", "return_abs_error_sum",
                                  "confidence_sum", "return_signed_sum", "return_win_sum", "return_loss_sum"):
                        joint_entry[field] = float(joint_e.get(field, 0.0))
                    restored_joint[(str(joint_symbol), str(joint_strategy),
                                    joint_interval if isinstance(joint_interval, str) else None,
                                    int(joint_horizon))] = joint_entry
                state["per_joint"] = restored_joint
            else:
                state["per_joint"] = None
                state["agg_version"] = 5
        except (KeyError, TypeError, ValueError, AttributeError):
            return None
        return state

    def _journal_tail_record_id(self) -> str | None:
        """record_id останнього рядка журналу — читає лише хвіст файлу.

        RA-16: привʼязка сайдкара до вмісту журналу без повного читання:
        голова ланцюга в сайдкарі має збігатися з хвостом файлу. None —
        хвіст не прочитати/не розпарсити (сайдкар тоді не довіряють).
        """
        try:
            size = self._path.stat().st_size
        except OSError:
            return None
        if size == 0:
            return ""
        try:
            with self._path.open("rb") as handle:
                buffer = b""
                position = size
                while position > 0:
                    step = min(position, 65536)
                    position -= step
                    handle.seek(position)
                    buffer = handle.read(step) + buffer
                    lines = buffer.split(b"\n")
                    for raw in reversed(lines[1:]):
                        if raw.strip():
                            record = json.loads(raw.decode("utf-8"))
                            rid = record.get("record_id") if isinstance(record, dict) else None
                            return rid if isinstance(rid, str) else None
                    buffer = lines[0]
                if buffer.strip():
                    record = json.loads(buffer.decode("utf-8"))
                    rid = record.get("record_id") if isinstance(record, dict) else None
                    return rid if isinstance(rid, str) else None
                return None
        except (OSError, ValueError, UnicodeDecodeError):
            return None

    def _sidecar_file_stat(self) -> tuple[int, int] | None:
        try:
            stat = self._agg_path.stat()
        except OSError:
            return None
        return (stat.st_size, stat.st_mtime_ns)

    def _mark_agg_failed(self, journal_stat: tuple[int, int]) -> None:
        """Caller holds _lock: запам'ятати stat, для якого агрегат не будується."""
        self._agg_failed_stat = journal_stat
        self._agg_failed_sidecar_stat = self._sidecar_file_stat()

    def _clear_agg_failure(self) -> None:
        """Caller holds _lock: агрегат зібрано — негативний кеш неактуальний."""
        self._agg_failed_stat = None
        self._agg_failed_sidecar_stat = None
        self._fallback_cache = {}

    def _fallback_result(self, key: str):
        """Кешований fallback-результат для поточного failed-stat, або None."""
        if self._agg_failed_stat is None or self._agg_failed_stat != self._file_stat_key():
            return None
        entry = self._fallback_cache.get(key)
        if entry is None or entry[0] != self._agg_failed_stat:
            return None
        return copy.deepcopy(entry[1])

    def _store_fallback_result(self, key: str, value) -> None:
        """Caller holds _lock: закешувати fallback під failed-stat."""
        if self._agg_failed_stat is not None \
                and self._agg_failed_stat == self._file_stat_key():
            self._fallback_cache[key] = (self._agg_failed_stat, copy.deepcopy(value))
            if key == "status":
                self._persist_disk_status(value)

    def _load_disk_status(self):
        """Caller holds _lock. Кешований status() із диска для того самого
        stat журналу, або None. Хіт одразу маркує stat несумісним, щоб
        append/status не ганяли catch-up і скан у цій сесії."""
        stat_key = self._file_stat_key()
        if stat_key == (-1, -1):
            return None
        try:
            payload = json.loads(self._status_cache_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(payload, dict):
            return None
        try:
            body = {key: value for key, value in payload.items() if key != "sha256"}
            if _fingerprint(body) != payload.get("sha256"):
                return None  # вміст кешу підправлено — не довіряємо
            if payload["size"] != stat_key[0] or payload["mtime_ns"] != stat_key[1]:
                return None  # журнал змінився від моменту кешування
            result = {"count": int(payload["count"]),
                      "pending": int(payload["pending"]),
                      "invalid_lines": int(payload["invalid_lines"])}
        except (KeyError, TypeError, ValueError):
            return None
        if result["count"] < 0 or result["pending"] < 0 or result["invalid_lines"] < 0 \
                or result["pending"] > result["count"]:
            return None
        self._agg_failed_stat = stat_key
        self._agg_failed_sidecar_stat = self._sidecar_file_stat()
        self._fallback_cache["status"] = (stat_key, copy.deepcopy(result))
        return result

    def _write_counts_cache(self, stat_key, count: int, pending: int,
                            invalid: int, chain_head: str) -> None:
        """DIAG-001o (0.2.85): best-effort крихітний кеш status-лічильників."""
        payload = {"size": int(stat_key[0]), "mtime_ns": int(stat_key[1]),
                   "count": int(count), "pending": int(pending),
                   "invalid_lines": int(invalid), "chain_head": str(chain_head)}
        payload["sha256"] = _fingerprint(payload)
        tmp_path = (self._counts_cache_path.parent
                    / (self._counts_cache_path.name + f".{threading.get_ident()}.tmp"))
        try:
            tmp_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp_path, self._counts_cache_path)
        except OSError:
            pass

    def _load_counts_cache(self) -> dict | None:
        """DIAG-001o: валідований кеш лічильників (будь-який stat) або None."""
        try:
            payload = json.loads(self._counts_cache_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(payload, dict):
            return None
        try:
            body = {key: value for key, value in payload.items() if key != "sha256"}
            if _fingerprint(body) != payload.get("sha256"):
                return None
            result = {"size": int(payload["size"]), "mtime_ns": int(payload["mtime_ns"]),
                      "count": int(payload["count"]), "pending": int(payload["pending"]),
                      "invalid_lines": int(payload["invalid_lines"]),
                      "chain_head": str(payload["chain_head"])}
        except (KeyError, TypeError, ValueError):
            return None
        if result["size"] < 0 or result["count"] < 0 or result["pending"] < 0 \
                or result["invalid_lines"] < 0 or result["pending"] > result["count"]:
            return None
        return result

    def _status_tail_delta(self, cache: dict, stat_key) -> dict | None:
        """DIAG-001o: точні status-лічильники = кеш префікса + валідований
        хвіст журналу. Caller holds _lock; хвіст у нормі — секунди дописувань
        від останнього persist'у. Будь-який розрив ланцюга — None (далі
        чесний ensure/scan шлях), ніяких наближених цифр."""
        covered = cache["size"]
        chain_head = cache["chain_head"]
        if not (0 <= covered < stat_key[0]) or stat_key[0] - covered > 512 * 1024 * 1024:
            return None
        if self._prefix_tail_record_id(covered) != chain_head:
            return None
        # DIAG-001p (0.2.86): lock-free delta може читати середину
        # конкурентного запису — цілий файл закінчується переведенням рядка.
        if stat_key[0] > 0:
            try:
                with self._path.open("rb") as _handle:
                    _handle.seek(stat_key[0] - 1)
                    if _handle.read(1) != b"\n":
                        return None
            except OSError:
                return None
        count, pending, invalid = cache["count"], cache["pending"], cache["invalid_lines"]
        expected_prev = chain_head
        linked = False
        try:
            with self._path.open("rb") as handle:
                handle.seek(covered)
                for raw in handle:
                    for line in raw.decode("utf-8").splitlines():
                        record, expected_prev = self._validated_record(line, expected_prev)
                        if record is None:
                            if not linked:
                                return None
                            invalid += 1
                            continue
                        if not linked:
                            if record.get("prev_fingerprint") != chain_head:
                                return None
                            linked = True
                        if record.get("kind") == "resolution":
                            pending -= 1
                            if pending < 0:
                                return None
                        elif self._is_prediction(record):
                            count += 1
                            if record.get("actual_direction") is None:
                                pending += 1
        except (OSError, UnicodeDecodeError):
            return None
        if not linked or self._file_stat_key() != stat_key:
            return None
        result = {"count": count, "pending": pending, "invalid_lines": invalid}
        self._write_counts_cache(stat_key, count, pending, invalid, expected_prev)
        return result

    def _persist_disk_status(self, result: dict) -> None:
        """Caller holds _lock. Best-effort запис кешу status() під failed-stat."""
        if self._agg_failed_stat is None:
            return
        payload = {"size": self._agg_failed_stat[0], "mtime_ns": self._agg_failed_stat[1],
                   "count": result["count"], "pending": result["pending"],
                   "invalid_lines": result["invalid_lines"]}
        payload["sha256"] = _fingerprint(payload)
        tmp_path = self._status_cache_path.parent / (self._status_cache_path.name + ".tmp")
        try:
            tmp_path.write_text(
                json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
                encoding="utf-8")
            os.replace(tmp_path, self._status_cache_path)
        except OSError:
            pass

    def _ensure_agg_state(self) -> bool:
        """True when incremental counters are usable. Caller holds _lock.

        DIAG-001: окрім точного піна (size, mtime_ns, chain_head), v5-
        сайдкар, що покриває ПРЕФІКС журналу (дописування після останнього
        персисту, напр. перед аварійним завершенням), наздоганяється
        інкрементно: хвіст валідується й застосовується лише він;
        префікс звіряється потоковим SHA-256 без парсингу лише у
        підозрілих випадках і як fallback (DIAG-001e). Будь-яка
        розбіжність (зміна префікса, розрив ланцюга) — чесний fallback
        на повну перебудову, як раніше."""
        if self._agg_state is not None:
            if self._agg_state_stat == self._file_stat_key():
                return True
            # DIAG-001o (0.2.85): статус-лічильники стану точні для поточного
            # stat (напр. після catch-up зі старого сайдкара) — стан готовий.
            if self._status_stat_key(self._agg_state) == self._file_stat_key():
                self._agg_state_stat = self._file_stat_key()
                return True
            # DIAG-001p (0.2.86): спершу інкрементний хвіст на живому стані —
            # відкидати стан і парсити сайдкар на кожен append поза ним
            # не треба.
            if self._agg_live_tail_catch_up():
                return True
            self._agg_state = None
            self._agg_state_stat = None
            self._agg_hasher = None
            self._agg_hasher_size = 0
        stat_key = self._file_stat_key()
        if stat_key == (-1, -1):
            return False
        # DIAG-001b: цей вміст (або цей незмінний сайдкар) уже доводив
        # несумісність агрегату — не повторюємо дорогий catch-up/хеш.
        if self._agg_failed_stat == stat_key:
            return False
        if self._agg_failed_sidecar_stat is not None \
                and self._agg_failed_sidecar_stat == self._sidecar_file_stat():
            return False
        try:
            payload = json.loads(self._agg_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        if not isinstance(payload, dict):
            return False
        state = self._agg_state_from_payload(payload)
        if state is None:
            return False
        covered_size = payload.get("size")
        prefix_sha256 = payload.get("prefix_sha256")
        has_prefix = payload.get("version") in (5, 6) and isinstance(prefix_sha256, str) \
            and isinstance(covered_size, int) and not isinstance(covered_size, bool) \
            and 0 <= covered_size <= stat_key[0]
        if has_prefix and covered_size == stat_key[0] \
                and payload.get("mtime_ns") == stat_key[1] \
                and payload.get("chain_head") == self._journal_tail_record_id():
            # DIAG-001e (27.12): точний пін (size+mtime+chain_head) — той
            # самий рівень довіри, що RA-16 для v4. Повний хеш префікса на
            # цьому шляху читав сотні МБ із зайнятого під стартовим
            # навантаженням диска й сам зривав IPC-таймаути status();
            # хеш лишено підозрілому випадку «той самий розмір — інший
            # mtime» прямо нижче. Хешер відкладено до першого persist'у.
            self._agg_state = state
            self._agg_state_stat = stat_key
            self._clear_agg_failure()
            return True
        if has_prefix and covered_size == stat_key[0]:
            # Той самий розмір, але mtime не збігається: можливий перезапис
            # у межах грубої зернистості часу ФС — піниться вміст (SHA-256).
            hasher = self._verify_prefix(covered_size, prefix_sha256)
            if hasher is None:
                return False  # вміст префікса змінено — повна перебудова
            self._agg_state = state
            self._agg_state_stat = stat_key
            self._agg_hasher = hasher
            self._agg_hasher_size = stat_key[0]
            self._clear_agg_failure()
            return True
        # RA-16: сайдкар має належати саме цьому вмісту журналу (голова
        # ланцюга == хвіст файлу), а не лише цепу (size, mtime_ns).
        if payload.get("size") == stat_key[0] and payload.get("mtime_ns") == stat_key[1] \
                and payload.get("chain_head") == self._journal_tail_record_id():
            self._agg_state = state
            self._agg_state_stat = stat_key
            self._clear_agg_failure()
            return True
        # DIAG-001 (27.12, таймаути status на холодному старті): журнал
        # лише виріс від покритої межі — спершу швидкий chain catch-up за
        # хвостими (останній запис префікса == chain_head сайдкара, перший
        # запис хвоста явно посилається на нього), без читання всього
        # префікса. DIAG-001e: chain першим і для v5 — hash catch-up
        # (повне читання префікса) лишився fallback'ом, коли ланцюг на
        # межі розірвано (напр. пошкоджена перша лінія хвоста), а хеш
        # префікса доступний. Без цього перший status() після оновлення
        # робив повний скан (620 тис. рядків) і не вкладався в 8/30 с.
        chain_head = payload.get("chain_head")
        if isinstance(covered_size, int) and not isinstance(covered_size, bool) \
                and isinstance(chain_head, str) \
                and 0 <= covered_size < stat_key[0]:
            if self._agg_chain_catch_up(state, covered_size, chain_head, stat_key):
                self._clear_agg_failure()
                return True
            if has_prefix:
                fresh_state = self._agg_state_from_payload(payload)
                if fresh_state is None:
                    self._mark_agg_failed(stat_key)
                    return False
                result = self._agg_catch_up(
                    fresh_state, covered_size, prefix_sha256, stat_key)
                if result:
                    self._clear_agg_failure()
                else:
                    self._mark_agg_failed(stat_key)
                return result
            self._mark_agg_failed(stat_key)
            return False
        if has_prefix:
            result = self._agg_catch_up(state, covered_size, prefix_sha256, stat_key)
            if result:
                self._clear_agg_failure()
            else:
                self._mark_agg_failed(stat_key)
            return result
        return False

    def _verify_prefix(self, covered_size: int, prefix_sha256: str):
        """Потоковий SHA-256 журналу[0:covered_size] (без парсингу).

        Повертає хешер (готовий до продовження хвостом) або None при
        невідповідності/коротшому файлі."""
        hasher = hashlib.sha256()
        remaining = covered_size
        try:
            with self._path.open("rb") as handle:
                while remaining > 0:
                    chunk = handle.read(min(1 << 20, remaining))
                    if not chunk:
                        return None
                    hasher.update(chunk)
                    remaining -= len(chunk)
        except OSError:
            return None
        return hasher if hasher.hexdigest() == prefix_sha256 else None

    def _agg_catch_up(self, state: dict, covered_size: int, prefix_sha256: str,
                      stat_key: tuple[int, int]) -> bool:
        """Advance a prefix-verified sidecar state over the journal tail.

        Caller holds _lock. On success the state is installed and persisted
        at the current file version; on any mismatch nothing is installed."""
        hasher = self._verify_prefix(covered_size, prefix_sha256)
        if hasher is None:
            return False  # префікс змінено/журнал коротший — повна перебудова
        expected_prev = state.get("chain_head", "")
        try:
            with self._path.open("rb") as handle:
                handle.seek(covered_size)
                for raw in handle:
                    hasher.update(raw)
                    for line in raw.decode("utf-8").splitlines():
                        record, expected_prev = self._validated_record(line, expected_prev)
                        if record is None:
                            state["invalid"] += 1
                            continue
                        if record.get("kind") == "resolution":
                            if not self._agg_apply_resolution(state, record):
                                return False
                        elif self._is_prediction(record):
                            self._agg_apply_prediction(state, record)
        except (OSError, UnicodeDecodeError):
            return False
        if self._file_stat_key() != stat_key:
            return False  # зовнішній запис під час catch-up — не встановлюємо
        state["status_stat"] = [stat_key[0], stat_key[1]]
        self._agg_state = state
        self._agg_state_stat = stat_key
        self._agg_hasher = hasher
        self._agg_hasher_size = stat_key[0]
        self._persist_agg_state(force=True)
        return True

    def _prefix_tail_record_id(self, covered_size: int) -> str | None:
        """record_id останнього повного рядка журналу[0:covered_size].

        Межа префікса має бути кінцем рядка (байт перед нею — переведення
        рядка): інакше запис не міг бути зроблений цим застосунком під
        цей вміст файлу. None — межу/запис не підтверджено."""
        if covered_size == 0:
            return ""
        try:
            with self._path.open("rb") as handle:
                handle.seek(covered_size - 1)
                if handle.read(1) != b"\n":
                    return None
                buffer = b""
                position = covered_size - 1  # перед кінцевим переведенням рядка
                while position > 0:
                    step = min(position, 65536)
                    position -= step
                    handle.seek(position)
                    buffer = handle.read(step) + buffer
                    lines = buffer.split(b"\n")
                    for raw in reversed(lines[1:]):
                        if raw.strip():
                            record = json.loads(raw.decode("utf-8"))
                            rid = record.get("record_id") if isinstance(record, dict) else None
                            return rid if isinstance(rid, str) else None
                    buffer = lines[0]
                if buffer.strip():
                    record = json.loads(buffer.decode("utf-8"))
                    rid = record.get("record_id") if isinstance(record, dict) else None
                    return rid if isinstance(rid, str) else None
                return None
        except (OSError, ValueError, UnicodeDecodeError):
            return None

    @staticmethod
    def _status_stat_key(state: dict):
        """DIAG-001o: stat (размер, mtime_ns) — для швидкого шляху status()."""
        value = state.get("status_stat")
        if isinstance(value, (list, tuple)) and len(value) == 2:
            return int(value[0]), int(value[1])
        return None

    def _apply_tail_from(self, state: dict, covered_size: int, hasher=None,
                         hasher_size: int | None = None, keys: dict | None = None):
        """DIAG-001p (0.2.86): застосувати до стану валідований хвіст
        журналу [covered_size, EOF); повертає (stat, hasher_ok) або None.

        Межа доводиться хеш-ланцюгом: останній запис префікса == chain_head
        стану, перший валідний запис хвоста явно посилається на неї.
        Проходи повторюються, доки stat не стабілізується (журнал
        append-only; зазвичай один прохід). Будь-який розрив — None."""
        boundary_head = str(state.get("chain_head", ""))
        if covered_size < 0:
            return None
        if covered_size == 0:
            if boundary_head:
                return None
        elif self._prefix_tail_record_id(covered_size) != boundary_head:
            return None
        hasher_ok = hasher is not None and hasher_size == covered_size
        covered = covered_size
        first_slice = True
        for _pass in range(32):
            stat_start = self._file_stat_key()
            if stat_start[0] < covered:
                return None
            expected_prev = str(state.get("chain_head", ""))
            linked = not first_slice
            invalid_local = 0
            consumed_end = covered
            saw_partial = False
            try:
                with self._path.open("rb") as handle:
                    handle.seek(covered)
                    for raw in handle:
                        if not raw.endswith(b"\n"):
                            # DIAG-001s (0.2.90): частковий останній рядок
                            # конкурентного запису не споживаємо й не
                            # рахуємо пошкодженим — наступний прохід
                            # прочитає його цілим від consumed_end.
                            saw_partial = True
                            break
                        if hasher_ok:
                            hasher.update(raw)
                        consumed_end += len(raw)
                        for line in raw.decode("utf-8").splitlines():
                            record, expected_prev = self._validated_record(line, expected_prev)
                            if record is None:
                                invalid_local += 1
                                continue
                            if not linked:
                                if record.get("prev_fingerprint") != boundary_head:
                                    return None
                                linked = True
                            if record.get("kind") == "resolution":
                                if not self._agg_apply_resolution(state, record):
                                    return None
                            elif self._is_prediction(record):
                                self._agg_apply_prediction(state, record)
                                if keys is not None:
                                    keys.setdefault(
                                        (record.get("symbol"), record.get("interval")),
                                        set()).add(prediction_dedup_key(record))
            except (OSError, UnicodeDecodeError):
                return None
            state["invalid"] = int(state.get("invalid", 0)) + invalid_local
            covered = consumed_end
            first_slice = False
            final_stat = self._file_stat_key()
            if saw_partial and final_stat == stat_start:
                return None  # стабільний обрив без \n — чесний fallback, не ковтати рядок
            if final_stat == stat_start:
                state["status_stat"] = [final_stat[0], final_stat[1]]
                return final_stat, hasher_ok
            if final_stat[0] < covered:
                return None
        return None

    def _agg_live_tail_catch_up(self) -> bool:
        """DIAG-001p (0.2.86): живий стан не відкидається при зміні stat —
        хвіст доігрується інкрементно. Раніше кожен append поза станом
        змушував наступний ensure відкидати стан і під локом парсити
        гігантський сайдкар (статус/list/arena — тайм-аути мосту)."""
        state = self._agg_state
        if state is None:
            return False
        candidates = []
        pinned = self._status_stat_key(state)
        if pinned is not None:
            candidates.append(pinned[0])
        if self._agg_state_stat is not None:
            candidates.append(self._agg_state_stat[0])
        if not candidates:
            return False
        covered = max(candidates)
        hasher = self._agg_hasher if self._agg_hasher_size == covered else None
        result = self._apply_tail_from(
            state, covered, hasher, covered if hasher is not None else None)
        if result is None:
            return False
        final_stat, hasher_ok = result
        self._agg_state_stat = final_stat
        if hasher_ok and hasher is not None:
            self._agg_hasher_size = final_stat[0]
        return True

    def _agg_chain_catch_up(self, state: dict, covered_size: int, chain_head: str,
                            stat_key: tuple[int, int]) -> bool:
        """Advance a legacy (v4) sidecar state over the journal tail.

        Caller holds _lock. Зв'язок хвоста зі станом доводиться хеш-
        ланцюгом на межі: останній запис префікса у файлі має бути
        chain_head сайдкара, а перший запис хвоста — валідним і явно
        мати prev_fingerprint == chain_head. Будь-який розрив — False і
        чесна повна перебудова, як раніше.

        DIAG-001b: префікс навмисно НЕ хешується на цьому шляху (це був
        зайвий повний прохід сотень МБ саме в першому status()); хешер
        лишається порожнім, і сайдкар персиститься без prefix_sha256 —
        наступний запуск знову наздожене його ланцюгом за хвіст."""
        if self._prefix_tail_record_id(covered_size) != chain_head:
            return False
        expected_prev = chain_head
        linked = False
        try:
            with self._path.open("rb") as handle:
                handle.seek(covered_size)
                for raw in handle:
                    for line in raw.decode("utf-8").splitlines():
                        record, expected_prev = self._validated_record(line, expected_prev)
                        if record is None:
                            if not linked:
                                return False  # хвіст не доводить зв'язок із префіксом
                            state["invalid"] += 1
                            continue
                        if not linked:
                            if record.get("prev_fingerprint") != chain_head:
                                return False  # без явного лінку префіксу не довіряємо
                            linked = True
                        if record.get("kind") == "resolution":
                            if not self._agg_apply_resolution(state, record):
                                return False
                        elif self._is_prediction(record):
                            self._agg_apply_prediction(state, record)
        except (OSError, UnicodeDecodeError):
            return False
        if not linked or self._file_stat_key() != stat_key:
            return False  # хвіст порожній/зовнішній запис під час catch-up
        state["status_stat"] = [stat_key[0], stat_key[1]]
        self._agg_state = state
        self._agg_state_stat = stat_key
        self._agg_hasher = None
        self._agg_hasher_size = 0
        self._persist_agg_state(force=True, hash_prefix=False)
        return True

    def _ensure_prefix_hasher(self, size: int) -> str | None:
        """Hexdigest SHA-256 журналу[0:size], підтримуючи інкрементний хешер.

        Caller holds _lock. Живий хешер уже покриває саме цей розмір —
        digest без читання; інакше файл потоково хешується один раз
        (без парсингу: секунди, не десятки секунд сканування)."""
        if size < 0:
            return None
        if self._agg_hasher is not None and self._agg_hasher_size == size:
            return self._agg_hasher.hexdigest()
        hasher = hashlib.sha256()
        remaining = size
        try:
            with self._path.open("rb") as handle:
                while remaining > 0:
                    chunk = handle.read(min(1 << 20, remaining))
                    if not chunk:
                        return None
                    hasher.update(chunk)
                    remaining -= len(chunk)
        except OSError:
            return None
        self._agg_hasher = hasher
        self._agg_hasher_size = size
        return hasher.hexdigest()

    def _persist_agg_state(self, force: bool = False, hash_prefix: bool = True) -> None:
        """Best-effort sidecar write. Caller holds _lock.

        Троттлінг 30 с (DIAG-001g, було 2 с): повна серіалізація стану
        (per_symbol scored_bars — на журналі користувача ~мільйон
        рядків) коштує секунди під _lock; кожні 2 с під час масового
        прогону лок був зайнятий саме серіалізацією, і status() чекав
        за ним до таймауту. Пропуск запису лише означає, що після
        аварійного завершення сайдкар покриватиме старіший префікс —
        _ensure_agg_state наздожене хвіст інкрементно (DIAG-001)."""
        if self._agg_state is None:
            return
        now = time.monotonic()
        if not force and now - self._agg_last_persist < 30.0:
            return
        self._agg_last_persist = now
        stat_key = self._file_stat_key()
        # DIAG-001g: prefix_sha256 — з живого інкрементного хешера;
        # відсутній хешер добудовується потоково ЛИШЕ до порогу
        # _PREFIX_HASH_MAX_BYTES. Раніше перший persist після рестарту
        # хешував увесь журнал під локом (2,6 ГБ користувача — секунди
        # саме на шляху перших append/status). Сайдкар без хешу
        # однаково проходить точний пін (size+mtime+chain_head,
        # гілка RA-16) і chain catch-up; hash catch-up лишається
        # доступним, коли хешер живий (після скану/верифікації в сесії).
        if hash_prefix and self._agg_hasher is not None \
                and self._agg_hasher_size == stat_key[0]:
            prefix_sha256 = self._agg_hasher.hexdigest()
        elif hash_prefix and 0 <= stat_key[0] <= _PREFIX_HASH_MAX_BYTES:
            # Малий журнал: добудувати хешер одним потоковим проходом
            # (інваріант DIAG-001 «кожен v5-сайдкар несе хеш префікса»
            # зберігається, де вартість обмежена).
            prefix_sha256 = self._ensure_prefix_hasher(stat_key[0])
        else:
            prefix_sha256 = None
        payload = self._agg_state_to_payload(self._agg_state, stat_key, prefix_sha256)
        # RA-16: хеш від вмісту сайдкара; будь-яка правка полів без
        # перерахунку хеша відхиляється при читанні (перебудова з журналу).
        payload["sidecar_sha256"] = _fingerprint(payload)
        tmp_path = self._path.with_suffix(".agg.json.tmp")
        try:
            tmp_path.write_text(
                json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
                encoding="utf-8")
            os.replace(tmp_path, self._agg_path)
        except OSError:
            pass
        else:
            # DIAG-001o (0.2.85): крихітний кеш статус-лічильників для того
            # самого stat — наступний холодний старт відповість status() за
            # мілісекунди, без парсингу великого сайдкара. Best-effort.
            state = self._agg_state
            pinned = self._status_stat_key(state)
            current = self._agg_state_stat
            if pinned is not None and current is not None:
                counts_stat = current if current[0] >= pinned[0] else pinned
            else:
                counts_stat = pinned or current or stat_key
            self._write_counts_cache(counts_stat, int(state["status_count"]),
                                     int(state["status_pending"]), int(state["invalid"]),
                                     str(state.get("chain_head", "")))

    def _agg_build_from_list(self, records: list[dict], invalid: int) -> dict | None:
        """Build incremental state from an ordered record list; None if a
        resolution references an unknown prediction (inconsistent)."""
        state = self._agg_empty_state(invalid)
        for record in records:
            if record.get("kind") == "resolution":
                if not self._agg_apply_resolution(state, record):
                    return None
            elif self._is_prediction(record):
                self._agg_apply_prediction(state, record)
        return state

    def _ensure_keys_snapshot(self) -> int:
        """DIAG-001p (0.2.86): холодна побудова кешу ключів дедупу +
        лічильника пошкоджених рядків БЕЗ утримання _lock.

        Раніше перший append після рестарту сканував увесь журнал
        (валідація fingerprint кожного запису) під _lock — status/list/
        arena чекали хвилини за локом і зривали тайм-аути мосту. Тепер
        прохід іде під окремим single-flight замком; _lock береться лише
        на встановлення кешу за незмінного stat. Повертає лічильник
        пошкоджених рядків снапшоту (авторитетний — під _lock у append)."""
        if self._cache_valid and self._cache_stat == self._file_stat_key():
            return self._cache_invalid
        with self._keys_build_lock:
            if self._cache_valid and self._cache_stat == self._file_stat_key():
                return self._cache_invalid
            stat_key = self._file_stat_key()
            if stat_key == (-1, -1):
                with self._lock:
                    self._keys_cache = {}
                    self._records_cache = []
                    self._cache_stat = stat_key
                    self._cache_invalid = 0
                    self._cache_valid = True
                return 0
            _records, keys, invalid, _hasher = self._scan_journal(collect_records=False)
            with self._lock:
                if self._file_stat_key() == stat_key:
                    self._keys_cache = keys
                    self._records_cache = None
                    self._cache_stat = stat_key
                    self._cache_invalid = invalid
                    self._cache_valid = True
            return invalid

    def _sidecar_head_pin(self):
        """DIAG-001p (0.2.86): (size, mtime_ns) сайдкара з перших байтів
        файлу без повного парсингу (payload пишеться з цими полями на
        початку JSON). None — не прочитано/не знайдено."""
        try:
            with self._agg_path.open("rb") as handle:
                head = handle.read(8192)
        except OSError:
            return None
        def _digits_after(marker: bytes):
            idx = head.find(marker)
            if idx < 0:
                return None
            idx += len(marker)
            end = idx
            while end < len(head) and 48 <= head[end] <= 57:
                end += 1
            return int(head[idx:end]) if end > idx else None
        size = _digits_after(b'"size":')
        mtime_ns = _digits_after(b'"mtime_ns":')
        if size is None or mtime_ns is None:
            return None
        return size, mtime_ns

    def _agg_seed_state(self) -> None:
        """Populate _agg_state before an append (lock held), cheaply:
        sidecar matching the pre-append stat, else the records cache if it
        is valid for exactly that stat. Otherwise leave None — the
        post-write hook / lazy rebuild will handle it."""
        if self._agg_state is not None:
            return
        # DIAG-001b: незмінний сайдкар уже падав на catch-up — не читаємо
        # і не хешуємо його на кожен append (це був лок-хог на live-циклах).
        if self._agg_failed_sidecar_stat is not None \
                and self._agg_failed_sidecar_stat == self._sidecar_file_stat():
            return
        stat_key = self._file_stat_key()
        # DIAG-001p (0.2.86): пін із заголовка сайдкара — якщо він не про
        # поточний файл, повний parse гігантського JSON на append-шляху
        # марний (ensure нижче наздожене хвіст за потреби); гілка
        # records-кешу лишається доступною.
        payload = None
        head_pin = self._sidecar_head_pin()
        if head_pin is None or head_pin == stat_key:
            try:
                payload = json.loads(self._agg_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                payload = None
        if payload is not None and payload.get("size") == stat_key[0] \
                and payload.get("mtime_ns") == stat_key[1] \
                and payload.get("chain_head") == self._journal_tail_record_id():
            self._agg_state = self._agg_state_from_payload(payload)
            if self._agg_state is not None:
                self._agg_state_stat = stat_key
                self._clear_agg_failure()
                return
        if (self._cache_valid and self._records_cache is not None
                and self._cache_stat == stat_key):
            state = self._agg_build_from_list(self._records_cache, self._cache_invalid)
            if state is not None:
                state["status_stat"] = [stat_key[0], stat_key[1]]
                self._agg_state = state
                self._agg_state_stat = stat_key
                self._clear_agg_failure()
            else:
                self._mark_agg_failed(stat_key)

    def _install_agg_state(self, state: dict, hasher=None) -> None:
        """Caller holds _lock: state стає живим агрегатом, сайдкар — force.

        DIAG-001: раніше кожен stats-метод сканував журнал ДВІЧІ (результат
        + перебудова стану). Тепер один скан: стан будується з тих самих
        записів і результат читається зі стану."""
        self._agg_state = state
        self._agg_state_stat = self._file_stat_key()
        self._clear_agg_failure()
        if hasher is not None and self._agg_state_stat[0] >= 0:
            self._agg_hasher = hasher
            self._agg_hasher_size = self._agg_state_stat[0]
            if self._agg_hasher_size == self._agg_state_stat[0]:
                state["status_stat"] = [self._agg_state_stat[0], self._agg_state_stat[1]]
        else:
            self._agg_hasher = None
            self._agg_hasher_size = 0
        self._persist_agg_state(force=True)

    def _agg_ready_state(self):
        """(state, records, invalid) для stats-методів. Caller holds _lock.

        Щонайбільше один скан журналу: свіжі агрегати — без скану;
        відсутні/застарілі — один стрімінговий скан будує стан (і кеш
        ключів), результат береться зі стану. state is None лише для
        несумісного журналу (resolution без prediction): тоді робиться
        один додатковий збиральний скан для чесного fallback'у."""
        if self._ensure_agg_state():
            return self._agg_state, None, None
        scan_stat = self._file_stat_key()
        # DIAG-001b: валідний кеш записів для того самого stat — без скану
        # (раніше _agg_ready_state сканував журнал на кожен виклик, навіть
        # коли _read_records міг віддати кеш).
        if self._cache_valid and self._records_cache is not None \
                and self._cache_stat == scan_stat:
            records = list(self._records_cache)
            invalid = self._cache_invalid
            state = self._agg_build_from_list(records, invalid)
            if state is None:
                self._mark_agg_failed(scan_stat)
                return None, records, invalid
            state["status_stat"] = [scan_stat[0], scan_stat[1]]
            self._install_agg_state(state)
            return state, None, None
        # DIAG-001f: стрімінговий build без списку всіх записів у RAM
        # (раніше кожен холодний скан тримав 620 тис. dict'ів — гігабайти
        # піку та GC-чурн під GIL на старті). Збиральний скан — лише для
        # рідкісного несумісного fallback'у нижче.
        keys, invalid, hasher, state = self._scan_and_build()
        stable = self._file_stat_key() == scan_stat
        # DIAG-001p (0.2.86): файл виріс під час скану — доіграти хвіст до
        # стану скану й встановити ТОЧНИЙ стан (раніше встановлювався
        # неповний, наступний ensure відкидав його й перепарсивав сайдкар).
        if state is not None and not stable:
            pinned = self._status_stat_key(state)
            if pinned is not None:
                applied = self._apply_tail_from(state, pinned[0], hasher, pinned[0], keys)
                if applied is not None:
                    scan_stat = applied[0]
                    stable = True
        if stable:
            self._keys_cache = keys
            self._cache_stat = scan_stat
            self._cache_invalid = invalid
            self._cache_valid = True
            self._records_cache = None  # записів не тримали
        if state is None:
            # DIAG-001b: запам'ятовуємо несумісний stat — повторні виклики
            # віддадуть кешований fallback без нового скану/хешу.
            self._mark_agg_failed(scan_stat)
            records, keys2, invalid2, _hasher2 = self._scan_journal(collect_records=True)
            if stable and self._file_stat_key() == scan_stat:
                self._keys_cache = keys2
                self._records_cache = records if len(records) <= _RECORDS_CACHE_MAX else None
            return None, records, invalid2
        self._install_agg_state(state, hasher if stable else None)
        return state, None, None

    def _scan_and_build(self, byte_limit: int | None = None):
        """Один стрімінговий прохід журналу: ключі дедупу + invalid +
        хешер + інкрементний agg-стан — без утримання списку записів.

        Повертає (keys, invalid, hasher, state|None); state None лише для
        несумісного журналу (resolution без prediction). Поведінка
        валідації тотожна _scan_journal/_validated_record."""
        hasher = hashlib.sha256()
        keys: dict = {}
        invalid = 0
        expected_prev = ""
        stat_at_start = self._file_stat_key()
        state = self._agg_empty_state(0)
        try:
            handle = self._path.open("rb")
        except FileNotFoundError:
            return keys, invalid, hasher, state
        with handle:
            consumed = 0
            for raw in handle:
                # DIAG-001l: фонова перебудова сканує лише зафіксований
                # префікс [0, byte_limit); хвіст доігрується окремо.
                if byte_limit is not None and consumed + len(raw) > byte_limit:
                    break
                hasher.update(raw)
                consumed += len(raw)
                for line in raw.decode("utf-8").splitlines():
                    record, expected_prev = self._validated_record(line, expected_prev)
                    if record is None:
                        invalid += 1
                        continue
                    if record.get("kind") != "resolution":
                        keys.setdefault(
                            (record.get("symbol"), record.get("interval")), set()).add(
                            prediction_dedup_key(record))
                    if state is not None:
                        if record.get("kind") == "resolution":
                            if not self._agg_apply_resolution(state, record):
                                state = None  # далі лише ключі/лічильники
                        elif self._is_prediction(record):
                            self._agg_apply_prediction(state, record)
        if state is not None:
            state["invalid"] = invalid
            # DIAG-001o: лічильники точні рівно для прочитаних байтів;
            # повний стабільний скан (consumed == size) піниться на stat.
            state["status_stat"] = [consumed, stat_at_start[1]]
        return keys, invalid, hasher, state

    @staticmethod
    def _validated_record(line: str, expected_prev: str) -> tuple[dict | None, str]:
        """Один рядок журналу → (record, наступна голова ланцюга).

        (None, prev) для пошкодженого рядка; пошкоджені рядки ланцюг НЕ
        просувають. Валідація тотожна історичному повному читанню:
        форма, SHA-256 fingerprint (record_id), prev_fingerprint-ланцюг."""
        if not line.strip():
            return None, expected_prev
        try:
            record = json.loads(line)
        except ValueError:
            return None, expected_prev
        if not isinstance(record, dict) or not _shape_valid(record):
            return None, expected_prev
        record_id = record.get("record_id")
        if not isinstance(record_id, str) or not record_id:
            return None, expected_prev
        body = {key: value for key, value in record.items() if key != "record_id"}
        try:
            if _fingerprint(body) != record_id:
                return None, expected_prev
        except (TypeError, ValueError):
            return None, expected_prev
        chain_prev = record.get("prev_fingerprint")
        if chain_prev is not None and chain_prev != expected_prev:
            return None, expected_prev
        return record, record_id

    def _scan_journal(self, *, collect_records: bool):
        """Один стрімінговий прохід журналу (рядок за рядком у бінарному
        режимі — без копій усього файлу в RAM: раніше read_text +
        splitlines тримали 2–3 розміри файлу плюс список записів).

        Повертає (records|None, keys, invalid, hasher); hasher покриває
        рівно спожиті байти. Декодування суворе (як read_text раніше):
        UnicodeDecodeError пробросається викликачу."""
        hasher = hashlib.sha256()
        records: list[dict] | None = [] if collect_records else None
        keys: dict = {}
        invalid = 0
        expected_prev = ""
        try:
            handle = self._path.open("rb")
        except FileNotFoundError:
            return records, keys, invalid, hasher
        with handle:
            for raw in handle:
                hasher.update(raw)
                # splitlines на шматку з тим самим результатом, що й на
                # всьому тексті (межі рядків усередині JSON-рядків пише
                # сам застосунок екрануванням _canonical).
                for line in raw.decode("utf-8").splitlines():
                    record, expected_prev = self._validated_record(line, expected_prev)
                    if record is None:
                        invalid += 1
                        continue
                    if records is not None:
                        records.append(record)
                    if record.get("kind") != "resolution":
                        keys.setdefault(
                            (record.get("symbol"), record.get("interval")), set()).add(
                            prediction_dedup_key(record))
        return records, keys, invalid, hasher

    def _refresh_keys_cache(self) -> int:
        """Ключі дедупу + лічильник пошкоджених рядків одним стрімінговим
        проходом без утримання списку записів. Caller holds _lock."""
        stat_key = self._file_stat_key()
        if stat_key == (-1, -1):
            self._keys_cache = {}
            self._records_cache = []
            self._cache_stat = stat_key
            self._cache_invalid = 0
            self._cache_valid = True
            return 0
        _records, keys, invalid, _hasher = self._scan_journal(collect_records=False)
        if self._file_stat_key() == stat_key:
            self._keys_cache = keys
            self._records_cache = None  # записів не тримали — кеш записів недійсний
            self._cache_stat = stat_key
            self._cache_invalid = invalid
            self._cache_valid = True
        return invalid

    def _read_records(self) -> tuple[list[dict], int]:
        """Valid records in order + count of damaged lines (streaming read)."""
        stat_key = self._file_stat_key()
        if self._cache_valid and self._records_cache is not None \
                and self._cache_stat == stat_key:
            return list(self._records_cache), self._cache_invalid
        if stat_key == (-1, -1):
            self._cache_stat = stat_key
            self._cache_invalid = 0
            self._cache_valid = True
            self._keys_cache = {}
            self._records_cache = []
            return [], 0
        records, keys_cache, invalid, _hasher = self._scan_journal(collect_records=True)
        assert records is not None
        if self._file_stat_key() == stat_key:
            self._cache_stat = stat_key
            self._cache_invalid = invalid
            self._cache_valid = True
            self._keys_cache = keys_cache
            self._records_cache = records if len(records) <= _RECORDS_CACHE_MAX else None
        return list(records), invalid

    def _invalid_count(self) -> int:
        """Damaged-line count, from cache when the file is unchanged.

        DIAG-001: холодний шлях — стрімінговий прохід лише ключів/лічильника
        (без утримання списку всіх записів у RAM)."""
        if self._cache_valid and self._cache_stat == self._file_stat_key():
            return self._cache_invalid
        return self._refresh_keys_cache()

    def _append_bodies(self, bodies: list[dict]) -> int:
        """Fingerprint and append already-validated bodies. Caller holds the lock."""
        self._agg_seed_state()
        if self._agg_state is None:
            # DIAG-001: холодний екземпляр — інкрементний catch-up із
            # сайдкара ДО запису (покриває префікс включно з хвостом після
            # останнього персисту), щоб пакет застосувався до актуального
            # стану, а перший append після рестарту не сканував журнал.
            self._ensure_agg_state()
        # RA-11 (0.2.51): дедуплікація під локом у момент append.
        # Викликачі в main спершу читають prediction_keys, потім окремим
        # to_thread дописують — між цим вікном ручний live і фоновий цикл
        # могли обидва записати ту саму свічку. Фільтруємо за тим самим
        # dedup-ключем (час свічки, RA-10) проти кешу ключів і всередині
        # самого батчу; резолюції dedup-ключа не мають (їхній дедуп —
        # resolved_ids у resolve_pending).
        if self._keys_cache is None or not self._cache_valid \
                or self._cache_stat != self._file_stat_key():
            # DIAG-001: для дедупу потрібні лише ключі — стрімінговий
            # прохід без списку записів (повне читання не тримає RAM).
            self._refresh_keys_cache()
        seen_in_batch: set[tuple] = set()
        unique_bodies: list[dict] = []
        for body in bodies:
            if body.get("kind") == "resolution":
                unique_bodies.append(body)
                continue
            series = (body.get("symbol"), body.get("interval"))
            key = prediction_dedup_key(body)
            known = (self._keys_cache or {}).get(series, set())
            if key in known or (series, key) in seen_in_batch:
                continue
            seen_in_batch.add((series, key))
            unique_bodies.append(body)
        bodies = unique_bodies
        if not bodies:
            return 0
        recorded_at = datetime.now(timezone.utc).isoformat()
        # RA-16: хеш-ланцюг — перше тіло батчу вказує на хвіст журналу
        # (дешеве читання хвоста), далі — на попередній запис батчу.
        prev_fingerprint = self._journal_tail_record_id() or ""
        lines = []
        stored_records: list[dict] = []
        for body in bodies:
            body["recorded_at"] = recorded_at
            body["prev_fingerprint"] = prev_fingerprint
            stored = {**body, "record_id": _fingerprint(body)}
            prev_fingerprint = stored["record_id"]
            stored_records.append(stored)
            lines.append(_canonical(stored))
        was_valid = self._cache_valid
        size_before = self._file_stat_key()[0]
        # DIAG-001: бінарний запис — точні байти відомі заздалегідь
        # (текстовий режим на Windows дописував \r\n і ламав і префіксний
        # хеш сайдкара, і арифметику cold-path). Читачі журналу до обох
        # закінчень рядків нечутливі (splitlines).
        payload_bytes = ("\n".join(lines) + "\n").encode("utf-8")
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._path.open("ab") as handle:
            handle.write(payload_bytes)
            handle.flush()
            os.fsync(handle.fileno())
        if self._agg_hasher is not None and self._agg_hasher_size == size_before:
            self._agg_hasher.update(payload_bytes)
            self._agg_hasher_size += len(payload_bytes)
        if was_valid:
            # Інкрементно оновлюємо кеші: наступні append/keys не перечитують
            # весь журнал (ключеве для масового прогону на сотні монет).
            if self._keys_cache is not None:
                for stored in stored_records:
                    if stored.get("kind") == "resolution":
                        continue
                    self._keys_cache.setdefault(
                        (stored.get("symbol"), stored.get("interval")), set()).add(
                        prediction_dedup_key(stored))
            if self._records_cache is not None:
                if len(self._records_cache) + len(stored_records) <= _RECORDS_CACHE_MAX:
                    self._records_cache.extend(stored_records)
                else:
                    self._records_cache = None  # стеля: далі без утримання в RAM
            self._cache_stat = self._file_stat_key()
            self._cache_invalid = 0
            self._cache_valid = True
        else:
            self._cache_valid = False
        # 0.2.40: інкрементно оновлюємо персистентні агрегати тим самим
        # пакетом записів (під тим самим локом) і зберігаємо сайдкар —
        # після рестарту статистика не перераховує журнал.
        # DIAG-001: холодний екземпляр уже наздогнав префікс вище
        # (_ensure_agg_state до запису); тут лише застосовуємо пакет.
        if self._agg_state is not None:
            ok = True
            for stored in stored_records:
                if stored.get("kind") == "resolution":
                    ok = self._agg_apply_resolution(self._agg_state, stored) and ok
                else:
                    self._agg_apply_prediction(self._agg_state, stored)
            if ok:
                self._agg_state_stat = self._file_stat_key()
                # DIAG-001p (0.2.86): статусні лічильники щойно застосовано
                # рівно до цього stat — пін рухається разом із ним (раніше
                # лишався старим, і counts-кеш писався чужим ключем).
                self._agg_state["status_stat"] = [self._agg_state_stat[0], self._agg_state_stat[1]]
                self._persist_agg_state()
            else:
                self._agg_state = None
                self._agg_state_stat = None
                self._agg_hasher = None
                self._agg_hasher_size = 0
                # DIAG-001b: пакет не застосувався до агрегату — цей вміст
                # несумісний; наступні append/status не ганятимуть catch-up.
                self._mark_agg_failed(self._file_stat_key())
        return len(lines)

    def append_many(self, records: list[dict]) -> int:
        """Append a batch of prediction records; returns how many were stored.

        Refuses (PredictionLogError) when any record is malformed or the
        existing log already contains damaged lines. An empty batch is a
        no-op returning 0 (and does not create the file).
        """
        if not isinstance(records, list):
            raise PredictionLogError("Прогнози по свічках мають бути списком.")
        if not records:
            return 0
        for index, record in enumerate(records):
            if not isinstance(record, dict) or record.get("kind") == "resolution" \
                    or not _prediction_shape_valid(record):
                raise PredictionLogError(
                    f"Прогноз по свічках №{index + 1} неповний або некоректний — запис зупинено.")
        try:
            bodies = [json.loads(_canonical(record)) for record in records]
        except (TypeError, ValueError) as exc:
            raise PredictionLogError(
                f"Прогноз по свічках не серіалізується в JSON: {exc}") from exc
        # DIAG-001p (0.2.86): холодна побудова ключів/лічильника — ДО _lock
        # і без нього (перший append після рестарту раніше сканував увесь
        # журнал під головним локом); під локом — лише звірка кешу, при
        # гонці зі снапшотом — чесний синхронний fallback.
        self._ensure_keys_snapshot()
        with self._lock:
            if self._cache_valid and self._cache_stat == self._file_stat_key():
                invalid = self._cache_invalid
            else:
                invalid = self._invalid_count()
            if invalid:
                raise PredictionLogError(
                    f"Журнал прогнозів по свічках містить пошкоджені рядки ({invalid}) — "
                    "дописування зупинено, щоб не подовжувати биту історію. "
                    "Надішліть цей текст розробнику.")
            return self._append_bodies(bodies)

    @staticmethod
    def _is_prediction(record: dict) -> bool:
        return record.get("kind") != "resolution"

    @staticmethod
    def _resolved_ids(records: list[dict]) -> set[str]:
        """Record ids of predictions already closed (inline or by resolution)."""
        resolved: set[str] = set()
        for record in records:
            if record.get("kind") == "resolution":
                resolved.add(record["prediction_record_id"])
            elif record.get("actual_direction") is not None:
                resolved.add(record["record_id"])
        return resolved

    def prediction_keys(self, symbol: str, interval: str) -> set[tuple]:
        """Existing (bar identity, horizon_bars, strategy) keys for one series.

        Bar identity is ``bar_open_time_ms`` (RA-10, 0.2.50) so gap-fill
        backfills cannot shift dedup onto other candles; legacy records
        without an open time key by ``("idx", bar_index)``.
        """
        with self._lock:
            if (self._keys_cache is None or not self._cache_valid
                    or self._cache_stat != self._file_stat_key()):
                # DIAG-001: стрімінговий прохід лише ключів (без списку записів)
                self._refresh_keys_cache()
            assert self._keys_cache is not None
            return set(self._keys_cache.get((symbol, interval), set()))

    def _resolve_pending_via_agg(self, symbol: str, interval: str, outcomes: dict,
                                  app_version=None) -> int | None:
        """Resolution bodies from the incremental pending_index (DIAG-001).

        Caller holds _lock. Returns None → caller falls back to the records
        path (identical matching/body rules): no usable aggregate state,
        damaged lines present (records path raises honestly), or a legacy
        pending entry without the raw prediction fields (v4 sidecar)."""
        if not self._ensure_agg_state():
            return None
        state = self._agg_state
        if state["invalid"]:
            return None
        required = ("interval", "horizon_bars", "model_version", "bar_index",
                    "bar_open_time_ms", "predicted_direction", "record_strategy")
        bodies = []
        for pid, ess in state["pending_index"].items():
            if ess.get("symbol") != symbol:
                if "symbol" not in ess:
                    return None  # належність до серії невідома — records path
                continue
            if any(field not in ess for field in required):
                return None  # legacy ess: records path has the full record
            if ess.get("interval") != interval:
                continue
            # RA-10: матчинг за часом свічки; legacy без часу — bar_index
            # (той самий підхід, що й у records-шляху нижче).
            open_time = ess.get("bar_open_time_ms")
            if _is_int(open_time):
                outcome = outcomes.get(open_time)
            else:
                outcome = outcomes.get(ess.get("bar_index"))
            if outcome not in ("UP", "DOWN", "FLAT"):
                continue
            bodies.append({
                "prediction_version": PREDICTION_LOG_VERSION,
                "kind": "resolution",
                "symbol": symbol,
                "interval": interval,
                "horizon_bars": ess.get("horizon_bars"),
                "strategy": ess.get("record_strategy"),
                "model_version": ess.get("model_version"),
                "bar_index": ess.get("bar_index"),
                "bar_open_time_ms": ess.get("bar_open_time_ms"),
                "prediction_record_id": pid,
                "actual_direction": outcome,
                "correct": None if outcome == "FLAT"
                else ess.get("predicted_direction") == outcome,
                "app_version": app_version,
            })
        if not bodies:
            return 0
        return self._append_bodies(bodies)

    def resolve_pending(self, *, symbol: str, interval: str, outcomes: dict,
                        app_version=None) -> int:
        """Append resolution records for pending predictions whose outcome is now known.

        ``outcomes`` maps bar_open_time_ms → "UP"/"DOWN"/"FLAT" (legacy
        records without an open time match by bar_index). Returns how many
        predictions were resolved by this call. Original prediction records
        are never touched.
        """
        if not isinstance(outcomes, dict):
            raise PredictionLogError("Результати свічок для закриття прогнозів мають бути словником.")
        with self._lock:
            # DIAG-001: живий agg-стан уже знає всі pending — жодного скану
            # журналу на кожен live-цикл (раніше: повне читання під локом).
            resolved_via_agg = self._resolve_pending_via_agg(
                symbol, interval, outcomes, app_version)
            if resolved_via_agg is not None:
                return resolved_via_agg
            records, invalid = self._read_records()
            if invalid:
                raise PredictionLogError(
                    f"Журнал прогнозів по свічках містить пошкоджені рядки ({invalid}) — "
                    "дописування зупинено, щоб не подовжувати биту історію. "
                    "Надішліть цей текст розробнику.")
            resolved_ids = self._resolved_ids(records)
            bodies = []
            for record in records:
                if not self._is_prediction(record):
                    continue
                if record.get("symbol") != symbol or record.get("interval") != interval:
                    continue
                if record["record_id"] in resolved_ids:
                    continue
                # RA-10 (0.2.50): матчинг за часом свічки — позиційний
                # bar_index зсувається gap-fill'ом історії, а час відкриття
                # лишається при своїй свічці. Legacy без часу — bar_index.
                open_time = record.get("bar_open_time_ms")
                if _is_int(open_time):
                    outcome = outcomes.get(open_time)
                else:
                    outcome = outcomes.get(record["bar_index"])
                if outcome not in ("UP", "DOWN", "FLAT"):
                    continue
                bodies.append({
                    "prediction_version": PREDICTION_LOG_VERSION,
                    "kind": "resolution",
                    "symbol": symbol,
                    "interval": interval,
                    "horizon_bars": record.get("horizon_bars"),
                    "strategy": record.get("strategy"),
                    "model_version": record.get("model_version"),
                    "bar_index": record["bar_index"],
                    "bar_open_time_ms": record.get("bar_open_time_ms"),
                    "prediction_record_id": record["record_id"],
                    "actual_direction": outcome,
                    "correct": None if outcome == "FLAT"
                    else record.get("predicted_direction") == outcome,
                    "app_version": app_version,
                })
            if not bodies:
                return 0
            return self._append_bodies(bodies)

    def watched_series(self) -> list[tuple[str, str, int]]:
        """Distinct (symbol, interval, horizon) series ever predicted on.

        The background live loop (0.1.88) watches exactly these series —
        the user opts a series in by running a live prediction for it
        once; nothing is watched for a fresh install.

        DIAG-001: береться з інкрементного агрегату (series у сайдкарі v5) —
        без скану журналу під локом на кожен refresh live-циклу. Повний
        скан лише коли стану немає або він без series (v4), і тоді він
        заодно встановлює повний стан одним проходом.
        """
        with self._lock:
            if self._ensure_agg_state() and self._agg_state.get("series") is not None:
                return sorted(self._agg_state["series"])
            records, invalid = self._read_records()
            state = self._agg_build_from_list(records, invalid)
            if state is not None:
                self._install_agg_state(state)
                return sorted(state["series"])
        seen: set[tuple[str, str, int]] = set()
        for record in records:
            if not self._is_prediction(record):
                continue
            symbol, interval = record.get("symbol"), record.get("interval")
            if not isinstance(symbol, str) or not isinstance(interval, str):
                continue
            horizon = record.get("horizon_bars")
            seen.add((symbol, interval, horizon if _is_int(horizon) else 5))
        return sorted(seen)

    def per_symbol_stats(self) -> dict[str, dict]:
        # 0.2.40: інкрементні лічильники (пам'ять + дисковий сайдкар) замість
        # перерахунку журналу; за розбіжності — чесний повний перерахунок
        # (DIAG-001: один скан на результат і на стан, а не два).
        with self._lock:
            cached = self._fallback_result("per_symbol")
            if cached is not None:
                return cached
            state, records, _invalid = self._agg_ready_state()
            if state is not None:
                if not self._prediction_fields_ready(state):
                    # DIAG-001m (0.2.83): legacy-стан віддає чесне None, але
                    # перебудову LONG/SHORT/FLAT/впевненість запускаємо саме
                    # звідси — сторінка «Статистика монет» могла відкритися
                    # до joint/recent і лишитися з прочерками назавжди.
                    self._spawn_agg_rebuild()
                return self._finalize_per_symbol()
        result = self._per_symbol_stats_from_records(records)
        with self._lock:
            self._store_fallback_result("per_symbol", result)
        return result

    def _per_symbol_stats_from_records(self, records: list[dict]) -> dict[str, dict]:
        """Per-symbol prediction accounting for the coin statistics page (0.1.93).

        ``resolved`` counts every closed prediction; ``scored`` only those
        with a real UP/DOWN outcome — a FLAT resolution is closed but is
        neither a hit nor a miss, so it stays out of accuracy and Brier.
        Brier is the mean squared error of ``predicted_probability_up``
        against the realised UP=1/DOWN=0 outcome over scored predictions.
        """
        resolutions: dict[str, dict] = {}
        for record in records:
            if record.get("kind") == "resolution":
                resolutions[record["prediction_record_id"]] = record
        stats: dict[str, dict] = {}
        for record in records:
            if not self._is_prediction(record):
                continue
            symbol = record.get("symbol")
            if not isinstance(symbol, str) or not symbol:
                continue
            entry = stats.setdefault(symbol, {
                "predictions": 0, "resolved": 0, "scored": 0,
                "correct": 0, "pending": 0, "brier_sum": 0.0, "log_loss_sum": 0.0,
                "prob_scored": 0, "return_scored": 0, "return_abs_error_sum": 0.0,
                "scored_bars": set(),
                "confidence_sum": 0.0, "pred_up": 0, "pred_down": 0, "flat_actual": 0,
                "return_signed_sum": 0.0, "return_win_sum": 0.0, "return_loss_sum": 0.0,
            })
            entry["predictions"] += 1
            predicted_direction = record.get("predicted_direction")
            if predicted_direction == "UP":
                entry["pred_up"] += 1
            elif predicted_direction == "DOWN":
                entry["pred_down"] += 1
            resolution = resolutions.get(record["record_id"])
            source = resolution if resolution is not None else record
            actual = source.get("actual_direction")
            if actual is None:
                entry["pending"] += 1
                continue
            entry["resolved"] += 1
            if actual not in ("UP", "DOWN"):
                entry["flat_actual"] += 1
                continue  # FLAT: закрито, але не оцінено
            entry["scored"] += 1
            entry["scored_bars"].add(self._bar_key(record))
            if source.get("correct") is True:
                entry["correct"] += 1
            # AI4 записів без імовірності: у Brier/log-loss вони не входять
            # (знаменник — лише ймовірнісні прогнози), помилка відстані — окремо.
            raw_probability = record.get("predicted_probability_up")
            if isinstance(raw_probability, (int, float)) and not isinstance(raw_probability, bool):
                probability = float(raw_probability)
                entry["prob_scored"] += 1
                entry["brier_sum"] += (probability - (1.0 if actual == "UP" else 0.0)) ** 2
                entry["confidence_sum"] += max(probability, 1.0 - probability)
                # COINSTATS-001 (0.2.13): per-coin log-loss, same clipping as totals.
                clipped = min(max(probability, 1e-15), 1.0 - 1e-15)
                entry["log_loss_sum"] += -(
                    math.log(clipped) if actual == "UP" else math.log(1.0 - clipped))
            raw_predicted_return = record.get("predicted_return_pct")
            raw_actual_return = record.get("actual_return_pct")
            if (isinstance(raw_predicted_return, (int, float)) and not isinstance(raw_predicted_return, bool)
                    and isinstance(raw_actual_return, (int, float)) and not isinstance(raw_actual_return, bool)):
                entry["return_scored"] += 1
                entry["return_abs_error_sum"] += abs(float(raw_predicted_return) - float(raw_actual_return))
                if predicted_direction in ("UP", "DOWN"):
                    signed_return = float(raw_actual_return) if predicted_direction == "UP" else -float(raw_actual_return)
                    entry["return_signed_sum"] += signed_return
                    if signed_return > 0:
                        entry["return_win_sum"] += signed_return
                    elif signed_return < 0:
                        entry["return_loss_sum"] += -signed_return
        for entry in stats.values():
            scored = entry["scored"]
            entry.update(self._agg_entry_extras(entry, True))
            entry["wrong"] = scored - entry["correct"]
            entry["confidence_level"] = confidence_level(scored)
            entry["accuracy_pct"] = round(100.0 * entry["correct"] / scored, 2) if scored else None
            prob_scored = entry.pop("prob_scored")
            entry["brier"] = round(entry.pop("brier_sum") / prob_scored, 4) if prob_scored else None
            entry["log_loss"] = round(entry.pop("log_loss_sum") / prob_scored, 4) if prob_scored else None
            entry["mae_return_pct"] = (
                round(entry.pop("return_abs_error_sum") / entry["return_scored"], 4)
                if entry["return_scored"] else None)
            # STAT-003 (0.1.108): точність без довірчого інтервалу — неповна цифра.
            # RA-03 (0.2.49): pooled по стратегіях — ДІ ціниться за
            # унікальними свічками (effective_bars), не за записами.
            bars = entry.pop("scored_bars")
            entry["effective_bars"] = len(bars)
            entry["accuracy_ci95"] = (
                effective_ci95_pct(entry["correct"], scored, len(bars))
                if bars else wilson_ci95_pct(entry["correct"], scored))
        return stats

    def per_model_stats(self) -> dict[str, dict]:
        # DIAG-001: один скан на результат і на стан (було два).
        with self._lock:
            cached = self._fallback_result("per_model")
            if cached is not None:
                return cached
            state, records, _invalid = self._agg_ready_state()
            if state is not None:
                if not self._prediction_fields_ready(state):
                    self._spawn_agg_rebuild()
                return self._finalize_per_model()
        result = self._per_model_stats_from_records(records)
        with self._lock:
            self._store_fallback_result("per_model", result)
        return result

    def per_joint_stats(self) -> dict:
        """DIAG-001k (0.2.82): матриця «модель × монета» з інкрементного стану.

        ``ready=False`` — стан зі старого сайдкара: joint-агрегати не
        велись, матрицю рано показувати (фонова перебудова її ввімкне).
        """
        with self._lock:
            cached = self._fallback_result("per_joint")
            if cached is not None:
                return cached
            state, records, _invalid = self._agg_ready_state()
            if state is not None:
                if not self._prediction_fields_ready(state):
                    self._spawn_agg_rebuild()
                    return {"ready": False, "cells": []}
                return {"ready": True, "cells": self._finalize_joint_cells(state["per_joint"])}
        result = {"ready": True, "cells": self._per_joint_stats_from_records(records)}
        with self._lock:
            self._store_fallback_result("per_joint", result)
        return result

    def _per_joint_stats_from_records(self, records: list[dict]) -> list[dict]:
        """Fallback joint-матриці для несумісного журналу (той самий підрахунок)."""
        resolutions: dict[str, dict] = {}
        for record in records:
            if record.get("kind") == "resolution":
                resolutions[record["prediction_record_id"]] = record
        per_joint: dict[tuple, dict] = {}
        for record in records:
            if not self._is_prediction(record):
                continue
            symbol = record.get("symbol")
            if not (isinstance(symbol, str) and symbol):
                continue
            strategy = record.get("strategy")
            if not (isinstance(strategy, str) and strategy):
                strategy = "unknown"
            interval = record.get("interval")
            horizon = record.get("horizon_bars")
            key = (symbol, strategy,
                   interval if isinstance(interval, str) else None,
                   horizon if _is_int(horizon) else 5)
            entry = per_joint.setdefault(key, self._agg_entry_joint())
            entry["predictions"] += 1
            predicted_direction = record.get("predicted_direction")
            if predicted_direction == "UP":
                entry["pred_up"] += 1
            elif predicted_direction == "DOWN":
                entry["pred_down"] += 1
            resolution = resolutions.get(record["record_id"])
            source = resolution if resolution is not None else record
            actual = source.get("actual_direction")
            if actual is None:
                entry["pending"] += 1
                continue
            self._agg_apply_outcome(
                entry, record.get("predicted_probability_up"),
                record.get("predicted_return_pct"), record.get("actual_return_pct"),
                actual, source.get("correct"), predicted_direction=predicted_direction)
        return self._finalize_joint_cells(per_joint)

    def _per_model_stats_from_records(self, records: list[dict]) -> dict[str, dict]:
        """Per-strategy prediction accounting for the model arena (0.1.110).

        Same honesty rules as ``per_symbol_stats`` (FLAT resolves but does
        not score), grouped by the model that made the forecast across
        ALL recorded coins — «хто краще вгадує» among AI1–AI4 (AI4: відсоток ходу).
        """
        resolutions: dict[str, dict] = {}
        for record in records:
            if record.get("kind") == "resolution":
                resolutions[record["prediction_record_id"]] = record
        stats: dict[str, dict] = {}
        for record in records:
            if not self._is_prediction(record):
                continue
            strategy = record.get("strategy")
            if not (isinstance(strategy, str) and strategy):
                strategy = "unknown"
            entry = stats.setdefault(strategy, {
                "predictions": 0, "resolved": 0, "scored": 0,
                "correct": 0, "pending": 0, "brier_sum": 0.0,
                "log_loss_sum": 0.0, "symbols": set(), "model_version": None,
                "prob_scored": 0, "return_scored": 0, "return_abs_error_sum": 0.0,
                "confidence_sum": 0.0, "pred_up": 0, "pred_down": 0, "flat_actual": 0,
                "return_signed_sum": 0.0, "return_win_sum": 0.0, "return_loss_sum": 0.0,
            })
            entry["predictions"] += 1
            predicted_direction = record.get("predicted_direction")
            if predicted_direction == "UP":
                entry["pred_up"] += 1
            elif predicted_direction == "DOWN":
                entry["pred_down"] += 1
            entry["model_version"] = record.get("model_version")
            symbol = record.get("symbol")
            if isinstance(symbol, str) and symbol:
                entry["symbols"].add(symbol)
            resolution = resolutions.get(record["record_id"])
            source = resolution if resolution is not None else record
            actual = source.get("actual_direction")
            if actual is None:
                entry["pending"] += 1
                continue
            entry["resolved"] += 1
            if actual not in ("UP", "DOWN"):
                entry["flat_actual"] += 1
                continue  # FLAT: закрито, але не оцінено
            entry["scored"] += 1
            if source.get("correct") is True:
                entry["correct"] += 1
            raw_probability = record.get("predicted_probability_up")
            if isinstance(raw_probability, (int, float)) and not isinstance(raw_probability, bool):
                probability = float(raw_probability)
                entry["prob_scored"] += 1
                entry["brier_sum"] += (probability - (1.0 if actual == "UP" else 0.0)) ** 2
                entry["confidence_sum"] += max(probability, 1.0 - probability)
                clipped = min(max(probability, 1e-15), 1.0 - 1e-15)
                entry["log_loss_sum"] += -(
                    math.log(clipped) if actual == "UP" else math.log(1.0 - clipped))
            raw_predicted_return = record.get("predicted_return_pct")
            raw_actual_return = record.get("actual_return_pct")
            if (isinstance(raw_predicted_return, (int, float)) and not isinstance(raw_predicted_return, bool)
                    and isinstance(raw_actual_return, (int, float)) and not isinstance(raw_actual_return, bool)):
                entry["return_scored"] += 1
                entry["return_abs_error_sum"] += abs(float(raw_predicted_return) - float(raw_actual_return))
                if predicted_direction in ("UP", "DOWN"):
                    signed_return = float(raw_actual_return) if predicted_direction == "UP" else -float(raw_actual_return)
                    entry["return_signed_sum"] += signed_return
                    if signed_return > 0:
                        entry["return_win_sum"] += signed_return
                    elif signed_return < 0:
                        entry["return_loss_sum"] += -signed_return
        for entry in stats.values():
            scored = entry["scored"]
            entry.update(self._agg_entry_extras(entry, True))
            entry["wrong"] = scored - entry["correct"]
            entry["confidence_level"] = confidence_level(scored)
            entry["accuracy_pct"] = round(100.0 * entry["correct"] / scored, 2) if scored else None
            entry["accuracy_ci95"] = wilson_ci95_pct(entry["correct"], scored)
            prob_scored = entry.pop("prob_scored")
            entry["brier"] = round(entry.pop("brier_sum") / prob_scored, 4) if prob_scored else None
            entry["log_loss"] = round(entry.pop("log_loss_sum") / prob_scored, 4) if prob_scored else None
            entry["mae_return_pct"] = (
                round(entry.pop("return_abs_error_sum") / entry["return_scored"], 4)
                if entry["return_scored"] else None)
            entry["coins"] = len(entry.pop("symbols"))
        return stats

    def latest_predictions(self, strategy: str | None = None) -> dict[tuple[str, str, int], dict]:
        """Newest prediction per series; with ``strategy`` — per that model only.

        0.2.47 (RA-01): без стратегії — legacy «останній доданий запис
        арени на серію»; paper-цикл передає закріплену в налаштуваннях
        стратегію сигналу й тому ніколи не торгує за чужу ймовірність.
        """
        # DIAG-001: один скан на результат і на стан (було два).
        cache_key = f"latest:{strategy!r}"
        with self._lock:
            cached = self._fallback_result(cache_key)
            if cached is not None:
                return cached
            state, records, _invalid = self._agg_ready_state()
            if state is not None:
                if strategy is None:
                    return copy.deepcopy(self._agg_state["latest"])
                return {
                    (symbol, interval, horizon): copy.deepcopy(entry)
                    for (symbol, interval, horizon, name), entry in self._agg_state["latest_by_strategy"].items()
                    if name == strategy
                }
        result = self._latest_predictions_from_records(strategy, records)
        with self._lock:
            self._store_fallback_result(cache_key, result)
        return result

    def _latest_predictions_from_records(self, strategy: str | None,
                                         records: list[dict]) -> dict[tuple[str, str, int], dict]:
        """Newest prediction per (symbol, interval, horizon) — paper-cycle input (0.1.94).

        The background paper cycle (PAPER-001) trades only on these:
        the latest model probability the log holds for each series the
        user already watches. Chronological order means the last record
        per key wins. With ``strategy`` (0.2.47, RA-01) only records of
        that one model compete — a newer record of another model never
        overwrites the configured signal strategy's latest bar.
        """
        latest: dict[tuple[str, str, int], dict] = {}
        for record in records:
            if not self._is_prediction(record):
                continue
            if strategy is not None and record.get("strategy") != strategy:
                continue
            symbol, interval = record.get("symbol"), record.get("interval")
            if not isinstance(symbol, str) or not isinstance(interval, str):
                continue
            horizon = record.get("horizon_bars")
            key = (symbol, interval, horizon if _is_int(horizon) else 5)
            try:
                probability = float(record.get("predicted_probability_up"))
            except (TypeError, ValueError):
                continue
            latest[key] = {
                "probability_up": probability,
                "direction": record.get("predicted_direction"),
                "bar_index": record.get("bar_index"),
                "bar_open_time_ms": record.get("bar_open_time_ms"),
                "recorded_at": record.get("recorded_at"),
                "strategy": record.get("strategy") if isinstance(record.get("strategy"), str) else None,
            }
        return latest

    def recent_predictions(self, limit: int = 100) -> dict:
        stat_key = self._file_stat_key()
        hit = self._agg_get(("recent", limit), stat_key)
        if hit is not None:
            return hit
        result = self._recent_predictions_from_records(limit)
        self._agg_put(("recent", limit), stat_key, result)
        return result

    def _recent_predictions_from_records(self, limit: int = 100) -> dict:
        """Newest per-bar predictions with outcomes merged (0.1.106).

        Each row merges the prediction with its resolution (if any):
        ``resolved`` stays false while the horizon has not elapsed yet.
        Totals cover the WHOLE log with the same accounting as
        ``per_symbol_stats`` (FLAT resolves but never scores).

        DIAG-001f: кеш записів покриває поточний stat — стара спискова
        логіка; інакше потоковий прохід із мінімальними кортежами
        (раніше кожна зміна stat на великому журналі тримала всі
        dict-записи в RAM).
        """
        # DIAG-001g: потоковий прохід НЕ тримає _lock (на журналі 2,6 ГБ
        # це десятки секунд — status()/append чекали за ним до таймаутів).
        # Знімок append-only файлу: конкурентний append під час проходу
        # робить результат старшим на один батч; кешування за stat у
        # recent_predictions такий результат не затвердить.
        # DIAG-001j: основний шлях — інкрементний стан (totals/bins/рядки
        # з агрегату, калібрування з вибірки ≤30 тис. пар): на журналі
        # 3,9 млн записів повний прохід + fit на всіх парах — хвилини.
        cached = None
        with self._lock:
            stat_key = self._file_stat_key()
            if self._cache_valid and self._records_cache is not None \
                    and self._cache_stat == stat_key:
                records = list(self._records_cache)
                invalid = self._cache_invalid
                snapshot = None
            else:
                # DIAG-001s (0.2.90): несумісний журнал на тому самому stat
                # віддавав fallback повторними повними сканами на кожен
                # list під тренуванням — кешуємо, як status/stats.
                cached = self._fallback_result(f"recent:{limit}")
                if cached is None:
                    records = None
                    invalid = 0
                    snapshot, records, invalid = self._recent_agg_snapshot_locked(limit)
                else:
                    records = None
                    invalid = 0
                    snapshot = None
        if cached is not None:
            return cached
        if snapshot is not None:
            return self._recent_finish(snapshot)
        if records is not None:
            result = self._recent_from_list(records, invalid, limit)
            with self._lock:
                self._store_fallback_result(f"recent:{limit}", result)
            return result
        return self._recent_streaming(limit)

    def _recent_agg_snapshot_locked(self, limit: int):
        """Caller holds _lock. (snapshot|None, fallback_records|None, invalid).

        DIAG-001l: стан із legacy-сайдкара (без DIAG-001j/001k полів) НЕ
        перебудується сканом на реквесті. Раніше _scan_and_build під
        локом на журналі 3,9 млн тривав хвилини, stat за цей час
        змінювався живим циклом — стан відкидався, і КОЖНЕ відкриття
        сторінки починало скан наново (вічний 30-с таймаут «Битви AI»).
        Тепер: рядки — із хвоста журналу (merge точний для append-only),
        totals — із legacy-стану (він їх має повні), перебудову полів
        робить фоновий потік (_rebuild_agg_fields). Несумісний журнал —
        records на чесний fallback."""
        state, records, invalid = self._agg_ready_state()
        if state is not None and not self._agg_fields_ready(state):
            self._spawn_agg_rebuild()
            tail_rows = self._recent_tail_rows(limit)
            return self._recent_snapshot(state, limit, rows_override=tail_rows), None, invalid
        if state is None:
            return None, records, invalid
        return self._recent_snapshot(state, limit), None, invalid

    @staticmethod
    def _prediction_fields_ready(state: dict) -> bool:
        # DIAG-001m (0.2.83): розширені поля (LONG/SHORT/FLAT, впевненість,
        # чистий результат) чесні лише в agg v6 із joint-агрегатами.
        return int(state.get("agg_version", 5)) >= 6 and state.get("per_joint") is not None

    @staticmethod
    def _agg_fields_ready(state: dict) -> bool:
        return (state.get("reliability_bins") is not None
                and state.get("pair_sample") is not None
                and state.get("recent_rows") is not None
                and state.get("per_joint") is not None)

    def _recent_tail_rows(self, limit: int) -> list[dict]:
        """DIAG-001l: найновіші прогнози з хвоста журналу без повного скану.

        Файл append-only: резолюція запису фізично ПІСЛЯ нього, тож ідучи
        від EOF назад ми зустрічаємо резолюцію раніше за її прогноз —
        merge у вікні точний, pending чесний. Валідація — fingerprint
        кожного прочитаного рядка (вікно — тисячі рядків, мілісекунди).
        """
        if limit <= 0:
            return []
        try:
            size = self._path.stat().st_size
        except OSError:
            return []
        if size == 0:
            return []
        resolutions: dict[str, tuple] = {}
        rows: list[dict] = []
        buffer = b""
        position = size
        try:
            with self._path.open("rb") as handle:
                while position > 0 and len(rows) < limit:
                    step = min(position, 1 << 20)
                    position -= step
                    handle.seek(position)
                    buffer = handle.read(step) + buffer
                    lines = buffer.split(b"\n")
                    complete = lines if position == 0 else lines[1:]
                    for raw in reversed(complete):
                        if not raw.strip():
                            continue
                        try:
                            record = json.loads(raw.decode("utf-8"))
                        except ValueError:
                            continue
                        if not isinstance(record, dict):
                            continue
                        record_id = record.get("record_id")
                        if not isinstance(record_id, str) or not record_id:
                            continue
                        body = {k: v for k, v in record.items() if k != "record_id"}
                        try:
                            if _fingerprint(body) != record_id:
                                continue
                        except (TypeError, ValueError):
                            continue
                        if record.get("kind") == "resolution":
                            pid = record.get("prediction_record_id")
                            if isinstance(pid, str):
                                resolutions[pid] = (record.get("actual_direction"), record.get("correct"))
                            continue
                        if not self._is_prediction(record):
                            continue
                        actual_inline = record.get("actual_direction")
                        resolved_pair = resolutions.get(record_id)
                        if resolved_pair is not None:
                            row_actual, row_correct = resolved_pair
                            row_resolved = True
                        elif actual_inline is not None:
                            row_actual, row_correct, row_resolved = actual_inline, record.get("correct"), True
                        else:
                            row_actual, row_correct, row_resolved = None, None, False
                        rows.append({
                            "record_id": record_id,
                            "symbol": record.get("symbol"),
                            "interval": record.get("interval"),
                            "horizon_bars": record.get("horizon_bars"),
                            "bar_index": record.get("bar_index"),
                            "bar_open_time_ms": record.get("bar_open_time_ms"),
                            "predicted_direction": record.get("predicted_direction"),
                            "predicted_probability_up": record.get("predicted_probability_up"),
                            "predicted_return_pct": record.get("predicted_return_pct"),
                            "actual_return_pct": record.get("actual_return_pct"),
                            "actual_direction": row_actual,
                            "correct": row_correct,
                            "resolved": row_resolved,
                            "strategy": record.get("strategy"),
                            "model_version": record.get("model_version"),
                            "recorded_at": record.get("recorded_at"),
                        })
                        if len(rows) >= limit:
                            break
                    buffer = lines[0] if position > 0 else b""
        except OSError:
            return rows
        return rows

    def _spawn_agg_rebuild(self) -> None:
        """DIAG-001l: single-flight фонова перебудова legacy-полів стану.

        Лок НЕ захоплює (виклик із-під _lock безпечний): thread сам
        дочекається лока на старті _rebuild_agg_fields."""
        thread = getattr(self, "_rebuild_thread", None)
        if thread is not None and thread.is_alive():
            return
        if self._rebuild_failed_stat is not None \
                and self._rebuild_failed_stat == self._file_stat_key():
            return  # цей самий вміст уже ламав перебудову — не крутимося
        thread = threading.Thread(
            target=self._rebuild_agg_fields, name="prediction-agg-rebuild", daemon=True)
        self._rebuild_thread = thread
        thread.start()

    def _rebuild_agg_fields(self) -> bool:
        """Фонова перебудова полів DIAG-001j/001k у повний v6-стан.

        Префікс сканується БЕЗ _lock (межа size0), хвіст [size0, EOF)
        доігрується під _lock, стан встановлюється атомарно — append'и
        під час скану не губляться (їх застосує delta-replay)."""
        try:
            with self._lock:
                current = self._agg_state
                if current is not None and self._agg_fields_ready(current):
                    return True
                try:
                    size0 = self._path.stat().st_size
                except OSError:
                    return False
            keys, _scan_invalid, hasher, new_state = self._scan_and_build(byte_limit=size0)
            if new_state is None:
                with self._lock:
                    self._rebuild_failed_stat = self._file_stat_key()
                return False
            with self._lock:
                current = self._agg_state
                if current is not None and self._agg_fields_ready(current):
                    return True
                try:
                    delta_bytes = self._path.stat().st_size - size0
                except OSError:
                    delta_bytes = -1
                if delta_bytes < 0 or delta_bytes > 512 * 1024 * 1024:
                    # Файл виріс надміру під час скану — наступний запуск
                    # скануватиме свіжіший префікс (не тримаємо lock довго).
                    self._rebuild_failed_stat = self._file_stat_key()
                    return False
                expected_prev = new_state.get("chain_head", "")
                extra_invalid = 0
                with self._path.open("rb") as handle:
                    handle.seek(size0)
                    for raw in handle:
                        hasher.update(raw)
                        for line in raw.decode("utf-8").splitlines():
                            record, expected_prev = self._validated_record(line, expected_prev)
                            if record is None:
                                extra_invalid += 1
                                continue
                            if record.get("kind") != "resolution":
                                keys.setdefault(
                                    (record.get("symbol"), record.get("interval")), set()).add(
                                    prediction_dedup_key(record))
                            if record.get("kind") == "resolution":
                                if not self._agg_apply_resolution(new_state, record):
                                    self._rebuild_failed_stat = self._file_stat_key()
                                    return False
                            elif self._is_prediction(record):
                                self._agg_apply_prediction(new_state, record)
                new_state["invalid"] = int(new_state.get("invalid", 0)) + extra_invalid
                self._install_agg_state(new_state, hasher)
                self._keys_cache = keys
                self._cache_stat = self._file_stat_key()
                self._cache_invalid = new_state["invalid"]
                self._cache_valid = True
                self._records_cache = None
                self._rebuild_failed_stat = None
                return True
        except (OSError, ValueError):
            with self._lock:
                self._rebuild_failed_stat = self._file_stat_key()
            return False

    def _recent_snapshot(self, state: dict, limit: int, rows_override=None) -> dict:
        """Caller holds _lock: знімок агрегатів recent із живого стану.

        DIAG-001l: rows_override (хвіст журналу) — для legacy-стану без
        буфера рядків; totals/bins/sample беруться зі стану як завжди.
        """
        per_model = state["per_model"]
        per_symbol = state["per_symbol"]
        if rows_override is not None:
            top_rows = [dict(r) for r in rows_override[:limit]] if limit > 0 else []
        else:
            rows = state["recent_rows"]
            ranked = sorted(
                rows.values(),
                key=lambda r: (self._bar_sort_float(r.get("bar_open_time_ms")),
                               int(r.get("_pos", 0)) if isinstance(r.get("_pos"), int) else 0),
                reverse=True,
            )
            top_rows = []
            if limit > 0:
                for row in ranked[:limit]:
                    top_rows.append({k: v for k, v in row.items() if k != "_pos"})
        return {
            "count": state["status_count"], "pending": state["status_pending"],
            "invalid": state["invalid"],
            "resolved": sum(e["resolved"] for e in per_model.values()),
            "scored": sum(e["scored"] for e in per_model.values()),
            "correct": sum(e["correct"] for e in per_model.values()),
            "brier_sum": sum(e["brier_sum"] for e in per_model.values()),
            "log_loss_sum": sum(e["log_loss_sum"] for e in per_model.values()),
            "prob_scored": sum(e["prob_scored"] for e in per_model.values()),
            "effective_bars": sum(len(e.get("scored_bars") or ()) for e in per_symbol.values()),
            "symbols_scored": sum(1 for e in per_symbol.values() if e["scored"] > 0),
            "bins": [dict(b) for b in state["reliability_bins"]] if state.get("reliability_bins") else [],
            "sample": list(state["pair_sample"]) if state.get("pair_sample") else [],
            "pair_seen": int(state.get("pair_seen", 0)),
            "rows": top_rows,
        }

    def _recent_finish(self, snapshot: dict) -> dict:
        """Збірка результату recent зі знімка; калібрування — поза локом,
        memo за лічильником пар (fit на вибірці ≤30 тис. — ~3 с перший раз,
        далі лише коли пара реально додалася)."""
        pair_seen = snapshot["pair_seen"]
        memo = self._calibration_memo
        if memo is not None and memo[0] == pair_seen:
            calibration = memo[1]
        else:
            calibration = calibration_correction(snapshot["sample"])
            self._calibration_memo = (pair_seen, calibration)
        scored = snapshot["scored"]
        correct = snapshot["correct"]
        effective_bars = snapshot["effective_bars"]
        symbols_scored = snapshot["symbols_scored"]
        return {
            "predictions": snapshot["rows"],
            "totals": {
                "count": snapshot["count"],
                "pending": snapshot["pending"],
                "resolved": snapshot["resolved"],
                "scored": scored,
                "correct": correct,
                "accuracy_pct": (round(100.0 * correct / scored, 2)
                                 if scored else None),
                "effective_bars": effective_bars,
                "accuracy_ci95": (
                    effective_ci95_pct(correct, scored, effective_bars)
                    if effective_bars else wilson_ci95_pct(correct, scored)),
                "accuracy_ci95_adjusted": (
                    effective_adjusted_ci95_pct(
                        correct, scored, effective_bars, symbols_scored)
                    if effective_bars else adjusted_ci95_pct(
                        correct, scored, symbols_scored)),
                "symbols_scored": symbols_scored,
                "brier": (round(snapshot["brier_sum"] / snapshot["prob_scored"], 4)
                          if snapshot["prob_scored"] else None),
                "log_loss": (round(snapshot["log_loss_sum"] / snapshot["prob_scored"], 4)
                             if snapshot["prob_scored"] else None),
            },
            "reliability": [
                {
                    "bin": index,
                    "low_pct": index * 10,
                    "high_pct": (index + 1) * 10,
                    "count": bucket["count"],
                    "predicted_pct": (round(100.0 * bucket["predicted_sum"] / bucket["count"], 1)
                                      if bucket["count"] else None),
                    "actual_pct": (round(100.0 * bucket["up_count"] / bucket["count"], 1)
                                   if bucket["count"] else None),
                }
                for index, bucket in enumerate(snapshot["bins"])
            ],
            "calibration_correction": calibration,
            "invalid_lines": snapshot["invalid"],
        }

    def _recent_streaming(self, limit: int = 100) -> dict:
        """Той самий результат, що _recent_from_list, але одним
        потоковим проходом: dict'и записів не утримуються — лише
        мінімальні кортежі полів предиктів і (actual, correct) резолюцій.
        Без _lock (DIAG-001g): append-only журнал безпечно читати
        конкурентно; частковий останній рядок під час запису батчу
        порахується invalid у цьому знімку і не закешується."""
        resolutions: dict[str, tuple] = {}
        # (position, record_id, symbol, interval, horizon_bars, bar_index,
        #  bar_open_time_ms, predicted_direction, prob, pred_ret, act_ret,
        #  actual_inline, correct_inline, strategy, model_version, recorded_at)
        preds: list[tuple] = []
        invalid = 0
        expected_prev = ""
        position = 0
        try:
            handle = self._path.open("rb")
        except FileNotFoundError:
            handle = None
        if handle is not None:
            with handle:
                for raw in handle:
                    for line in raw.decode("utf-8").splitlines():
                        record, expected_prev = self._validated_record(line, expected_prev)
                        if record is None:
                            invalid += 1
                            continue
                        if record.get("kind") == "resolution":
                            resolutions[record.get("prediction_record_id")] = (
                                record.get("actual_direction"), record.get("correct"))
                        elif self._is_prediction(record):
                            preds.append((
                                position, record.get("record_id"), record.get("symbol"),
                                record.get("interval"), record.get("horizon_bars"),
                                record.get("bar_index"), record.get("bar_open_time_ms"),
                                record.get("predicted_direction"),
                                record.get("predicted_probability_up"),
                                record.get("predicted_return_pct"),
                                record.get("actual_return_pct"),
                                record.get("actual_direction"), record.get("correct"),
                                record.get("strategy"), record.get("model_version"),
                                record.get("recorded_at")))
                        position += 1
        totals = {"count": 0, "pending": 0, "resolved": 0, "scored": 0,
                  "correct": 0, "brier_sum": 0.0, "log_loss_sum": 0.0, "prob_scored": 0}
        bins = [{"count": 0, "predicted_sum": 0.0, "up_count": 0} for _ in range(10)]
        scored_pairs: list[tuple[float, int]] = []
        scored_symbols: set[str] = set()
        scored_bars: set[str] = set()
        for (_pos, record_id, symbol, interval, horizon, bar_index, bar_open,
             _dir, raw_probability, _pred_ret, _act_ret,
             actual_inline, correct_inline, _strategy, _mv, _rec) in preds:
            totals["count"] += 1
            resolution = resolutions.get(record_id)
            if resolution is not None:
                actual, correct = resolution
            else:
                actual, correct = actual_inline, correct_inline
            resolved = actual is not None
            if resolved:
                totals["resolved"] += 1
                if actual in ("UP", "DOWN"):
                    totals["scored"] += 1
                    bar_time = bar_open
                    if isinstance(bar_time, bool) or not isinstance(bar_time, (int, float)):
                        bar_time = bar_index
                    if isinstance(bar_time, bool) or not isinstance(bar_time, (int, float)):
                        bar_time = record_id
                    if isinstance(bar_time, float) and bar_time.is_integer():
                        bar_time = int(bar_time)
                    scored_bars.add("{}|{}|{}|{}".format(symbol, interval, horizon, bar_time))
                    if correct is True:
                        totals["correct"] += 1
                    if isinstance(symbol, str):
                        scored_symbols.add(symbol)
                    if isinstance(raw_probability, (int, float)) and not isinstance(raw_probability, bool):
                        probability = float(raw_probability)
                        totals["prob_scored"] += 1
                        scored_pairs.append((probability, 1 if actual == "UP" else 0))
                        totals["brier_sum"] += (
                            probability - (1.0 if actual == "UP" else 0.0)) ** 2
                        clipped = min(max(probability, 1e-15), 1.0 - 1e-15)
                        totals["log_loss_sum"] += -(
                            math.log(clipped) if actual == "UP"
                            else math.log(1.0 - clipped))
                        bin_index = min(9, max(0, int(probability * 10)))
                        bins[bin_index]["count"] += 1
                        bins[bin_index]["predicted_sum"] += probability
                        if actual == "UP":
                            bins[bin_index]["up_count"] += 1
            else:
                totals["pending"] += 1

        def _row_key(index: int):
            bar = preds[index][6]
            return (float(bar) if isinstance(bar, (int, float)) else -1.0, preds[index][0])

        order = sorted(range(len(preds)), key=_row_key, reverse=True)
        rows = []
        if limit > 0:
            for index in order[:limit]:
                (_pos, record_id, symbol, interval, horizon, bar_index, bar_open,
                 direction, prob, pred_ret, act_ret,
                 actual_inline, correct_inline, strategy, mv, recorded) = preds[index]
                resolution = resolutions.get(record_id)
                if resolution is not None:
                    actual, correct = resolution
                else:
                    actual, correct = actual_inline, correct_inline
                rows.append({
                    "record_id": record_id,
                    "symbol": symbol,
                    "interval": interval,
                    "horizon_bars": horizon,
                    "bar_index": bar_index,
                    "bar_open_time_ms": bar_open,
                    "predicted_direction": direction,
                    "predicted_probability_up": prob,
                    "predicted_return_pct": pred_ret,
                    "actual_return_pct": act_ret,
                    "actual_direction": actual,
                    "correct": correct,
                    "resolved": actual is not None,
                    "strategy": strategy,
                    "model_version": mv,
                    "recorded_at": recorded,
                })
        scored = totals["scored"]
        return {
            "predictions": rows,
            "totals": {
                "count": totals["count"],
                "pending": totals["pending"],
                "resolved": totals["resolved"],
                "scored": scored,
                "correct": totals["correct"],
                "accuracy_pct": (round(100.0 * totals["correct"] / scored, 2)
                                 if scored else None),
                "effective_bars": len(scored_bars),
                "accuracy_ci95": (
                    effective_ci95_pct(totals["correct"], scored, len(scored_bars))
                    if scored_bars else wilson_ci95_pct(totals["correct"], scored)),
                "accuracy_ci95_adjusted": (
                    effective_adjusted_ci95_pct(
                        totals["correct"], scored, len(scored_bars),
                        len(scored_symbols))
                    if scored_bars else adjusted_ci95_pct(
                        totals["correct"], scored, len(scored_symbols))),
                "symbols_scored": len(scored_symbols),
                "brier": (round(totals["brier_sum"] / totals["prob_scored"], 4)
                          if totals["prob_scored"] else None),
                "log_loss": (round(totals["log_loss_sum"] / totals["prob_scored"], 4)
                             if totals["prob_scored"] else None),
            },
            "reliability": [
                {
                    "bin": index,
                    "low_pct": index * 10,
                    "high_pct": (index + 1) * 10,
                    "count": bucket["count"],
                    "predicted_pct": (round(100.0 * bucket["predicted_sum"] / bucket["count"], 1)
                                      if bucket["count"] else None),
                    "actual_pct": (round(100.0 * bucket["up_count"] / bucket["count"], 1)
                                   if bucket["count"] else None),
                }
                for index, bucket in enumerate(bins)
            ],
            "calibration_correction": calibration_correction(scored_pairs),
            "invalid_lines": invalid,
        }

    def _recent_from_list(self, records: list[dict], invalid: int,
                          limit: int = 100) -> dict:
        resolutions: dict[str, dict] = {}
        for record in records:
            if record.get("kind") == "resolution":
                resolutions[record["prediction_record_id"]] = record
        totals = {"count": 0, "pending": 0, "resolved": 0, "scored": 0,
                  "correct": 0, "brier_sum": 0.0, "log_loss_sum": 0.0, "prob_scored": 0}
        # CAL-001 (0.1.109): reliability bins over SCORED predictions only —
        # what the model said vs how often price really rose, out of sample.
        bins = [{"count": 0, "predicted_sum": 0.0, "up_count": 0} for _ in range(10)]
        # CAL-001 (0.2.11): chronological scored pairs for the split-half
        # Platt correction; STAT-003: distinct scored symbols = test family.
        scored_pairs: list[tuple[float, int]] = []
        scored_symbols: set[str] = set()
        scored_bars: set[str] = set()  # RA-03: distinct candles behind pooled scored
        indexed_rows: list[tuple[int, dict]] = []
        for position, record in enumerate(records):
            if not self._is_prediction(record):
                continue
            totals["count"] += 1
            resolution = resolutions.get(record.get("record_id"))
            source = resolution if resolution is not None else record
            actual = source.get("actual_direction")
            resolved = actual is not None
            correct = source.get("correct") if resolved else None
            if resolved:
                totals["resolved"] += 1
                if actual in ("UP", "DOWN"):
                    totals["scored"] += 1
                    scored_bars.add(self._bar_key(record))
                    if correct is True:
                        totals["correct"] += 1
                    if isinstance(record.get("symbol"), str):
                        scored_symbols.add(record["symbol"])
                    raw_probability = record.get("predicted_probability_up")
                    if isinstance(raw_probability, (int, float)) and not isinstance(raw_probability, bool):
                        probability = float(raw_probability)
                        totals["prob_scored"] += 1
                        scored_pairs.append((probability, 1 if actual == "UP" else 0))
                        totals["brier_sum"] += (
                            probability - (1.0 if actual == "UP" else 0.0)) ** 2
                        clipped = min(max(probability, 1e-15), 1.0 - 1e-15)
                        totals["log_loss_sum"] += -(
                            math.log(clipped) if actual == "UP"
                            else math.log(1.0 - clipped))
                        bin_index = min(9, max(0, int(probability * 10)))
                        bins[bin_index]["count"] += 1
                        bins[bin_index]["predicted_sum"] += probability
                        if actual == "UP":
                            bins[bin_index]["up_count"] += 1
            else:
                totals["pending"] += 1
            indexed_rows.append((position, {
                "record_id": record.get("record_id"),
                "symbol": record.get("symbol"),
                "interval": record.get("interval"),
                "horizon_bars": record.get("horizon_bars"),
                "bar_index": record.get("bar_index"),
                "bar_open_time_ms": record.get("bar_open_time_ms"),
                "predicted_direction": record.get("predicted_direction"),
                "predicted_probability_up": record.get("predicted_probability_up"),
                "predicted_return_pct": record.get("predicted_return_pct"),
                "actual_return_pct": record.get("actual_return_pct"),
                "actual_direction": actual,
                "correct": correct,
                "resolved": resolved,
                "strategy": record.get("strategy"),
                "model_version": record.get("model_version"),
                "recorded_at": record.get("recorded_at"),
            }))

        def _sort_key(item: tuple[int, dict]) -> tuple[float, int]:
            position, row = item
            bar = row.get("bar_open_time_ms")
            return (float(bar) if isinstance(bar, (int, float)) else -1.0, position)

        indexed_rows.sort(key=_sort_key, reverse=True)
        scored = totals["scored"]
        return {
            "predictions": ([row for _pos, row in indexed_rows[:limit]]
                            if limit > 0 else []),
            "totals": {
                "count": totals["count"],
                "pending": totals["pending"],
                "resolved": totals["resolved"],
                "scored": scored,
                "correct": totals["correct"],
                "accuracy_pct": (round(100.0 * totals["correct"] / scored, 2)
                                 if scored else None),
                # RA-03 (0.2.49): pooled totals — intervals priced by
                # distinct candles (effective_bars), not by records.
                "effective_bars": len(scored_bars),
                "accuracy_ci95": (
                    effective_ci95_pct(totals["correct"], scored, len(scored_bars))
                    if scored_bars else wilson_ci95_pct(totals["correct"], scored)),
                # STAT-003 (0.2.11): interval wide enough for the whole
                # family of scored symbols scanned in this journal.
                "accuracy_ci95_adjusted": (
                    effective_adjusted_ci95_pct(
                        totals["correct"], scored, len(scored_bars),
                        len(scored_symbols))
                    if scored_bars else adjusted_ci95_pct(
                        totals["correct"], scored, len(scored_symbols))),
                "symbols_scored": len(scored_symbols),
                "brier": (round(totals["brier_sum"] / totals["prob_scored"], 4)
                          if totals["prob_scored"] else None),
                "log_loss": (round(totals["log_loss_sum"] / totals["prob_scored"], 4)
                             if totals["prob_scored"] else None),
            },
            "reliability": [
                {
                    "bin": index,
                    "low_pct": index * 10,
                    "high_pct": (index + 1) * 10,
                    "count": bucket["count"],
                    "predicted_pct": (round(100.0 * bucket["predicted_sum"] / bucket["count"], 1)
                                      if bucket["count"] else None),
                    "actual_pct": (round(100.0 * bucket["up_count"] / bucket["count"], 1)
                                   if bucket["count"] else None),
                }
                for index, bucket in enumerate(bins)
            ],
            # CAL-001 completion (0.2.11): honest split-half Platt report
            # over ALL scored journal pairs (None until >=60 scored).
            "calibration_correction": calibration_correction(scored_pairs),
            "invalid_lines": invalid,
        }

    def status(self) -> dict:
        # DIAG-001: один скан на результат і на стан (було два поспіль);
        # холодний старт — catch-up із сайдкара взагалі без скану.
        # DIAG-001b: на несумісному журналі fallback-результат кешується
        # за stat — повторні виклики O(1) замість скану на кожен поллінг.
        # DIAG-001p (0.2.86): швидкі шляхи БЕЗ _lock — крихітний кеш
        # лічильників (точний stat або валідований хвіст за хеш-ланцюгом)
        # не чекає, доки живий цикл тримає лок на append/persist.
        stat_now = self._file_stat_key()
        counts_cache = self._load_counts_cache()
        if counts_cache is not None and counts_cache["size"] == stat_now[0] \
                and counts_cache["mtime_ns"] == stat_now[1] \
                and self._prefix_tail_record_id(stat_now[0]) == counts_cache["chain_head"]:
            return {"count": counts_cache["count"], "pending": counts_cache["pending"],
                    "invalid_lines": counts_cache["invalid_lines"]}
        if counts_cache is not None:
            delta = self._status_tail_delta(counts_cache, stat_now)
            if delta is not None:
                return delta
        with self._lock:
            cached = self._fallback_result("status")
            if cached is not None:
                return cached
            # DIAG-001o (0.2.85): швидкі шляхи холодного старту — живий стан
            # у пам'яті або крихітний кеш лічильників для того самого stat
            # (без парсингу великого сайдкара і без повного скану під локом).
            stat_now = self._file_stat_key()
            if self._agg_state is not None and (
                    self._agg_state_stat == stat_now
                    or self._status_stat_key(self._agg_state) == stat_now):
                return {"count": self._agg_state["status_count"],
                        "pending": self._agg_state["status_pending"],
                        "invalid_lines": self._agg_state["invalid"]}
            counts_cache = self._load_counts_cache()
            if counts_cache is not None and counts_cache["size"] == stat_now[0] \
                    and counts_cache["mtime_ns"] == stat_now[1]:
                return {"count": counts_cache["count"], "pending": counts_cache["pending"],
                        "invalid_lines": counts_cache["invalid_lines"]}
            # DIAG-001d: холодний старт — дисковий кеш того самого stat
            # віддає статус без скану взагалі (і без хешу/catch-up).
            disk = self._load_disk_status()
            if disk is not None:
                return disk
            if counts_cache is not None:
                delta = self._status_tail_delta(counts_cache, stat_now)
                if delta is not None:
                    return delta
            state, records, invalid = self._agg_ready_state()
            if state is not None:
                return {"count": state["status_count"],
                        "pending": state["status_pending"],
                        "invalid_lines": state["invalid"]}
        # Несумісний журнал (resolution без prediction): чесні підрахунки
        # з того самого скану (_agg_ready_state віддав records).
        resolved_ids = self._resolved_ids(records)
        predictions = [r for r in records if self._is_prediction(r)]
        pending = sum(1 for r in predictions if r["record_id"] not in resolved_ids)
        result = {"count": len(predictions), "pending": pending, "invalid_lines": invalid}
        with self._lock:
            self._store_fallback_result("status", result)
        return result
