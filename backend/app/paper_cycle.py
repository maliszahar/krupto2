"""Autonomous Spot PAPER cycle settings/state (PAPER-001, Stage 14 core).

Opt-in only: the cycle ships DISABLED and does nothing until the user
enables it in the wallet page. Even then it only ever touches the
PAPER wallet through the very same execution path as manual trades
(fresh Binance prices, Stage 06 risk gate, idempotent ledger journal)
and only for series the user already watches via live predictions.
Real trading does not exist in this application — this module talks
about the paper wallet only, and says so in every payload.

Settings/state live in ``<data_dir>/paper_cycle.json``: thresholds and
the master switch, plus honest counters and the most recent decisions
(with bounded history). A corrupted file fails closed — disabled —
instead of trading on guessed settings.
"""
from __future__ import annotations

import json
import math
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PAPER_CYCLE_VERSION = "paper-cycle-v1"
MAX_DECISIONS = 50
# FUNNEL-001 (0.3.0): фактичні коди причин, чому цикл (не) торгує по серії.
FUNNEL_MAX_SERIES = 100
FUNNEL_LABELS: dict[str, str] = {
    "CYCLE_DISABLED": "Цикл вимкнено в налаштуваннях",
    "WALLET_NOT_INITIALIZED": "Paper-гаманець ще не ініціалізовано",
    "NO_SERVER_TIME": "Немає підтвердженого серверного часу — прохід пропущено",
    "STATE_UNAVAILABLE": "Стан циклу недоступний (помилка читання)",
    "NO_SERIES": "Немає серій із прогнозами закріпленої стратегії",
    "HOLD_NEUTRAL_ZONE": "Імовірність у нейтральній зоні між порогами купівлі/продажу",
    "HOLD_ALREADY_LONG": "Сигнал купівлі, але позиція вже відкрита (цикл не докуповує)",
    "HOLD_NO_POSITION": "Сигнал продажу, але позиції немає — продавати нічого",
    "STALE_SIGNAL": "Сигнал застарілий (свічка сигналу не серед найновіших)",
    "ALREADY_DECIDED": "Цю свічку вже оброблено минулого проходу",
    "EXECUTED_BUY": "Купівля виконана",
    "EXECUTED_SELL": "Продаж виконаний",
    "INSUFFICIENT_CASH": "Вільних коштів замало для ордера",
    "RISK_BLOCKED": "Заблоковано модулем ризиків (див. деталь)",
    "EXECUTION_ERROR": "Помилка виконання (див. деталь)",
}


def hold_reason(probability_up: float, *, has_position: bool,
                settings: dict[str, Any]) -> str:
    """FUNNEL-001: причина HOLD-сигналу одним фактом з порогів/позиції."""
    if probability_up >= settings["buy_probability"]:
        return "HOLD_ALREADY_LONG"
    if probability_up <= settings["sell_probability"]:
        return "HOLD_NO_POSITION"
    return "HOLD_NEUTRAL_ZONE"


def build_funnel(entries: list[dict]) -> dict:
    """FUNNEL-001: агрегувати записи проходу в counts + (обмежений) список серій."""
    counts: dict[str, int] = {}
    for entry in entries:
        code = entry.get("reason_code")
        if isinstance(code, str) and code:
            counts[code] = counts.get(code, 0) + 1
    return {
        "counts": counts,
        "series": list(entries[:FUNNEL_MAX_SERIES]),
        "labels": dict(FUNNEL_LABELS),
    }

# 0.2.47 (RA-01): стратегії арени з імовірністю вгору — саме вони можуть
# бути сигналом paper-циклу. "regression" сюди не входить: імовірності
# не має (лише очікуваний рух у %), тож торгувати за нею нічим.
SIGNAL_STRATEGIES: tuple[str, ...] = ("logistic", "forest", "knn", "multi_1m5m")
DEFAULT_SIGNAL_STRATEGY = "logistic"

DEFAULT_SETTINGS: dict[str, Any] = {
    "enabled": False,
    "signal_strategy": DEFAULT_SIGNAL_STRATEGY,
    "buy_probability": 0.65,
    "sell_probability": 0.35,
    "order_percent": 5.0,
}


