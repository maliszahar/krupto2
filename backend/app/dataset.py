"""Dataset validation/build over verified Parquet (Stage 07 step 3, DATA-003).

A *dataset* here is a versioned, point-in-time snapshot descriptor: the
list of Parquet series it was built from (with their manifest SHA-256),
the validation verdict per series, and an optional ``as_of`` cut. The
Parquet files themselves are not copied — the manifest pins them by
checksum, so a dataset id identifies exact bytes forever.

Validation re-checks, on the verified Parquet columns, everything the
later feature stages will rely on:

- schema: the eight expected columns, nothing missing;
- prices finite and positive, volume finite and non-negative;
- OHLC ranges (``low <= open/close <= high``);
- candle grid: ``close_time_ms == open_time_ms + step - 1``, strictly
  increasing open times, gaps counted as missing grid steps;
- point-in-time: ``received_at >= close_time_ms`` for every row — a
  candle received before it closed would be look-ahead (TIME-001);
- ``as_of`` slice: only rows with ``received_at <= as_of`` are included,
  the excluded count is reported honestly.

Verdicts: ``OK`` (no problems), ``DEGRADED`` (valid candles but gaps),
``INVALID`` (broken values — the series must not train anything),
``ERROR`` (the Parquet could not even be loaded/verified),
``SKIPPED`` (0.2.33: no Parquet for this interval in an ALL build — the
series is auto-excluded from the dataset, like a per-interval blacklist;
NOT an error, and it heals itself if the Parquet ever appears).
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import threading
from datetime import datetime, timezone
from pathlib import Path

from .features import FEATURE_NAMES, FeatureError, compute_features, feature_completeness
from .history import INTERVALS_MS
from .labels import (
    DEFAULT_SL_MULT,
    DEFAULT_TP_MULT,
    DEFAULT_VERTICAL_BARS,
    LABEL_NAMES,
    LABEL_VERSION,
    LabelError,
    empty_label_summary,
    label_columns,
    summarize_triple_barrier,
)
from .market import is_usdt_pair
from .parquet_store import ParquetError, ParquetStore, pylist_columns

logger = logging.getLogger(__name__)

EXPECTED_COLUMNS = (
    "open_time_ms", "close_time_ms", "open", "high", "low", "close",
    "volume", "received_at",
)
DATASET_FORMAT = "stage07-data003-v1"
_MAX_REPORTED_ISSUES = 20


class DatasetError(ValueError):
    """A dataset build/status request violates the DATA-003 policy."""


def _received_at_ms(value) -> int | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return int(value.timestamp() * 1000)
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def validate_columns(symbol: str, interval: str, columns: dict) -> dict:
    """Validate one series' columns (plain lists) and return the report row.

    Pure function — no I/O — so every verdict branch is unit-testable
    without touching disk. ``columns`` maps column name to a list; values
    may be int/float/datetime/None.
    """
    step = INTERVALS_MS[interval]
    counts = {
        "non_finite": 0, "bad_price": 0, "bad_volume": 0, "ohlc_range": 0,
        "close_time_mismatch": 0, "received_before_close": 0,
        "missing_received_at": 0, "non_monotonic": 0, "irregular_spacing": 0,
        "off_grid": 0,
    }
    issues: list[str] = []

    def note(code: str) -> None:
        if code not in issues:
            issues.append(code)

    missing_columns = [c for c in EXPECTED_COLUMNS if c not in columns]
    if missing_columns:
        return {
            "symbol": symbol, "interval": interval, "status": "INVALID",
            "rows": 0, "sha256": None, "source_sha256": None,
            "first_open_time_ms": None, "last_open_time_ms": None,
            "expected_rows": 0, "missing_steps": 0, "coverage_pct": 0.0,
            "issue_counts": counts,
            "issues": [f"Відсутні колонки: {', '.join(missing_columns)}"][:_MAX_REPORTED_ISSUES],
            "excluded_after_as_of": 0,
        }

    opens = columns["open_time_ms"]
    closes = columns["close_time_ms"]
    open_p = columns["open"]
    high_p = columns["high"]
    low_p = columns["low"]
    close_p = columns["close"]
    volume = columns["volume"]
    received = columns["received_at"]
    rows = len(opens)

    missing_steps = 0
    for i in range(rows):
        o, h, l, c, v = open_p[i], high_p[i], low_p[i], close_p[i], volume[i]
        values = (o, h, l, c, v)
        if any(not isinstance(x, (int, float)) or not math.isfinite(float(x)) for x in values):
            counts["non_finite"] += 1
            note("non_finite")
        else:
            if min(float(o), float(h), float(l), float(c)) <= 0:
                counts["bad_price"] += 1
                note("bad_price")
            if float(v) < 0:
                counts["bad_volume"] += 1
                note("bad_volume")
            if float(l) > min(float(o), float(c)) or float(h) < max(float(o), float(c)) or float(h) < float(l):
                counts["ohlc_range"] += 1
                note("ohlc_range")
        if opens[i] % step != 0:
            counts["off_grid"] += 1
            note("off_grid")
        if closes[i] - opens[i] + 1 != step:
            counts["close_time_mismatch"] += 1
            note("close_time_mismatch")
        received_ms = _received_at_ms(received[i])
        if received_ms is None:
            counts["missing_received_at"] += 1
            note("missing_received_at")
        elif received_ms < closes[i]:
            counts["received_before_close"] += 1
            note("received_before_close")
        if i:
            diff = opens[i] - opens[i - 1]
            if diff <= 0:
                counts["non_monotonic"] += 1
                note("non_monotonic")
            elif diff % step != 0:
                counts["irregular_spacing"] += 1
                note("irregular_spacing")
            else:
                missing_steps += diff // step - 1

    expected_rows = 0
    if rows:
        span_steps = (opens[-1] - opens[0]) // step + 1 if opens[-1] >= opens[0] else rows
        expected_rows = max(span_steps, rows)
    coverage_pct = round(rows / expected_rows * 100, 2) if expected_rows else 0.0

    broken = any(counts[k] for k in (
        "non_finite", "bad_price", "bad_volume", "ohlc_range",
        "close_time_mismatch", "received_before_close",
        "missing_received_at", "non_monotonic", "irregular_spacing", "off_grid",
    ))
    if broken:
        status = "INVALID"
    elif missing_steps:
        status = "DEGRADED"
    else:
        status = "OK"

    labels = {
        "non_finite": "нескінченні/NaN значення",
        "bad_price": "ціни ≤ 0",
        "bad_volume": "від’ємний обсяг",
        "ohlc_range": "порушені OHLC межі",
        "close_time_mismatch": "close_time не відповідає інтервалу",
        "received_before_close": "received_at раніше за закриття свічки (look-ahead!)",
        "missing_received_at": "немає received_at",
        "non_monotonic": "час відкриття не зростає",
        "irregular_spacing": "нерівні кроки часової сітки",
        "off_grid": "час відкриття поза сіткою інтервалу",
    }
    issue_texts = [
        f"{labels[code]}: {counts[code]}" for code in issues if counts.get(code)
    ]
    if missing_steps:
        issue_texts.append(f"пропущено свічок за сіткою: {missing_steps}")

    return {
        "symbol": symbol, "interval": interval, "status": status,
        "rows": rows, "sha256": None, "source_sha256": None,
        "first_open_time_ms": opens[0] if rows else None,
        "last_open_time_ms": opens[-1] if rows else None,
        "expected_rows": expected_rows, "missing_steps": missing_steps,
        "coverage_pct": coverage_pct,
        "issue_counts": {k: v for k, v in counts.items() if v},
        "issues": issue_texts[:_MAX_REPORTED_ISSUES],
        "excluded_after_as_of": 0,
    }


def _overall_status(series: list[dict]) -> str:
    statuses = {s["status"] for s in series}
    if "INVALID" in statuses:
        return "INVALID"
    if "ERROR" in statuses:
        return "INCOMPLETE"
    if "DEGRADED" in statuses:
        return "DEGRADED"
    return "OK"


def _is_missing_parquet(message: str) -> bool:
    return "відсутній" in (message or "")


def _representative_errors(series: list[dict], limit: int = 3) -> list[dict]:
    """First REAL errors worth showing a human (0.2.33).

    Missing-Parquet series in an ALL build are SKIPPED, not ERROR, so
    they never crowd out a genuinely broken series here.
    """
    errors = [s for s in series if s.get("status") == "ERROR"]
    return [
        {"symbol": s["symbol"],
         "issue": s["issues"][0] if s.get("issues") else "невідома помилка"}
        for s in errors[:limit]
    ]


def _representative_skipped(series: list[dict], limit: int = 3) -> list[dict]:
    """First auto-excluded series (no Parquet for this interval)."""
    skipped = [s for s in series if s.get("status") == "SKIPPED"]
    return [
        {"symbol": s["symbol"],
         "issue": s["issues"][0] if s.get("issues") else "немає Parquet"}
        for s in skipped[:limit]
    ]


def _representative_degraded(series: list[dict], limit: int = 5) -> list[dict]:
    """DIAG-001r (0.2.88): серії з прогалинами на ймення — людина має
    бачити, ЯКІ монети дозбирати, а не лише їхню кількість."""
    degraded = [s for s in series if s.get("status") == "DEGRADED"]
    return [
        {"symbol": s.get("symbol"), "interval": s.get("interval"),
         "missing_steps": s.get("missing_steps", 0), "rows": s.get("rows", 0)}
        for s in degraded[:limit]
    ]


def _error_series_entry(symbol: str, interval: str, message: str,
                        status: str = "ERROR") -> dict:
    """One ERROR/SKIPPED series row: a bad series never sinks the build."""
    return {
        "symbol": symbol, "interval": interval, "status": status,
        "rows": 0, "sha256": None, "source_sha256": None,
        "first_open_time_ms": None, "last_open_time_ms": None,
        "expected_rows": 0, "missing_steps": 0, "coverage_pct": 0.0,
        "issue_counts": {}, "issues": [message],
        "excluded_after_as_of": 0,
        "features": {"names": list(FEATURE_NAMES), "rows_total": 0, "rows_complete": 0},
        "labels": empty_label_summary(0),
    }


class DatasetStore:
    """Versioned dataset manifests under ``<data_dir>/datasets/``."""

    def __init__(self, parquet_store: ParquetStore, data_dir: str | Path) -> None:
        self._parquet = parquet_store
        self._root = Path(data_dir).expanduser() / "datasets"
        self._lock = threading.RLock()

    def _validate_pair(self, symbol: str, interval: str) -> None:
        if symbol != "ALL" and not is_usdt_pair(symbol):
            raise DatasetError(
                f"Непідтримуваний символ датасету: {symbol!r}. Потрібна USDT-пара у форматі BTCUSDT або ALL."
            )
        if interval not in INTERVALS_MS:
            raise DatasetError(f"Непідтримуваний інтервал датасету: {interval!r}.")

    # -- build ---------------------------------------------------------------

    def build(self, symbols, interval: str, *, as_of_ms: int | None = None,
              single: bool = False) -> dict:
        """Validate the requested series and pin a versioned manifest."""
        self._validate_pair("ALL" if not single else symbols[0], interval)
        series: list[dict] = []
        for symbol in symbols:
            try:
                table = self._parquet.load(symbol, interval)
            except (ParquetError, OSError) as exc:
                if "pyarrow" in str(exc):
                    raise  # відсутня бібліотека — це 503 із підказкою SETUP.bat, не 422
                if single:
                    raise DatasetError(str(exc)) from exc
                # 0.2.33: відсутній Parquet для інтервалу (монета не
                # тягнеться саме на цьому інтервалі, напр. SNDKBUSDT 1h) —
                # це НЕ помилка: серія автоматично виключається з датасету
                # (SKIPPED, «чорний список» лише для цього інтервалу) і сама
                # повертається, щойно Parquet з'явиться. Справжні пошкодження
                # лишаються ERROR/INCOMPLETE.
                status = "SKIPPED" if _is_missing_parquet(str(exc)) else "ERROR"
                series.append(_error_series_entry(symbol, interval, str(exc), status=status))
                continue
            try:
                all_columns = pylist_columns(table)
                columns = {name: all_columns[name] for name in EXPECTED_COLUMNS}
                excluded = 0
                if as_of_ms is not None:
                    keep = []
                    for idx, value in enumerate(columns["received_at"]):
                        received_ms = _received_at_ms(value)
                        if received_ms is not None and received_ms <= as_of_ms:
                            keep.append(idx)
                        else:
                            excluded += 1
                    columns = {name: [vals[i] for i in keep] for name, vals in columns.items()}
                result = validate_columns(symbol, interval, columns)
                result["excluded_after_as_of"] = excluded
                if result["status"] in ("OK", "DEGRADED"):
                    # DATA-005: ознаки рахуються тією самою причинною функцією,
                    # що й онлайн-шлях; у маніфест іде лише повнота (сам ряд ознак
                    # детерміновано відновлюється з тих самих колонок).
                    feature_rows = compute_features(columns, step_ms=INTERVALS_MS[interval])
                    result["features"] = feature_completeness(feature_rows)
                    # LABEL-001: мітки лишаються з маніфестом тієї самої точної
                    # версії серії (підсумок без погорового списку; самі мітки
                    # детерміновано відновлюються з колонок і тих самих ознак).
                    try:
                        result["labels"] = summarize_triple_barrier(label_columns(
                            columns, step_ms=INTERVALS_MS[interval],
                            feature_rows=feature_rows))
                    except LabelError:
                        result["labels"] = empty_label_summary(result["rows"])
                        result["issues"] = [*result.get("issues", []),
                                            "Не вдалося порахувати triple-barrier мітки для серії."]
                else:
                    result["features"] = {
                        "names": list(FEATURE_NAMES),
                        "rows_total": result["rows"], "rows_complete": 0,
                    }
                    result["labels"] = empty_label_summary(result["rows"])
                entry = self._manifest_entry(symbol, interval)
                result["sha256"] = entry.get("sha256")
                result["source_sha256"] = entry.get("source_sha256")
                series.append(result)
            except (FeatureError, KeyError, TypeError, ValueError, OSError) as exc:
                logger.warning("Dataset series %s failed processing", symbol, exc_info=True)
                if single:
                    raise DatasetError(f"Серія {symbol} не пройшла обробку: {exc}") from exc
                series.append(_error_series_entry(                    symbol, interval, f"Помилка обробки серії: {exc}"))
                continue

        if not any(s["status"] not in ("ERROR", "SKIPPED") for s in series):
            failed = [s for s in series if s.get("status") in ("ERROR", "SKIPPED")]
            all_missing = bool(failed) and all(
                s["status"] == "SKIPPED"
                or any("відсутній" in issue for issue in s.get("issues", []))
                for s in failed
            )
            if all_missing:
                # Немає жодного експорту саме для цього інтервалу (типово:
                # дані/parquet є для іншого інтервалу) — кажемо прямо, які
                # інтервали наявні, замість списку відсутніх монет.
                try:
                    available = sorted({
                        str(e.get("interval"))
                        for e in self._parquet.status()["entries"]
                        if e.get("sha256") and e.get("interval")
                    })
                except Exception:
                    available = []
                have = ", ".join(available) if available else "немає жодного"
                raise DatasetError(
                    f"Немає жодної серії для інтервалу {interval}: жодного експортованого "
                    f"Parquet не знайдено (наявні експорти: {have}). Спочатку зберіть "
                    f"історію для інтервалу {interval} кнопками «Історія основних "
                    f"5 монет»/«Історія всього універсу», потім «Експорт у Parquet "
                    f"({interval})» і «Зібрати датасет» — або оберіть на графіку "
                    "інтервал, для якого експорт уже є."
                )
            reasons = [
                f"{item['symbol']}: {item['issue']}"
                for item in _representative_errors(series)
            ]
            hint = (" Перші причини: " + "; ".join(reasons) + ".") if reasons else ""
            raise DatasetError(
                "Немає жодної серії для датасету: жодну серію не вдалося "
                "завантажити чи обробити." + hint +
                f" Спершу натисніть «Експорт у Parquet ({interval})»; якщо помилка "
                "повторюється, надішліть цей текст розробнику."
            )

        label_counts = {name: 0 for name in LABEL_NAMES}
        label_excluded = {
            "missing_atr": 0, "zero_atr": 0,
            "insufficient_future": 0, "gap_in_lookahead": 0,
        }
        total_labeled_rows = 0
        for item in series:
            summary = item.get("labels") or {}
            total_labeled_rows += int(summary.get("labeled_rows") or 0)
            counts = summary.get("counts") or {}
            for name in LABEL_NAMES:
                label_counts[name] += int(counts.get(name) or 0)
            excluded = summary.get("excluded") or {}
            for key in label_excluded:
                label_excluded[key] += int(excluded.get(key) or 0)
        label_counts_pct = {
            name: (round(label_counts[name] / total_labeled_rows * 100, 2)
                   if total_labeled_rows else 0.0)
            for name in LABEL_NAMES
        }
        label_params = {
            "tp_mult": DEFAULT_TP_MULT,
            "sl_mult": DEFAULT_SL_MULT,
            "vertical_bars": DEFAULT_VERTICAL_BARS,
        }

        identity = {
            "format": DATASET_FORMAT, "interval": interval, "as_of_ms": as_of_ms,
            "labels": {"version": LABEL_VERSION, **label_params},
            "series": [
                {"symbol": s["symbol"], "sha256": s["sha256"], "rows": s["rows"]}
                for s in series
            ],
        }
        dataset_id = hashlib.sha256(
            json.dumps(identity, sort_keys=True).encode("utf-8")
        ).hexdigest()[:16]

        report = {
            "dataset_id": dataset_id,
            "format": DATASET_FORMAT,
            "interval": interval,
            "as_of_ms": as_of_ms,
            "built_at": datetime.now(timezone.utc).isoformat(),
            "status": _overall_status(series),
            "series_count": len(series),
            "ok_count": sum(1 for s in series if s["status"] == "OK"),
            "degraded_count": sum(1 for s in series if s["status"] == "DEGRADED"),
            "invalid_count": sum(1 for s in series if s["status"] == "INVALID"),
            "error_count": sum(1 for s in series if s["status"] == "ERROR"),
            "skipped_count": sum(1 for s in series if s["status"] == "SKIPPED"),
            "total_rows": sum(s["rows"] for s in series),
            "total_missing_steps": sum(s["missing_steps"] for s in series),
            "total_excluded_after_as_of": sum(s["excluded_after_as_of"] for s in series),
            "total_feature_rows": sum(s["features"]["rows_complete"] for s in series),
            "label_version": LABEL_VERSION,
            "label_params": label_params,
            "total_labeled_rows": total_labeled_rows,
            "label_counts": label_counts,
            "label_counts_pct": label_counts_pct,
            "label_excluded": label_excluded,
            "first_errors": _representative_errors(series),
            "first_skipped": _representative_skipped(series),
            "first_degraded": _representative_degraded(series),
            "series": series,
        }
        with self._lock:
            self._root.mkdir(parents=True, exist_ok=True)
            path = self._root / f"dataset_{dataset_id}.json"
            tmp_path = path.with_suffix(".json.tmp")
            tmp_path.write_text(
                json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True),
                encoding="utf-8",
            )
            os.replace(tmp_path, path)
        return report

    def _manifest_entry(self, symbol: str, interval: str) -> dict:
        return self._parquet.manifest_entry(symbol, interval)

    # -- status ---------------------------------------------------------------

    def status(self) -> dict:
        datasets: list[dict] = []
        if self._root.exists():
            for path in sorted(self._root.glob("dataset_*.json")):
                try:
                    raw = json.loads(path.read_text(encoding="utf-8"))
                except (ValueError, OSError):
                    continue
                if not isinstance(raw, dict) or raw.get("format") != DATASET_FORMAT:
                    continue
                datasets.append({
                    "dataset_id": raw.get("dataset_id"),
                    "interval": raw.get("interval"),
                    "as_of_ms": raw.get("as_of_ms"),
                    "built_at": raw.get("built_at"),
                    "status": raw.get("status"),
                    "series_count": raw.get("series_count"),
                    "ok_count": raw.get("ok_count"),
                    "degraded_count": raw.get("degraded_count"),
                    "invalid_count": raw.get("invalid_count"),
                    "error_count": raw.get("error_count"),
                    "skipped_count": raw.get("skipped_count", 0),
                    "total_rows": raw.get("total_rows"),
                    "total_missing_steps": raw.get("total_missing_steps"),
                    "total_feature_rows": raw.get("total_feature_rows"),
                    "label_version": raw.get("label_version"),
                    "label_params": raw.get("label_params"),
                    "total_labeled_rows": raw.get("total_labeled_rows"),
                    "label_counts": raw.get("label_counts"),
                    "label_counts_pct": raw.get("label_counts_pct"),
                    "label_excluded": raw.get("label_excluded"),
                    "first_errors": raw.get("first_errors", []),
                    "first_skipped": raw.get("first_skipped", []),
                    "first_degraded": raw.get("first_degraded", []),
                    "degraded_series": [
                        {"symbol": s.get("symbol"), "interval": s.get("interval"),
                         "missing_steps": s.get("missing_steps", 0),
                         "rows": s.get("rows", 0)}
                        for s in (raw.get("series") or [])
                        if isinstance(s, dict) and s.get("status") == "DEGRADED"
                    ][:100],
                })
        datasets.sort(key=lambda d: str(d.get("built_at") or ""), reverse=True)
        return {"datasets": datasets[:50], "count": len(datasets)}
