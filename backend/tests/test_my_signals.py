"""MY SIGNALS (0.2.89): voting gate, formation, lifecycle, settings."""
import pytest

from backend.app.history import INTERVALS_MS
from backend.app.my_signals import (
    GATE_MIN_SCORED,
    SignalEngine,
    SignalSettingsError,
    SignalSettingsStore,
    atr_from_columns,
    build_gate,
    collect_votes,
    default_settings,
    notification_allowed,
    voting_table,
)

NOW = 1_700_100_000_000


def _cell(strategy="logistic", symbol="BTCUSDT", interval="1m", horizon=5, scored=200, correct=130):
    return {"strategy": strategy, "symbol": symbol, "interval": interval,
            "horizon_bars": horizon, "scored": scored, "correct": correct}


def _entry(direction="UP", bar=NOW, prob=0.7, returned=None):
    entry = {"direction": direction, "probability_up": prob,
             "bar_open_time_ms": bar, "recorded_at": "2026-12-27T00:00:00+00:00"}
    if returned is not None:
        entry["predicted_return_pct"] = returned
    return entry


def _latest(strategy_votes, bar=NOW):
    """strategy_votes: {strategy: direction} -> latest_by_strategy shape."""
    return {
        name: {("BTCUSDT", "1m", 5): _entry(direction, bar)}
        for name, direction in strategy_votes.items()
    }


def _gate(cells, ready=True, threshold=60):
    return build_gate(cells, ready, threshold)


# --- settings ---------------------------------------------------------------

def test_settings_defaults_and_validation(tmp_path):
    store = SignalSettingsStore(tmp_path / "signal_settings.json")
    settings = store.get()
    assert settings["min_accuracy_pct"] == 60
    assert settings["notifications"]["enabled"] is True
    assert settings["notifications"]["sound"] is True
    assert all(settings["notifications"]["types"].values())

    updated = store.update({"min_accuracy_pct": 75,
                            "notifications": {"types": {"tp": False}}})
    assert updated["min_accuracy_pct"] == 75
    assert updated["notifications"]["types"]["tp"] is False
    assert updated["notifications"]["types"]["sl"] is True  # не чіпали — лишився
    reloaded = SignalSettingsStore(tmp_path / "signal_settings.json").get()
    assert reloaded == updated

    for bad in ({"min_accuracy_pct": 49}, {"min_accuracy_pct": 96},
                {"min_accuracy_pct": 60.5}, {"min_accuracy_pct": True},
                {"notifications": {"enabled": "yes"}},
                {"notifications": {"types": {"bogus": True}}}):
        with pytest.raises(SignalSettingsError):
            store.update(bad)
    assert store.get()["min_accuracy_pct"] == 75  # невдалі патчі нічого не зіпсували


def test_corrupt_settings_file_falls_back_to_defaults(tmp_path):
    path = tmp_path / "signal_settings.json"
    path.write_text("{ не json", encoding="utf-8")
    assert SignalSettingsStore(path).get() == default_settings()


def test_notification_gating_master_and_type():
    settings = default_settings()
    assert notification_allowed(settings, "new") is True
    settings["notifications"]["enabled"] = False
    assert notification_allowed(settings, "tp") is False
    settings["notifications"]["enabled"] = True
    settings["notifications"]["types"]["sl"] = False
    assert notification_allowed(settings, "sl") is False
    assert notification_allowed(settings, "tp") is True


# --- gate -------------------------------------------------------------------

