"""STOR-001 (0.4.0): контроль диска — звіт бюджету/резерву та охоронювана очистка.

Очистка видаляє ЛИШЕ похідні дані, які програма вміє перебудувати сама:

- тимчасові файли незавершених атомних записів (``*.tmp`` старше 10 хв —
  свіжі не чіпаємо: їх міг писати живий експорт/маніфест);
- осиротілі Parquet: файл є, а JSONL-джерела серії вже немає, і жоден
  датасет його не закріпив;
- за явним запитом користувача — Parquet, не закріплені жодним датасетом
  (перебудовуються кнопкою «Експорт у Parquet»).

ФІНАНСОВІ дані під очистку не потрапляють НІКОЛИ: каталоги сканування —
лише корінь даних, ``history/``, ``history_parquet/``, ``datasets/``;
гаманець (``paper-ledger.sqlite3`` + ``snapshots/``), журнали прогнозів
(``prediction_journal/``), стан циклу (``paper_cycle.json``) та реєстр
ордерів (``order_states.json``) поза скануванням, а кожен запланований
шлях додатково звіряється із захищеним списком перед видаленням.
JSONL-історія (вихідні дані) очисткою не видаляється взагалі.
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path

from .history import HistoryStore
from .parquet_store import ParquetStore

_HISTORY_SUFFIX = ".jsonl"
_PARQUET_SUFFIX = ".parquet"
_TMP_MIN_AGE_SECONDS = 600  # 10 хв: свіжі .tmp може писати живий запис
_SCAN_SUBDIRS = ("", "history", "history_parquet", "datasets")
PROTECTED_SUBDIRS = ("prediction_journal", "snapshots")
PROTECTED_FILES = ("paper-ledger.sqlite3", "paper_cycle.json", "order_states.json",
                   "limit_orders.json", "fee_settings.json")
PROTECTED_NOTE = (
    "Гаманець, журнали прогнозів, стан циклу, лімітні ордери, реєстр ордерів і JSONL-історія "
    "очисткою не видаляються ніколи — видаляються лише похідні дані, "
    "які програма перебудує сама."
)


class StorageError(ValueError):
    """Порушено охоронні правила очищення (шлях поза дозволу/захищений)."""


def _is_protected(data_dir: Path, path: Path) -> bool:
    try:
        rel = path.relative_to(data_dir)
    except ValueError:
        return True  # поза каталогом даних — вважаємо захищеним
    parts = rel.parts
    if parts and parts[0] in PROTECTED_SUBDIRS:
        return True
    return rel.name in PROTECTED_FILES


def _size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


def _pinned_parquet_keys(datasets_root: Path) -> set[str]:
    """Ключі Parquet-серій, закріплених SHA-256 у маніфестах датасетів."""
    pinned: set[str] = set()
    if not datasets_root.exists():
        return pinned
    for path in datasets_root.glob("dataset_*.json"):
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            continue
        if not isinstance(raw, dict):
            continue
        for entry in raw.get("series") or []:
            if not isinstance(entry, dict) or not entry.get("sha256"):
                continue
            symbol, interval = entry.get("symbol"), entry.get("interval")
            if symbol and interval:
                pinned.add(f"{symbol}_{interval}")
    return pinned


def _tmp_files(data_dir: Path) -> list[tuple[Path, int]]:
    found: list[tuple[Path, int]] = []
    now = time.time()
    for sub in _SCAN_SUBDIRS:
        root = data_dir / sub if sub else data_dir
        if not root.exists():
            continue
        for path in sorted(root.glob("*.tmp")):
            if not path.is_file() or _is_protected(data_dir, path):
                continue
            try:
                age = now - path.stat().st_mtime
            except OSError:
                continue
            if age < _TMP_MIN_AGE_SECONDS:
                continue
            found.append((path, _size(path)))
    return found


def _parquet_files(data_dir: Path) -> dict[str, tuple[Path, int]]:
    root = data_dir / "history_parquet"
    files: dict[str, tuple[Path, int]] = {}
    if root.exists():
        for path in sorted(root.glob(f"*{_PARQUET_SUFFIX}")):
            if path.is_file():
                files[path.name[: -len(_PARQUET_SUFFIX)]] = (path, _size(path))
    return files


def build_cleanup_plan(data_dir: str | Path, *, include_unpinned_parquet: bool = False) -> dict:
    """Сухий план очистки: категорії файлів із розмірами, без видалень."""
    root = Path(data_dir).expanduser()
    pinned = _pinned_parquet_keys(root / "datasets")
    parquet = _parquet_files(root)
    history_root = root / "history"

    def _entry(path: Path, size: int) -> dict:
        return {"path": path.relative_to(root).as_posix(), "bytes": size}

    categories = []
    tmp = _tmp_files(root)
    categories.append({
        "id": "temp_files",
        "label": "Тимчасові файли незавершених записів (старші 10 хвилин)",
        "files": [_entry(p, s) for p, s in tmp],
        "total_bytes": sum(s for _, s in tmp),
    })
    orphans = {
        key: value for key, value in parquet.items()
        if key not in pinned
        and not (history_root / f"{key}{_HISTORY_SUFFIX}").exists()
    }
    categories.append({
        "id": "orphan_parquet",
        "label": "Parquet без JSONL-джерела (осиротілі експорти)",
        "files": [_entry(p, s) for p, s in sorted(orphans.values())],
        "total_bytes": sum(s for _, s in orphans.values()),
    })
    if include_unpinned_parquet:
        unpinned = {
            key: value for key, value in parquet.items()
            if key not in pinned and key not in orphans
        }
        categories.append({
            "id": "unpinned_parquet",
            "label": "Parquet без закріплення в датасетах (перебудуються експортом)",
            "files": [_entry(p, s) for p, s in sorted(unpinned.values())],
            "total_bytes": sum(s for _, s in unpinned.values()),
        })
    return {
        "categories": categories,
        "total_reclaimable_bytes": sum(c["total_bytes"] for c in categories),
        "include_unpinned_parquet": include_unpinned_parquet,
    }


def _used_bytes(data_dir: Path) -> int:
    total = 0
    for sub, suffix in (("history", _HISTORY_SUFFIX), ("history_parquet", _PARQUET_SUFFIX)):
        root = data_dir / sub
        if root.exists():
            total += sum(_size(p) for p in root.glob(f"*{suffix}") if p.is_file())
    return total


def storage_report(
    data_dir: str | Path,
    history_store: HistoryStore,
    parquet_store: ParquetStore,
    *,
    include_unpinned_parquet: bool = False,
) -> dict:
    """Бюджет/резерв диска + план очистки (нічого не видаляє)."""
    root = Path(data_dir).expanduser()
    used = _used_bytes(root)
    budget = history_store.disk_limit_bytes
    free = history_store.free_bytes()
    reserve = history_store.min_free_bytes
    return {
        "budget_bytes": budget,
        "used_bytes": used,
        "budget_used_pct": round(used / budget * 100, 1) if budget else None,
        "free_bytes": free,
        "min_free_bytes": reserve,
        "reserve_ok": None if free is None else free >= reserve,
        "cleanup": build_cleanup_plan(
            root, include_unpinned_parquet=include_unpinned_parquet),
        "protected_note": PROTECTED_NOTE,
        "checked_at": datetime.now(timezone.utc).isoformat(),
    }


def perform_cleanup(
    data_dir: str | Path,
    history_store: HistoryStore,
    parquet_store: ParquetStore,
    *,
    include_unpinned_parquet: bool = False,
) -> dict:
    """Виконати план очистки похідних даних; фінансове не чіпає за побудовою."""
    root = Path(data_dir).expanduser()
    plan = build_cleanup_plan(
        root, include_unpinned_parquet=include_unpinned_parquet)
    deleted_files = 0
    deleted_bytes = 0
    errors: list[str] = []
    parquet_keys: list[str] = []
    for category in plan["categories"]:
        for item in category["files"]:
            path = root / item["path"]
            # Охоронна звірка ПЕРЕД кожним видаленням (STOR-001): шлях має
            # лишатись у каталозі даних, не в захищених місцях і мати
            # суфікс похідних даних. Будь-яке порушення — стоп усієї очистки.
            if _is_protected(root, path) or path.suffix not in (".tmp", _PARQUET_SUFFIX):
                raise StorageError(
                    f"Запланований шлях не дозволено видаляти: {item['path']}")
            if category["id"] == "temp_files":
                try:
                    path.unlink(missing_ok=True)
                    deleted_files += 1
                    deleted_bytes += item["bytes"]
                except OSError as exc:
                    errors.append(f"{item['path']}: {exc}")
            else:
                parquet_keys.append(
                    Path(item["path"]).name[: -len(_PARQUET_SUFFIX)])
    if parquet_keys:
        files, byte_count = parquet_store.delete_derived(parquet_keys)
        deleted_files += files
        deleted_bytes += byte_count
    report = storage_report(
        root, history_store, parquet_store,
        include_unpinned_parquet=include_unpinned_parquet)
    report.update({
        "applied": True,
        "deleted_files": deleted_files,
        "deleted_bytes": deleted_bytes,
        "errors": errors,
    })
    return report
