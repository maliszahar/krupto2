"""DIAG-001: persistent diagnostic log for timing problems on the user's machine.

Writes to ``<data_dir>/logs/diagnostics.log`` (rotating, 5 MB x 3 files).
Records only timings and identifiers (path, symbol, page, durations, status
codes) — never tokens, keys, balances or request bodies.

Three kinds of records:
- ``LOOP_LAG``: the asyncio event loop was blocked longer than the threshold.
- ``SLOW_HTTP``: an outbound Binance request took longer than the threshold.
- ``CANDLE_FAIL`` / ``BACKFILL_PAGE``: candle snapshot breakdown and backfill
  page timings, written by the callers.

The file is the single thing the user needs to send for diagnosis.
"""

from __future__ import annotations

import asyncio
import logging
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

LOG_DIRECTORY_NAME = "logs"
LOG_FILE_NAME = "diagnostics.log"
LOOP_LAG_THRESHOLD_SECONDS = 0.5
SLOW_HTTP_THRESHOLD_SECONDS = 2.0
LOOP_PROBE_INTERVAL_SECONDS = 0.25

_logger = logging.getLogger("cas.diagnostics")
_logger.propagate = False
_logger.setLevel(logging.INFO)
_configured_path: Path | None = None


def configure_diagnostic_log(data_dir: str | Path) -> Path:
    """Attach the rotating file handler once; return the log file path."""
    global _configured_path
    directory = Path(data_dir).expanduser() / LOG_DIRECTORY_NAME
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / LOG_FILE_NAME
    if _configured_path == path:
        return path
    for handler in list(_logger.handlers):
        _logger.removeHandler(handler)
        handler.close()
    handler = RotatingFileHandler(path, maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
    _logger.addHandler(handler)
    _configured_path = path
    _logger.info("SESSION_START pid=%s", _pid())
    return path


def _pid() -> int:
    import os

    return os.getpid()


def record(kind: str, message: str) -> None:
    """Write one diagnostic line; never raises into the caller."""
    try:
        _logger.info("%s %s", kind, message)
    except Exception:  # noqa: BLE001 - diagnostics must never break trading paths
        pass


async def loop_lag_monitor(
    interval: float = LOOP_PROBE_INTERVAL_SECONDS,
    threshold: float = LOOP_LAG_THRESHOLD_SECONDS,
) -> None:
    """Log how late the event loop woke up compared with the requested sleep."""
    while True:
        started = time.monotonic()
        await asyncio.sleep(interval)
        lag = time.monotonic() - started - interval
        if lag >= threshold:
            record("LOOP_LAG", f"lag={lag:.3f}s")


def log_slow_http(path: str, elapsed: float, status: int | None, error: str | None = None) -> None:
    if elapsed < SLOW_HTTP_THRESHOLD_SECONDS and error is None:
        return
    suffix = f" error={error}" if error else ""
    record("SLOW_HTTP", f"path={path} elapsed={elapsed:.3f}s status={status}{suffix}")
