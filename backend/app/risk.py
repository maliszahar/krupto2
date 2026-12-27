"""Independent risk gate for paper trading (Stage 06, step 1).

Pure Decimal math plus a small JSON store kept next to the wallet data
directory. This module never touches the Ledger: the caller supplies the
current equity (cash + positions valued by the caller), and the module
decides whether a NEW entry is allowed. Protective exits (sells and
close-all) are never blocked here — `evaluate_exit` documents that rule
explicitly for future automated paths.

Scope of step 1 (Master Specification §22 defaults, editable):
- risk per trade 0.5% (checked from the stop-loss distance when a buy or
  protective order carries a stop; dormant for stop-less manual trades),
- daily loss limit 2% of day-start equity,
- max drawdown 10% from the high-water mark,
- at most 3 simultaneous positions, Spot leverage 1x,
- RISK-004 gates for new entries: minimum 24h quote volume (0.1.97) and
  correlation with already-open positions (0.1.103),
- emergency switches: stop entries / observation mode. Close-all is an
  exit path handled by the API layer and is never gated.

Daily-loss and drawdown fractions are computed on *adjusted* equity:
actual equity minus cumulative external net flows (deposits minus
withdrawals). A top-up therefore never counts as trading profit and a
withdrawal never masks a trading loss. The paper wallet currently has no
post-opening external flows, but the adjustment is implemented and tested
so later deposit/withdrawal features cannot silently corrupt the limits.
"""
from __future__ import annotations

import json
import os
import threading
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path


class RiskError(ValueError):
    """Risk configuration/state is invalid or cannot be persisted honestly."""


def _check_fraction(value: Decimal, label: str, maximum: Decimal) -> Decimal:
    if not isinstance(value, Decimal) or not value.is_finite() or value <= 0 or value > maximum:
        raise RiskError(f"{label} має бути скінченним Decimal у діапазоні (0, {maximum}].")
    return value


@dataclass(frozen=True, slots=True)
class RiskConfig:
    """Editable simulation limits (§22 defaults). Fractions, not percents."""

    risk_per_trade: Decimal = Decimal("0.005")
    daily_loss_limit: Decimal = Decimal("0.02")
    max_drawdown: Decimal = Decimal("0.10")
    max_positions: int = 3
    max_leverage: Decimal = Decimal("1")
    # RISK-004 (0.1.97): мінімальний 24h quote-обсяг пари для НОВОГО входу.
    # 0 вимикає гейт ліквідності повністю (свідомо, через налаштування).
    min_quote_volume_24h: Decimal = Decimal("1000000")
    # RISK-004 (0.1.103): кореляційний гейт. Поріг |corr| ≥ threshold
    # (0.50–0.99; 0 вимикає гейт) і максимум уже відкритих позицій,
    # корельованих із кандидатом, перш ніж вхід буде заблоковано.
    # max_correlated_positions = 0 також вимикає гейт.
    correlation_threshold: Decimal = Decimal("0.80")
    max_correlated_positions: int = 1

    def __post_init__(self) -> None:
        _check_fraction(self.risk_per_trade, "Ризик на угоду", Decimal("0.10"))
        _check_fraction(self.daily_loss_limit, "Денний ліміт збитку", Decimal("0.50"))
        _check_fraction(self.max_drawdown, "Максимальна просадка", Decimal("0.90"))
        if isinstance(self.max_positions, bool) or not isinstance(self.max_positions, int) \
                or not 1 <= self.max_positions <= 20:
            raise RiskError("Максимум одночасних позицій має бути цілим числом від 1 до 20.")
        if not isinstance(self.max_leverage, Decimal) or not self.max_leverage.is_finite() \
                or self.max_leverage != Decimal("1"):
            raise RiskError("Плече відмінне від 1x ще не підтримується для Spot paper (Stage 06 крок 1).")
        if not isinstance(self.min_quote_volume_24h, Decimal) \
                or not self.min_quote_volume_24h.is_finite() \
                or not Decimal("0") <= self.min_quote_volume_24h <= Decimal("1000000000000"):
            raise RiskError(
                "Мінімальний обсяг 24г має бути скінченним Decimal від 0 до 1e12 USDT "
                "(0 вимикає гейт ліквідності).")
        if not isinstance(self.correlation_threshold, Decimal) \
                or not self.correlation_threshold.is_finite() \
                or not (self.correlation_threshold == 0
                        or Decimal("0.50") <= self.correlation_threshold <= Decimal("0.99")):
            raise RiskError(
                "Поріг кореляції має бути скінченним Decimal: 0 (гейт вимкнено) "
                "або від 0.50 до 0.99.")
        if isinstance(self.max_correlated_positions, bool) \
                or not isinstance(self.max_correlated_positions, int) \
                or not 0 <= self.max_correlated_positions <= 20:
            raise RiskError(
                "Максимум корельованих відкритих позицій має бути цілим числом "
                "від 0 до 20 (0 вимикає кореляційний гейт).")