class PaperCycleError(ValueError):
    """Paper-cycle settings are malformed or out of the honest ranges."""


def _default_state() -> dict[str, Any]:
    return {
        "cycles": 0,
        "buys": 0,
        "sells": 0,
        "blocked": 0,
        "last_cycle_at": None,
        "last_error": None,
        "decisions": [],
        "last_by_series": {},
        # FUNNEL-001 (0.3.0): знімок воронки останнього проходу.
        "funnel": {"counts": {}, "series": [], "labels": dict(FUNNEL_LABELS)},
    }


def _probability(raw: dict, name: str, low: float, high: float, label: str) -> float:
    value = raw.get(name)
    if isinstance(value, bool) or not isinstance(value, (int, float)) \
            or not math.isfinite(float(value)):
        raise PaperCycleError(f"{label}: потрібно число від {low} до {high}.")
    number = float(value)
    if not low <= number <= high:
        raise PaperCycleError(f"{label}: потрібно число від {low} до {high}.")
    return number


def validate_settings(raw: Any) -> dict[str, Any]:
    """Strict settings validation — the only door into the cycle."""
    if not isinstance(raw, dict):
        raise PaperCycleError("Налаштування paper-циклу мають бути об’єктом.")
    enabled = raw.get("enabled")
    if not isinstance(enabled, bool):
        raise PaperCycleError("Стан paper-циклу (enabled) має бути true або false.")
    buy = _probability(raw, "buy_probability", 0.5, 0.95, "Поріг купівлі")
    sell = _probability(raw, "sell_probability", 0.05, 0.5, "Поріг продажу")
    percent = _probability(raw, "order_percent", 0.5, 25.0, "Розмір ордера, % від вільних коштів")
    if sell >= buy:
        raise PaperCycleError("Поріг продажу має бути нижчим за поріг купівлі.")
    # 0.2.47 (RA-01): відсутня стратегія у старому файлі = logistic за
    # замовчуванням; присутня, але невідома — помилка (fail-closed через
    # _load: цикл лишається вимкненим).
    strategy = raw.get("signal_strategy", DEFAULT_SIGNAL_STRATEGY)
    if not isinstance(strategy, str) or strategy not in SIGNAL_STRATEGIES:
        raise PaperCycleError(
            f"Стратегія сигналу: потрібна одна з {', '.join(SIGNAL_STRATEGIES)}.")
    return {
        "enabled": enabled,
        "signal_strategy": strategy,
        "buy_probability": buy,
        "sell_probability": sell,
        "order_percent": percent,
    }


def decide_action(probability_up: float, *, has_position: bool,
                  settings: dict[str, Any]) -> str:
    """Pure signal→action rule. Never adds to an open position, never
    sells what is not held, ignores everything in the neutral band."""
    if probability_up >= settings["buy_probability"] and not has_position:
        return "BUY"
    if probability_up <= settings["sell_probability"] and has_position:
        return "SELL"
    return "HOLD"


def _safe_int(value: Any) -> int:
    if isinstance(value, bool):
        return 0
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


