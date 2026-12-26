"""Point-in-time instrument registry (INSTRUMENT-001, 0.2.17).

Binance public ``exchangeInfo`` is a moving target: symbols get
listed, halted and delisted; PRICE_FILTER/LOT_SIZE/MIN_NOTIONAL
values change. Any backtest or dataset built "as of" a past moment
silently assumes today's filters. This module keeps an append-only
registry of exchangeInfo snapshots taken over time, so:

- ``first_seen`` / ``latest_as_of`` answer "what did we know about
  this symbol, and when" (point-in-time, not today's truth);
- ``diff_snapshots`` surfaces what changed between two snapshots:
  new listings, symbols that disappeared (delisted between syncs),
  TRADING<->halt transitions, and filter value changes.

Honesty boundary: snapshots exist only where the user synced; a
delisting is inferred as "present in an earlier snapshot, absent in
a later one" — the registry never invents listing dates Binance
does not publish in this public payload. Unknown filter values stay
``None`` (shown as "—"), never guessed.

Storage: one JSON line per symbol per snapshot in
``<data_dir>/instruments.jsonl`` (append-only, like the candle
history). Damaged lines are counted (``invalid_lines``) and skipped,
mirroring the other stores.
"""
from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

INSTRUMENTS_VERSION = "instruments-v1"

FILTER_FIELDS = ("tick_size", "step_size", "min_qty", "min_notional")

_FILTER_SOURCES = {
    "PRICE_FILTER": (("tick_size", "tickSize"),),
    "LOT_SIZE": (("step_size", "stepSize"), ("min_qty", "minQty")),
    "MIN_NOTIONAL": (("min_notional", "minNotional"),),
}


def parse_exchange_info(payload: Any) -> list[dict[str, Any]]:
    """Extract registry records from an exchangeInfo payload.

    Keeps only the point-in-time-relevant facts per symbol: status,
    quote asset, and the trading filters. Anything missing stays
    None — the registry records what Binance said, nothing more.
    """
    records: list[dict[str, Any]] = []
    symbols = payload.get("symbols") if isinstance(payload, dict) else None
    if not isinstance(symbols, list):
        return records
    for entry in symbols:
        if not isinstance(entry, dict):
            continue
        symbol = entry.get("symbol")
        if not isinstance(symbol, str) or not symbol:
            continue
        record: dict[str, Any] = {
            "symbol": symbol.upper(),
            "status": entry.get("status") if isinstance(entry.get("status"), str) else None,
            "quote_asset": entry.get("quoteAsset") if isinstance(entry.get("quoteAsset"), str) else None,
            "tick_size": None,
            "step_size": None,
            "min_qty": None,
            "min_notional": None,
        }
        filters = entry.get("filters")
        if isinstance(filters, list):
            for flt in filters:
                if not isinstance(flt, dict):
                    continue
                for field, source_key in _FILTER_SOURCES.get(flt.get("filterType"), ()):
                    value = flt.get(source_key)
                    record[field] = value if isinstance(value, str) else None
        records.append(record)
    return records