def test_gate_aggregates_horizons_and_applies_threshold_and_min_scored():
    cells = [
        _cell(horizon=5, scored=80, correct=56),
        _cell(horizon=10, scored=40, correct=16),   # сумарно 120 scored, 72/120 = 60.0%
        _cell(strategy="forest", scored=99, correct=99),
        _cell(strategy="knn", scored=300, correct=150),  # 50% < 60
    ]
    gate = _gate(cells)
    logistic = gate[("logistic", "BTCUSDT", "1m")]
    assert logistic["scored"] == 120 and logistic["accuracy_pct"] == 60.0
    assert logistic["admitted"] is True and logistic["reason"] == "ok"
    forest = gate[("forest", "BTCUSDT", "1m")]
    assert forest["admitted"] is False and forest["reason"] == "insufficient_data"
    knn = gate[("knn", "BTCUSDT", "1m")]
    assert knn["admitted"] is False and knn["reason"] == "below_threshold"
    # клітинки немає взагалі -> чесно недостатньо даних
    from backend.app.my_signals import gate_row
    missing = gate_row(gate, True, 60, ("boosting", "BTCUSDT", "1m"))
    assert missing["scored"] == 0 and missing["reason"] == "insufficient_data"
    # joint не готовий -> ніхто не допущений, навіть із великою базою
    not_ready = _gate(cells, ready=False)
    assert not_ready[("logistic", "BTCUSDT", "1m")]["admitted"] is False
    assert not_ready[("logistic", "BTCUSDT", "1m")]["reason"] == "joint_not_ready"


# --- votes ------------------------------------------------------------------

def test_voting_table_shows_admitted_excluded_and_reasons():
    cells = [
        _cell(strategy="logistic", scored=200, correct=140),   # 70% допущено
        _cell(strategy="forest", scored=50, correct=50),        # мало даних
        _cell(strategy="knn", scored=200, correct=100),         # 50% нижче порога
    ]
    gate = _gate(cells)
    latest = _latest({"logistic": "UP", "forest": "UP", "knn": "DOWN"})
    rows = voting_table("BTCUSDT", "1m", latest, gate, True, 60, NOW)
    by_strategy = {row["strategy"]: row for row in rows}
    assert by_strategy["logistic"]["admitted"] is True
    assert by_strategy["logistic"]["vote"]["counts"] is True
    assert by_strategy["forest"]["reason"] == "insufficient_data"
    assert by_strategy["forest"]["vote"]["counts"] is False
    assert by_strategy["knn"]["reason"] == "below_threshold"
    assert by_strategy["regression"]["scored"] == 0  # моделі без клітинки — чесний нуль
    assert sum(1 for row in rows if row["admitted"]) == 1


def test_collected_votes_skip_stale_and_non_admitted():
    gate = _gate([_cell(strategy="logistic", scored=200, correct=140),
                  _cell(strategy="forest", scored=200, correct=140)])
    stale_bar = NOW - 10 * INTERVALS_MS["1m"]
    latest = {
        "logistic": {("BTCUSDT", "1m", 5): _entry("UP", NOW)},
        "forest": {("BTCUSDT", "1m", 5): _entry("DOWN", stale_bar)},
        "knn": {("BTCUSDT", "1m", 5): _entry("UP", NOW)},  # не допущена (немає клітинки)
    }
    votes = collect_votes(latest, gate, True, 60, NOW)
    # Knyha-stale vote не рахується; не допущений knn — теж ні.
    assert set(votes[("BTCUSDT", "1m")]) == {"logistic"}


def test_regression_votes_by_predicted_return_sign():
    gate = _gate([_cell(strategy="regression", scored=200, correct=140)])
    latest = {"regression": {("BTCUSDT", "1m", 5): {
        "direction": None, "probability_up": None, "predicted_return_pct": -1.25,
        "bar_open_time_ms": NOW}}}
    votes = collect_votes(latest, gate, True, 60, NOW)
    assert votes[("BTCUSDT", "1m")]["regression"]["direction"] == "DOWN"


# --- formation ---------------------------------------------------------------

def _engine_with_gate(threshold=60):
    cells = [_cell(strategy=name, scored=200, correct=140)
             for name in ("logistic", "forest", "knn", "boosting")]
    return SignalEngine(), _gate(cells, threshold=threshold)


