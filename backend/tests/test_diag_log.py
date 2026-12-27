"""DIAG-001: diagnostic log records real timing problems and nothing else."""

import asyncio
import faulthandler
import os
import time

from backend.app import diag_log


def _read(path) -> str:
    return path.read_text(encoding="utf-8")


def test_configure_creates_rotating_file_in_data_dir(tmp_path):
    path = diag_log.configure_diagnostic_log(tmp_path)
    assert path == tmp_path / "logs" / "diagnostics.log"
    assert path.exists()
    assert "SESSION_START" in _read(path)


def test_loop_monitor_detects_blocked_event_loop(tmp_path):
    path = diag_log.configure_diagnostic_log(tmp_path)

    async def scenario():
        monitor = asyncio.create_task(diag_log.loop_lag_monitor(interval=0.05, threshold=0.2))
        await asyncio.sleep(0.1)
        time.sleep(0.5)  # блокування loop, як синхронний шматок у обробнику
        await asyncio.sleep(0.1)
        monitor.cancel()
        try:
            await monitor
        except asyncio.CancelledError:
            pass

    asyncio.run(scenario())
    assert "LOOP_LAG" in _read(path)


def test_idle_loop_writes_no_lag_lines(tmp_path):
    path = diag_log.configure_diagnostic_log(tmp_path)

    async def scenario():
        monitor = asyncio.create_task(diag_log.loop_lag_monitor(interval=0.05, threshold=0.2))
        await asyncio.sleep(0.3)
        monitor.cancel()
        try:
            await monitor
        except asyncio.CancelledError:
            pass

    asyncio.run(scenario())
    assert "LOOP_LAG" not in _read(path)


def test_slow_http_logs_only_slow_or_failed_calls_and_never_query(tmp_path):
    path = diag_log.configure_diagnostic_log(tmp_path)
    diag_log.log_slow_http("/api/v3/klines", 0.1, 200)
    assert "SLOW_HTTP" not in _read(path)
    diag_log.log_slow_http("/api/v3/klines", 3.5, 200)
    diag_log.log_slow_http("/api/v3/time", 0.2, None, error="ReadTimeout")
    text = _read(path)
    assert "SLOW_HTTP path=/api/v3/klines elapsed=3.500s status=200" in text
    assert "error=ReadTimeout" in text
    assert "?" not in text.split("SLOW_HTTP", 1)[1].split("\n")[0]


def _blocking_culprit():
    time.sleep(1.2)  # синхронний блок loop; ім'я має з'явитися у stall-файлі


def test_stall_dump_names_the_function_that_blocked_the_loop(tmp_path):
    diag_log.configure_diagnostic_log(tmp_path)

    async def scenario():
        monitor = asyncio.create_task(
            diag_log.loop_lag_monitor(interval=0.05, threshold=0.2, stall_seconds=0.4))
        await asyncio.sleep(0.1)
        _blocking_culprit()
        await asyncio.sleep(0.1)
        monitor.cancel()
        try:
            await monitor
        except asyncio.CancelledError:
            pass

    asyncio.run(scenario())
    stall = tmp_path / "logs" / f"stall-{os.getpid()}.log"
    assert stall.exists()
    assert "_blocking_culprit" in stall.read_text(encoding="utf-8")


def test_log_lines_carry_pid(tmp_path):
    path = diag_log.configure_diagnostic_log(tmp_path)
    diag_log.record("TEST_LINE", "x=1")
    assert f"pid={os.getpid()} TEST_LINE x=1" in _read(path)


def test_fatal_dump_is_enabled_and_file_created(tmp_path):
    diag_log.configure_diagnostic_log(tmp_path)
    assert faulthandler.is_enabled()
    assert (tmp_path / "logs" / f"fatal-{os.getpid()}.log").exists()
