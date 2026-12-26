"""Resource profiles with task priorities (RES-001, 0.2.16).

Heavy analysis jobs (Parquet export, dataset build, baselines /
walk-forward / label models, backtests, universe-wide history
collection) must never starve the interactive path — fresh prices,
wallet trades and protection exits stay responsive while a big job
runs. This module is the pure decision core plus the gate:

- profiles (eco/balanced/full) cap how many background jobs may run
  at once (``background_workers``) and how much RAM they must leave
  free (``ram_reserve_pct`` of total RAM — a percentage, so a profile
  behaves sanely on both a 32 GB workstation and a small container);
- ``detect_profile`` suggests a profile from CPU cores + RAM;
- the RAM guard refuses to START a heavy job that would eat into the
  reserve (409 [RESOURCE_GUARD] in main.py) instead of letting the
  machine swap itself to death;
- ``BackgroundGate`` is the counting semaphore behind the cap.

Honesty boundary: all model math in this app is pure Python on the
CPU — the GPU is monitored (nvidia-smi) but never used for compute,
so profiles do not pretend otherwise (``gpu_mode`` is informational).
Interactive endpoints never take gate slots: only background jobs do.
"""
from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

RESOURCES_VERSION = "resources-v1"

PROFILES: dict[str, dict[str, Any]] = {
    "eco": {
        "label_uk": "Економний",
        "background_workers": 1,
        "ram_reserve_pct": 25,
        "description_uk": ("Важкі задачі — по одній; компʼютер лишається "
                           "максимально чуйним для графіка й цін."),
    },
    "balanced": {
        "label_uk": "Збалансований",
        "background_workers": 2,
        "ram_reserve_pct": 12,
        "description_uk": ("Дві важкі задачі паралельно; "
                           "стандартний режим для звичайної роботи."),
    },
    "full": {
        "label_uk": "Повний",
        "background_workers": 4,
        "ram_reserve_pct": 5,
        "description_uk": ("До чотирьох важких задач паралельно — "
                             "найшвидше, але може гальмувати інші програми."),
    },
}

DEFAULT_PROFILE = "balanced"

GPU_MODE = "monitor-only"
GPU_NOTE_UK = ("Обчислення моделей — на CPU (чистий Python); GPU лише "
               "моніториться (nvidia-smi), як і раніше.")

BACKGROUND_TASKS_UK = [
    "експорт у Parquet",
    "збірка датасету",
    "бейзлайн / walk-forward / горизонти / моделі міток",
    "бектести стратегій і моделей",
    "історія для всіх монет універсу",
]


class ResourceSettingsError(ValueError):
    """Requested profile is unknown or the payload is malformed."""


def validate_profile(raw: Any) -> str:
    if not isinstance(raw, str) or raw not in PROFILES:
        raise ResourceSettingsError(
            "Профіль має бути одним із: " + ", ".join(sorted(PROFILES)) + ".")
    return raw


def detect_profile(cpu_count: int, ram_total_gb: float) -> str:
    """Suggested profile for this machine (cores x RAM tiers)."""
    cores = int(cpu_count or 0)
    ram = float(ram_total_gb or 0)
    if cores >= 8 and ram >= 16:
        return "full"
    if cores >= 4 and ram >= 8:
        return "balanced"
    return "eco"


def ram_reserve_gb(profile: str, ram_total_gb: float) -> float:
    pct = PROFILES[profile]["ram_reserve_pct"]
    return round(float(ram_total_gb or 0) * pct / 100.0, 2)


def ram_guard_allows(profile: str, ram_total_gb: float,
                     ram_available_gb: float) -> bool:
    """True when a heavy job may start without eating into the reserve.

    Unknown totals (0) never block: we do not refuse work on numbers
    we could not measure.
    """
    total = float(ram_total_gb or 0)
    if total <= 0:
        return True
    return float(ram_available_gb or 0) >= ram_reserve_gb(profile, total)


class BackgroundGate:
    """Counting semaphore capping concurrent background (heavy) jobs."""

    def __init__(self, workers: int) -> None:
        self._workers = max(1, int(workers))
        self._semaphore = threading.BoundedSemaphore(self._workers)
        self._lock = threading.Lock()
        self._active = 0

    @property
    def workers(self) -> int:
        return self._workers

    @property
    def active_count(self) -> int:
        with self._lock:
            return self._active

    def acquire(self) -> None:
        self._semaphore.acquire()
        with self._lock:
            self._active += 1

    def release(self) -> None:
        with self._lock:
            self._active = max(0, self._active - 1)
        try:
            self._semaphore.release()
        except ValueError:  # defensive: never release past the bound
            pass


class ResourceStore:
    """Persisted profile choice in ``<data_dir>/resources.json``.

    ``get_profile`` returns the saved profile or None meaning "auto"
    (suggested from hardware). A corrupted file fails closed to the
    most restrictive profile ("eco") rather than guessing "full".
    """

    def __init__(self, path: str | Path) -> None:
        self._path = Path(path)
        self._lock = threading.Lock()

    def get_profile(self) -> str | None:
        with self._lock:
            if not self._path.exists():
                return None
            try:
                raw = json.loads(self._path.read_text(encoding="utf-8"))
                return validate_profile(raw.get("profile"))
            except (OSError, ValueError, AttributeError):
                return "eco"  # fail closed: least background parallelism

    def set_profile(self, raw: Any) -> str:
        profile = validate_profile(raw)
        payload = {"version": RESOURCES_VERSION, "profile": profile}
        with self._lock:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._path.with_suffix(".tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                           encoding="utf-8")
            tmp.replace(self._path)
        return profile
