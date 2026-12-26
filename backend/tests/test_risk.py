"""Stage 06 step 1: independent risk gate math and boundaries.

Expected values are hand-computed from the §22 defaults:
risk/trade 0.5%, daily loss 2%, max drawdown 10%, 3 positions, 1x.
No network, no floats: Decimal everywhere.
"""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from decimal import Decimal

import pytest

from backend.app.risk import (
    RiskConfig,
    RiskError,
    RiskState,
    RiskStore,
    daily_loss_fraction,
    drawdown_fraction,
    evaluate_entry,
    evaluate_exit,
    kyiv_today,
    pearson_correlation,
    _kyiv_fallback_offset,
)

NOW = datetime(2026, 1, 15, 12, 0, tzinfo=timezone.utc)       # Kyiv 14:00, Jan 15
NEXT_DAY = datetime(2026, 1, 16, 12, 0, tzinfo=timezone.utc)  # Kyiv Jan 16


def _state(**overrides) -> RiskState:
    base = RiskState(
        day_date="2026-01-15",
        day_start_adjusted_equity=Decimal("10000"),
        adjusted_high_water_mark=Decimal("10000"),
        external_net_total=Decimal("0"),
    )
    for key, value in overrides.items():
        setattr(base, key, value)
    return base


def _entry(state: RiskState, equity: str, **kwargs):
    kwargs.setdefault("open_position_count", 0)
    kwargs.setdefault("is_new_position", True)
    return evaluate_entry(RiskConfig(), state, equity=Decimal(equity), **kwargs)


# --- daily loss boundary (limit 2% of 10000 = 200) ---

def test_daily_loss_exactly_at_limit_blocks_entry():
    decision = _entry(_state(), "9800")  # loss exactly 200 = 2%
    assert not decision.allowed
    assert "DAILY_LOSS_LIMIT" in decision.codes


def test_daily_loss_just_below_limit_allows_entry():
    decision = _entry(_state(), "9800.01")  # loss 199.99 < 2%
    assert decision.allowed, decision.reasons


def test_daily_loss_fraction_math():
    assert daily_loss_fraction(_state(), Decimal("9700")) == Decimal("0.03")
    assert daily_loss_fraction(_state(), Decimal("10100")) == Decimal("0")
    assert daily_loss_fraction(RiskState(), Decimal("100")) is None


# --- drawdown boundary (limit 10% of HWM 10000 = 1000) ---

def test_drawdown_exactly_at_limit_blocks_entry():
    # Якір дня = 9000, щоб денний ліміт 2% не спрацьовував раніше просадки.
    decision = _entry(_state(day_start_adjusted_equity=Decimal("9000")), "9000")
    assert not decision.allowed
    assert "MAX_DRAWDOWN" in decision.codes


def test_drawdown_just_below_limit_allows_entry():
    decision = _entry(_state(day_start_adjusted_equity=Decimal("9000")), "9000.01")
    assert decision.allowed, decision.reasons


def test_drawdown_fraction_math():
    assert drawdown_fraction(_state(), Decimal("8500")) == Decimal("0.15")
    assert drawdown_fraction(_state(), Decimal("12000")) == Decimal("0")
    assert drawdown_fraction(RiskState(), Decimal("100")) is None


# --- external flows must not masquerade as profit or hide losses ---

def test_deposit_does_not_hide_drawdown(tmp_path):
    store = RiskStore(tmp_path / "risk.json")
    store.initialize_anchors(Decimal("10000"), now=NOW)
    store.record_external_flow(Decimal("2000"))  # top-up, not trading profit
    state = store.refresh(Decimal("11000"), now=NOW)  # adjusted equity still 9000
    assert drawdown_fraction(state, Decimal("11000")) == Decimal("0.10")
    assert daily_loss_fraction(state, Decimal("11000")) == Decimal("0.10")
    decision = evaluate_entry(
        RiskConfig(), state, equity=Decimal("11000"),
        open_position_count=0, is_new_position=True,
    )
    assert not decision.allowed


