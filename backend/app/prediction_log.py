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
record, same scheme as the run journal); appending refuses to continue
on a log with damaged lines instead of extending a broken history.
There is deliberately no update/delete API. Nothing here is a trading
signal.
"""
from __future__ import annotations

import copy
import json
import math
import os
import threading
from datetime import datetime, timezone
from pathlib import Path

from .calibration import calibration_correction
from .prediction_journal import _canonical, _fingerprint
from .stats_math import adjusted_ci95_pct, wilson_ci95_pct

PREDICTION_LOG_VERSION = "per-bar-predictions-v2"
# 0.2.38: стеля кешу розпарсованих записів. На журналі в мільйони записів
# тримати все в RAM небезпечно; понад стелю працюють лише кеші ключів і
# агрегатів (повне читання — раз на зміну stat файлу).
_RECORDS_CACHE_MAX = 400_000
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

    def _read_records(self) -> tuple[list[dict], int]:
        """Valid records in order + count of damaged lines (full read)."""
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
        records: list[dict] = []
        invalid = 0
        keys_cache: dict[tuple[str, str], set[tuple]] = {}
        lines = self._path.read_text(encoding="utf-8").splitlines()
        for line in lines:
            if not line.strip():
                invalid += 1
                continue
            try:
                record = json.loads(line)
            except ValueError:
                invalid += 1
                continue
            if not isinstance(record, dict) or not _shape_valid(record):
                invalid += 1
                continue
            record_id = record.get("record_id")
            if not isinstance(record_id, str) or not record_id:
                invalid += 1
                continue
            body = {key: value for key, value in record.items() if key != "record_id"}
            try:
                if _fingerprint(body) != record_id:
                    invalid += 1
                    continue
            except (TypeError, ValueError):
                invalid += 1
                continue
            records.append(record)
            if record.get("kind") != "resolution":
                keys_cache.setdefault(
                    (record.get("symbol"), record.get("interval")), set()).add(
                    (record.get("bar_index"), record.get("horizon_bars"),
                     record.get("strategy")))
        if self._file_stat_key() == stat_key:
            self._cache_stat = stat_key
            self._cache_invalid = invalid
            self._cache_valid = True
            self._keys_cache = keys_cache
            self._records_cache = records if len(records) <= _RECORDS_CACHE_MAX else None
        return list(records), invalid

    def _invalid_count(self) -> int:
        """Damaged-line count, from cache when the file is unchanged."""
        if self._cache_valid and self._cache_stat == self._file_stat_key():
            return self._cache_invalid
        _records, invalid = self._read_records()
        return invalid

    def _append_bodies(self, bodies: list[dict]) -> int:
        """Fingerprint and append already-validated bodies. Caller holds the lock."""
        recorded_at = datetime.now(timezone.utc).isoformat()
        lines = []
        stored_records: list[dict] = []
        for body in bodies:
            body["recorded_at"] = recorded_at
            stored = {**body, "record_id": _fingerprint(body)}
            stored_records.append(stored)
            lines.append(_canonical(stored))
        was_valid = self._cache_valid
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._path.open("a", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        if was_valid:
            # Інкрементно оновлюємо кеші: наступні append/keys не перечитують
            # весь журнал (ключеве для масового прогону на сотні монет).
            if self._keys_cache is not None:
                for stored in stored_records:
                    if stored.get("kind") == "resolution":
                        continue
                    self._keys_cache.setdefault(
                        (stored.get("symbol"), stored.get("interval")), set()).add(
                        (stored.get("bar_index"), stored.get("horizon_bars"),
                         stored.get("strategy")))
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
        with self._lock:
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
        """Existing (bar_index, horizon_bars, strategy) keys for one series — dedup for live runs."""
        with self._lock:
            if (self._keys_cache is None or not self._cache_valid
                    or self._cache_stat != self._file_stat_key()):
                self._read_records()
            assert self._keys_cache is not None
            return set(self._keys_cache.get((symbol, interval), set()))

    def resolve_pending(self, *, symbol: str, interval: str, outcomes: dict,
                        app_version=None) -> int:
        """Append resolution records for pending predictions whose outcome is now known.

        ``outcomes`` maps bar_index → "UP"/"DOWN"/"FLAT". Returns how many
        predictions were resolved by this call. Original prediction records
        are never touched.
        """
        if not isinstance(outcomes, dict):
            raise PredictionLogError("Результати свічок для закриття прогнозів мають бути словником.")
        with self._lock:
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
        """
        with self._lock:
            records, _invalid = self._read_records()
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
        # 0.2.37: агрегати кешуються за stat файлу (див. _agg_get) — повторні
        # виклики не перераховують журнал; власний append змінює stat.
        stat_key = self._file_stat_key()
        hit = self._agg_get("per_symbol", stat_key)
        if hit is not None:
            return hit
        result = self._per_symbol_stats_from_records()
        self._agg_put("per_symbol", stat_key, result)
        return result

    def _per_symbol_stats_from_records(self) -> dict[str, dict]:
        """Per-symbol prediction accounting for the coin statistics page (0.1.93).

        ``resolved`` counts every closed prediction; ``scored`` only those
        with a real UP/DOWN outcome — a FLAT resolution is closed but is
        neither a hit nor a miss, so it stays out of accuracy and Brier.
        Brier is the mean squared error of ``predicted_probability_up``
        against the realised UP=1/DOWN=0 outcome over scored predictions.
        """
        with self._lock:
            records, _invalid = self._read_records()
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
            })
            entry["predictions"] += 1
            resolution = resolutions.get(record["record_id"])
            source = resolution if resolution is not None else record
            actual = source.get("actual_direction")
            if actual is None:
                entry["pending"] += 1
                continue
            entry["resolved"] += 1
            if actual not in ("UP", "DOWN"):
                continue  # FLAT: закрито, але не оцінено
            entry["scored"] += 1
            if source.get("correct") is True:
                entry["correct"] += 1
            # AI4 записів без імовірності: у Brier/log-loss вони не входять
            # (знаменник — лише ймовірнісні прогнози), помилка відстані — окремо.
            raw_probability = record.get("predicted_probability_up")
            if isinstance(raw_probability, (int, float)) and not isinstance(raw_probability, bool):
                probability = float(raw_probability)
                entry["prob_scored"] += 1
                entry["brier_sum"] += (probability - (1.0 if actual == "UP" else 0.0)) ** 2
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
        for entry in stats.values():
            scored = entry["scored"]
            entry["accuracy_pct"] = round(100.0 * entry["correct"] / scored, 2) if scored else None
            prob_scored = entry.pop("prob_scored")
            entry["brier"] = round(entry.pop("brier_sum") / prob_scored, 4) if prob_scored else None
            entry["log_loss"] = round(entry.pop("log_loss_sum") / prob_scored, 4) if prob_scored else None
            entry["mae_return_pct"] = (
                round(entry.pop("return_abs_error_sum") / entry["return_scored"], 4)
                if entry["return_scored"] else None)
            # STAT-003 (0.1.108): точність без довірчого інтервалу — неповна цифра.
            entry["accuracy_ci95"] = wilson_ci95_pct(entry["correct"], scored)
        return stats

    def per_model_stats(self) -> dict[str, dict]:
        stat_key = self._file_stat_key()
        hit = self._agg_get("per_model", stat_key)
        if hit is not None:
            return hit
        result = self._per_model_stats_from_records()
        self._agg_put("per_model", stat_key, result)
        return result

    def _per_model_stats_from_records(self) -> dict[str, dict]:
        """Per-strategy prediction accounting for the model arena (0.1.110).

        Same honesty rules as ``per_symbol_stats`` (FLAT resolves but does
        not score), grouped by the model that made the forecast across
        ALL recorded coins — «хто краще вгадує» among AI1–AI4 (AI4: відсоток ходу).
        """
        with self._lock:
            records, _invalid = self._read_records()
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
            })
            entry["predictions"] += 1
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
                continue  # FLAT: закрито, але не оцінено
            entry["scored"] += 1
            if source.get("correct") is True:
                entry["correct"] += 1
            raw_probability = record.get("predicted_probability_up")
            if isinstance(raw_probability, (int, float)) and not isinstance(raw_probability, bool):
                probability = float(raw_probability)
                entry["prob_scored"] += 1
                entry["brier_sum"] += (probability - (1.0 if actual == "UP" else 0.0)) ** 2
                clipped = min(max(probability, 1e-15), 1.0 - 1e-15)
                entry["log_loss_sum"] += -(
                    math.log(clipped) if actual == "UP" else math.log(1.0 - clipped))
            raw_predicted_return = record.get("predicted_return_pct")
            raw_actual_return = record.get("actual_return_pct")
            if (isinstance(raw_predicted_return, (int, float)) and not isinstance(raw_predicted_return, bool)
                    and isinstance(raw_actual_return, (int, float)) and not isinstance(raw_actual_return, bool)):
                entry["return_scored"] += 1
                entry["return_abs_error_sum"] += abs(float(raw_predicted_return) - float(raw_actual_return))
        for entry in stats.values():
            scored = entry["scored"]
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

    def latest_predictions(self) -> dict[tuple[str, str, int], dict]:
        stat_key = self._file_stat_key()
        hit = self._agg_get("latest", stat_key)
        if hit is not None:
            return hit
        result = self._latest_predictions_from_records()
        self._agg_put("latest", stat_key, result)
        return result

    def _latest_predictions_from_records(self) -> dict[tuple[str, str, int], dict]:
        """Newest prediction per (symbol, interval, horizon) — paper-cycle input (0.1.94).

        The background paper cycle (PAPER-001) trades only on these:
        the latest model probability the log holds for each series the
        user already watches. Chronological order means the last record
        per key wins.
        """
        with self._lock:
            records, _invalid = self._read_records()
        latest: dict[tuple[str, str, int], dict] = {}
        for record in records:
            if not self._is_prediction(record):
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
        """
        with self._lock:
            records, invalid = self._read_records()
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
                "accuracy_ci95": wilson_ci95_pct(totals["correct"], scored),
                # STAT-003 (0.2.11): interval wide enough for the whole
                # family of scored symbols scanned in this journal.
                "accuracy_ci95_adjusted": adjusted_ci95_pct(
                    totals["correct"], scored, len(scored_symbols)),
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
        stat_key = self._file_stat_key()
        hit = self._agg_get("status", stat_key)
        if hit is not None:
            return hit
        result = self._status_from_records()
        self._agg_put("status", stat_key, result)
        return result

    def _status_from_records(self) -> dict:
        """Honest counts: predictions, still-pending ones, damaged lines."""
        with self._lock:
            records, invalid = self._read_records()
        resolved_ids = self._resolved_ids(records)
        predictions = [r for r in records if self._is_prediction(r)]
        pending = sum(1 for r in predictions if r["record_id"] not in resolved_ids)
        return {"count": len(predictions), "pending": pending, "invalid_lines": invalid}