def _snapshot_map(records: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {r["symbol"]: r for r in records if isinstance(r.get("symbol"), str)}


def diff_snapshots(previous: dict[str, dict[str, Any]],
                   current: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """What changed between two snapshots (pure; testable offline).

    ``previous``/``current`` are symbol -> record maps. Delisted means
    "was in the previous snapshot, gone from the current one" — the
    only inference a snapshot registry can honestly make.
    """
    prev_syms = set(previous)
    curr_syms = set(current)
    halted: list[str] = []
    resumed: list[str] = []
    filter_changes: list[dict[str, Any]] = []
    for symbol in sorted(prev_syms & curr_syms):
        before, after = previous[symbol], current[symbol]
        was_trading = before.get("status") == "TRADING"
        now_trading = after.get("status") == "TRADING"
        if was_trading and not now_trading:
            halted.append(symbol)
        elif now_trading and not was_trading:
            resumed.append(symbol)
        for field in FILTER_FIELDS:
            if before.get(field) != after.get(field):
                filter_changes.append({
                    "symbol": symbol, "field": field,
                    "old": before.get(field), "new": after.get(field),
                })
    listed = sorted(curr_syms - prev_syms)
    removed = sorted(prev_syms - curr_syms)
    return {
        "listed": listed,
        "removed": removed,
        "halted": halted,
        "resumed": resumed,
        "filter_changes": filter_changes,
        "counts": {
            "listed": len(listed),
            "removed": len(removed),
            "halted": len(halted),
            "resumed": len(resumed),
            "filter_changes": len(filter_changes),
        },
    }


class InstrumentRegistryStore:
    """Append-only point-in-time registry (one JSON line per record)."""

    def __init__(self, path: str | Path) -> None:
        self._path = Path(path)
        self._lock = threading.Lock()

    # -- writing ----------------------------------------------------------

    def record_snapshot(self, records: list[dict[str, Any]], recorded_at_ms: int) -> int:
        """Append one snapshot (all symbols share the timestamp)."""
        lines = [
            json.dumps({"recorded_at_ms": int(recorded_at_ms), **record},
                       ensure_ascii=False)
            for record in records
        ]
        if not lines:
            return 0
        with self._lock:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with self._path.open("a", encoding="utf-8") as handle:
                handle.write("\n".join(lines) + "\n")
        return len(lines)

    # -- reading ----------------------------------------------------------

    def _read_all(self) -> tuple[list[dict[str, Any]], int]:
        records: list[dict[str, Any]] = []
        invalid = 0
        try:
            lines = self._path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return records, 0
        for line in lines:
            line = line.strip()
            if not line:
                continue
            try:
                parsed = json.loads(line)
            except ValueError:
                invalid += 1
                continue
            if not isinstance(parsed, dict) or not isinstance(parsed.get("symbol"), str) \
                    or not isinstance(parsed.get("recorded_at_ms"), (int, float)):
                invalid += 1
                continue
            records.append(parsed)
        return records, invalid

    def status(self) -> dict[str, Any]:
        with self._lock:
            records, invalid = self._read_all()
        timestamps = [r["recorded_at_ms"] for r in records]
        return {
            "version": INSTRUMENTS_VERSION,
            "symbols_known": len({r["symbol"] for r in records}),
            "records": len(records),
            "snapshots": len(set(timestamps)),
            "first_recorded_at_ms": min(timestamps) if timestamps else None,
            "last_recorded_at_ms": max(timestamps) if timestamps else None,
            "invalid_lines": invalid,
        }

    def latest_snapshot(self) -> tuple[int | None, dict[str, dict[str, Any]]]:
        """(timestamp, symbol->record) of the newest snapshot, or (None, {})."""
        with self._lock:
            records, _invalid = self._read_all()
        if not records:
            return None, {}
        newest = max(r["recorded_at_ms"] for r in records)
        return int(newest), _snapshot_map(
            [r for r in records if r["recorded_at_ms"] == newest])

    def latest_as_of(self, symbol: str, ts_ms: int | None = None) -> dict[str, Any] | None:
        """Newest record for symbol at or before ts_ms (point-in-time)."""
        symbol = symbol.upper()
        with self._lock:
            records, _invalid = self._read_all()
        best: dict[str, Any] | None = None
        for record in records:
            if record["symbol"] != symbol:
                continue
            if ts_ms is not None and record["recorded_at_ms"] > ts_ms:
                continue
            if best is None or record["recorded_at_ms"] >= best["recorded_at_ms"]:
                best = record
        return best

    def first_seen(self, symbol: str) -> dict[str, Any] | None:
        symbol = symbol.upper()
        with self._lock:
            records, _invalid = self._read_all()
        seen = [r for r in records if r["symbol"] == symbol]
        if not seen:
            return None
        return min(seen, key=lambda r: r["recorded_at_ms"])

    def history(self, symbol: str, limit: int = 20) -> list[dict[str, Any]]:
        """All records for symbol, newest first (capped at limit)."""
        symbol = symbol.upper()
        with self._lock:
            records, _invalid = self._read_all()
        own = [r for r in records if r["symbol"] == symbol]
        own.sort(key=lambda r: r["recorded_at_ms"], reverse=True)
        return own[: max(0, int(limit))]
