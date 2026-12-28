"""MY SIGNALS (0.2.89): persistent signals from admitted-model consensus.

A signal is born when, for one (symbol, interval), the models that hold
voting rights on that pair agree by strict majority on a direction.
Voting rights are earned honestly from the prediction journal's joint
statistics: a model votes on (coin × 1m/3m/5m) only when it has at
least ``GATE_MIN_SCORED`` scored predictions there AND its historical
accuracy is not below the user threshold (default 60%, range 50–95).
Excluded models never influence the consensus; with no admitted model
there is no signal, and a single admitted model produces a signal
honestly labelled one-model, not a consensus.

Lifecycle (one active signal per coin×interval, no duplicates):
NEW → ACTIVE on the next still-valid evaluation; STRENGTHENING when
the admitted majority grows, WEAKENING when it shrinks but holds,
INVALIDATED when the majority flips or vanishes, EXPIRED after
``EXPIRY_BARS`` bars without reaching TP/SL, COMPLETED on TP2 or SL
(TP1 emits a notification but the signal keeps running). SL/TP levels
are ATR multiples fixed at creation (SL 1×, TP1 2×, TP2 3× ATR14 —
the same family as the dataset's triple-barrier labels), so the
risk/reward to TP1 is 2.0 by construction and is labelled as such.
Results are shown gross and net of an assumed round-trip taker fee
plus a disclosed slippage assumption (0.05% per side); these are
analytics assumptions, not recorded fills.

Votes come from the journal's latest live predictions per model
(``PredictionLogStore.latest_predictions``), never from retraining —
the on-demand «Топ сигналів» snapshot (SIG-001) is untouched. The
engine is pure logic over injected snapshots (tests drive it with
fixtures); ``main.py`` owns the background loop, price fetching and
notification emission. Signals never place orders and never touch the
wallet: this is a paper-watching surface only.
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

from .history import INTERVALS_MS

MY_SIGNALS_VERSION = "my-signals-v1"
SIGNAL_INTERVALS = ("1m", "3m", "5m")
STRATEGIES = ("logistic", "forest", "knn", "regression", "multi_1m5m", "boosting", "book_agent")

GATE_MIN_SCORED = 100
MIN_ACCURACY_FLOOR = 50
MIN_ACCURACY_CEIL = 95
DEFAULT_MIN_ACCURACY_PCT = 60

ATR_PERIOD = 14
SL_ATR_MULT = 1.0
TP1_ATR_MULT = 2.0
TP2_ATR_MULT = 3.0
EXPIRY_BARS = 15
VOTE_FRESH_BARS = 3

# Disclosed analytics assumptions for the net result (not recorded fills).
FEE_ROUNDTRIP_PCT = 0.2
SLIPPAGE_PER_SIDE_PCT = 0.05

STRONG_MIN_VOTES = 3
STRONG_MIN_SHARE = 0.75

STATUS_NEW = "NEW"
STATUS_ACTIVE = "ACTIVE"
STATUS_STRENGTHENING = "STRENGTHENING"
STATUS_WEAKENING = "WEAKENING"
STATUS_INVALIDATED = "INVALIDATED"
STATUS_EXPIRED = "EXPIRED"
STATUS_COMPLETED = "COMPLETED"
ACTIVE_STATUSES = (STATUS_NEW, STATUS_ACTIVE, STATUS_STRENGTHENING, STATUS_WEAKENING)
TERMINAL_STATUSES = (STATUS_INVALIDATED, STATUS_EXPIRED, STATUS_COMPLETED)

NOTIFY_TYPES = ("new", "strong", "strengthened", "weakened", "invalidated", "tp", "sl", "completed")
EVENT_LEVELS = {
    "new": "info",
    "strong": "success",
    "strengthened": "info",
    "weakened": "warn",
    "invalidated": "warn",
    "tp": "success",
    "sl": "error",
    "completed": "success",
}

MAX_SIGNAL_HISTORY = 1000


class SignalSettingsError(ValueError):
    """Signal settings file/value is invalid (fail closed, keep old)."""


def default_settings() -> dict:
    return {
        "min_accuracy_pct": DEFAULT_MIN_ACCURACY_PCT,
        "notifications": {
            "enabled": True,
            "sound": True,
            "types": {event_type: True for event_type in NOTIFY_TYPES},
        },
    }


def _validate_patch(patch) -> dict:
    if not isinstance(patch, dict):
        raise SignalSettingsError("Налаштування мають бути обʼєктом.")
    cleaned: dict = {}
    if "min_accuracy_pct" in patch:
        value = patch["min_accuracy_pct"]
        if isinstance(value, bool) or not isinstance(value, int):
            raise SignalSettingsError("Мінімальна точність має бути цілим числом (%).")
        if not MIN_ACCURACY_FLOOR <= value <= MIN_ACCURACY_CEIL:
            raise SignalSettingsError(
                f"Мінімальна точність — від {MIN_ACCURACY_FLOOR}% до {MIN_ACCURACY_CEIL}%.")
        cleaned["min_accuracy_pct"] = value
    if "notifications" in patch:
        notifications = patch["notifications"]
        if not isinstance(notifications, dict):
            raise SignalSettingsError("Налаштування сповіщень мають бути обʼєктом.")
        cleaned_notifications: dict = {}
        for flag in ("enabled", "sound"):
            if flag in notifications:
                if not isinstance(notifications[flag], bool):
                    raise SignalSettingsError(f"Поле «{flag}» має бути true/false.")
                cleaned_notifications[flag] = notifications[flag]
        if "types" in notifications:
            types = notifications["types"]
            if not isinstance(types, dict):
                raise SignalSettingsError("Типи сповіщень мають бути обʼєктом.")
            cleaned_types = {}
            for event_type, enabled in types.items():
                if event_type not in NOTIFY_TYPES:
                    raise SignalSettingsError(f"Невідомий тип сповіщення: {event_type!r}.")
                if not isinstance(enabled, bool):
                    raise SignalSettingsError(f"Тип «{event_type}» має бути true/false.")
                cleaned_types[event_type] = enabled
            cleaned_notifications["types"] = cleaned_types
        cleaned["notifications"] = cleaned_notifications
    return cleaned


class SignalSettingsStore:
    """JSON-persisted signal settings (locked, atomic replace)."""

    def __init__(self, path: str | Path) -> None:
        self._path = Path(path).expanduser()
        self._lock = threading.RLock()

    def get(self) -> dict:
        with self._lock:
            data = default_settings()
            if not self._path.exists():
                return data
            try:
                raw = json.loads(self._path.read_text(encoding="utf-8"))
            except (ValueError, OSError):
                return data  # битий файл не блокує програму: чесні дефолти
            if not isinstance(raw, dict):
                return data
            try:
                cleaned = _validate_patch(raw)
            except SignalSettingsError:
                return data
            _merge_into(data, cleaned)
            return data

    def update(self, patch: dict) -> dict:
        cleaned = _validate_patch(patch)
        with self._lock:
            data = self.get()
            _merge_into(data, cleaned)
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(tmp, self._path)
            return data


def _merge_into(target: dict, patch: dict) -> None:
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(target.get(key), dict):
            _merge_into(target[key], value)
        else:
            target[key] = value


def notification_allowed(settings: dict, event_type: str) -> bool:
    """Engine-side gating: master switch + per-type toggle (spec §4/§6)."""
    notifications = (settings or {}).get("notifications") or {}
    if not notifications.get("enabled", True):
        return False
    return bool((notifications.get("types") or {}).get(event_type, True))


# ---------------------------------------------------------------------------
# Voting gate (pure)
# ---------------------------------------------------------------------------

def build_gate(cells: list[dict], ready: bool, min_accuracy_pct: int) -> dict[tuple, dict]:
    """Aggregate joint cells over horizons per (strategy, symbol, interval).

    Returns {(strategy, symbol, interval): {scored, correct, accuracy_pct,
    admitted, reason}} for every key present in cells. Admission needs
    the joint state ready, >= GATE_MIN_SCORED scored and accuracy not
    below the threshold; the human-readable reason is always attached.
    """
    aggregated: dict[tuple, dict] = {}
    for cell in cells or []:
        if not isinstance(cell, dict):
            continue
        key = (cell.get("strategy"), cell.get("symbol"), cell.get("interval"))
        if not all(isinstance(part, str) for part in key):
            continue
        row = aggregated.setdefault(key, {"scored": 0, "correct": 0})
        scored = cell.get("scored") or 0
        correct = cell.get("correct") or 0
        if isinstance(scored, int) and scored > 0:
            row["scored"] += scored
        if isinstance(correct, int) and correct > 0:
            row["correct"] += correct
    gate: dict[tuple, dict] = {}
    for key, row in aggregated.items():
        scored = row["scored"]
        accuracy = round(100.0 * row["correct"] / scored, 2) if scored else None
        admitted, reason = _admission(ready, scored, accuracy, min_accuracy_pct)
        gate[key] = {"scored": scored, "correct": row["correct"],
                     "accuracy_pct": accuracy, "admitted": admitted, "reason": reason}
    return gate


def _admission(ready: bool, scored: int, accuracy, min_accuracy_pct: int) -> tuple[bool, str]:
    if not ready:
        return False, "joint_not_ready"
    if scored < GATE_MIN_SCORED:
        return False, "insufficient_data"
    if accuracy is None or accuracy < min_accuracy_pct:
        return False, "below_threshold"
    return True, "ok"


def gate_row(gate: dict, ready: bool, min_accuracy_pct: int, key: tuple) -> dict:
    """Gate verdict for one (strategy, symbol, interval), cell or not."""
    row = gate.get(key)
    if row is None:
        admitted, reason = _admission(ready, 0, None, min_accuracy_pct)
        return {"scored": 0, "correct": 0, "accuracy_pct": None,
                "admitted": admitted, "reason": reason}
    return dict(row)


# ---------------------------------------------------------------------------
# Votes (pure)
# ---------------------------------------------------------------------------

def _entry_direction(entry: dict):
    direction = entry.get("direction") or entry.get("predicted_direction")
    if direction in ("UP", "DOWN"):
        return direction
    returned = entry.get("predicted_return_pct")
    if isinstance(returned, (int, float)) and not isinstance(returned, bool) and returned != 0:
        return "UP" if returned > 0 else "DOWN"
    return None


def _entry_probability(entry: dict):
    for field in ("probability_up", "predicted_probability_up"):
        value = entry.get(field)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
    return None


def collect_votes(latest_by_strategy: dict, gate: dict, ready: bool,
                  min_accuracy_pct: int, now_ms: int) -> dict[tuple, dict]:
    """Latest fresh vote per admitted model, grouped by (symbol, interval).

    Only admitted models vote (spec §2). Per model+pair the newest bar
    across horizons wins. Returns {(symbol, interval): {strategy: vote}}
    with vote {direction, probability_up, bar_open_time_ms, horizon_bars,
    accuracy_pct, scored}.
    """
    grouped: dict[tuple, dict] = {}
    for strategy in STRATEGIES:
        per_series = (latest_by_strategy or {}).get(strategy) or {}
        best_by_pair: dict[tuple, tuple] = {}
        for (symbol, interval, horizon), entry in per_series.items():
            if interval not in SIGNAL_INTERVALS or not isinstance(entry, dict):
                continue
            bar_open = entry.get("bar_open_time_ms")
            if not isinstance(bar_open, int) or isinstance(bar_open, bool):
                continue
            rank = (bar_open, horizon if isinstance(horizon, int) else 0)
            current = best_by_pair.get((symbol, interval))
            if current is None or rank > current[0]:
                best_by_pair[(symbol, interval)] = (rank, entry, horizon)
        for (symbol, interval), (_rank, entry, horizon) in best_by_pair.items():
            verdict = gate_row(gate, ready, min_accuracy_pct, (strategy, symbol, interval))
            if not verdict["admitted"]:
                continue
            direction = _entry_direction(entry)
            if direction is None:
                continue
            bar_open = entry["bar_open_time_ms"]
            interval_ms = INTERVALS_MS[interval]
            fresh = now_ms - VOTE_FRESH_BARS * interval_ms <= bar_open <= now_ms + interval_ms
            if not fresh:
                continue
            grouped.setdefault((symbol, interval), {})[strategy] = {
                "direction": direction,
                "probability_up": _entry_probability(entry),
                "bar_open_time_ms": bar_open,
                "horizon_bars": horizon if isinstance(horizon, int) else None,
                "accuracy_pct": verdict["accuracy_pct"],
                "scored": verdict["scored"],
            }
    return grouped


def voting_table(symbol: str, interval: str, latest_by_strategy: dict, gate: dict,
                 ready: bool, min_accuracy_pct: int, now_ms: int) -> list[dict]:
    """Per-model voting-rights rows for the settings block (spec §2)."""
    rows = []
    for strategy in STRATEGIES:
        verdict = gate_row(gate, ready, min_accuracy_pct, (strategy, symbol, interval))
        vote = None
        per_series = (latest_by_strategy or {}).get(strategy) or {}
        candidates = [
            (entry.get("bar_open_time_ms"), horizon, entry)
            for (sym, iv, horizon), entry in per_series.items()
            if sym == symbol and iv == interval and isinstance(entry, dict)
        ]
        candidates = [c for c in candidates if isinstance(c[0], int) and not isinstance(c[0], bool)]
        if candidates:
            bar_open, horizon, entry = max(candidates, key=lambda c: (c[0], c[1] if isinstance(c[1], int) else 0))
            direction = _entry_direction(entry)
            interval_ms = INTERVALS_MS.get(interval, 60_000)
            fresh = now_ms - VOTE_FRESH_BARS * interval_ms <= bar_open <= now_ms + interval_ms
            if direction is not None:
                vote = {
                    "direction": direction,
                    "probability_up": _entry_probability(entry),
                    "bar_open_time_ms": bar_open,
                    "horizon_bars": horizon if isinstance(horizon, int) else None,
                    "fresh": bool(fresh),
                    "counts": bool(verdict["admitted"] and fresh),
                }
        rows.append({
            "strategy": strategy,
            "accuracy_pct": verdict["accuracy_pct"],
            "scored": verdict["scored"],
            "correct": verdict["correct"],
            "admitted": verdict["admitted"],
            "reason": verdict["reason"],
            "vote": vote,
        })
    return rows


def atr_from_columns(columns: dict, period: int = ATR_PERIOD):
    """Simple-mean ATR over the last ``period`` true ranges (floats)."""
    try:
        highs = [float(v) for v in (columns.get("high") or [])]
        lows = [float(v) for v in (columns.get("low") or [])]
        closes = [float(v) for v in (columns.get("close") or [])]
    except (TypeError, ValueError):
        return None
    count = min(len(highs), len(lows), len(closes))
    if count < period + 1:
        return None
    highs, lows, closes = highs[-period - 1:], lows[-period - 1:], closes[-period - 1:]
    ranges = []
    for index in range(1, len(highs)):
        true_range = max(
            highs[index] - lows[index],
            abs(highs[index] - closes[index - 1]),
            abs(lows[index] - closes[index - 1]),
        )
        ranges.append(true_range)
    value = sum(ranges[-period:]) / period
    return value if value > 0 else None


# ---------------------------------------------------------------------------
# Engine (state + transitions, IO injected by the caller)
# ---------------------------------------------------------------------------

class SignalEngine:
    """Signal lifecycle state machine. Pure: inputs are snapshots."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._signals: dict[str, dict] = {}
        self._active_by_key: dict[tuple, str] = {}
        self._counter = 0
        self.last_tick_ms: int | None = None
        self.gate_ready = False

    # -- persistence ---------------------------------------------------------
    def load(self, path: str | Path) -> None:
        path = Path(path)
        with self._lock:
            if not path.exists():
                return
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
            except (ValueError, OSError):
                return
            if not isinstance(raw, dict) or raw.get("version") != MY_SIGNALS_VERSION:
                return
            signals = raw.get("signals")
            if not isinstance(signals, list):
                return
            self._signals = {}
            self._active_by_key = {}
            max_counter = 0
            for signal in signals:
                if not isinstance(signal, dict) or not isinstance(signal.get("id"), str):
                    continue
                self._signals[signal["id"]] = signal
                try:
                    max_counter = max(max_counter, int(str(signal["id"]).rsplit("-", 1)[-1]))
                except ValueError:
                    pass
                if signal.get("status") in ACTIVE_STATUSES:
                    self._active_by_key[(signal.get("symbol"), signal.get("interval"))] = signal["id"]
            self._counter = max(int(raw.get("counter") or 0), max_counter)
            self.last_tick_ms = raw.get("last_tick_ms") if isinstance(raw.get("last_tick_ms"), int) else None

    def save(self, path: str | Path) -> None:
        path = Path(path)
        with self._lock:
            payload = {
                "version": MY_SIGNALS_VERSION,
                "counter": self._counter,
                "last_tick_ms": self.last_tick_ms,
                "signals": list(self._signals.values()),
            }
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(tmp, path)

    # -- views ---------------------------------------------------------------
    def active_signals(self) -> list[dict]:
        with self._lock:
            return [dict(s) for s in self._signals.values() if s.get("status") in ACTIVE_STATUSES]

    def view(self, limit_history: int = 300) -> dict:
        with self._lock:
            active = [s for s in self._signals.values() if s.get("status") in ACTIVE_STATUSES]
            ended = [s for s in self._signals.values() if s.get("status") in TERMINAL_STATUSES]
            active.sort(key=lambda s: s.get("created_at_ms") or 0, reverse=True)
            ended.sort(key=lambda s: s.get("ended_at_ms") or s.get("created_at_ms") or 0, reverse=True)
            return {
                "signals": [dict(s) for s in active],
                "history": [dict(s) for s in ended[:limit_history]],
                "active_count": len(active),
                "history_total": len(ended),
                "updated_at_ms": self.last_tick_ms,
                "gate_ready": self.gate_ready,
                "version": MY_SIGNALS_VERSION,
            }

    # -- evaluation ----------------------------------------------------------
    def evaluate(self, *, latest_by_strategy: dict, gate: dict, gate_ready: bool,
                 prices: dict, atr_by_key: dict, now_ms: int, min_accuracy_pct: int) -> list[dict]:
        """One tick: lifecycle updates, then formations. Returns events."""
        events: list[dict] = []
        with self._lock:
            self.last_tick_ms = now_ms
            self.gate_ready = gate_ready
            votes_by_pair = collect_votes(latest_by_strategy, gate, gate_ready,
                                          min_accuracy_pct, now_ms)
            for signal_id in list(self._active_by_key.values()):
                signal = self._signals.get(signal_id)
                if signal is not None:
                    self._update_active(signal, votes_by_pair.get(
                        (signal["symbol"], signal["interval"]), {}), prices, now_ms, events)
            for (symbol, interval), votes in sorted(votes_by_pair.items()):
                if (symbol, interval) in self._active_by_key:
                    continue
                self._maybe_form(symbol, interval, votes, prices, atr_by_key, now_ms, events)
            changed = bool(events)
            self._trim_history()
            return events if changed else events

    def _update_active(self, signal: dict, votes: dict, prices: dict, now_ms: int,
                       events: list[dict]) -> None:
        symbol, interval = signal["symbol"], signal["interval"]
        price = prices.get(symbol)
        if isinstance(price, (int, float)) and price and price > 0:
            price = float(price)
            signal["current_price"] = price
            self._refresh_result(signal, price)
            terminal = self._price_terminal(signal, price, now_ms, events)
            if terminal:
                return
        if now_ms >= (signal["created_at_ms"] or 0) + EXPIRY_BARS * INTERVALS_MS[interval]:
            self._end(signal, STATUS_EXPIRED, now_ms, events, "completed")
            return
        for_count, against_count = _direction_counts(signal["direction"], votes)
        signal["votes_for"] = for_count
        signal["votes_against"] = against_count
        signal["admitted_count"] = len(votes)
        if for_count == 0 or against_count >= for_count:
            self._end(signal, STATUS_INVALIDATED, now_ms, events, "invalidated")
            return
        previous_for = signal.get("_last_votes_for")
        status = signal["status"]
        if status == STATUS_NEW:
            signal["status"] = STATUS_ACTIVE
        elif previous_for is not None and for_count > previous_for and status != STATUS_STRENGTHENING:
            signal["status"] = STATUS_STRENGTHENING
            signal.setdefault("events", []).append({"at_ms": now_ms, "status": STATUS_STRENGTHENING})
            events.append(_event("strengthened", signal, now_ms))
        elif previous_for is not None and for_count < previous_for and status != STATUS_WEAKENING:
            signal["status"] = STATUS_WEAKENING
            signal.setdefault("events", []).append({"at_ms": now_ms, "status": STATUS_WEAKENING})
            events.append(_event("weakened", signal, now_ms))
        elif status in (STATUS_WEAKENING, STATUS_STRENGTHENING):
            signal["status"] = STATUS_ACTIVE
        signal["_last_votes_for"] = for_count

    def _price_terminal(self, signal: dict, price: float, now_ms: int, events: list[dict]) -> bool:
        direction = signal["direction"]
        if direction == "LONG":
            if price <= signal["sl_price"]:
                self._end(signal, STATUS_COMPLETED, now_ms, events, "sl")
                return True
            if price >= signal["tp2_price"]:
                if not signal.get("tp1_hit"):
                    signal["tp1_hit"] = True
                    events.append(_event("tp", signal, now_ms))
                self._end(signal, STATUS_COMPLETED, now_ms, events, "completed")
                return True
            if price >= signal["tp1_price"] and not signal.get("tp1_hit"):
                signal["tp1_hit"] = True
                signal.setdefault("events", []).append({"at_ms": now_ms, "status": "TP1"})
                events.append(_event("tp", signal, now_ms))
        else:
            if price >= signal["sl_price"]:
                self._end(signal, STATUS_COMPLETED, now_ms, events, "sl")
                return True
            if price <= signal["tp2_price"]:
                if not signal.get("tp1_hit"):
                    signal["tp1_hit"] = True
                    events.append(_event("tp", signal, now_ms))
                self._end(signal, STATUS_COMPLETED, now_ms, events, "completed")
                return True
            if price <= signal["tp1_price"] and not signal.get("tp1_hit"):
                signal["tp1_hit"] = True
                signal.setdefault("events", []).append({"at_ms": now_ms, "status": "TP1"})
                events.append(_event("tp", signal, now_ms))
        return False

    def _maybe_form(self, symbol: str, interval: str, votes: dict, prices: dict,
                    atr_by_key: dict, now_ms: int, events: list[dict]) -> None:
        long_votes = sum(1 for v in votes.values() if v["direction"] == "UP")
        short_votes = len(votes) - long_votes
        if long_votes == short_votes:
            return  # нічия серед допущених: сигналу немає
        direction = "LONG" if long_votes > short_votes else "SHORT"
        votes_for = max(long_votes, short_votes)
        votes_against = min(long_votes, short_votes)
        price = prices.get(symbol)
        atr = atr_by_key.get((symbol, interval))
        if not (isinstance(price, (int, float)) and price and float(price) > 0):
            return  # без ціни входу сигнал не вигадуємо
        if not (isinstance(atr, (int, float)) and atr and float(atr) > 0):
            return  # без ATR рівні не рахуємо навмання
        price, atr = float(price), float(atr)
        self._counter += 1
        sign = 1.0 if direction == "LONG" else -1.0
        strong = votes_for >= STRONG_MIN_VOTES and votes_for / max(1, votes_for + votes_against) >= STRONG_MIN_SHARE
        signal = {
            "id": f"sig-{self._counter}",
            "symbol": symbol,
            "interval": interval,
            "direction": direction,
            "status": STATUS_NEW,
            "created_at_ms": now_ms,
            "entry_price": price,
            "sl_price": price - sign * SL_ATR_MULT * atr,
            "tp1_price": price + sign * TP1_ATR_MULT * atr,
            "tp2_price": price + sign * TP2_ATR_MULT * atr,
            "atr": atr,
            "risk_reward_tp1": TP1_ATR_MULT / SL_ATR_MULT,
            "risk_reward_tp2": TP2_ATR_MULT / SL_ATR_MULT,
            "tp1_hit": False,
            "one_model": len(votes) == 1,
            "strong": strong,
            "admitted_count": len(votes),
            "votes_for": votes_for,
            "votes_against": votes_against,
            "votes": {name: dict(vote) for name, vote in votes.items()},
            "current_price": price,
            "result_gross_pct": 0.0,
            "result_net_pct": _net_pct(direction, price, price),
            "events": [{"at_ms": now_ms, "status": STATUS_NEW}],
            "_last_votes_for": votes_for,
        }
        self._signals[signal["id"]] = signal
        self._active_by_key[(symbol, interval)] = signal["id"]
        events.append(_event("new", signal, now_ms))
        if strong:
            events.append(_event("strong", signal, now_ms))

    def _end(self, signal: dict, status: str, now_ms: int, events: list[dict], event_type: str) -> None:
        signal["status"] = status
        signal["ended_at_ms"] = now_ms
        signal.setdefault("events", []).append({"at_ms": now_ms, "status": status})
        self._active_by_key.pop((signal["symbol"], signal["interval"]), None)
        events.append(_event(event_type, signal, now_ms))

    def _refresh_result(self, signal: dict, price: float) -> None:
        entry = signal["entry_price"]
        if not entry:
            return
        sign = 1.0 if signal["direction"] == "LONG" else -1.0
        signal["result_gross_pct"] = round(sign * (price - entry) / entry * 100.0, 4)
        signal["result_net_pct"] = _net_pct(signal["direction"], entry, price)
        signal["result_updated_ms"] = self.last_tick_ms

    def _trim_history(self) -> None:
        ended = [s for s in self._signals.values() if s.get("status") in TERMINAL_STATUSES]
        if len(ended) <= MAX_SIGNAL_HISTORY:
            return
        ended.sort(key=lambda s: s.get("ended_at_ms") or 0)
        for signal in ended[: len(ended) - MAX_SIGNAL_HISTORY]:
            self._signals.pop(signal["id"], None)