def test_deposit_not_counted_as_daily_profit(tmp_path):
    store = RiskStore(tmp_path / "risk.json")
    store.initialize_anchors(Decimal("10000"), now=NOW)
    store.record_external_flow(Decimal("2000"))
    state = store.refresh(Decimal("11900"), now=NOW)  # adjusted 9900 => -1% day
    assert daily_loss_fraction(state, Decimal("11900")) == Decimal("0.01")
    assert drawdown_fraction(state, Decimal("11900")) == Decimal("0.01")


# --- max positions ---

def test_third_new_position_allowed_fourth_blocked():
    assert _entry(_state(), "10000", open_position_count=2).allowed
    decision = _entry(_state(), "10000", open_position_count=3)
    assert not decision.allowed
    assert "MAX_POSITIONS" in decision.codes


def test_adding_to_existing_position_not_blocked_by_count():
    decision = _entry(_state(), "10000", open_position_count=3, is_new_position=False)
    assert decision.allowed, decision.reasons


# --- per-trade stop-loss risk (0.5% of 10000 = 50) ---

def test_per_trade_risk_at_limit_allowed_above_blocked():
    assert _entry(_state(), "10000", proposed_risk_usdt=Decimal("50")).allowed
    decision = _entry(_state(), "10000", proposed_risk_usdt=Decimal("50.01"))
    assert not decision.allowed
    assert "RISK_PER_TRADE" in decision.codes


def test_per_trade_risk_dormant_without_stop():
    # Manual Stage 05 trades have no stop yet: proposed_risk=None must not block.
    assert _entry(_state(), "10000", proposed_risk_usdt=None).allowed


# --- leverage 1x ---

def test_notional_above_equity_blocked_by_leverage():
    decision = _entry(_state(), "10000", proposed_notional_usdt=Decimal("10000.01"))
    assert not decision.allowed
    assert "LEVERAGE_LIMIT" in decision.codes


# --- emergency switches gate entries, exits always allowed ---

def test_entries_stopped_switch_blocks_only_entries():
    state = _state(entries_stopped=True)
    decision = _entry(state, "10000")
    assert not decision.allowed
    assert "ENTRIES_STOPPED" in decision.codes
    assert evaluate_exit().allowed


def test_observation_mode_blocks_entries_not_exits():
    state = _state(observation_mode=True)
    decision = _entry(state, "10000")
    assert not decision.allowed
    assert "OBSERVATION_MODE" in decision.codes
    assert evaluate_exit().allowed


# --- config validation ---

@pytest.mark.parametrize("overrides", [
    {"risk_per_trade": Decimal("0")},
    {"risk_per_trade": Decimal("0.11")},
    {"daily_loss_limit": Decimal("0.51")},
    {"max_drawdown": Decimal("0.91")},
    {"max_positions": 0},
    {"max_positions": 21},
    {"max_leverage": Decimal("2")},
])
def test_invalid_config_rejected(overrides):
    with pytest.raises(RiskError):
        RiskConfig(**overrides)


def test_default_config_matches_spec_section_22():
    config = RiskConfig()
    assert config.risk_per_trade == Decimal("0.005")
    assert config.daily_loss_limit == Decimal("0.02")
    assert config.max_drawdown == Decimal("0.10")
    assert config.max_positions == 3
    assert config.max_leverage == Decimal("1")


# --- store: persistence, day rollover, corruption ---

def test_store_roundtrip_and_day_rollover(tmp_path):
    store = RiskStore(tmp_path / "risk.json")
    store.initialize_anchors(Decimal("10000"), now=NOW)
    store.set_switches(entries_stopped=True)
    state = store.refresh(Decimal("9900"), now=NOW)
    assert state.day_start_adjusted_equity == Decimal("10000")
    assert state.entries_stopped is True

    reloaded = RiskStore(tmp_path / "risk.json")
    config, loaded = reloaded.get()
    assert config.max_positions == 3
    assert loaded.day_start_adjusted_equity == Decimal("10000")
    assert loaded.adjusted_high_water_mark == Decimal("10000")

    rolled = reloaded.refresh(Decimal("9900"), now=NEXT_DAY)
    assert rolled.day_date == "2026-01-16"
    assert rolled.day_start_adjusted_equity == Decimal("9900")
    # Після нового дня денний збиток починається з нуля, але HWM лишається.
    assert daily_loss_fraction(rolled, Decimal("9900")) == Decimal("0")


