"""Point-in-time candle history store (Stage 07, step 1).

Append-only JSONL files, one per (symbol, interval), under the wallet data
directory: ``history/BTCUSDT_1m.jsonl`` etc. Invariants:

- Only *closed* candles are persisted (close_time < received_at). The
  still-forming candle is never stored, so later training features cannot
  silently repaint history (no look-ahead through restated candles).
- Every record carries ``received_at`` (when we fetched it) next to the
  exchange ``open_time_ms`` — point-in-time provenance.
- Re-delivery of the same open_time is deduplicated; a *different* payload
  for an already stored open_time is a conflict: the first record wins and
  the conflict is counted in the manifest, never silently overwritten.
- Gaps (missing grid steps between first and last stored candle) are
  computed and reported honestly.
- ``manifest.json`` holds per-file line counts and SHA-256 of the JSONL
  bytes; status verification recomputes the digest so tampering or
  truncation is visible instead of hidden.
- A byte limit guards the disk: a batch that would exceed it is refused
  wholesale with HistoryError; nothing is partially appended.

Parquet conversion is a later substep (when ML training needs columnar
reads); JSONL keeps step 1 dependency-free and auditable by eye.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from .market import SYMBOLS, is_usdt_pair

# Supported history intervals for step 1: scalping timeframes first
# (1m/3m/5m entry timing), 15m/1h as trend context. Chart-only intervals
# (30m/2h/4h/1d) stay chart-only for now.
INTERVALS_MS: dict[str, int] = {
    "1m": 60_000, "3m": 180_000, "5m": 300_000, "15m": 900_000, "1h": 3_600_000,
}
# 0.2.27: було 512 МБ — з усіма інтервалами універсу історія одразу ~0.5 ГБ
# і самоперевірка світилася жовтим «91% ліміту» при вільних 96 ГБ на диску
# користувача. Ліміт — запобіжник від розбухання, а не стеля диска: 8 ГБ.
DEFAULT_DISK_LIMIT_BYTES = 8 * 1024 * 1024 * 1024
# STOR-001 (0.4.0): вільний резерв диска — запис історії зупиняється, якщо
# після нього на тому самому томі лишиться менше цього запасу. Резерв —
# окрема політика від бюджету програми: бюджет каже, скільки МОЖЕ займати
# історія+Parquet; резерв каже, скільки ВІЛЬНОГО має лишатись диску загалом.
DEFAULT_MIN_FREE_BYTES = 1024 ** 3
MAX_STORED_GAPS = 1000


class HistoryError(ValueError):
    """History store is corrupt, over its disk limit, or given bad candles."""


@dataclass(frozen=True, slots=True)
class AppendReport:
    added: int = 0
    duplicates: int = 0
    conflicts: int = 0
    skipped_forming: int = 0


def _decimal_text(value: object) -> str:
    number = Decimal(str(value))
    if not number.is_finite():
        raise InvalidOperation("non-finite")
    return format(number, "f")


@dataclass(slots=True)
class _FileIndex:
    records: dict[int, tuple[str, str, str, str, str]]  # open_time -> (o,h,l,c,v) texts
    conflicts: int = 0
    # DIAG-001k: інкрементний SHA-256 файла та його поточний розмір.
    # Хешер стартує від фактичних байтів файла при завантаженні індексу,
    # далі його годують лише власні append'и під _lock — digest у
    # маніфесті без перечитування всього JSONL на кожен пакет (раніше
    # _refresh_manifest_entry читав+хешував весь файл під локом, і під
    # автозбором 529 монет _lock історії тримався секундами, ставлячи на
    # чергу status()/статистику). None = ще не ініціалізовано → fallback
    # на повне читання.
    sha_hasher: Any = None
    file_bytes: int = 0


_UNAVAILABLE_TTL_MS = 7 * 24 * 3600 * 1000  # 7 днів
_UNAVAILABLE_FAILURE_THRESHOLD = 6  # 0.2.45: стабільних відмов backfill до позначки

class HistoryStore:
    def __init__(self, data_dir: str | Path, *, disk_limit_bytes: int = DEFAULT_DISK_LIMIT_BYTES,
                 min_free_bytes: int = DEFAULT_MIN_FREE_BYTES) -> None:
        self._root = Path(data_dir).expanduser() / "history"
        self._disk_limit_bytes = disk_limit_bytes
        self._min_free_bytes = int(min_free_bytes)
        self._lock = threading.RLock()
        self._indexes: dict[str, _FileIndex] = {}
        # AUD-11: кеш SHA-256 за (шлях, розмір, mtime_ns) — статус/selfcheck
        # не перечитують незмінні файли цілком кожні 30 с; індексів у RAM
        # тримаємо щонайбільше _MAX_INDEXES (витіснення найстаршого).
        self._sha_cache: dict[tuple[str, int, int], str] = {}
        # DIAG-001i: окремий лок кешу хешів — status() хешує без _lock.
        self._sha_lock = threading.Lock()
        # DIAG-001h: знімок files маніфесту за (size, mtime_ns) файла —
        # file_sha256 кличе його на кожну серію в parquet-статусі.
        self._manifest_cache_key: tuple[int, int] | None = None
        self._manifest_cache_files: dict | None = None
        self._MAX_INDEXES = 64
        self.last_error: str | None = None
        self._unavailable_cache: dict | None = None  # 0.2.41, див. unavailable_pairs

    # -- paths / manifest -------------------------------------------------

    def _file_for(self, symbol: str, interval: str) -> Path:
        return self._root / f"{symbol}_{interval}.jsonl"

    def _manifest_path(self) -> Path:
        return self._root / "manifest.json"

    def _load_manifest(self) -> dict:
        path = self._manifest_path()
        if not path.exists():
            return {"v": 1, "files": {}}
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if raw.get("v") != 1 or not isinstance(raw.get("files"), dict):
                raise HistoryError("Маніфест історії має невідомий формат.")
            return raw
        except HistoryError:
            raise
        except (ValueError, OSError) as exc:
            raise HistoryError(
                "Файл маніфесту історії (manifest.json) пошкоджено; історію не скинуто мовчки."
            ) from exc

    def _save_manifest(self, manifest: dict) -> None:
        self._root.mkdir(parents=True, exist_ok=True)
        tmp_path = self._manifest_path().with_suffix(".json.tmp")
        tmp_path.write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
        os.replace(tmp_path, self._manifest_path())

    # -- недоступні пари (0.2.41) ------------------------------------------
    # Деякі пари універсу Binance стабільно не віддає на споті (напр.
    # SNDKBUSDT: токенізована акція без klines) — кожна автоматика пробувала
    # їх наново, падала в failed і лякала нотою «не завантажено». Тепер така
    # пара позначається в unavailable.json і пропускається протягом TTL;
    # після TTL пробується знову (раптом пара оживе).
    def _unavailable_path(self) -> Path:
        return self._root / "unavailable.json"

    def _load_unavailable(self) -> dict:
        if self._unavailable_cache is not None:
            return self._unavailable_cache
        data: dict = {"pairs": {}, "failures": {}}
        path = self._unavailable_path()
        if path.exists():
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(raw, dict) and isinstance(raw.get("pairs"), dict):
                    data = raw
            except (ValueError, OSError):
                data = {"pairs": {}, "failures": {}}  # битий сайдкар не блокує історію
        if not isinstance(data.get("failures"), dict):
            data["failures"] = {}
        self._unavailable_cache = data
        return data

    def _save_unavailable(self) -> None:
        self._root.mkdir(parents=True, exist_ok=True)
        tmp_path = self._unavailable_path().with_suffix(".json.tmp")
        tmp_path.write_text(
            json.dumps(self._unavailable_cache or {"pairs": {}}, indent=2, sort_keys=True),
            encoding="utf-8")
        os.replace(tmp_path, self._unavailable_path())

    def unavailable_pairs(self, interval: str, now_ms: int | None = None) -> dict[str, str]:
        """символ → причина для пар, яким Binance стабільно не віддає історію."""
        if now_ms is None:
            now_ms = int(time.time() * 1000)
        with self._lock:
            data = self._load_unavailable()
            kept: dict = {}
            changed = False
            for key, entry in data["pairs"].items():
                marked = entry.get("marked_at_ms") if isinstance(entry, dict) else None
                if isinstance(marked, int) and now_ms - marked <= _UNAVAILABLE_TTL_MS:
                    kept[key] = entry
                else:
                    changed = True
            failures_kept = {
                key: entry for key, entry in (data.get("failures") or {}).items()
                if isinstance(entry, dict) and isinstance(entry.get("last_ms"), int)
                and now_ms - entry["last_ms"] <= _UNAVAILABLE_TTL_MS
            }
            if failures_kept != (data.get("failures") or {}):
                data["failures"] = failures_kept
                changed = True
            if changed:
                data["pairs"] = kept
                self._save_unavailable()
            result: dict[str, str] = {}
            for key, entry in kept.items():
                symbol, _, entry_interval = key.rpartition("|")
                if entry_interval == interval and symbol:
                    result[symbol] = str(
                        entry.get("reason") or "Binance не віддає історію цієї пари.")
            return result

    def note_backfill_failure(self, symbol: str, interval: str, reason: str,
                              now_ms: int | None = None) -> bool:
        """0.2.45: стабільні (не мережеві) відмови backfill для пари рахуємо;
        після порогу пару позначаємо unavailable. True = щойно позначено.

        Закриває випадки, де Binance відмовляє нестабільною формою помилки
        (не 400/−1121 і не 451): пара не лишається вічно в failed, але й
        тимчасові мережеві збої сюди не рахуються (їх не викликають)."""
        if now_ms is None:
            now_ms = int(time.time() * 1000)
        with self._lock:
            data = self._load_unavailable()
            failures = data.setdefault("failures", {})
            key = f"{symbol}|{interval}"
            entry = failures.get(key) or {"count": 0}
            entry["count"] = int(entry.get("count") or 0) + 1
            entry["reason"] = reason
            entry["last_ms"] = now_ms
            failures[key] = entry
            if entry["count"] >= _UNAVAILABLE_FAILURE_THRESHOLD:
                data["pairs"][key] = {"marked_at_ms": now_ms, "reason": reason}
                del failures[key]
                self._save_unavailable()
                return True
            self._save_unavailable()
            return False

    def clear_backfill_failures(self, symbol: str, interval: str) -> None:
        with self._lock:
            data = self._load_unavailable()
            failures = data.get("failures") or {}
            key = f"{symbol}|{interval}"
            if key in failures:
                del failures[key]
                self._save_unavailable()

    def mark_unavailable(self, symbol: str, interval: str, reason: str,
                         now_ms: int | None = None) -> None:
        if now_ms is None:
            now_ms = int(time.time() * 1000)
        with self._lock:
            data = self._load_unavailable()
            data["pairs"][f"{symbol}|{interval}"] = {"marked_at_ms": now_ms, "reason": reason}
            self._save_unavailable()

    # -- index loading -----------------------------------------------------

    def _index_for(self, symbol: str, interval: str) -> _FileIndex:
        key = f"{symbol}_{interval}"
        index = self._indexes.get(key)
        if index is not None:
            # LRU-refresh: щойно використаний індекс — найновіший у черзі витіснення.
            self._indexes[key] = self._indexes.pop(key)
            return index
        if index is not None:
            return index
        index = _FileIndex(records={})
        path = self._file_for(symbol, interval)
        # DIAG-001k: файл читаємо байтами один раз — і парсимо, і стартуємо
        # інкрементний хешер від фактичних байтів диска.
        index.sha_hasher = hashlib.sha256()
        index.file_bytes = 0
        line_no = 0
        if path.exists():
            try:
                data = path.read_bytes()
                index.sha_hasher = hashlib.sha256(data)
                index.file_bytes = len(data)
                for line_no, line in enumerate(data.decode("utf-8").splitlines(), start=1):
                    if not line.strip():
                        continue
                    record = json.loads(line)
                    open_time = int(record["open_time_ms"])
                    index.records[open_time] = (
                        str(record["open"]), str(record["high"]), str(record["low"]),
                        str(record["close"]), str(record["volume"]),
                    )
            except (ValueError, KeyError, TypeError, OSError) as exc:
                raise HistoryError(
                    f"Файл історії {path.name} пошкоджено (рядок {line_no}); запис зупинено."
                ) from exc
        # AUD-14: лічильник конфліктів переживає перезапуск (із маніфесту).
        try:
            manifest_entry = self._load_manifest()["files"].get(key, {})
            index.conflicts = int(manifest_entry.get("conflicts", 0))
        except (HistoryError, ValueError, TypeError):
            index.conflicts = 0  # пошкоджений маніфест покаже наступний запис/статус
        while len(self._indexes) >= self._MAX_INDEXES:
            self._indexes.pop(next(iter(self._indexes)))
        self._indexes[key] = index
        return index

    # -- validation --------------------------------------------------------

    def _validate_candle(self, symbol: str, interval: str, candle: dict, received_ms: int) -> dict | None:
        """Return a normalized record, or None for a still-forming candle."""
        step = INTERVALS_MS[interval]
        try:
            open_time = int(candle["open_time_ms"])
            close_time = int(candle["close_time_ms"])
            open_text = _decimal_text(candle["open"])
            high_text = _decimal_text(candle["high"])
            low_text = _decimal_text(candle["low"])
            close_text = _decimal_text(candle["close"])
            volume_text = _decimal_text(candle["volume"])
        except (KeyError, TypeError, ValueError, InvalidOperation) as exc:
            raise HistoryError(f"Некоректна свічка для {symbol} {interval}: {exc}") from exc
        if open_time % step != 0 or close_time - open_time + 1 != step:
            raise HistoryError(f"Свічка {symbol} {interval} поза часовою сіткою або з хибною тривалістю.")
        if close_time >= received_ms:
            return None  # ще формується — не зберігаємо (захист від перемальовування)
        open_v, high_v, low_v, close_v = (Decimal(open_text), Decimal(high_text),
                                          Decimal(low_text), Decimal(close_text))
        if min(open_v, high_v, low_v, close_v) <= 0 or Decimal(volume_text) < 0 \
                or low_v > min(open_v, close_v) or high_v < max(open_v, close_v) or high_v < low_v:
            raise HistoryError(f"Свічка {symbol} {interval} на {open_time} порушує OHLC межі.")
        return {
            "symbol": symbol,
            "interval": interval,
            "open_time_ms": open_time,
            "close_time_ms": close_time,
            "open": open_text,
            "high": high_text,
            "low": low_text,
            "close": close_text,
            "volume": volume_text,
            "received_at": datetime.fromtimestamp(received_ms / 1000, tz=timezone.utc).isoformat(),
        }

    # -- append ------------------------------------------------------------

    def append_candles(self, symbol: str, interval: str, candles,
                       received_at: datetime | None = None) -> AppendReport:
        if not is_usdt_pair(symbol):
            raise HistoryError(
                f"Непідтримуваний символ історії: {symbol!r}. Потрібна USDT-пара у форматі BTCUSDT."
            )
        if interval not in INTERVALS_MS:
            raise HistoryError(f"Непідтримуваний інтервал історії: {interval!r}.")
        moment = received_at or datetime.now(timezone.utc)
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
        received_ms = int(moment.timestamp() * 1000)

        with self._lock:
            try:
                report = self._append_locked(symbol, interval, candles, received_ms)
                self.last_error = None
                return report
            except (HistoryError, OSError) as exc:
                self.last_error = str(exc)
                raise

    def _append_locked(self, symbol: str, interval: str, candles, received_ms: int) -> AppendReport:
        index = self._index_for(symbol, interval)
        new_records: list[dict] = []
        added = duplicates = conflicts = skipped = 0
        pending: dict[int, tuple[str, str, str, str, str]] = {}
        for candle in candles:
            record = self._validate_candle(symbol, interval, candle, received_ms)
            if record is None:
                skipped += 1
                continue
            payload = (record["open"], record["high"], record["low"], record["close"], record["volume"])
            open_time = record["open_time_ms"]
            existing = pending.get(open_time, index.records.get(open_time))
            if existing is not None:
                if existing == payload:
                    duplicates += 1
                else:
                    conflicts += 1  # перший запис перемагає; конфлікт рахується в маніфесті
                continue
            pending[open_time] = payload
            new_records.append(record)
            added += 1
        if conflicts:
            index.conflicts += conflicts
        if not new_records:
            if conflicts:
                # AUD-14: пакет без нових свічок, але з конфліктами все одно
                # персистить лічильник у маніфест (інакше конфлікт губиться).
                manifest = self._load_manifest()
                self._refresh_manifest_entry(manifest, symbol, interval, index)
                self._save_manifest(manifest)
            return AppendReport(added=0, duplicates=duplicates, conflicts=conflicts, skipped_forming=skipped)

        lines = "".join(json.dumps(record, separators=(",", ":"), sort_keys=True) + "\n"
                        for record in new_records)
        encoded = lines.encode("utf-8")
        manifest = self._load_manifest()
        current_total = self._total_bytes_locked(manifest)
        if current_total + len(encoded) > self._disk_limit_bytes:
            raise HistoryError(
                f"Ліміт диска історії ({self._disk_limit_bytes} байт) було б перевищено; "
                "пакет не записано. Звільніть місце або розширте ліміт налаштуванням."
            )
        # STOR-001 (0.4.0): резерв вільного місця на тому самому томі —
        # пакет, який лишить менше резерву, не записується взагалі.
        free = self.free_bytes()
        if free is not None and free - len(encoded) < self._min_free_bytes:
            raise HistoryError(
                f"Вільного місця на диску менше резерву програми "
                f"({self._min_free_bytes} байт): вільно {free} байт, "
                "пакет не записано. Звільніть місце — сторінка «Стан системи», "
                "блок «Контроль диска» покаже, що можна прибрати."
            )
        self._root.mkdir(parents=True, exist_ok=True)
        path = self._file_for(symbol, interval)
        # DIAG-001k: бінарний append — записані байти == encoded на всіх ОС
        # (текстовий режим на Windows перекладає \n → \r\n, і тоді digest
        # інкрементного хешера розійшовся б із диском). Хешер/розмір
        # індексу годуємо тими самими байтами одразу після запису.
        with path.open("ab") as handle:
            handle.write(encoded)
        if index.sha_hasher is not None:
            index.sha_hasher.update(encoded)
            index.file_bytes += len(encoded)
        for record in new_records:
            index.records[record["open_time_ms"]] = (
                record["open"], record["high"], record["low"], record["close"], record["volume"],
            )
        self._refresh_manifest_entry(manifest, symbol, interval, index)
        self._save_manifest(manifest)
        return AppendReport(added=added, duplicates=duplicates, conflicts=conflicts, skipped_forming=skipped)

    def _total_bytes_locked(self, manifest: dict) -> int:
        total = 0
        for entry in manifest["files"].values():
            total += int(entry.get("bytes", 0))
        return total

    def _refresh_manifest_entry(self, manifest: dict, symbol: str, interval: str, index: _FileIndex) -> None:
        key = f"{symbol}_{interval}"
        path = self._file_for(symbol, interval)
        # DIAG-001k: digest/розмір — з інкрементного хешера індексу (він
        # стартував від байтів диска й бачив усі наші append'и), без
        # перечитування всього файла. Fallback — старе повне читання
        # (індекс без хешера: ручні/тестові конструкції).
        if index.sha_hasher is not None:
            digest = index.sha_hasher.copy().hexdigest()
            data_len = index.file_bytes
        else:
            data = path.read_bytes() if path.exists() else b""
            digest = hashlib.sha256(data).hexdigest()
            data_len = len(data)
        times = sorted(index.records)
        gaps: list[int] = []
        gaps_total = 0
        if len(times) >= 2:
            step = INTERVALS_MS[interval]
            expected = times[0] + step
            for open_time in times[1:]:
                while expected < open_time:
                    gaps_total += 1
                    if len(gaps) < MAX_STORED_GAPS:
                        gaps.append(expected)
                    expected += step
                expected = open_time + step
        # DIAG-001h: mtime_ns у маніфесті — точний пін для статусів:
        # status()/file_sha256 звіряють файл за size+mtime без читання
        # (раніше перший статус після рестарту перехешовувал усі 1,4 ГБ
        # історії, і сторінка «Стан системи» довго крутила завантаження).
        try:
            file_stat = path.stat()
        except OSError:
            file_stat = None
        manifest["files"][key] = {
            "symbol": symbol,
            "interval": interval,
            "candles": len(times),
            "first_open_time_ms": times[0] if times else None,
            "last_open_time_ms": times[-1] if times else None,
            "gaps_total": gaps_total,
            "gaps": gaps,
            "conflicts": index.conflicts,
            "bytes": data_len,
            "sha256": digest,
            "mtime_ns": file_stat.st_mtime_ns if file_stat is not None else None,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        # 0.2.29: щойно порахований digest одразу в кеш статусу — інакше
        # status() після кожного інтервалу автоматики перечитував і
        # перехешовував сотні файлів (586 МБ) і тримав lock історії.
        if file_stat is not None:
            _key = (str(path), file_stat.st_size, file_stat.st_mtime_ns)
            with self._sha_lock:
                self._sha_cache = {k: v for k, v in self._sha_cache.items() if k[0] != _key[0]}
                self._sha_cache[_key] = digest

    # -- queries -------------------------------------------------------------

    @property
    def root(self) -> Path:
        return self._root

    @property
    def disk_limit_bytes(self) -> int:
        return self._disk_limit_bytes

    @property
    def min_free_bytes(self) -> int:
        return self._min_free_bytes

    def free_bytes(self) -> int | None:
        """STOR-001 (0.4.0): вільне місце на томі кореня історії.

        None — виміряти не вдалося; гард на запис тоді не блокує: сам запис
        упаде голосно, якщо диску справді ніде писати.
        """
        candidate = self._root
        while not candidate.exists() and candidate != candidate.parent:
            candidate = candidate.parent
        try:
            return shutil.disk_usage(candidate).free
        except OSError:
            return None

    def file_size(self, symbol: str, interval: str) -> int | None:
        """Розмір JSONL-файла серії або None, якщо файлу ще немає."""
        try:
            return self._file_for(symbol, interval).stat().st_size
        except OSError:
            return None

    def read_records(self, symbol: str, interval: str) -> list[dict]:
        """All stored records (with received_at) sorted by open_time.

        Used by the Parquet exporter (Stage 07 step 2); the JSONL files
        remain the exact source of truth, this is a plain read.
        """
        if not is_usdt_pair(symbol):
            raise HistoryError(
                f"Непідтримуваний символ історії: {symbol!r}. Потрібна USDT-пара у форматі BTCUSDT."
            )
        if interval not in INTERVALS_MS:
            raise HistoryError(f"Непідтримуваний інтервал історії: {interval!r}.")
        with self._lock:
            path = self._file_for(symbol, interval)
            if not path.exists():
                return []
            records: list[dict] = []
            try:
                # DIAG-001f: рядок за рядком — read_text()+splitlines()
                # тримали кілька копій усього файлу в RAM на кожен виклик.
                with path.open(encoding="utf-8") as handle:
                    for line in handle:
                        if line.strip():
                            records.append(json.loads(line))
            except (ValueError, OSError) as exc:
                raise HistoryError(f"Файл історії {path.name} пошкоджено; читання зупинено.") from exc
            records.sort(key=lambda record: int(record["open_time_ms"]))
            return records

    def file_sha256(self, symbol: str, interval: str) -> str | None:
        """SHA-256 of the raw JSONL file for a series, or None if absent."""
        if not is_usdt_pair(symbol):
            raise HistoryError(
                f"Непідтримуваний символ історії: {symbol!r}. Потрібна USDT-пара у форматі BTCUSDT."
            )
        if interval not in INTERVALS_MS:
            raise HistoryError(f"Непідтримуваний інтервал історії: {interval!r}.")
        with self._lock:
            path = self._file_for(symbol, interval)
            # DIAG-001h: точний пін із маніфесту (size+mtime_ns) — без
            # читання файла; інакше кешований/чесний хеш як раніше.
            try:
                stat = path.stat()
            except OSError:
                return None
            try:
                entry = self._manifest_files_cached().get(f"{symbol}_{interval}")
            except Exception:
                entry = None  # битий маніфест не ламає хеш (статус покаже сам)
            if entry is not None and entry.get("mtime_ns") == stat.st_mtime_ns \
                    and int(entry.get("bytes", -1)) == stat.st_size \
                    and isinstance(entry.get("sha256"), str):
                return entry["sha256"]
            return self._sha256_of(path)

    def _manifest_files_cached(self) -> dict:
        """Caller holds _lock. `files` маніфесту зі знімком за stat файла:
        file_sha256 у parquet-статусі кличе на кожну серію (тисячі) —
        перечитування й парсинг маніфесту щоразу коштували б секунди.
        Повернутий dict — спільний знімок, лише для читання."""
        path = self._manifest_path()
        try:
            stat = path.stat()
        except OSError:
            return {}
        key = (stat.st_size, stat.st_mtime_ns)
        if self._manifest_cache_key == key and self._manifest_cache_files is not None:
            return self._manifest_cache_files
        files = self._load_manifest().get("files", {})
        if not isinstance(files, dict):
            files = {}
        self._manifest_cache_key = key
        self._manifest_cache_files = files
        return files

    def _sha256_of(self, path: Path) -> str | None:
        """Кешований SHA-256 (AUD-11): перерахунок лише коли size/mtime змінились.

        DIAG-001i: викликачі можуть не тримати _lock (status) — кеш під
        окремим _sha_lock, а хешування поза ним. Якщо файл змінився під
        час читання, digest не кешується під старий stat (повторна
        спроба — чесний новий stat)."""
        for _attempt in range(2):
            try:
                stat = path.stat()
            except OSError:
                return None
            cache_key = (str(path), stat.st_size, stat.st_mtime_ns)
            with self._sha_lock:
                cached = self._sha_cache.get(cache_key)
            if cached is not None:
                return cached
            digest = hashlib.sha256()
            try:
                with path.open("rb") as handle:
                    for chunk in iter(lambda: handle.read(65536), b""):
                        digest.update(chunk)
            except OSError:
                return None
            result = digest.hexdigest()
            try:
                stat_after = path.stat()
            except OSError:
                return result
            if (stat_after.st_size, stat_after.st_mtime_ns) != (stat.st_size, stat.st_mtime_ns):
                continue  # файл змінився під час читання — перечитати свіжий
            with self._sha_lock:
                self._sha_cache = {k: v for k, v in self._sha_cache.items() if k[0] != cache_key[0]}
                self._sha_cache[cache_key] = result
            return result
        return result

    def candle_count(self, symbol: str, interval: str) -> int:
        """Stored candle count for one series (backfill gap-fill decision)."""
        with self._lock:
            return len(self._index_for(symbol, interval).records)

    def manifest_candle_counts(self) -> dict[str, int]:
        """Кількість свічок по серіях із маніфесту (0.2.29): для статусів,
        де справжній індекс не потрібен, — не вантажить сотні файлів."""
        with self._lock:
            manifest = self._load_manifest()
            return {
                key: int(entry.get("candles", 0) or 0)
                for key, entry in manifest.get("files", {}).items()
                if isinstance(entry, dict)
            }

    def watermark(self, symbol: str, interval: str) -> int | None:
        """Latest stored open_time (ms) for backfill resume, or None."""
        with self._lock:
            index = self._index_for(symbol, interval)
            return max(index.records) if index.records else None

    def first_gap_ms(self, symbol: str, interval: str) -> int | None:
        """First missing open_time inside the stored series, if known."""
        with self._lock:
            entry = self._load_manifest().get("files", {}).get(f"{symbol}_{interval}")
            gaps = entry.get("gaps") if entry else None
            return int(gaps[0]) if gaps else None

    def status(self) -> dict:
        # DIAG-001i: знімок маніфесту — під локом, хешування файлів — БЕЗ
        # лока. Раніше перший статус після рестарту тримав _lock на весь
        # час хешування історії (legacy без пінів — усі файли), і запис
        # свічок графіка чекав за ним до таймауту оболонки (30 с), хоча
        # Binance відповідав за частки секунди. Піни дописуються у свіжий
        # маніфест лише якщо запис не змінився за час звірки.
        with self._lock:
            try:
                manifest = self._load_manifest()
            except HistoryError as exc:
                self.last_error = str(exc)
                raise
            featured_keys = [(symbol, interval) for symbol in SYMBOLS for interval in INTERVALS_MS]
            extra_keys = sorted({
                (str(entry.get("symbol")), str(entry.get("interval")))
                for entry in manifest["files"].values()
            } - set(featured_keys))
            snapshot = []
            for symbol, interval in featured_keys + extra_keys:
                entry = manifest["files"].get(f"{symbol}_{interval}")
                snapshot.append((
                    symbol, interval,
                    dict(entry) if isinstance(entry, dict) else entry,
                    self._file_for(symbol, interval),
                ))
        entries = []
        total_candles = 0
        total_bytes = 0
        all_checksums_ok = True
        verified_pins = []
        for symbol, interval, entry, path in snapshot:
            if entry is None:
                entries.append({
                    "symbol": symbol, "interval": interval, "candles": 0,
                    "first_open_time_ms": None, "last_open_time_ms": None,
                    "gaps_total": 0, "gaps": [], "conflicts": 0,
                    "bytes": 0, "sha256": None, "checksum_ok": True,
                })
                continue
            # 0.2.29/DIAG-001h: кеш за (size, mtime) або точний пін із
            # маніфесту — без читання файла; після повної звірки хешем
            # записуємо пін для наступних рестартів.
            try:
                _stat = path.stat()
            except OSError:
                _stat = None
            if _stat is not None and entry.get("mtime_ns") == _stat.st_mtime_ns \
                    and int(entry.get("bytes", -1)) == _stat.st_size:
                checksum_ok = True
            else:
                checksum_ok = self._sha256_of(path) == entry.get("sha256")
                if checksum_ok and _stat is not None:
                    verified_pins.append((
                        f"{symbol}_{interval}", _stat.st_mtime_ns,
                        _stat.st_size, entry.get("sha256")))
            all_checksums_ok = all_checksums_ok and checksum_ok
            total_candles += int(entry.get("candles", 0))
            total_bytes += int(entry.get("bytes", 0))
            entries.append({
                "symbol": symbol, "interval": interval,
                "candles": int(entry.get("candles", 0)),
                "first_open_time_ms": entry.get("first_open_time_ms"),
                "last_open_time_ms": entry.get("last_open_time_ms"),
                "gaps_total": int(entry.get("gaps_total", 0)),
                "gaps": list(entry.get("gaps", []))[:MAX_STORED_GAPS],
                "conflicts": int(entry.get("conflicts", 0)),
                "bytes": int(entry.get("bytes", 0)),
                "sha256": entry.get("sha256"),
                "checksum_ok": checksum_ok,
            })
        if self.last_error is None and not all_checksums_ok:
            self.last_error = "Контрольна сума файлу історії не збігається з маніфестом."
        if verified_pins:
            with self._lock:
                current = self._load_manifest()
                changed = False
                for key, mtime_ns, size, sha in verified_pins:
                    cur = current["files"].get(key)
                    if cur is not None and cur.get("sha256") == sha \
                            and (cur.get("mtime_ns") != mtime_ns
                                 or int(cur.get("bytes", -1)) != size):
                        cur["mtime_ns"] = mtime_ns
                        cur["bytes"] = size
                        changed = True
                if changed:
                    try:
                        self._save_manifest(current)
                    except OSError:
                        pass
        # STOR-001 (0.4.0): резерв/бюджет — числа для панелі й самоперевірки.
        free_bytes = self.free_bytes()
        reserve_ok = None if free_bytes is None else free_bytes >= self._min_free_bytes
        budget_used_pct = (
            round(total_bytes / self._disk_limit_bytes * 100, 1)
            if self._disk_limit_bytes else None)
        return {
            "entries": entries,
            "total_candles": total_candles,
            "total_bytes": total_bytes,
            "disk_limit_bytes": self._disk_limit_bytes,
            "min_free_bytes": self._min_free_bytes,
            "free_bytes": free_bytes,
            "reserve_ok": reserve_ok,
            "budget_used_pct": budget_used_pct,
            "all_checksums_ok": all_checksums_ok,
            "supported_intervals": sorted(INTERVALS_MS),
            "last_error": self.last_error,
        }