def test_formation_majority_and_signal_fields():
    engine, gate = _engine_with_gate()
    latest = _latest({"logistic": "UP", "forest": "UP", "knn": "DOWN"})
    events = engine.evaluate(
        latest_by_strategy=latest, gate=gate, gate_ready=True,
        prices={"BTCUSDT": 100_000.0}, atr_by_key={("BTCUSDT", "1m"): 500.0},
        now_ms=NOW, min_accuracy_pct=60)
    view = engine.view()
    assert view["active_count"] == 1
    signal = view["signals"][0]
    assert signal["direction"] == "LONG" and signal["status"] == "NEW"
    assert signal["entry_price"] == 100_000.0
    assert signal["sl_price"] == 99_500.0
    assert signal["tp1_price"] == 101_000.0
    assert signal["tp2_price"] == 101_500.0
    assert signal["risk_reward_tp1"] == 2.0
    assert signal["admitted_count"] == 3 and signal["votes_for"] == 2
    assert signal["one_model"] is False and signal["strong"] is False
    assert [e["type"] for e in events] == ["new"]
    # повторний тік без змін: дубліката немає, NEW -> ACTIVE мовчки
    events2 = engine.evaluate(
        latest_by_strategy=latest, gate=gate, gate_ready=True,
        prices={"BTCUSDT": 100_000.0}, atr_by_key={("BTCUSDT", "1m"): 500.0},
        now_ms=NOW + 20_000, min_accuracy_pct=60)
    assert engine.view()["active_count"] == 1
    assert engine.view()["signals"][0]["status"] == "ACTIVE"
    assert events2 == []


def test_formation_tie_and_no_admitted_create_nothing():
    engine, gate = _engine_with_gate()
    tie = _latest({"logistic": "UP", "forest": "DOWN"})
    engine.evaluate(latest_by_strategy=tie, gate=gate, gate_ready=True,
                    prices={"BTCUSDT": 100_000.0}, atr_by_key={("BTCUSDT", "1m"): 500.0},
                    now_ms=NOW, min_accuracy_pct=60)
    assert engine.view()["active_count"] == 0
    # жодна модель не допущена (поріг 95%)
    events = engine.evaluate(latest_by_strategy=tie, gate=gate, gate_ready=True,
                             prices={"BTCUSDT": 100_000.0}, atr_by_key={("BTCUSDT", "1m"): 500.0},
                             now_ms=NOW, min_accuracy_pct=95)
    assert engine.view()["active_count"] == 0 and events == []


def test_formation_one_model_and_strong_flags():
    engine, gate = _engine_with_gate()
    single = _latest({"logistic": "DOWN"})
    events = engine.evaluate(latest_by_strategy=single, gate=gate, gate_ready=True,
                             prices={"BTCUSDT": 100_000.0}, atr_by_key={("BTCUSDT", "1m"): 500.0},
                             now_ms=NOW, min_accuracy_pct=60)
    signal = engine.view()["signals"][0]
    assert signal["direction"] == "SHORT" and signal["one_model"] is True
    assert signal["tp1_price"] == 99_000.0
    assert [e["type"] for e in events] == ["new"]

    engine2, gate2 = _engine_with_gate()
    strong = _latest({"logistic": "UP", "forest": "UP", "knn": "UP", "boosting": "DOWN"})
    events2 = engine2.evaluate(latest_by_strategy=strong, gate=gate2, gate_ready=True,
                               prices={"BTCUSDT": 100_000.0}, atr_by_key={("BTCUSDT", "1m"): 500.0},
                               now_ms=NOW, min_accuracy_pct=60)
    signal2 = engine2.view()["signals"][0]
    assert signal2["strong"] is True and signal2["one_model"] is False
    assert [e["type"] for e in events2] == ["new", "strong"]


