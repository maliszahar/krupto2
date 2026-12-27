"""Parquet export of the JSONL candle history (Stage 07 step 2).

The append-only JSONL files managed by :mod:`backend.app.history` stay the
exact source of truth (decimal text, conflict/dedupe policy). This module
derives columnar Parquet files — one per symbol+interval — for fast
analytical reads by later stages (dataset builds, baselines, ML):

- Prices/volume become ``float64`` (standard for numeric features); the
  exact decimal text remains in JSONL, so nothing is lost.
- ``received_at`` is stored as UTC timestamp — it doubles as
  ``available_at``: a candle may only be used by a model after the moment
  it was received (point-in-time discipline, TIME-001).
- Each Parquet file records the SHA-256 of its JSONL source in schema
  metadata and in ``parquet_manifest.json``; status reports ``stale``
  when the JSONL moved on after the export, and ``checksum_ok`` when the
  Parquet bytes still match the manifest.
- Exports respect the same disk budget as the JSONL store: writing a
  file that pushes history+parquet over the limit removes it again.

``pyarrow`` is imported lazily: installations that predate this step keep
running the whole app; only the Parquet endpoints answer 503 until
``SETUP.bat`` installs the updated lock file.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .history import INTERVALS_MS, HistoryError, HistoryStore
from .market import SYMBOLS, is_usdt_pair


class ParquetError(ValueError):
    """A Parquet export/read violates the storage policy."""


def _load_pyarrow():
    try:
        import pyarrow as pa
        import pyarrow.parquet as pq
    except ImportError as exc:
        raise ParquetError(
            "Бібліотеку pyarrow не встановлено. Запустіть SETUP.bat один раз, "
            "щоб встановити оновлені залежності, і перезапустіть програму."
        ) from exc
    return pa, pq


def _schema():
    pa, _pq = _load_pyarrow()
    return pa.schema([
        ("open_time_ms", pa.int64()),
        ("close_time_ms", pa.int64()),
        ("open", pa.float64()),
        ("high", pa.float64()),
        ("low", pa.float64()),
        ("close", pa.float64()),
        ("volume", pa.float64()),
        ("received_at", pa.timestamp("us", tz="UTC")),
    ])


_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def pylist_columns(table) -> dict[str, list]:
    """{column: python list} without pyarrow timezone localization.

    ``received_at`` is tz-aware; on Windows without the ``tzdata``
    package pyarrow raises "The zoneinfo module or pytz package must
    be installed" when converting it via ``to_pylist()`` (confirmed on
    a real machine: every dataset series failed with exactly that).
    Casting timestamp columns to int64 epoch units avoids the tz
    database entirely; values are rebuilt as aware UTC datetimes with
    exact microsecond arithmetic, so downstream code sees the same
    values ``to_pylist()`` would have produced.
    """
    pa, _pq = _load_pyarrow()
    columns: dict[str, list] = {}
    for name in table.column_names:
        column = table.column(name)
        if pa.types.is_timestamp(column.type):
            unit = getattr(column.type, "unit", "us")
            raw = column.cast(pa.int64()).to_pylist()
            values: list = []
            for value in raw:
                if value is None:
                    values.append(None)
                elif unit == "s":
                    values.append(_EPOCH + timedelta(microseconds=value * 1_000_000))
                elif unit == "ms":
                    values.append(_EPOCH + timedelta(microseconds=value * 1_000))
                elif unit == "ns":
                    values.append(_EPOCH + timedelta(microseconds=value // 1_000))
                else:  # us
                    values.append(_EPOCH + timedelta(microseconds=value))
            columns[name] = values
        else:
            columns[name] = column.to_pylist()
    return columns


class ParquetStore:
    """Derived Parquet files under ``<data_dir>/history_parquet/``."""

    def __init__(self, store: HistoryStore, data_dir: str | Path) -> None:
        self._store = store
        self._root = Path(data_dir).expanduser() / "history_parquet"
        self._lock = threading.RLock()
        self.last_error: str | None = None
        self._sha_cache: dict[tuple[str, int, int], str] = {}

    # -- paths / manifest ---------------------------------------------------

    def _file_for(self, symbol: str, interval: str) -> Path:
        return self._root / f"{symbol}_{interval}.parquet"

    def _manifest_path(self) -> Path:
        return self._root / "parquet_manifest.json"

    def _load_manifest(self) -> dict:
        path = self._manifest_path()
        if not path.exists():
            return {"v": 1, "files": {}}
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if raw.get("v") != 1 or not isinstance(raw.get("files"), dict):
                raise ParquetError("Маніфест Parquet має невідомий формат.")
            return raw
        except ParquetError:
            raise
        except (ValueError, OSError) as exc:
            raise ParquetError(
                "Файл маніфесту Parquet пошкоджено; експорт зупинено, нічого не скинуто мовчки."
            ) from exc

    def _save_manifest(self, manifest: dict) -> None:
        self._root.mkdir(parents=True, exist_ok=True)
        tmp_path = self._manifest_path().with_suffix(".json.tmp")
        tmp_path.write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
        os.replace(tmp_path, self._manifest_path())

    def _validate_pair(self, symbol: str, interval: str) -> None:
        if not is_usdt_pair(symbol):
            raise ParquetError(
                f"Непідтримуваний символ Parquet: {symbol!r}. Потрібна USDT-пара у форматі BTCUSDT."
            )
        if interval not in INTERVALS_MS:
            raise ParquetError(f"Непідтримуваний інтервал Parquet: {interval!r}.")

    def _sha256_cached(self, path: Path) -> str | None:
        """Кешований SHA-256 за (path, size, mtime_ns) — AUD-11."""
        if not path.exists():
            return None
        stat = path.stat()
        cache_key = (str(path), stat.st_size, stat.st_mtime_ns)
        cached = self._sha_cache.get(cache_key)
        if cached is not None:
            return cached
        result = hashlib.sha256(path.read_bytes()).hexdigest()
        self._sha_cache = {k: v for k, v in self._sha_cache.items() if k[0] != cache_key[0]}
        self._sha_cache[cache_key] = result
        return result

    def _total_bytes(self) -> int:
        """JSONL + Parquet bytes on disk — the shared storage budget."""
        total = 0
        for root, suffix in ((self._store.root, ".jsonl"), (self._root, ".parquet")):
            if root.exists():
                total += sum(p.stat().st_size for p in root.glob(f"*{suffix}"))
        return total

    # -- export ---------------------------------------------------------------

    def export(self, symbol: str, interval: str) -> dict:
        """Export one stored series to Parquet; returns the manifest entry."""
        self._validate_pair(symbol, interval)
        pa, pq = _load_pyarrow()
        with self._lock:
            try:
                entry = self._export_locked(symbol, interval, pa, pq)
                self.last_error = None
                return entry
            except (ParquetError, HistoryError, OSError) as exc:
                self.last_error = str(exc)
                raise

    def _export_locked(self, symbol: str, interval: str, pa, pq) -> dict:
        records = self._store.read_records(symbol, interval)
        if not records:
            raise ParquetError(
                f"Немає збережених свічок {symbol} {interval} для експорту в Parquet."
            )
        # STOR-001 (0.4.0): не пишемо експорт, якщо на тому самому томі
        # лишиться менше резерву (верхня оцінка розміру — JSONL-джерело).
        free = self._store.free_bytes()
        source_bytes = self._store.file_size(symbol, interval) or 0
        if free is not None and free - source_bytes < self._store.min_free_bytes:
            raise ParquetError(
                "Замало вільного місця на диску з урахуванням резерву програми "
                f"({self._store.min_free_bytes} байт); експорт не виконано, "
                "JSONL-історія не змінена. Звільніть місце (сторінка «Стан системи» → «Контроль диска»)."
            )
        source_sha256 = self._store.file_sha256(symbol, interval)
        key = f"{symbol}_{interval}"
        table = pa.table(
            {
                "open_time_ms": pa.array([int(r["open_time_ms"]) for r in records], type=pa.int64()),
                "close_time_ms": pa.array([int(r["close_time_ms"]) for r in records], type=pa.int64()),
                "open": pa.array([float(r["open"]) for r in records], type=pa.float64()),
                "high": pa.array([float(r["high"]) for r in records], type=pa.float64()),
                "low": pa.array([float(r["low"]) for r in records], type=pa.float64()),
                "close": pa.array([float(r["close"]) for r in records], type=pa.float64()),
                "volume": pa.array([float(r["volume"]) for r in records], type=pa.float64()),
                "received_at": pa.array(
                    [datetime.fromisoformat(str(r["received_at"])) for r in records],
                    type=pa.timestamp("us", tz="UTC"),
                ),
            },
            schema=_schema(),
        ).replace_schema_metadata({
            b"crypto-ai-scalper.symbol": symbol.encode(),
            b"crypto-ai-scalper.interval": interval.encode(),
            b"crypto-ai-scalper.source_sha256": (source_sha256 or "").encode(),
            b"crypto-ai-scalper.rows": str(len(records)).encode(),
            b"crypto-ai-scalper.format": b"stage07-step2-v1",
        })

        self._root.mkdir(parents=True, exist_ok=True)
        path = self._file_for(symbol, interval)
        tmp_path = path.with_suffix(".parquet.tmp")
        pq.write_table(table, tmp_path, compression="zstd", write_statistics=True)
        os.replace(tmp_path, path)

        data = path.read_bytes()
        sha256 = hashlib.sha256(data).hexdigest()
        if self._total_bytes() > self._store.disk_limit_bytes:
            path.unlink(missing_ok=True)
            raise ParquetError(
                "Експорт у Parquet перевищив бюджет диска історії; файл видалено, "
                "JSONL-історія не змінена."
            )

        entry = {
            "symbol": symbol,
            "interval": interval,
            "rows": len(records),
            "bytes": len(data),
            "sha256": sha256,
            # DIAG-001h: точний пін для статусів без читання файла.
            "mtime_ns": path.stat().st_mtime_ns,
            "source_sha256": source_sha256,
            "exported_at": datetime.now(timezone.utc).isoformat(),
            "checksum_ok": True,
            "stale": False,
        }
        manifest = self._load_manifest()
        manifest["files"][key] = entry
        self._save_manifest(manifest)
        return entry

    def delete_derived(self, keys) -> tuple[int, int]:
        """STOR-001 (0.4.0): видалити похідні Parquet-файли за ключами серій.

        Під локом: файл і запис маніфесту зникають разом, тож статус не
        бачить «фантомних» файлів. Повертає (файлів, байтів).
        """
        removed_files = 0
        removed_bytes = 0
        with self._lock:
            manifest = self._load_manifest()
            changed = False
            for key in keys:
                path = self._root / f"{key}.parquet"
                try:
                    size = path.stat().st_size
                except OSError:
                    size = 0
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    continue
                entry = manifest["files"].pop(key, None)
                if entry is not None:
                    changed = True
                    removed_bytes += int(entry.get("bytes", size) or size)
                else:
                    removed_bytes += size
                removed_files += 1
            if changed:
                self._save_manifest(manifest)
        return removed_files, removed_bytes

    def export_many(self, symbols, interval: str) -> dict:
        """Export many series; empty series are skipped, failures collected."""
        if interval not in INTERVALS_MS:
            raise ParquetError(f"Непідтримуваний інтервал Parquet: {interval!r}.")
        results: list[dict] = []
        failed: list[dict] = []
        skipped: list[dict] = []
        for symbol in symbols:
            try:
                if not self._store.read_records(symbol, interval):
                    skipped.append({"symbol": symbol, "detail": "немає збережених свічок"})
                    continue
                results.append(self.export(symbol, interval))
            except (ParquetError, HistoryError, OSError) as exc:
                failed.append({"symbol": symbol, "detail": str(exc)})
        return {"interval": interval, "results": results, "failed": failed, "skipped": skipped}

    # -- read / status ----------------------------------------------------------

    def manifest_entry(self, symbol: str, interval: str) -> dict:
        """Public read of one manifest entry ({} when absent) — used by dataset builds."""
        with self._lock:
            try:
                entry = self._load_manifest()["files"].get(f"{symbol}_{interval}")
            except ParquetError:
                return {}
            return entry if isinstance(entry, dict) else {}

    def load(self, symbol: str, interval: str):
        """Verified Parquet table for later stages (checksums + monotonic time)."""
        self._validate_pair(symbol, interval)
        _pa, pq = _load_pyarrow()
        with self._lock:
            manifest = self._load_manifest()
            entry = manifest["files"].get(f"{symbol}_{interval}")
            path = self._file_for(symbol, interval)
            if entry is None or not path.exists():
                available = sorted({
                    str(e.get("interval"))
                    for e in manifest["files"].values()
                    if e.get("symbol") == symbol and e.get("interval")
                })
                if available:
                    raise ParquetError(
                        f"Parquet для {symbol} {interval} відсутній; наявні інтервали "
                        f"{symbol}: {'/'.join(available)}. Зберіть історію для {interval} "
                        f"і натисніть «Експорт у Parquet ({interval})», або оберіть "
                        "наявний інтервал на графіку."
                    )
                raise ParquetError(
                    f"Parquet для {symbol} {interval} відсутній; спершу зберіть історію "
                    f"({symbol}, {interval}) і натисніть «Експорт у Parquet ({interval})»."
                )
            # Verified read: хеш рахуємо ЗАВЖДИ свіжим (кеш за mtime міг би
            # пропустити підміну того самого розміру в межах гранулярності
            # файлової системи); свіже значення оновлює кеш для статусів.
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            stat = path.stat()
            self._sha_cache = {(str(path), stat.st_size, stat.st_mtime_ns): digest}
            if digest != entry.get("sha256"):
                raise ParquetError(
                    f"Контрольна сума Parquet {symbol} {interval} не збігається з маніфестом; читання зупинено."
                )
            try:
                table = pq.read_table(path)
                open_times = table.column("open_time_ms").to_pylist()
            except Exception as exc:  # pyarrow surface varies by version/platform
                raise ParquetError(
                    f"Не вдалося прочитати Parquet {symbol} {interval}: {exc}"
                ) from exc
            if any(b <= a for a, b in zip(open_times, open_times[1:])):
                raise ParquetError(
                    f"Час відкриття у Parquet {symbol} {interval} не монотонно зростає."
                )
            return table

    def status(self) -> dict:
        with self._lock:
            manifest = self._load_manifest()
            # 0.2.29: лічильники серій беремо з маніфесту історії одним
            # проходом; candle_count() через індекс для сотень застарілих
            # серій вантажив кожен JSONL у пам'ять і витісняв кеш індексів.
            try:
                _counts_fn = getattr(self._store, "manifest_candle_counts", None)
                source_counts = _counts_fn() if callable(_counts_fn) else {}
            except Exception:
                source_counts = {}
            entries = []
            total_rows = 0
            total_bytes = 0
            all_checksums_ok = True
            manifest_dirty = False  # DIAG-001h: дописали mtime_ns піни
            featured_keys = [(s, i) for s in SYMBOLS for i in INTERVALS_MS]
            extra_keys = sorted({
                (str(e.get("symbol")), str(e.get("interval")))
                for e in manifest["files"].values()
            } - set(featured_keys))
            for symbol, interval in featured_keys + extra_keys:
                entry = manifest["files"].get(f"{symbol}_{interval}")
                if entry is None:
                    entries.append({
                        "symbol": symbol, "interval": interval, "rows": 0, "bytes": 0,
                        "sha256": None, "source_sha256": None, "exported_at": None,
                        "checksum_ok": True, "stale": False, "rows_behind": 0,
                    })
                    continue
                path = self._file_for(symbol, interval)
                # DIAG-001h: точний пін (bytes + mtime_ns із маніфесту) —
                # без читання файла; після повної звірки хешем записуємо
                # пін для наступних рестартів (переживає перезапуск).
                try:
                    _stat = path.stat()
                except OSError:
                    _stat = None
                if _stat is not None and entry.get("mtime_ns") == _stat.st_mtime_ns \
                        and int(entry.get("bytes", -1)) == _stat.st_size:
                    checksum_ok = True
                else:
                    checksum_ok = self._sha256_cached(path) == entry.get("sha256")
                    if checksum_ok and _stat is not None:
                        entry["mtime_ns"] = _stat.st_mtime_ns
                        entry["bytes"] = _stat.st_size
                        manifest_dirty = True
                all_checksums_ok = all_checksums_ok and checksum_ok
                stale = self._store.file_sha256(symbol, interval) != entry.get("source_sha256")
                total_rows += int(entry.get("rows", 0))
                total_bytes += int(entry.get("bytes", 0))
                # 0.1.87: наскільки джерело виросло після експорту (рядків).
                # Графік дописує хвіст постійно — сам факт «stale» майже
                # завжди означає кілька свіжих свічок, а не проблему.
                rows_behind = 0
                if stale:
                    try:
                        _have = source_counts.get(f"{symbol}_{interval}")
                        if _have is None:
                            _have = self._store.candle_count(symbol, interval)
                        rows_behind = max(0, int(_have) - int(entry.get("rows", 0)))
                    except Exception:
                        rows_behind = 0
                entries.append({
                    "symbol": symbol, "interval": interval,
                    "rows": int(entry.get("rows", 0)), "bytes": int(entry.get("bytes", 0)),
                    "sha256": entry.get("sha256"), "source_sha256": entry.get("source_sha256"),
                    "exported_at": entry.get("exported_at"),
                    "checksum_ok": checksum_ok, "stale": stale,
                    "rows_behind": rows_behind,
                })
            if manifest_dirty:
                try:
                    self._save_manifest(manifest)
                except OSError:
                    pass  # пін не записався — наступний статус перехешує
            return {
                "entries": entries,
                "total_rows": total_rows,
                "total_bytes": total_bytes,
                "files": sum(1 for e in entries if e["rows"] > 0),
                "stale_files": sum(1 for e in entries if e["stale"]),
                "stale_rows_behind": sum(e.get("rows_behind", 0) for e in entries),
                "all_checksums_ok": all_checksums_ok,
                "last_error": self.last_error,
            }
