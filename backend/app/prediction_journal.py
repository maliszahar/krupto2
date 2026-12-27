"""Append-only prediction journal (Stage 08, PRED-001 core).

Every successful baseline / walk-forward / horizon / triple-barrier
evaluation through the API appends one immutable record: what was
measured (strategy summaries), on which exact data (Parquet SHA-256
fingerprints pinned by the verified loader), with which app version.
Records are never edited or deleted by the app; there is deliberately
no update/delete API. Each record carries a content fingerprint
(SHA-256 over the canonical record including its sequence number) and a
hash-chain link (``prev_fingerprint`` — RA-16 (0.2.51): the previous
record's fingerprint), so rewriting history with recomputed
fingerprints still breaks the chain at the next record. Appending
refuses to continue on a journal with damaged lines instead of
silently extending a broken history. Boundary (same as KNOWN_ISSUES):
the chain proves internal consistency of this file against naive or
accidental edits; a local writer who recomputes the whole chain can
still rewrite history — there is no key/signature in a single-user app.

This is the journal of *evaluation runs*. Per-bar live predictions
with realised outcomes (PRED-002 completion) build on these records
in later stages; nothing here is a trading signal.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path

JOURNAL_VERSION = "prediction-journal-v1"
_MAX_STATUS_RECORDS = 50
# DIAG-001: стеля stat-кешу записів. Записи арени — великі вкладені
# summaries (кілобайти кожен), тож стеля нижча за prediction_log:
# DIAG-001f (27.12) 400 тис. таких записів утримували гігабайти RAM
# у процесі; понад стелю читання лишається чесним повним скануванням.
_JOURNAL_CACHE_MAX = 100_000


class PredictionJournalError(ValueError):
    """The journal cannot be written or verified honestly."""


def _canonical(value: dict) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _fingerprint(record_without_id: dict) -> str:
    return hashlib.sha256(_canonical(record_without_id).encode("utf-8")).hexdigest()


def _strategy_summary(metrics: dict) -> dict:
    summary = {
        "scored": metrics.get("scored"),
        "correct": metrics.get("correct"),
        "accuracy_pct": metrics.get("accuracy_pct"),
        "balanced_accuracy_pct": metrics.get("balanced_accuracy_pct"),
    }
    if metrics.get("brier_score") is not None:
        summary["brier_score"] = metrics["brier_score"]
    if metrics.get("advantage_verdict") is not None:  # ML-004 (0.1.96)
        summary["advantage_verdict"] = metrics["advantage_verdict"]
        summary["advantage_margin_pct"] = metrics.get("advantage_margin_pct")
    calibration = metrics.get("calibration")
    if calibration and calibration.get("expected_calibration_error") is not None:
        summary["expected_calibration_error"] = calibration["expected_calibration_error"]
    correction = metrics.get("calibration_correction")  # CAL-001 (0.2.11)
    if isinstance(correction, dict):
        summary["calibration_platt_a"] = correction.get("platt_a")
        summary["calibration_platt_b"] = correction.get("platt_b")
        summary["calibration_eval_log_loss_raw"] = correction.get("eval_log_loss_raw")
        summary["calibration_eval_log_loss_calibrated"] = correction.get("eval_log_loss_calibrated")
    return summary


def _common(report: dict, kind: str, app_version) -> dict:
    return {
        "journal_version": JOURNAL_VERSION,
        "kind": kind,
        "symbol": report.get("symbol"),
        "interval": report.get("interval"),
        "app_version": app_version,
        "data_sha256": report.get("data_sha256"),
        "source_sha256": report.get("source_sha256"),
    }


def build_baseline_record(report: dict, *, app_version=None) -> dict:
    """Journal payload for one split / walk-forward baseline report."""
    record = _common(report, "baseline_run", app_version)
    record.update({
        "mode": report.get("mode", "split"),
        "horizon_bars": report.get("horizon_bars"),
        "folds_count": report.get("folds_count", 0),
        "rows_total": report.get("rows_total"),
        "labeled_rows": report.get("labeled_rows"),
        "test_rows": report.get("test_rows"),
        "train_majority": report.get("train_majority"),
        "strategies": {
            name: _strategy_summary(metrics)
            for name, metrics in (report.get("strategies") or {}).items()
        },
    })
    return record


def build_horizon_record(report: dict, *, app_version=None) -> dict:
    """Journal payload for one horizon-comparison report."""
    record = _common(report, "horizon_comparison", app_version)
    record.update({
        "mode": report.get("mode"),
        "folds_count": report.get("folds_count"),
        "horizons": copy.deepcopy(report.get("horizons")),
        "comparisons": copy.deepcopy(report.get("comparisons")),
    })
    return record


def build_labels_record(report: dict, *, app_version=None) -> dict:
    """Journal payload for one triple-barrier labeling summary."""
    record = _common(report, "triple_barrier_labels", app_version)
    record.update({
        "labels_version": report.get("version"),
        "tp_mult": report.get("tp_mult"),
        "sl_mult": report.get("sl_mult"),
        "vertical_bars": report.get("vertical_bars"),
        "rows_total": report.get("rows_total"),
        "labeled_rows": report.get("labeled_rows"),
        "counts": copy.deepcopy(report.get("counts")),
        "counts_pct": copy.deepcopy(report.get("counts_pct")),
        "excluded": copy.deepcopy(report.get("excluded")),
    })
    return record


def build_per_bar_record(report: dict, *, app_version=None) -> dict:
    """Journal payload for one per-bar prediction run (PRED-002 core)."""
    record = _common(report, "per_bar_predictions", app_version)
    record.update({
        "mode": report.get("mode", "per_bar_predictions"),
        "strategy": report.get("strategy"),
        "models": report.get("models"),
        "recorded_by_model": report.get("recorded_by_model"),
        "horizon_bars": report.get("horizon_bars"),
        "rows_total": report.get("rows_total"),
        "labeled_rows": report.get("labeled_rows"),
        "train_rows": report.get("train_rows"),
        "test_rows": report.get("test_rows"),
        "scored": report.get("scored"),
        "skipped_unusable": report.get("skipped_unusable"),
        "correct": report.get("correct"),
        "accuracy_pct": report.get("accuracy_pct"),
        "brier_score": report.get("brier_score"),
        "expected_calibration_error": report.get("expected_calibration_error"),
        # CAL-001 completion (0.2.11): split-half Platt report (AI1 pairs).
        "calibration_correction": copy.deepcopy(report.get("calibration_correction")),
        # AI4 (0.2.34): підсумок відстані — у журнал прогонів поруч із записом.
        "regression": copy.deepcopy(report.get("regression")),
        # AI5 (0.2.36): підсумок спільної 1m+5m моделі (шанс + очікуваний %).
        "multi": copy.deepcopy(report.get("multi")),
        "predictions_recorded": report.get("predictions_recorded", 0),
    })
    return record


def build_live_record(report: dict, *, app_version=None) -> dict:
    """Journal payload for one live-prediction run (PRED-002 live layer)."""
    record = _common(report, "live_predictions", app_version)
    record.update({
        "source": report.get("source"),
        "mode": report.get("mode", "live_predictions"),
        "strategy": report.get("strategy"),
        "horizon_bars": report.get("horizon_bars"),
        "train_rows": report.get("train_rows"),
        "live_bars": report.get("live_bars"),
        "skipped_unusable": report.get("skipped_unusable"),
        "predicted_new": report.get("predicted_new"),
        "resolved": report.get("resolved"),
        "pending_total": report.get("pending_total"),
        "predictions_recorded": report.get("predictions_recorded", 0),
    })
    return record


def build_triple_barrier_model_record(report: dict, *, app_version=None) -> dict:
    """Journal payload for one triple-barrier model run (LABEL-001 model)."""
    record = _common(report, "triple_barrier_model", app_version)
    record.update({
        "mode": report.get("mode", "triple_barrier_model"),
        "strategy": report.get("strategy"),
        "target": report.get("target"),
        "labels_version": report.get("labels_version"),
        "tp_mult": report.get("tp_mult"),
        "sl_mult": report.get("sl_mult"),
        "vertical_bars": report.get("vertical_bars"),
        "model_rows": report.get("model_rows"),
        # RA-22 (0.2.51): точність моделі міток читається разом із часткою
        # вирішальних барів, на яких вона порахована, — і в журналі PRED-001.
        "decisive_rows": report.get("decisive_rows"),
        "decisive_share_pct": report.get("decisive_share_pct"),
        "excluded_timeout_rows": report.get("excluded_timeout_rows"),
        "excluded_ambiguous_rows": report.get("excluded_ambiguous_rows"),
        "train_rows": report.get("train_rows"),
        "embargo_rows": report.get("embargo_rows"),
        "test_rows": report.get("test_rows"),
        "scored": report.get("scored"),
        "correct": report.get("correct"),
        "accuracy_pct": report.get("accuracy_pct"),
        "majority_accuracy_pct": report.get("majority_accuracy_pct"),
        "brier_score": report.get("brier_score"),
        "forest_scored": report.get("forest_scored"),
        "forest_correct": report.get("forest_correct"),
        "forest_accuracy_pct": report.get("forest_accuracy_pct"),
        "forest_brier_score": report.get("forest_brier_score"),
        "expected_calibration_error": report.get("expected_calibration_error"),
        "counts": copy.deepcopy(report.get("counts")),
    })
    return record


def build_backtest_record(report: dict, *, app_version=None) -> dict:
    """Journal payload for one backtest run (BACKTEST-001 core)."""
    record = _common(report, "backtest_run", app_version)
    record.update({
        "mode": report.get("mode", "backtest"),
        "strategy": report.get("strategy"),
        "backtest_version": report.get("backtest_version"),
        # RA-20 (0.2.51): межа float64-точність фіксується разом із цифрами.
        "arithmetic": report.get("arithmetic"),
        "precision_note": report.get("precision_note"),
        "fee_rate_each_side": report.get("fee_rate_each_side"),
        "initial_cash": report.get("initial_cash"),
        "final_equity": report.get("final_equity"),
        "total_return_pct": report.get("total_return_pct"),
        "buy_hold_return_pct": report.get("buy_hold_return_pct"),
        "trades": report.get("trades"),
        "wins": report.get("wins"),
        "losses": report.get("losses"),
        "fees_paid": report.get("fees_paid"),
        "max_drawdown_pct": report.get("max_drawdown_pct"),
        "exposure_pct": report.get("exposure_pct"),
        "model": report.get("model"),
        "horizon_bars": report.get("horizon_bars"),
        # BACKTEST-002 (0.1.107): відбиток даних — повторний прогін на тих
        # самих даних дає той самий відбиток і ті самі цифри.
        "data_sha256": report.get("data_sha256"),
        "source_sha256": report.get("source_sha256"),
        "stop_loss_pct": report.get("stop_loss_pct"),
        "take_profit_pct": report.get("take_profit_pct"),
        "barrier_exits": report.get("barrier_exits"),
        "ambiguous_exits": report.get("ambiguous_exits"),
        "bars": report.get("bars"),
        "retrains": report.get("retrains"),
        "test_bars": report.get("test_bars"),
    })
    return record


class PredictionJournalStore:
    """Append-only JSONL journal under ``<data_dir>/prediction_journal/``."""

    def __init__(self, data_dir: str | Path) -> None:
        self._path = Path(data_dir).expanduser() / "prediction_journal" / "journal.jsonl"
        self._lock = threading.Lock()
        # DIAG-001 (27.12): stat-кеш розпарсених записів. Раніше КОЖЕН
        # status()/append() перечитував і_fingerprint-валідував весь журнал
        # арени; predictions/status і звірка кличуть status() регулярно,
        # і на великому журналі це секунди під локом на старті (разом із
        # prediction_log.status — за межами IPC-бюджетів 8/30 с).
        self._cache_stat: tuple[int, int] | None = None
        self._cache_records: list[dict] | None = None
        self._cache_invalid: int = 0
        # DIAG-001d: дисковий статус-кеш (count/invalid/хвіст): холодний
        # старт віддає status() без повного скану журналу арени.
        self._status_cache_path = self._path.with_suffix(".status.json")
        # DIAG-001r (0.2.88): кеш готового реєстру експериментів за stat
        # журналу — повторні виклики (сторінка «Битва AI» + оновлення)
        # не перегруповують усі записи щоразу.
        self._registry_cache_stat: tuple[int, int] | None = None
        self._registry_cache_result: dict | None = None

    @property
    def path(self) -> Path:
        return self._path

    def _file_stat_key(self) -> tuple[int, int]:
        try:
            stat = self._path.stat()
        except OSError:
            return (-1, -1)
        return (stat.st_size, stat.st_mtime_ns)

    def _read_records(self) -> tuple[list[dict], int]:
        """Valid records in order + count of damaged lines (stat-cached)."""
        stat_key = self._file_stat_key()
        if self._cache_records is not None and self._cache_stat == stat_key:
            return list(self._cache_records), self._cache_invalid
        if stat_key == (-1, -1):
            self._cache_stat = stat_key
            self._cache_records = []
            self._cache_invalid = 0
            return [], 0
        records: list[dict] = []
        invalid = 0
        # RA-16: очікуваний хвіст ланцюга — record_id попереднього
        # валідного запису ("" для першого). Legacy-записи без поля
        # приймаються (старі журнали), але ланцюг далі ведеться від них.
        # DIAG-001b: стрімінг рядок за рядком — раніше read_text +
        # splitlines тримали 2–3 копії всього файлу в RAM на кожен виклик.
        expected_prev = ""
        with self._path.open("rb") as handle:
            for raw in handle:
                for line in raw.decode("utf-8").splitlines():
                    if not line.strip():
                        invalid += 1
                        continue
                    try:
                        record = json.loads(line)
                    except ValueError:
                        invalid += 1
                        continue
                    if not isinstance(record, dict) or not self._record_valid(record):
                        invalid += 1
                        continue
                    if record.get("seq") != len(records) + 1:
                        invalid += 1
                        continue
                    chain_prev = record.get("prev_fingerprint")
                    if chain_prev is not None and chain_prev != expected_prev:
                        invalid += 1
                        continue
                    records.append(record)
                    expected_prev = record["record_id"]
        if self._file_stat_key() == stat_key and len(records) <= _JOURNAL_CACHE_MAX:
            self._cache_stat = stat_key
            self._cache_records = records
            self._cache_invalid = invalid
        return list(records), invalid

    @staticmethod
    def _record_valid(record: dict) -> bool:
        record_id = record.get("record_id")
        if not isinstance(record_id, str) or not record_id:
            return False
        if not isinstance(record.get("seq"), int) or isinstance(record.get("seq"), bool):
            return False
        body = {key: value for key, value in record.items() if key != "record_id"}
        try:
            return _fingerprint(body) == record_id
        except (TypeError, ValueError):
            return False

    def append(self, record: dict) -> dict:
        """Append one record; returns the stored record with seq/record_id.

        Refuses (PredictionJournalError) when the record is malformed or
        the existing journal already contains damaged lines.
        """
        if not isinstance(record, dict):
            raise PredictionJournalError("Запис журналу прогнозів має бути об’єктом.")
        for field in ("kind", "symbol", "interval"):
            if not isinstance(record.get(field), str) or not record.get(field):
                raise PredictionJournalError(
                    f"Запис журналу прогнозів: обов’язкове поле {field} відсутнє або не текст.")
        try:
            stored_body = json.loads(_canonical(record))
        except (TypeError, ValueError) as exc:
            raise PredictionJournalError(
                f"Запис журналу прогнозів не серіалізується в JSON: {exc}") from exc
        with self._lock:
            # DIAG-001g: seq/prev/invalid — з дискового статус-кешу того
            # самого stat (SHA-256 цілісності), коли він є. Раніше КОЖЕН
            # append перечитував і fingerprint-валідував увесь журнал
            # арени; понад стелю кешу записів — на кожен append масового
            # прогону (сотні монет), під локом.
            pre_stat = self._file_stat_key()
            records = None
            disk = self._load_disk_status()
            if disk is not None:
                count, invalid, tail = disk
                prev_id = tail[-1].get("record_id") if tail else ""
                if count > 0 and not isinstance(prev_id, str):
                    disk = None  # хвіст без record_id — чесний повний скан
                else:
                    records_count = count
            if disk is None:
                records, invalid = self._read_records()
                records_count = len(records)
                tail = records[-_MAX_STATUS_RECORDS:]
                prev_id = records[-1]["record_id"] if records else ""
            if invalid:
                raise PredictionJournalError(
                    f"Журнал прогнозів містить пошкоджені рядки ({invalid}) — "
                    "дописування зупинено, щоб не подовжувати биту історію. "
                    "Надішліть цей текст розробнику.")
            stored_body["seq"] = records_count + 1
            stored_body["prev_fingerprint"] = prev_id
            stored_body["recorded_at"] = datetime.now(timezone.utc).isoformat()
            stored = {**stored_body, "record_id": _fingerprint(stored_body)}
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with self._path.open("a", encoding="utf-8") as handle:
                handle.write(_canonical(stored) + "\n")
                handle.flush()
                os.fsync(handle.fileno())
            # DIAG-001: кеш подовжуємо щойно записаним валідним записом;
            # понад стелю кеш скидаємо, наступне читання просканує файл.
            # DIAG-001g (дискова гілка): пам'ятний кеш подовжуємо лише
            # якщо він був валідний для pre-append stat.
            if records is not None:
                if len(records) <= _JOURNAL_CACHE_MAX:
                    self._cache_records = [*records, stored]
                    self._cache_stat = self._file_stat_key()
                    self._cache_invalid = invalid
                else:
                    self._cache_records = None
                    self._cache_stat = None
            elif self._cache_records is not None and self._cache_stat == pre_stat:
                if len(self._cache_records) + 1 <= _JOURNAL_CACHE_MAX:
                    self._cache_records.append(stored)
                    self._cache_stat = self._file_stat_key()
                    self._cache_invalid = invalid
                else:
                    self._cache_records = None
                    self._cache_stat = None
            # DIAG-001d: дисковий статус-кеш оновлюємо тим самим записом —
            # холодний старт після цього append'у не сканує журнал.
            self._persist_disk_status(
                records_count + 1, invalid, (tail + [stored])[-_MAX_STATUS_RECORDS:])
            return stored

    def _symbol_runs_and_latest(self, records: list[dict]) -> tuple[dict[str, int], dict[str, dict]]:
        """(лічильник прогонів, останній backtest) по символах за один прохід."""
        runs: dict[str, int] = {}
        latest: dict[str, dict] = {}
        for record in records:
            symbol = record.get("symbol")
            if isinstance(symbol, str) and symbol:
                runs[symbol] = runs.get(symbol, 0) + 1
                if record.get("kind") == "backtest_run":
                    latest[symbol] = {
                        field: record.get(field) for field in self.BACKTEST_SUMMARY_FIELDS
                    }
        return runs, latest

    def per_symbol_runs(self) -> dict[str, int]:
        """Evaluation-run counts per symbol over the WHOLE journal (0.1.93).

        ``status()`` deliberately caps the returned records at the last
        ``_MAX_STATUS_RECORDS``; statistics need every record counted.
        """
        with self._lock:
            records, _invalid = self._read_records()
        runs, _latest = self._symbol_runs_and_latest(records)
        return runs

    def symbols_snapshot(self) -> tuple[dict[str, int], dict[str, dict], int]:
        """DIAG-001k: (runs, latest_backtests, invalid) одним читанням журналу.

        Сторінка «Статистика монет» раніше тричі читала журнал (runs +
        latest + status-invalid) — на холодному старті кожне читання
        валідне, і сумарний час саме це і був. Тепер одне читання під
        локом віддає всі три агрегати.
        """
        with self._lock:
            records, invalid = self._read_records()
        runs, latest = self._symbol_runs_and_latest(records)
        return runs, latest, invalid

    # STAT-001 (0.1.105): fields of a journal backtest_run shown per coin.
    BACKTEST_SUMMARY_FIELDS = (
        "seq", "recorded_at", "strategy", "model", "horizon_bars", "interval",
        "total_return_pct", "buy_hold_return_pct", "final_equity", "trades",
        "wins", "fees_paid", "max_drawdown_pct", "exposure_pct",
        "data_sha256", "source_sha256",
        "stop_loss_pct", "take_profit_pct", "barrier_exits", "ambiguous_exits",
    )

    def latest_backtests_by_symbol(self) -> dict[str, dict]:
        """Newest backtest_run summary per symbol over the WHOLE journal."""
        with self._lock:
            records, _invalid = self._read_records()
        _runs, latest = self._symbol_runs_and_latest(records)
        return latest

    def _load_disk_status(self):
        """Caller holds _lock. (count, invalid, tail) із дискового кешу для
        поточного stat журналу, або None (нема кешу/застарів/підправлено)."""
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
            count = int(payload["count"])
            invalid = int(payload["invalid_lines"])
            tail = payload["tail"]
        except (KeyError, TypeError, ValueError):
            return None
        if count < 0 or invalid < 0 or not isinstance(tail, list) \
                or len(tail) != min(_MAX_STATUS_RECORDS, count) \
                or any(not isinstance(record, dict) for record in tail):
            return None
        return count, invalid, tail

    def _persist_disk_status(self, count: int, invalid: int, tail: list[dict]) -> None:
        """Caller holds _lock. Best-effort запис дискового статус-кешу."""
        stat_key = self._file_stat_key()
        payload = {"size": stat_key[0], "mtime_ns": stat_key[1],
                   "count": count, "invalid_lines": invalid, "tail": tail}
        payload["sha256"] = _fingerprint(payload)
        tmp_path = self._status_cache_path.parent / (self._status_cache_path.name + ".tmp")
        try:
            tmp_path.write_text(
                json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
                encoding="utf-8")
            os.replace(tmp_path, self._status_cache_path)
        except OSError:
            pass

    def status(self, limit: int = _MAX_STATUS_RECORDS) -> dict:
        with self._lock:
            # DIAG-001d: пам'ять (stat-кеш) або диск (той самий stat) —
            # status() без перечитування/валідації всього журналу.
            if self._cache_records is not None \
                    and self._cache_stat == self._file_stat_key():
                return {
                    "count": len(self._cache_records),
                    "invalid_lines": self._cache_invalid,
                    "records": self._cache_records[-limit:] if limit > 0 else [],
                }
            disk = self._load_disk_status()
            if disk is not None:
                count, invalid, tail = disk
                return {
                    "count": count,
                    "invalid_lines": invalid,
                    "records": tail[-limit:] if limit > 0 else [],
                }
            records, invalid = self._read_records()
            self._persist_disk_status(
                len(records), invalid, records[-_MAX_STATUS_RECORDS:])
        return {
            "count": len(records),
            "invalid_lines": invalid,
            "records": records[-limit:] if limit > 0 else [],
        }

    def experiment_registry(self) -> dict:
        """STAT-002 (0.2.12): every experiment ever run, negatives included.

        The journal already refuses to forget; this registry makes the
        full history browsable per experiment (kind × symbol × strategy):
        how many runs, the best and worst result, and how many runs were
        NEGATIVE by that run's own honest criterion (advantage verdict
        NOT_CONFIRMED / accuracy below the majority or 50% line /
        negative backtest return). Cherry-picking becomes visible: an
        experiment with 30 runs and 29 negatives cannot pose as a win.
        """
        with self._lock:
            stat_key = self._file_stat_key()
            # DIAG-001r (0.2.88): готовий реєстр для незмінного журналу
            # віддається з кешу — без перегрупування всіх записів.
            if self._registry_cache_result is not None \
                    and self._registry_cache_stat == stat_key:
                return self._registry_cache_result
            records, invalid = self._read_records()
            grouped: dict[tuple, dict] = {}
            for record in records:
                for key, metric_label, metric, negative in _experiment_entries(record):
                    row = grouped.get(key)
                    if row is None:
                        row = {
                            "kind": key[0], "symbol": key[1], "interval": key[2],
                            "strategy": key[3], "variant": key[4],
                            "runs": 0, "negative_runs": 0,
                            "metric_label": metric_label,
                            "best_pct": None, "worst_pct": None,
                            "first_seq": record.get("seq"), "last_seq": record.get("seq"),
                        }
                        grouped[key] = row
                    row["runs"] += 1
                    if negative:
                        row["negative_runs"] += 1
                    if isinstance(metric, (int, float)) and not isinstance(metric, bool):
                        value = float(metric)
                        row["best_pct"] = value if row["best_pct"] is None else max(row["best_pct"], value)
                        row["worst_pct"] = value if row["worst_pct"] is None else min(row["worst_pct"], value)
                    row["last_seq"] = record.get("seq")
            experiments = sorted(
                grouped.values(),
                key=lambda r: (-r["runs"], r["kind"], r["symbol"], r["strategy"], r["variant"]))
            result = {
                "experiments": experiments,
                "totals": {
                    "experiments": len(experiments),
                    "journal_records": len(records),
                    "experiment_runs": sum(row["runs"] for row in experiments),
                    "negative_runs": sum(row["negative_runs"] for row in experiments),
                    "experiments_with_negatives": sum(
                        1 for row in experiments if row["negative_runs"] > 0),
                    "invalid_lines": invalid,
                },
                "invalid_lines": invalid,
            }

            self._registry_cache_stat = stat_key
            self._registry_cache_result = result
            return result

def _experiment_entries(record: dict):
    """Yield (key, metric_label, metric_pct|None, negative|None) per record.

    ``negative`` is judged by the run's OWN criterion, never invented:
    ML-004 verdict for probabilistic strategies, the 50%/majority line
    for rules and per-bar summaries, negative return for backtests.
    Run kinds without a comparable metric still register their runs.
    """
    kind = record.get("kind")
    symbol = record.get("symbol") or ""
    interval = record.get("interval") or ""

    def _num(value):
        return float(value) if isinstance(value, (int, float)) \
            and not isinstance(value, bool) else None

    if kind == "baseline_run":
        variant = f"{record.get('mode') or 'split'} · горизонт {record.get('horizon_bars')}"
        for name, metrics in (record.get("strategies") or {}).items():
            if not isinstance(metrics, dict):
                continue
            accuracy = _num(metrics.get("accuracy_pct"))
            verdict = metrics.get("advantage_verdict")
            if verdict == "ADVANTAGE_NOT_CONFIRMED":
                negative = True
            elif verdict == "ADVANTAGE_CONFIRMED":
                negative = False
            else:  # rules carry no verdict: below coin-flip is negative
                negative = accuracy is not None and accuracy < 50.0
            yield (kind, symbol, interval, str(name), variant), \
                "точність, %", accuracy, negative
    elif kind == "backtest_run":
        strategy = str(record.get("strategy") or "")
        variant = f"{record.get('model') or 'правило'} · горизонт {record.get('horizon_bars')}"
        total = _num(record.get("total_return_pct"))
        yield (kind, symbol, interval, strategy, variant), \
            "дохідність, %", total, (total is not None and total < 0.0)
    elif kind == "per_bar_predictions":
        variant = f"горизонт {record.get('horizon_bars')}"
        accuracy = _num(record.get("accuracy_pct"))
        yield (kind, symbol, interval, str(record.get("strategy") or "logistic"), variant), \
            "точність, %", accuracy, (accuracy is not None and accuracy < 50.0)
    elif kind == "triple_barrier_model":
        variant = f"вертикаль {record.get('vertical_bars')}"
        majority = _num(record.get("majority_accuracy_pct"))
        accuracy = _num(record.get("accuracy_pct"))
        strategy = str(record.get("strategy") or "logistic")
        yield (kind, symbol, interval, strategy, variant), "точність, %", accuracy, (
            accuracy is not None and majority is not None and accuracy <= majority)
        forest_accuracy = _num(record.get("forest_accuracy_pct"))
        if forest_accuracy is not None:
            yield (kind, symbol, interval, f"{strategy} (forest)", variant), \
                "точність, %", forest_accuracy, (
                    majority is not None and forest_accuracy <= majority)
    else:
        variant = str(record.get("mode") or "")
        yield (kind, symbol, interval, str(record.get("strategy") or ""), variant), \
            "—", None, None
