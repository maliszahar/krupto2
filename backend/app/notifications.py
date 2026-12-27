"""NOTIFY-001 (0.6.0): in-app notifications with priority levels + anti-spam.

A bounded in-memory ring of notification items the frontend polls
(``GET /api/notifications?after_id=``): executions, protective/limit
fills, cycle blocks and execution errors emit here, the UI shows toasts
and plays a sound per level (settings live in the frontend). Levels
carry priority (``info`` < ``success`` < ``warn`` < ``error`` is *not* a
total order — the UI filter is "all" vs "warn+error"); identical events
are deduplicated by key inside a time window so a repeating block or a
retry storm cannot spam the user (or the sound).

Notifications are ephemeral by design (last ``MAX_ITEMS`` kept in RAM);
they never gate or break trading paths — emitters swallow failures.
"""
from __future__ import annotations

import threading
import time
from datetime import datetime, timezone

LEVELS = ("info", "success", "warn", "error")
MAX_ITEMS = 200


class NotificationStore:
    """Bounded ring + dedup windows, thread-safe, optional injected clock."""

    def __init__(self, *, max_items: int = MAX_ITEMS) -> None:
        self._max_items = max(1, int(max_items))
        self._lock = threading.Lock()
        self._items: list[dict] = []
        self._seq = 0
        self._dedup: dict[str, float] = {}

    def emit(self, level: str, category: str, title: str, detail: str = "", *,
             dedup_key: str | None = None, dedup_window_s: float = 60.0,
             now: float | None = None) -> dict | None:
        """Record one notification; returns the item or None when deduped."""
        if level not in LEVELS:
            raise ValueError(f"Невідомий рівень сповіщення: {level!r}")
        ts = time.time() if now is None else float(now)
        with self._lock:
            if dedup_key is not None:
                last = self._dedup.get(dedup_key)
                if last is not None and ts - last < dedup_window_s:
                    return None
                self._dedup[dedup_key] = ts
                if len(self._dedup) > 1000:  # прибирання рідко, щоб не роздувати
                    self._dedup = {
                        key: seen for key, seen in self._dedup.items()
                        if ts - seen < max(dedup_window_s, 60.0)
                    }
            self._seq += 1
            item = {
                "id": self._seq,
                "ts": datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(),
                "level": level,
                "category": str(category)[:40],
                "title": str(title)[:160],
                "detail": str(detail)[:500],
            }
            self._items.append(item)
            while len(self._items) > self._max_items:
                self._items.pop(0)
            return dict(item)

    def list_after(self, after_id: int = 0, limit: int = 50) -> dict:
        with self._lock:
            fresh = [dict(item) for item in self._items if item["id"] > after_id]
            return {"items": fresh[-max(1, limit):], "latest_id": self._seq}

    def clear(self) -> None:
        """Test hook: forget everything (production code never calls this)."""
        with self._lock:
            self._items.clear()
            self._seq = 0
            self._dedup.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._items)


STORE = NotificationStore()