@dataclass(slots=True)
class RiskState:
    """Persisted risk anchors and emergency switches (all amounts USDT)."""

    day_date: str | None = None  # ISO date, Europe/Kyiv
    day_start_adjusted_equity: Decimal | None = None
    # Остання відома adjusted-вартість (оновлюється кожним refresh): якір
    # нового дня береться від неї («учорашнє закриття»), а не від поточного
    # значення в момент першого ранкового виклику (AUD-02).
    last_adjusted_equity: Decimal | None = None
    adjusted_high_water_mark: Decimal = Decimal("0")
    external_net_total: Decimal = Decimal("0")
    entries_stopped: bool = False
    observation_mode: bool = False


@dataclass(frozen=True, slots=True)
class RiskDecision:
    allowed: bool
    codes: tuple[str, ...] = ()
    reasons: tuple[str, ...] = ()


def _kyiv_fallback_offset(moment_utc: datetime) -> timedelta:
    """Europe/Kyiv offset without the IANA database (AUD-16).

    Ukraine follows the EU rule: UTC+3 from the last Sunday of March
    01:00 UTC until the last Sunday of October 01:00 UTC, else UTC+2.
    Deterministic and dependency-free, unlike a fixed UTC+2 fallback
    that is wrong by an hour all summer.
    """
    year = moment_utc.year

    def _last_sunday(month: int) -> datetime:
        day = date(year, month, 31)
        while day.weekday() != 6:  # Sunday == 6
            day -= timedelta(days=1)
        return datetime(day.year, day.month, day.day, 1, 0, tzinfo=timezone.utc)

    if _last_sunday(3) <= moment_utc < _last_sunday(10):
        return timedelta(hours=3)
    return timedelta(hours=2)


def kyiv_today(now: datetime | None = None) -> date:
    """Current calendar date in Europe/Kyiv (IANA first, DST-rule fallback)."""
    moment = now or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    try:
        from zoneinfo import ZoneInfo
        return moment.astimezone(ZoneInfo("Europe/Kyiv")).date()
    except Exception:
        utc = moment.astimezone(timezone.utc)
        return utc.astimezone(timezone(_kyiv_fallback_offset(utc))).date()


def _pct_text(fraction: Decimal) -> str:
    return f"{fraction * 100:.2f}%"


def pearson_correlation(xs, ys) -> float | None:
    """Pearson correlation of two return series (statistics only, not money).

    Returns None for mismatched/short series or zero variance — callers
    treat that as «не вдалося порахувати» (fail-closed at the API layer).
    """
    xs = list(xs)
    ys = list(ys)
    if len(xs) != len(ys) or len(xs) < 2:
        return None
    n = len(xs)
    mean_x = sum(xs) / n
    mean_y = sum(ys) / n
    cov = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
    var_x = sum((x - mean_x) ** 2 for x in xs)
    var_y = sum((y - mean_y) ** 2 for y in ys)
    if var_x <= 0 or var_y <= 0:
        return None
    value = cov / (var_x * var_y) ** 0.5
    if value != value or value in (float("inf"), float("-inf")):
        return None
    return max(-1.0, min(1.0, value))