def test_high_water_mark_rises_but_never_falls(tmp_path):
    store = RiskStore(tmp_path / "risk.json")
    store.initialize_anchors(Decimal("10000"), now=NOW)
    assert store.refresh(Decimal("12000"), now=NOW).adjusted_high_water_mark == Decimal("12000")
    assert store.refresh(Decimal("11000"), now=NOW).adjusted_high_water_mark == Decimal("12000")


def test_corrupt_store_file_raises_instead_of_silent_reset(tmp_path):
    path = tmp_path / "risk.json"
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(RiskError):
        RiskStore(path).get()


def test_kyiv_today_uses_kyiv_calendar_date():
    # 22:30 UTC у січні = 00:30 наступного дня за Києвом (UTC+2).
    assert kyiv_today(datetime(2026, 1, 15, 22, 30, tzinfo=timezone.utc)).isoformat() == "2026-01-16"
    assert kyiv_today(datetime(2026, 1, 15, 21, 59, tzinfo=timezone.utc)).isoformat() == "2026-01-15"


def test_day_anchor_uses_yesterday_close_not_first_morning_value(tmp_path):
    # AUD-02: учора останнє відоме значення 10000; сьогодні equity уже 9000
    # до першого refresh — якір має бути 10000, денний збиток 10%, вхід заблоковано.
    store = RiskStore(tmp_path / "risk.json")
    store.initialize_anchors(Decimal("10000"), now=NOW)
    store.refresh(Decimal("10000"), now=NOW)
    rolled = RiskStore(tmp_path / "risk.json").refresh(Decimal("9000"), now=NEXT_DAY)
    assert rolled.day_start_adjusted_equity == Decimal("10000")
    assert rolled.last_adjusted_equity == Decimal("9000")
    assert daily_loss_fraction(rolled, Decimal("9000")) == Decimal("0.10")
    decision = evaluate_entry(
        RiskConfig(), rolled, equity=Decimal("9000"), open_position_count=0,
        is_new_position=True, proposed_notional_usdt=Decimal("100"),
    )
    assert not decision.allowed
    assert "DAILY_LOSS_LIMIT" in decision.codes


def test_kyiv_fallback_offset_follows_dst_rule():
    # AUD-16: без tzdata — літній час UTC+3, зимовий UTC+2 (не фіксований +2).
    assert _kyiv_fallback_offset(datetime(2026, 7, 1, 12, 0, tzinfo=timezone.utc)) == timedelta(hours=3)
    assert _kyiv_fallback_offset(datetime(2026, 1, 15, 12, 0, tzinfo=timezone.utc)) == timedelta(hours=2)
    # Перехід 2026: остання неділя березня = 29-те, о 01:00 UTC.
    assert _kyiv_fallback_offset(datetime(2026, 3, 29, 0, 59, tzinfo=timezone.utc)) == timedelta(hours=2)
    assert _kyiv_fallback_offset(datetime(2026, 3, 29, 1, 0, tzinfo=timezone.utc)) == timedelta(hours=3)
    assert _kyiv_fallback_offset(datetime(2026, 10, 25, 1, 0, tzinfo=timezone.utc)) == timedelta(hours=2)


def test_reanchor_resets_day_and_hwm(tmp_path):
    # AUD-10: після restore якорі не блокують входи вічно.
    store = RiskStore(tmp_path / "risk.json")
    store.initialize_anchors(Decimal("10000"), now=NOW)
    store.refresh(Decimal("15000"), now=NOW)
    state = store.reanchor(Decimal("9000"), now=NOW)
    assert state.day_start_adjusted_equity == Decimal("9000")
    assert state.adjusted_high_water_mark == Decimal("9000")
    assert daily_loss_fraction(state, Decimal("9000")) == Decimal("0")


