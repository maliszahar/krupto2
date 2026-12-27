"""LAB-002 (0.2.65): AI7 Knyha — book features + causal race-leader feature."""
import math

import pytest

from backend.app.agent7 import (
    BOOK_FEATURE_NAMES, EXTENDED_FEATURE_NAMES, LEADER_CANDIDATES,
    book_feature_maps, enrich_features, expert_signal_maps,
    predict_book_agent_proba, select_leader, train_book_agent,
)
from backend.app.backtest import backtest_model_columns
from backend.app.baselines import _build_labeled
from backend.app.features import FEATURE_NAMES
from backend.app.lab import MODES, race_lab_columns


def _synthetic_columns(n=900):
    step = 60_000
    start = 1_700_000_000_000
    opens, highs, lows, closes, vols, times = [], [], [], [], [], []
    price = 100.0
    for i in range(n):
        drift = 0.05 if (i // 150) % 2 == 0 else -0.03
        wave = 0.35 * math.sin(i / 17.0)
        open_ = price
        close = (open_ + drift + wave - 0.35 * math.sin((i - 1) / 17.0)
                 + ((i * 2654435761) % 1000) / 1000.0 * 0.2 - 0.1)
        opens.append(open_)
        closes.append(close)
        highs.append(max(open_, close) * 1.0015)
        lows.append(min(open_, close) * 0.9985)
        vols.append(100.0 + (500.0 if i % 37 == 0 else 0.0) + (i % 13) * 3.0)
        times.append(start + i * step)
        price = close
    return {
        "open_time_ms": times,
        "close_time_ms": [t + step - 1 for t in times],
        "open": opens, "high": highs, "low": lows, "close": closes,
        "volume": vols,
        "received_at": [t + 30_000 for t in times],
    }, step


def _rows(start, count, actual_fn):
    return [(i, {}, actual_fn(i)) for i in range(start, start + count)]


def test_extended_feature_names_layout():
    assert EXTENDED_FEATURE_NAMES[:len(FEATURE_NAMES)] == FEATURE_NAMES
    assert EXTENDED_FEATURE_NAMES[len(FEATURE_NAMES):-1] == BOOK_FEATURE_NAMES
    assert EXTENDED_FEATURE_NAMES[-1] == "leader_vote"
    assert set(LEADER_CANDIDATES) >= {"momentum", "sr_bounce", "whale_flow", "always_up"}


def test_select_leader_picks_best_on_train_window_only():
    # momentum ідеальний на перших 100 рядках, rsi_rule — на других.
    experts = {
        "momentum": {i: 1 for i in range(100)},
        "rsi_rule": {i: -1 for i in range(100, 200)},
        "always_up": {i: 1 for i in range(200)},
    }
    first = _rows(0, 100, lambda i: 1)
    second = _rows(100, 100, lambda i: -1)
    assert select_leader(experts, first) == "momentum"
    assert select_leader(experts, second) == "rsi_rule"
    # менше 20 прогнозів — кандидат не допускається
    assert select_leader(experts, _rows(0, 10, lambda i: 1)) is None


def test_leader_choice_is_prefix_causal():
    columns, step = _synthetic_columns(600)
    labeled, _flat, _gap, _n = _build_labeled(columns, 5, step)
    cut = 300
    experts_full = expert_signal_maps(columns, labeled)
    leader_prefix = select_leader(experts_full, labeled[:cut])
    truncated = {name: values[:cut] for name, values in columns.items()}
    labeled_trunc, _f, _g, _n2 = _build_labeled(truncated, 5, step)
    # префіксні рядки ті самі; лідер, обраний зі шматка, не залежить від хвоста
    assert leader_prefix == select_leader(
        expert_signal_maps(truncated, labeled_trunc), labeled_trunc[:cut])


def test_enrich_features_adds_book_and_leader():
    book_maps = {"book_sr": [1.0, 0.0], "book_candle": [-1.0, 0.0],
                 "book_breakout": [0.0, 1.0], "book_whale": [0.0, 0.0]}
    experts = {"momentum": {0: -1}}
    feats = {"ret_1": 0.01}
    enriched = enrich_features(feats, 0, book_maps, experts, "momentum")
    assert enriched["book_sr"] == 1.0
    assert enriched["book_candle"] == -1.0
    assert enriched["leader_vote"] == -1.0
    assert enriched["ret_1"] == 0.01
    quiet = enrich_features(feats, 99, book_maps, experts, None)
    assert quiet["book_sr"] == 0.0 and quiet["leader_vote"] == 0.0


def test_book_feature_maps_match_book_signals():
    columns, _step = _synthetic_columns(300)
    maps = book_feature_maps(columns)
    assert set(maps) == set(BOOK_FEATURE_NAMES)
    assert all(len(series) == 300 for series in maps.values())
    assert all(value in (-1.0, 0.0, 1.0) for series in maps.values() for value in series)


def test_train_and_predict_book_agent():
    columns, step = _synthetic_columns()
    labeled, _flat, _gap, _n = _build_labeled(columns, 5, step)
    book_maps = book_feature_maps(columns)
    experts = expert_signal_maps(columns, labeled)
    split = len(labeled) // 2
    model, leader = train_book_agent(labeled[:split - 5], book_maps, experts)
    assert leader in LEADER_CANDIDATES or leader is None
    index, feats, _actual = labeled[split]
    prob = predict_book_agent_proba(model, feats, index, book_maps, experts, leader)
    assert prob is not None and 0.0 <= prob <= 1.0
    # бита базова ознака — чесне «не знаю», як у всіх моделей
    broken = dict(feats)
    broken["ret_1"] = float("nan")
    assert predict_book_agent_proba(
        model, broken, index, book_maps, experts, leader) is None


def test_lab_race_includes_book_agent_mode():
    columns, step = _synthetic_columns(700)
    report = race_lab_columns(columns, budget_usdt=5000.0, horizon=5, step_ms=step)
    names = [mode["name"] for mode in report["modes"]]
    assert names == list(MODES)
    assert "book_agent" in names
    row = next(mode for mode in report["modes"] if mode["name"] == "book_agent")
    assert row["final_equity"] > 0 and row["fees_paid"] >= 0
    assert report["combo_votes"]["book_agent"] in (-1, 0, 1)


def test_backtest_book_agent_kind():
    columns, step = _synthetic_columns()
    result = backtest_model_columns(
        columns, horizon=5, step_ms=step, model_kind="book_agent")
    assert result["strategy"] == "book_agent_walkforward"
    assert result["model"] == "book_agent"
    assert result["final_equity"] > 0
    with pytest.raises(Exception):
        backtest_model_columns(columns, horizon=5, step_ms=step, model_kind="nope")