def adjusted_equity(equity: Decimal, external_net_total: Decimal) -> Decimal:
    return equity - external_net_total


def daily_loss_fraction(state: RiskState, equity: Decimal) -> Decimal | None:
    """Day loss as a fraction of day-start adjusted equity (None if no anchor)."""
    anchor = state.day_start_adjusted_equity
    if anchor is None or anchor <= 0:
        return None
    loss = anchor - adjusted_equity(equity, state.external_net_total)
    return max(Decimal("0"), loss) / anchor if loss > 0 else Decimal("0")


def drawdown_fraction(state: RiskState, equity: Decimal) -> Decimal | None:
    """Drawdown from the adjusted high-water mark (None before any peak)."""
    peak = state.adjusted_high_water_mark
    if peak <= 0:
        return None
    loss = peak - adjusted_equity(equity, state.external_net_total)
    return max(Decimal("0"), loss) / peak if loss > 0 else Decimal("0")


def evaluate_entry(
    config: RiskConfig,
    state: RiskState,
    *,
    equity: Decimal,
    open_position_count: int,
    is_new_position: bool,
    proposed_notional_usdt: Decimal | None = None,
    proposed_risk_usdt: Decimal | None = None,
    proposed_quote_volume_24h: Decimal | None = None,
    correlated_open_positions: tuple[tuple[str, Decimal], ...] | None = None,
) -> RiskDecision:
    """Decide whether a NEW paper entry may increase exposure right now.

    `proposed_risk_usdt` is the stop-loss based risk (distance to stop x
    quantity). Buys without a stop pass None and stay dormant for this
    check; buys/protective orders with a stop are gated by it. The status
    payload reports that basis honestly (`STOP_LOSS_DISTANCE_WHEN_SET`).
    """
    codes: list[str] = []
    reasons: list[str] = []

    if state.entries_stopped:
        codes.append("ENTRIES_STOPPED")
        reasons.append("Нові входи зупинено аварійним перемикачем.")
    if state.observation_mode:
        codes.append("OBSERVATION_MODE")
        reasons.append("Увімкнено режим спостереження: нові входи заборонено.")

    daily = daily_loss_fraction(state, equity)
    if daily is not None and daily >= config.daily_loss_limit:
        codes.append("DAILY_LOSS_LIMIT")
        reasons.append(
            f"Денний ліміт збитку вичерпано: втрата за день {_pct_text(daily)} "
            f"при ліміті {_pct_text(config.daily_loss_limit)}."
        )

    drawdown = drawdown_fraction(state, equity)
    if drawdown is not None and drawdown >= config.max_drawdown:
        codes.append("MAX_DRAWDOWN")
        reasons.append(
            f"Максимальна просадка від історичного максимуму досягнута: {_pct_text(drawdown)} "
            f"при ліміті {_pct_text(config.max_drawdown)}."
        )

    if is_new_position and open_position_count >= config.max_positions:
        codes.append("MAX_POSITIONS")
        reasons.append(
            f"Досягнуто максимум одночасних позицій ({config.max_positions}); "
            "нова монета заборонена, додавання до відкритої позиції можливе."
        )

    if proposed_risk_usdt is not None and equity > 0 \
            and proposed_risk_usdt > equity * config.risk_per_trade:
        codes.append("RISK_PER_TRADE")
        reasons.append(
            f"Ризик угоди становить {format(proposed_risk_usdt, 'f')} USDT і перевищує ліміт "
            f"{_pct_text(config.risk_per_trade)} від капіталу ({format(equity * config.risk_per_trade, 'f')} USDT). "
            "Зменшіть суму або підніміть стоп-лос ближче до ціни купівлі."
        )

    # RISK-004 (0.1.97): гейт ліквідності. None = викликач не надав обсяг
    # (старі шляхи/тести без параметра) — перевірка спить, як і stop-risk
    # без стопа. API-шар САМ вирішує fail-closed, коли обсяг мав бути
    # отриманий із Binance, але не отримався (LIQUIDITY_UNVERIFIED там).
    if config.min_quote_volume_24h > 0 and proposed_quote_volume_24h is not None \
            and proposed_quote_volume_24h < config.min_quote_volume_24h:
        codes.append("LIQUIDITY_GATE")
        reasons.append(
            f"Ліквідність пари занадто низька: обсяг 24г "
            f"{format(proposed_quote_volume_24h, 'f')} USDT при мінімумі "
            f"{format(config.min_quote_volume_24h, 'f')} USDT. "
            "Такі пари легко «зрушити» і важко вийти без втрат — вхід заблоковано."
        )

    # RISK-004 (0.1.103): кореляційний гейт для НОВОГО входу. None =
    # викликач не надав кореляцій (старі шляхи/тести) — перевірка спить,
    # як stop-risk/ліквідність; API-шар САМ вирішує fail-closed
    # (CORRELATION_UNVERIFIED), коли кореляцію порахувати не вдалося.
    # Додавання до вже відкритої позиції гейт не бачить: кластер не росте.
    if config.correlation_threshold > 0 and config.max_correlated_positions >= 1 \
            and is_new_position and correlated_open_positions is not None:
        correlated = [
            (sym, corr) for sym, corr in correlated_open_positions
            if abs(corr) >= config.correlation_threshold
        ]
        if len(correlated) >= config.max_correlated_positions:
            strongest_symbol, strongest_corr = max(correlated, key=lambda pair: abs(pair[1]))
            codes.append("CORRELATION_GATE")
            reasons.append(
                f"Кандидат сильно корелює з відкритою позицією {strongest_symbol} "
                f"(коефіцієнт {format(strongest_corr, '.2f')} при порозі "
                f"{format(config.correlation_threshold, 'f')}): корельованих відкритих "
                f"позицій щонайменше {len(correlated)} при ліміті "
                f"{config.max_correlated_positions}. Корельовані монети рухаються "
                "разом — така «диверсифікація» не захищає від спільного падіння."
            )

    if proposed_notional_usdt is not None and equity > 0 \
            and proposed_notional_usdt > equity * config.max_leverage:
        codes.append("LEVERAGE_LIMIT")
        reasons.append(
            f"Розмір входу {format(proposed_notional_usdt, 'f')} USDT перевищує капітал "
            f"({format(equity, 'f')} USDT) при допустимому для Spot paper плечі 1x."
        )

    return RiskDecision(allowed=not codes, codes=tuple(codes), reasons=tuple(reasons))


