"""DIAG-001d regression: /api/system/status must not block the event loop.

Field stall dump (stall-29752.log, 27.12): the event loop was inside
`system_status` -> `_safe_disk_usage` -> `psutil.disk_usage` (synchronous system
call on a slow volume). While it ran, every other route timed out.
"""

import asyncio
import time

from backend.app import main


async def _ticker(counter: list[int], stop: asyncio.Event) -> None:
    while not stop.is_set():
        counter[0] += 1
        await asyncio.sleep(0.01)


class _Store:
    min_free_bytes = 1024**3

    def free_bytes(self):
        time.sleep(0.6)  # повільний том
        return 5 * 1024**3


def test_system_status_disk_calls_do_not_block_event_loop(monkeypatch):
    def slow_disk_usage(path):
        time.sleep(0.6)  # синхронний системний виклик на повільному томі
        return None

    monkeypatch.setattr(main, "_safe_disk_usage", slow_disk_usage)
    monkeypatch.setattr(main, "_get_history_store", lambda: _Store())
    monkeypatch.setattr(main, "_gpu_metrics", lambda: {})

    async def run() -> int:
        counter = [0]
        stop = asyncio.Event()
        ticker = asyncio.create_task(_ticker(counter, stop))
        try:
            payload = await main.system_status()
        finally:
            stop.set()
            await ticker
        assert "disk_reserve_ok" in payload
        return counter[0]

    ticks = asyncio.run(run())
    # ~1.2 с синхронних дискових викликів; вільний loop дає ~100 тіків, заблокований — кілька.
    assert ticks >= 20, f"event loop was blocked: only {ticks} ticks during disk status"