def _direction_counts(direction: str, votes: dict) -> tuple[int, int]:
    wanted = "UP" if direction == "LONG" else "DOWN"
    votes_for = sum(1 for v in votes.values() if v.get("direction") == wanted)
    return votes_for, len(votes) - votes_for


def _net_pct(direction: str, entry: float, price: float) -> float:
    if not entry:
        return 0.0
    sign = 1.0 if direction == "LONG" else -1.0
    gross = sign * (price - entry) / entry * 100.0
    return round(gross - FEE_ROUNDTRIP_PCT - 2 * SLIPPAGE_PER_SIDE_PCT, 4)


def public_signal(signal: dict) -> dict:
    """View copy without internal bookkeeping fields."""
    return {key: value for key, value in signal.items() if not key.startswith("_")}


def _event(event_type: str, signal: dict, now_ms: int) -> dict:
    direction_word = "LONG ↑" if signal["direction"] == "LONG" else "SHORT ↓"
    titles = {
        "new": "Новий сигнал {symbol}",
        "strong": "Сильний сигнал {symbol}",
        "strengthened": "Сигнал посилився {symbol}",
        "weakened": "Сигнал ослаб {symbol}",
        "invalidated": "Сигнал скасовано {symbol}",
        "tp": "Take Profit {symbol}",
        "sl": "Stop Loss {symbol}",
        "completed": "Сигнал завершено {symbol}",
    }
    title = titles[event_type].format(symbol=signal["symbol"])
    detail = (
        f"{signal['symbol']} · {direction_word} · {signal['interval']} · "
        f"вхід {signal['entry_price']} · "
        f"голосів {signal.get('votes_for', 0)}/{signal.get('admitted_count', 0)}"
        + (" · одномодельний" if signal.get("one_model") else "")
    )
    return {
        "type": event_type,
        "level": EVENT_LEVELS[event_type],
        "signal_id": signal["id"],
        "symbol": signal["symbol"],
        "direction": signal["direction"],
        "interval": signal["interval"],
        "title": title,
        "detail": detail,
        "at_ms": now_ms,
    }


def now_ms() -> int:
    return int(time.time() * 1000)