def evaluate_exit() -> RiskDecision:
    """Protective exits are never blocked by risk limits (spec acceptance)."""
    return RiskDecision(
        allowed=True,
        codes=("PROTECTIVE_EXIT",),
        reasons=("Захисний вихід (продаж/закриття) дозволено завжди.",),
    )


class RiskStore:
    """Small JSON store for RiskConfig + RiskState next to the wallet data."""

    def __init__(self, path: str | Path) -> None:
        self._path = Path(path).expanduser()
        self._lock = threading.RLock()

    # -- persistence -----------------------------------------------------

    def _load_unlocked(self) -> tuple[RiskConfig, RiskState]:
        if not self._path.exists():
            return RiskConfig(), RiskState()
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
            stored_config = raw["config"]
            stored_state = raw["state"]
            config = RiskConfig(
                risk_per_trade=Decimal(str(stored_config["risk_per_trade"])),
                daily_loss_limit=Decimal(str(stored_config["daily_loss_limit"])),
                max_drawdown=Decimal(str(stored_config["max_drawdown"])),
                max_positions=int(stored_config["max_positions"]),
                max_leverage=Decimal(str(stored_config.get("max_leverage", "1"))),
                min_quote_volume_24h=Decimal(str(
                    stored_config.get("min_quote_volume_24h", "1000000"))),
                correlation_threshold=Decimal(str(
                    stored_config.get("correlation_threshold", "0.80"))),
                max_correlated_positions=int(stored_config.get(
                    "max_correlated_positions", 1)),
            )
            state = RiskState(
                day_date=stored_state.get("day_date"),
                last_adjusted_equity=(
                    Decimal(str(stored_state["last_adjusted_equity"]))
                    if stored_state.get("last_adjusted_equity") is not None else None
                ),
                day_start_adjusted_equity=(
                    Decimal(str(stored_state["day_start_adjusted_equity"]))
                    if stored_state.get("day_start_adjusted_equity") is not None else None
                ),
                adjusted_high_water_mark=Decimal(str(stored_state.get("adjusted_high_water_mark", "0"))),
                external_net_total=Decimal(str(stored_state.get("external_net_total", "0"))),
                entries_stopped=bool(stored_state.get("entries_stopped", False)),
                observation_mode=bool(stored_state.get("observation_mode", False)),
            )
        except RiskError:
            raise
        except (KeyError, TypeError, ValueError, InvalidOperation, OSError) as exc:
            raise RiskError(
                "Файл налаштувань ризиків пошкоджено або має невідомий формат; "
                "нове блокування не скинуто мовчки. Виправте або видаліть risk.json вручну."
            ) from exc
        return config, state

    def _save_unlocked(self, config: RiskConfig, state: RiskState) -> None:
        payload = {
            "v": 1,
            "config": {
                "risk_per_trade": format(config.risk_per_trade, "f"),
                "daily_loss_limit": format(config.daily_loss_limit, "f"),
                "max_drawdown": format(config.max_drawdown, "f"),
                "max_positions": config.max_positions,
                "max_leverage": format(config.max_leverage, "f"),
                "min_quote_volume_24h": format(config.min_quote_volume_24h, "f"),
                "correlation_threshold": format(config.correlation_threshold, "f"),
                "max_correlated_positions": config.max_correlated_positions,
            },
            "state": {
                "day_date": state.day_date,
                "day_start_adjusted_equity": (
                    format(state.day_start_adjusted_equity, "f")
                    if state.day_start_adjusted_equity is not None else None
                ),
                "last_adjusted_equity": (
                    format(state.last_adjusted_equity, "f")
                    if state.last_adjusted_equity is not None else None
                ),
                "adjusted_high_water_mark": format(state.adjusted_high_water_mark, "f"),
                "external_net_total": format(state.external_net_total, "f"),
                "entries_stopped": state.entries_stopped,
                "observation_mode": state.observation_mode,
            },
        }
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self._path.with_suffix(".json.tmp")
        tmp_path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
        os.replace(tmp_path, self._path)

    # -- operations ------------------------------------------------------

    def get(self) -> tuple[RiskConfig, RiskState]:
        with self._lock:
            config, state = self._load_unlocked()
            return config, replace(state)

    def set_config(self, config: RiskConfig) -> None:
        with self._lock:
            _stored_config, state = self._load_unlocked()
            self._save_unlocked(config, state)

    def set_switches(self, *, entries_stopped: bool | None = None,
                     observation_mode: bool | None = None) -> RiskState:
        with self._lock:
            config, state = self._load_unlocked()
            if entries_stopped is not None:
                state.entries_stopped = entries_stopped
            if observation_mode is not None:
                state.observation_mode = observation_mode
            self._save_unlocked(config, state)
            return replace(state)

    def record_external_flow(self, amount_usdt: Decimal) -> RiskState:
        """Register a deposit (+) or withdrawal (-) outside trading.

        Anchors are stored in adjusted terms, so only the cumulative flow
        total changes; deposits cannot masquerade as profit afterwards.
        """
        if not isinstance(amount_usdt, Decimal) or not amount_usdt.is_finite():
            raise RiskError("Зовнішній рух має бути скінченним Decimal.")
        with self._lock:
            config, state = self._load_unlocked()
            state.external_net_total += amount_usdt
            self._save_unlocked(config, state)
            return replace(state)

    def refresh(self, equity: Decimal, now: datetime | None = None) -> RiskState:
        """Roll the Kyiv day anchor and raise the adjusted high-water mark."""
        if not isinstance(equity, Decimal) or not equity.is_finite() or equity < 0:
            raise RiskError("Капітал для оновлення ризику має бути невід'ємним скінченним Decimal.")
        with self._lock:
            config, state = self._load_unlocked()
            adjusted = adjusted_equity(equity, state.external_net_total)
            today = kyiv_today(now).isoformat()
            changed = False
            if state.day_date != today:
                state.day_date = today
                # AUD-02: якір дня = остання відома вартість учора («закриття»),
                # ніколи не поточне значення першого виклику нового дня —
                # інакше ранкова втрата до першого refresh «обнулялася» б.
                state.day_start_adjusted_equity = (
                    state.last_adjusted_equity
                    if state.last_adjusted_equity is not None else adjusted
                )
                changed = True
            if adjusted > state.adjusted_high_water_mark:
                state.adjusted_high_water_mark = adjusted
                changed = True
            if state.last_adjusted_equity != adjusted:
                state.last_adjusted_equity = adjusted
                changed = True
            if changed:
                self._save_unlocked(config, state)
            return replace(state)

    def reanchor(self, adjusted: Decimal, now: datetime | None = None) -> RiskState:
        """Reset day/HWM anchors to an adjusted equity (post wallet-restore, AUD-10).

        Without this, anchors from the discarded journal timeline could
        permanently block entries (HWM above the restored equity).
        """
        if not isinstance(adjusted, Decimal) or not adjusted.is_finite() or adjusted < 0:
            raise RiskError("Якір ризику має бути невід'ємним скінченним Decimal.")
        with self._lock:
            config, state = self._load_unlocked()
            state.day_date = kyiv_today(now).isoformat()
            state.day_start_adjusted_equity = adjusted
            state.adjusted_high_water_mark = adjusted
            state.last_adjusted_equity = adjusted
            self._save_unlocked(config, state)
            return replace(state)

    def reset_anchors(self) -> RiskState:
        """WALLET-001 (0.2.57): очистити якірний стан перед скиданням гаманця.

        Наступна ініціалізація гаманця заякорить день і HWM від нового
        початкового капіталу; зовнішні потоки старої шкали часу теж
        скидаються, інакше adjusted-економіка рахувала б від чужого минулого.
        Конфігурацію лімітів і аварійні перемикачі не чіпаємо.
        """
        with self._lock:
            config, state = self._load_unlocked()
            state.day_date = None
            state.day_start_adjusted_equity = None
            state.last_adjusted_equity = None
            state.adjusted_high_water_mark = Decimal("0")
            state.external_net_total = Decimal("0")
            self._save_unlocked(config, state)
            return replace(state)

    def initialize_anchors(self, equity: Decimal, now: datetime | None = None) -> RiskState:
        """Anchor day start and HWM at wallet creation (opening balance)."""
        if not isinstance(equity, Decimal) or not equity.is_finite() or equity <= 0:
            raise RiskError("Початковий капітал для якорів ризику має бути додатним скінченним Decimal.")
        with self._lock:
            config, state = self._load_unlocked()
            adjusted = adjusted_equity(equity, state.external_net_total)
            # Only anchor the day once: a repeated initialize call must not
            # reset the day-start anchor to the opening amount mid-day.
            if state.day_date is None:
                state.day_date = kyiv_today(now).isoformat()
                state.day_start_adjusted_equity = adjusted
            if state.last_adjusted_equity is None:
                state.last_adjusted_equity = adjusted
            if adjusted > state.adjusted_high_water_mark:
                state.adjusted_high_water_mark = adjusted
            self._save_unlocked(config, state)
            return replace(state)