def test_liquidity_gate_blocks_thin_pairs_but_not_liquid_ones():
    # RISK-004 (0.1.97): обсяг нижче мінімуму блокує новий вхід; вище —
    # пропускає; без параметра (None) перевірка спить, як stop-risk без стопа.
    config = RiskConfig(min_quote_volume_24h=Decimal("1000000"))
    state = _state()
    thin = evaluate_entry(
        config, state, equity=Decimal("10000"), open_position_count=0,
        is_new_position=True, proposed_quote_volume_24h=Decimal("999999"))
    assert not thin.allowed and "LIQUIDITY_GATE" in thin.codes
    enough = evaluate_entry(
        config, state, equity=Decimal("10000"), open_position_count=0,
        is_new_position=True, proposed_quote_volume_24h=Decimal("1000000"))
    assert enough.allowed
    unknown = evaluate_entry(
        config, state, equity=Decimal("10000"), open_position_count=0,
        is_new_position=True)
    assert unknown.allowed  # API-шар окремо fail-closить на невідомий обсяг


def test_liquidity_gate_disabled_with_zero_threshold():
    # 0 = свідоме вимкнення гейта налаштуванням; навіть нульовий обсяг проходить.
    config = RiskConfig(min_quote_volume_24h=Decimal("0"))
    decision = evaluate_entry(
        config, state=_state(), equity=Decimal("10000"), open_position_count=0,
        is_new_position=True, proposed_quote_volume_24h=Decimal("0"))
    assert decision.allowed


def test_liquidity_threshold_persists_and_old_files_default(tmp_path: Path):
    # Збереження/читання порога + сумісність зі старими risk.json без поля.
    store = RiskStore(tmp_path / "risk.json")
    store.initialize_anchors(Decimal("10000"), now=NOW)
    config = RiskConfig(min_quote_volume_24h=Decimal("250000"))
    store.set_config(config)
    assert RiskStore(tmp_path / "risk.json").get()[0].min_quote_volume_24h == Decimal("250000")

    legacy = tmp_path / "risk.json"
    data = json.loads(legacy.read_text(encoding="utf-8"))
    del data["config"]["min_quote_volume_24h"]
    legacy.write_text(json.dumps(data), encoding="utf-8")
    assert RiskStore(legacy).get()[0].min_quote_volume_24h == Decimal("1000000")


def test_correlation_gate_blocks_highly_correlated_new_position():
    # RISK-004 (0.1.103): |corr| ≥ порога з ≥1 відкритою позицією → блок.
    config = RiskConfig(correlation_threshold=Decimal("0.80"), max_correlated_positions=1)
    state = _state()
    blocked = evaluate_entry(
        config, state, equity=Decimal("10000"), open_position_count=1,
        is_new_position=True,
        correlated_open_positions=(("BTCUSDT", Decimal("0.93")),))
    assert not blocked.allowed and "CORRELATION_GATE" in blocked.codes
    assert "BTCUSDT" in blocked.reasons[0]
    # Сильна ВІД'ЄМНА кореляція — теж спільний ризик (рух протилежний, але пов'язаний).
    negative = evaluate_entry(
        config, state, equity=Decimal("10000"), open_position_count=1,
        is_new_position=True,
        correlated_open_positions=(("BTCUSDT", Decimal("-0.85")),))
    assert not negative.allowed and "CORRELATION_GATE" in negative.codes


def test_correlation_gate_passes_below_threshold_and_for_existing_position():
    config = RiskConfig(correlation_threshold=Decimal("0.80"), max_correlated_positions=1)
    state = _state()
    below = evaluate_entry(
        config, state, equity=Decimal("10000"), open_position_count=1,
        is_new_position=True,
        correlated_open_positions=(("BTCUSDT", Decimal("0.79")),))
    assert below.allowed
    # Додавання до вже відкритої позиції кластер не збільшує — гейт мовчить.
    adding = evaluate_entry(
        config, state, equity=Decimal("10000"), open_position_count=1,
        is_new_position=False,
        correlated_open_positions=(("BTCUSDT", Decimal("0.99")),))
    assert adding.allowed
    # None (викликач не надав кореляцій) — перевірка спить, як stop-risk без стопа.
    unknown = evaluate_entry(
        config, state, equity=Decimal("10000"), open_position_count=1,
        is_new_position=True)
    assert unknown.allowed