def test_formation_requires_price_and_atr():
    engine, gate = _engine_with_gate()
    latest = _latest({"logistic": "UP", "forest": "UP"})
    engine.evaluate(latest_by_strategy=latest, gate=gate, gate_ready=True,
                    prices={}, atr_by_key={("BTCUSDT", "1m"): 500.0},
                    now_ms=NOW, min_accuracy_pct=60)
    assert engine.view()["active_count"] == 0
    engine.evaluate(latest_by_strategy=latest, gate=gate, gate_ready=True,
                    prices={"BTCUSDT": 100_000.0}, atr_by_key={},
                    now_ms=NOW, min_accuracy_pct=60)
    assert engine.view()["active_count"] == 0


# --- lifecycle ---------------------------------------------------------------

def _form_long(engine, gate, now=NOW):
    latest = _latest({"logistic": "UP", "forest": "UP", "knn": "UP"})
    engine.evaluate(latest_by_strategy=latest, gate=gate, gate_ready=True,
                    prices={"BTCUSDT": 100_000.0}, atr_by_key={("BTCUSDT", "1m"): 500.0},
                    now_ms=now, min_accuracy_pct=60)
    return latest


def test_lifecycle_tp1_then_tp2_completes_with_net_result():
    engine, gate = _engine_with_gate()
    latest = _form_long(engine, gate)
    # ціна до TP1 (101000): статус ACTIVE (NEW->ACTIVE), подія tp
    events = engine.evaluate(latest_by_strategy=latest, gate=gate, gate_ready=True,
                             prices={"BTCUSDT": 101_100.0}, atr_by_key={},
                             now_ms=NOW + 60_000, min_accuracy_pct=60)
    signal = engine.view()["signals"][0]
    assert signal["tp1_hit"] is True and signal["status"] == "ACTIVE"
    assert [e["type"] for e in events] == ["tp"]
    assert signal["result_gross_pct"] == 1.1
    assert signal["result_net_pct"] == pytest.approx(1.1 - 0.2 - 0.1, abs=1e-9)
    # ціна до TP2: COMPLETED + подія completed (без повторного tp)
    events = engine.evaluate(latest_by_strategy=latest, gate=gate, gate_ready=True,
                             prices={"BTCUSDT": 101_600.0}, atr_by_key={},
                             now_ms=NOW + 120_000, min_accuracy_pct=60)
    view = engine.view()
    assert view["active_count"] == 0 and view["history_total"] == 1
    assert view["history"][0]["status"] == "COMPLETED"
    assert [e["type"] for e in events] == ["completed"]


def test_lifecycle_stop_loss_completes():
    engine, gate = _engine_with_gate()
    latest = _form_long(engine, gate)
    events = engine.evaluate(latest_by_strategy=latest, gate=gate, gate_ready=True,
                             prices={"BTCUSDT": 99_400.0}, atr_by_key={},
                             now_ms=NOW + 60_000, min_accuracy_pct=60)
    ended = engine.view()["history"][0]
    assert ended["status"] == "COMPLETED"
    assert [e["type"] for e in events] == ["sl"]
    assert ended["result_gross_pct"] == -0.6


def test_lifecycle_weakening_then_invalidation_on_flip():
    engine, gate = _engine_with_gate()
    latest = _form_long(engine, gate)  # 3 голоси UP
    engine.evaluate(latest_by_strategy=latest, gate=gate, gate_ready=True,
                    prices={"BTCUSDT": 100_100.0}, atr_by_key={},
                    now_ms=NOW + 60_000, min_accuracy_pct=60)  # NEW -> ACTIVE
    weaker = _latest({"logistic": "UP", "forest": "UP", "knn": "DOWN"}, bar=NOW + 60_000)
    events = engine.evaluate(latest_by_strategy=weaker, gate=gate, gate_ready=True,
                             prices={"BTCUSDT": 100_100.0}, atr_by_key={},
                             now_ms=NOW + 120_000, min_accuracy_pct=60)
    signal = engine.view()["signals"][0]
    assert signal["status"] == "WEAKENING"
    assert [e["type"] for e in events] == ["weakened"]
    flipped = _latest({"logistic": "DOWN", "forest": "DOWN", "knn": "DOWN"}, bar=NOW + 120_000)
    events = engine.evaluate(latest_by_strategy=flipped, gate=gate, gate_ready=True,
                             prices={"BTCUSDT": 100_100.0}, atr_by_key={},
                             now_ms=NOW + 180_000, min_accuracy_pct=60)
    view = engine.view()
    assert view["history"][0]["status"] == "INVALIDATED"
    assert "invalidated" in [e["type"] for e in events]