class PaperCycleStore:
    """JSON settings+state under ``<data_dir>/paper_cycle.json`` (locked)."""

    def __init__(self, data_dir: str | Path) -> None:
        self._path = Path(data_dir).expanduser() / "paper_cycle.json"
        self._lock = threading.Lock()

    @property
    def path(self) -> Path:
        return self._path

    def _load(self) -> dict[str, Any]:
        data: dict[str, Any] = {"settings": dict(DEFAULT_SETTINGS), "state": _default_state()}
        if not self._path.exists():
            return data
        try:
            parsed = json.loads(self._path.read_text(encoding="utf-8"))
            if not isinstance(parsed, dict):
                raise ValueError("корінь — не об’єкт")
            data["settings"] = validate_settings(parsed.get("settings"))
        except (ValueError, PaperCycleError) as exc:
            # Fail closed: битий файл ніколи не вмикає торгівлю сам.
            data["settings"] = {**DEFAULT_SETTINGS, "enabled": False}
            data["state"]["last_error"] = f"paper_cycle.json пошкоджено ({exc}); цикл вимкнено."
            return data
        state = parsed.get("state")
        if isinstance(state, dict):
            clean = _default_state()
            for field in ("cycles", "buys", "sells", "blocked"):
                clean[field] = _safe_int(state.get(field))
            clean["last_cycle_at"] = state.get("last_cycle_at") if isinstance(state.get("last_cycle_at"), str) else None
            clean["last_error"] = state.get("last_error") if isinstance(state.get("last_error"), str) else None
            decisions = state.get("decisions")
            clean["decisions"] = [d for d in decisions if isinstance(d, dict)][-MAX_DECISIONS:] \
                if isinstance(decisions, list) else []
            last_by_series = state.get("last_by_series")
            clean["last_by_series"] = {
                str(key): value for key, value in last_by_series.items()
                if isinstance(value, dict)
            } if isinstance(last_by_series, dict) else {}
            funnel = state.get("funnel")
            if isinstance(funnel, dict) and isinstance(funnel.get("counts"), dict):
                clean["funnel"] = {
                    "counts": {str(k): _safe_int(v) for k, v in funnel["counts"].items()},
                    "series": [dict(e) for e in funnel.get("series") or []
                               if isinstance(e, dict)][:FUNNEL_MAX_SERIES]
                    if isinstance(funnel.get("series"), list) else [],
                    "labels": dict(FUNNEL_LABELS),
                }
            data["state"] = clean
        return data

    def _save(self, data: dict[str, Any]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self._path.with_suffix(".json.tmp")
        tmp_path.write_text(
            json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
        with tmp_path.open("a", encoding="utf-8") as handle:
            os.fsync(handle.fileno())
        os.replace(tmp_path, self._path)

    def get(self) -> tuple[dict[str, Any], dict[str, Any]]:
        with self._lock:
            data = self._load()
        settings = dict(data["settings"])
        state = dict(data["state"])
        state["decisions"] = list(state["decisions"])
        state["last_by_series"] = dict(state["last_by_series"])
        return settings, state

    def set_settings(self, raw: Any) -> dict[str, Any]:
        settings = validate_settings(raw)
        with self._lock:
            data = self._load()
            data["settings"] = settings
            self._save(data)
        return dict(settings)

    def record_cycle(self, decisions: list[dict], *, error: str | None = None,
                     funnel: dict | None = None) -> dict[str, Any]:
        """Advance counters with one cycle's decisions; returns the new state.

        BUY/SELL/BLOCKED/ERROR decisions also mark their (series, bar)
        as decided so the next minute does not re-trade the same bar.
        """
        with self._lock:
            data = self._load()
            state = data["state"]
            state["cycles"] = _safe_int(state.get("cycles")) + 1
            state["last_cycle_at"] = datetime.now(timezone.utc).isoformat()
            if error:
                state["last_error"] = error[:300]
            all_decisions = list(state["decisions"])
            for decision in decisions:
                if not isinstance(decision, dict):
                    continue
                action = decision.get("action")
                if action == "BUY":
                    state["buys"] = _safe_int(state.get("buys")) + 1
                elif action == "SELL":
                    state["sells"] = _safe_int(state.get("sells")) + 1
                elif action == "BLOCKED":
                    state["blocked"] = _safe_int(state.get("blocked")) + 1
                series_key = decision.get("series_key")
                if isinstance(series_key, str) and series_key and action in (
                        "BUY", "SELL", "BLOCKED", "ERROR"):
                    state["last_by_series"][series_key] = {
                        "bar_id": str(decision.get("bar_id")),
                        "action": action,
                        # Дія, яку ЦИКЛ хотів зробити до блокування/помилки:
                        # дедуп наступного проходу порівнює саме з нею.
                        "intended": decision.get("intended_action") or action,
                        "at": decision.get("at"),
                    }
                all_decisions.append(decision)
            state["decisions"] = all_decisions[-MAX_DECISIONS:]
            if funnel is not None:
                state["funnel"] = {
                    "counts": {str(k): _safe_int(v) for k, v in (funnel.get("counts") or {}).items()},
                    "series": [dict(e) for e in (funnel.get("series") or [])
                               if isinstance(e, dict)][:FUNNEL_MAX_SERIES],
                    "labels": dict(FUNNEL_LABELS),
                }
            self._save(data)
        _settings, fresh_state = self.get()
        return fresh_state