def test_correlation_gate_allows_up_to_configured_count():
    # Ліміт 2: одна корельована позиція — ще можна; друга досягає ліміту.
    config = RiskConfig(correlation_threshold=Decimal("0.80"), max_correlated_positions=2)
    state = _state()
    one = evaluate_entry(
        config, state, equity=Decimal("10000"), open_position_count=1,
        is_new_position=True,
        correlated_open_positions=(("BTCUSDT", Decimal("0.90")),))
    assert one.allowed
    two = evaluate_entry(
        config, state, equity=Decimal("10000"), open_position_count=2,
        is_new_position=True,
        correlated_open_positions=(
            ("BTCUSDT", Decimal("0.90")), ("ETHUSDT", Decimal("0.85"))))
    assert not two.allowed and "CORRELATION_GATE" in two.codes


def test_correlation_gate_disabled_by_zero_threshold_or_zero_limit():
    state = _state()
    off_threshold = RiskConfig(correlation_threshold=Decimal("0"))
    decision = evaluate_entry(
        off_threshold, state, equity=Decimal("10000"), open_position_count=1,
        is_new_position=True,
        correlated_open_positions=(("BTCUSDT", Decimal("0.99")),))
    assert decision.allowed
    off_limit = RiskConfig(max_correlated_positions=0)
    decision = evaluate_entry(
        off_limit, state, equity=Decimal("10000"), open_position_count=1,
        is_new_position=True,
        correlated_open_positions=(("BTCUSDT", Decimal("0.99")),))
    assert decision.allowed


def test_correlation_config_validation():
    RiskConfig(correlation_threshold=Decimal("0"))
    RiskConfig(correlation_threshold=Decimal("0.50"))
    RiskConfig(correlation_threshold=Decimal("0.99"))
    for bad in (Decimal("0.49"), Decimal("1.00"), Decimal("1.5"), Decimal("-0.1")):
        with pytest.raises(RiskError):
            RiskConfig(correlation_threshold=bad)
    with pytest.raises(RiskError):
        RiskConfig(max_correlated_positions=21)
    with pytest.raises(RiskError):
        RiskConfig(max_correlated_positions=True)  # bool — не int для ліміту


def test_correlation_settings_persist_and_old_files_default(tmp_path: Path):
    store = RiskStore(tmp_path / "risk.json")
    store.initialize_anchors(Decimal("10000"), now=NOW)
    config = RiskConfig(correlation_threshold=Decimal("0.70"), max_correlated_positions=2)
    store.set_config(config)
    loaded = RiskStore(tmp_path / "risk.json").get()[0]
    assert loaded.correlation_threshold == Decimal("0.70")
    assert loaded.max_correlated_positions == 2

    legacy = tmp_path / "risk.json"
    data = json.loads(legacy.read_text(encoding="utf-8"))
    del data["config"]["correlation_threshold"]
    del data["config"]["max_correlated_positions"]
    legacy.write_text(json.dumps(data), encoding="utf-8")
    loaded = RiskStore(legacy).get()[0]
    assert loaded.correlation_threshold == Decimal("0.80")
    assert loaded.max_correlated_positions == 1


def test_pearson_correlation_known_values():
    assert pearson_correlation([1.0, 2.0, 3.0], [2.0, 4.0, 6.0]) == pytest.approx(1.0)
    assert pearson_correlation([1.0, 2.0, 3.0], [6.0, 4.0, 2.0]) == pytest.approx(-1.0)
    assert pearson_correlation([1.0, 1.0, 1.0], [1.0, 2.0, 3.0]) is None  # нульова дисперсія
    assert pearson_correlation([1.0], [1.0]) is None  # замало точок
    assert pearson_correlation([1.0, 2.0], [1.0]) is None  # різна довжина