def test_lifecycle_strengthening_event_and_no_repeat():
    engine, gate = _engine_with_gate()
    latest = _latest({"logistic": "UP", "forest": "UP"})
    engine.evaluate(latest_by_strategy=latest, gate=gate, gate_ready=True,
                    prices={"BTCUSDT": 100_000.0}, atr_by_key={("BTCUSDT", "1m"): 500.0},
                    now_ms=NOW, min_accuracy_pct=60)
    engine.evaluate(latest_by_strategy=latest, gate=gate, gate_ready=True,
                    prices={"BTCUSDT": 100_000.0}, atr_by_key={},
                    now_ms=NOW + 60_000, min_accuracy_pct=60)  # -> ACTIVE
    more = _latest({"logistic": "UP", "forest": "UP", "knn": "UP"}, bar=NOW + 60_000)
    events = engine.evaluate(latest_by_strategy=more, gate=gate, gate_ready=True,
                             prices={"BTCUSDT": 100_000.0}, atr_by_key={},
                             now_ms=NOW + 120_000, min_accuracy_pct=60)
    assert engine.view()["signals"][0]["status"] == "STRENGTHENING"
    assert [e["type"] for e in events] == ["strengthened"]
    # той самий стан повторно: жодної повторної події
    events = engine.evaluate(latest_by_strategy=more, gate=gate, gate_ready=True,
                             prices={"BTCUSDT": 100_000.0}, atr_by_key={},
                             now_ms=NOW + 180_000, min_accuracy_pct=60)
    assert events == []


def test_lifecycle_expiry_after_15_bars():
    engine, gate = _engine_with_gate()
    latest = _form_long(engine, gate)
    later = NOW + 15 * INTERVALS_MS["1m"] + 1
    fresh = _latest({"logistic": "UP", "forest": "UP", "knn": "UP"}, bar=later)
    events = engine.evaluate(latest_by_strategy=fresh, gate=gate, gate_ready=True,
                             prices={"BTCUSDT": 100_050.0}, atr_by_key={},
                             now_ms=later, min_accuracy_pct=60)
    ended = engine.view()["history"][0]
    assert ended["status"] == "EXPIRED"
    assert [e["type"] for e in events] == ["completed"]


# --- persistence & ATR --------------------------------------------------------

def test_engine_persistence_roundtrip(tmp_path):
    engine, gate = _engine_with_gate()
    _form_long(engine, gate)
    path = tmp_path / "my_signals.json"
    engine.save(path)
    reloaded = SignalEngine()
    reloaded.load(path)
    view = reloaded.view()
    assert view["active_count"] == 1
    assert view["signals"][0]["id"] == "sig-1"
    assert (view["signals"][0]["symbol"], view["signals"][0]["interval"]) == ("BTCUSDT", "1m")


def test_atr_from_columns():
    highs = [110.0] * 20
    lows = [90.0] * 20
    closes = [100.0] * 20
    # TR кожного бару = max(20, |110-100|, |90-100|) = 20
    assert atr_from_columns({"high": highs, "low": lows, "close": closes}) == 20.0
    assert atr_from_columns({"high": highs[:5], "low": lows[:5], "close": closes[:5]}) is None
    assert atr_from_columns({"high": ["x"] * 20, "low": lows, "close": closes}) is None
