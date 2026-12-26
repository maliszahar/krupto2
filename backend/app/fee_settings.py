"""Fee payment mode setting (FEE-001, 0.7.0): USDT (default) or BNB.

Persisted as a small JSON file next to the other wallet-adjacent state
(``fee_settings.json``, protected from STOR-001 cleanup like the rest).
When the mode is BNB, execution paths price the fee in BNB at a fresh
BNB/USDT quote with the simulation discount from the fee policy; when
the BNB balance cannot cover it, the wallet honestly falls back to a fee
in the traded asset (engine semantics) and the trade payload says so.
"""
from __future__ import annotations

import json
import os
import threading
from dataclasses import dataclass, replace
from pathlib import Path

USDT = "USDT"
BNB = "BNB"
MODES = frozenset({USDT, BNB})


class FeeSettingsError(ValueError):
    """Fee-settings file is corrupt or the mode value is invalid."""


@dataclass(frozen=True, slots=True)
class FeeSettings:
    mode: str = USDT

    def __post_init__(self) -> None:
        if self.mode not in MODES:
            raise FeeSettingsError(f"Некоректний режим комісії: {self.mode!r}.")


class FeeSettingsStore:
    """JSON-persisted fee payment mode (locked, atomic replace)."""

    def __init__(self, path: str | Path) -> None:
        self._path = Path(path).expanduser()
        self._lock = threading.RLock()

    def get(self) -> FeeSettings:
        with self._lock:
            if not self._path.exists():
                return FeeSettings()
            try:
                raw = json.loads(self._path.read_text(encoding="utf-8"))
                return FeeSettings(mode=str(raw["mode"]))
            except (KeyError, TypeError, ValueError, OSError) as exc:
                raise FeeSettingsError(
                    "Файл налаштувань комісії (fee_settings.json) пошкоджено або має "
                    "невідомий формат; режим не скинуто мовчки. Виправте або видаліть "
                    "fee_settings.json вручну."
                ) from exc

    def get_mode(self) -> str:
        return self.get().mode

    def set_mode(self, mode: str) -> FeeSettings:
        settings = FeeSettings(mode=mode)  # валідація в dataclass
        with self._lock:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = self._path.with_suffix(".json.tmp")
            tmp_path.write_text(
                json.dumps({"mode": settings.mode}, indent=2, sort_keys=True),
                encoding="utf-8")
            os.replace(tmp_path, self._path)
            return replace(settings)
