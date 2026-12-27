"""Regression: a slow journal read must not freeze the whole backend event loop.

Field log (0.2.72 dev run): unrelated routes (/api/market/prices,
/api/predictions/list, candle snapshot) all timed out together. Root cause in
`signals_top`: `per_model_stats()` ran synchronously inside an async handler,
so a full journal re-read blocked every other request until it finished.
"""
import asyncio
import time

from backend.app import main


class SlowPredictionLog:
    """Stands in for a journal whose cold aggregate read takes ~0.6 s."""

    def per_model_stats(self):
        time.sleep(0.6)
        return {}


async def _ticker(counter: list[int], stop: asyncio.Event) -> None:
    while not stop.is_set():
        counter[0] += 1
        await asyncio.sleep(0.01)


def test_signals_top_does_not_block_event_loop(monkeypatch):
    monkeypatch.setattr(main, "_get_prediction_log", lambda: SlowPredictionLog())
    monkeypatch.setattr(main, "_enforce_ram_guard", lambda: None)
    # No network: the universe is empty, so candidates fall back to SYMBOLS.
    async def no_universe():
        return {"tickers": {}}
    monkeypatch.setattr(main.service, "universe_tickers", no_universe)
    # Stop the handler right after the slow step; no real history is touched.
    def no_history():
        raise RuntimeError("stop after slow step")
    monkeypatch.setattr(main, "_get_history_store", no_history)

    async def run() -> int:
        counter = [0]
        stop = asyncio.Event()
        ticker = asyncio.create_task(_ticker(counter, stop))
        try:
            await main.signals_top(main.TopSignalsRequest(interval="1m", limit=3))
        except Exception:
            pass  # expected: the fake history store stops the handler
        finally:
            stop.set()
            await ticker
        return counter[0]

    ticks = asyncio.run(run())
    # ~0.6 s of free loop time at 10 ms per tick is ~50 ticks; a blocked loop gives ~1–2.
    assert ticks >= 20, f"event loop was blocked: only {ticks} ticks during slow journal read"
