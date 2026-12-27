"""SIG-001 (0.2.66): combined per-coin signal — weighted by proven arena skill."""
import asyncio
import math

import pytest
from httpx import ASGITransport, AsyncClient

from backend.app import main as main_module
from backend.app import signals as signals_module
from backend.app.main import app
from backend.app.signals import (
    SignalsError, combine_probabilities, combined_signal_columns, scan_top_signals,
    signal_label, weights_from_arena,
)

AUTH = {"x-session-token": "test-secret"}


def _synthetic_columns(n=1200):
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


def test_weights_cold_start_are_equal_and_say_so():
    weights, basis = weights_from_arena({})
    assert basis == "equal_no_stats"
    assert set(weights.values()) == {1.0}


def test_weights_follow_proven_skill_and_ignore_thin_stats():
    weights, basis = weights_from_arena({
        "logistic": {"accuracy_pct": 58.0, "scored": 800},
        "forest": {"accuracy_pct": 52.0, "scored": 800},
        "boosting": {"accuracy_pct": 45.0, "scored": 800},
        "knn": {"accuracy_pct": 70.0, "scored": 10},
    })
    assert basis == "arena_accuracy"
    assert weights["logistic"] == pytest.approx(8.0)
    assert weights["forest"] == pytest.approx(2.0)
    assert weights["boosting"] == 0.0   # гірша за монетку — ваги немає
    assert weights["knn"] == 0.0        # замало даних — ще не доведена


def test_combine_weighted_average_and_agreement():
    models = [
        {"strategy": "logistic", "prob_up": 0.8},
        {"strategy": "forest", "prob_up": 0.4},
        {"strategy": "knn", "prob_up": None},
    ]
    combined = combine_probabilities(models, {"logistic": 8.0, "forest": 2.0, "knn": 1.0})
    assert combined["combined_prob_up"] == pytest.approx(0.72, abs=0.001)
    assert combined["agreement_up_pct"] == pytest.approx(80.0)
    assert combined["signal_label"] == "Сильний угору"
    assert combined["direction"] == "up"
    assert models[2]["direction"] is None  # утрималась — чесно None


def test_combine_dispute_is_not_a_signal():
    models = [
        {"strategy": "logistic", "prob_up": 0.7},
        {"strategy": "forest", "prob_up": 0.3},
    ]
    combined = combine_probabilities(models, {"logistic": 1.0, "forest": 1.0})
    assert combined["combined_prob_up"] == pytest.approx(0.5)
    assert combined["signal_label"] == "Суперечка моделей"
    assert combined["direction"] == "flat"


def test_signal_label_thresholds():
    assert signal_label(0.7, 0.8) == ("Сильний угору", "up")
    assert signal_label(0.56, 0.2) == ("Слабкий угору", "up")
    assert signal_label(0.3, 0.1) == ("Сильний униз", "down")
    assert signal_label(0.44, 0.9) == ("Слабкий униз", "down")
    assert signal_label(0.5, 0.5) == ("Суперечка моделей", "flat")
    assert signal_label(None, None) == ("Немає даних", "flat")


def test_combined_signal_columns_runs_all_probability_models():
    columns, step = _synthetic_columns()
    weights, _basis = weights_from_arena({
        "logistic": {"accuracy_pct": 58.0, "scored": 800},
        "book_agent": {"accuracy_pct": 61.0, "scored": 300},
    })
    signal = combined_signal_columns(columns, weights=weights, step_ms=step)
    names = [model["strategy"] for model in signal["models"]]
    assert names == ["logistic", "forest", "knn", "boosting", "book_agent"]
    assert signal["combined_prob_up"] is not None
    assert signal["bar_index"] > 0 and signal["train_rows"] > 60
    assert signal["regression"] is None or "predicted_return_pct" in signal["regression"]


def test_scan_skips_coins_without_history_honestly(monkeypatch):
    columns, _step = _synthetic_columns(900)
    short = {name: values[:100] for name, values in columns.items()}

    def fake_load(_store, symbol, interval):
        if interval == "5m":
            raise RuntimeError("немає 5m")
        if symbol == "BTCUSDT":
            return columns
        if symbol == "ETHUSDT":
            return short
        raise RuntimeError("файл відсутній")

    monkeypatch.setattr(signals_module, "_load_history_columns", fake_load)
    report = scan_top_signals(
        object(), "1m", ["SOLUSDT", "ETHUSDT", "BTCUSDT"], {}, limit=1)
    assert [coin["symbol"] for coin in report["coins"]] == ["BTCUSDT"]
    skipped = {item["symbol"] for item in report["skipped"]}
    assert skipped == {"SOLUSDT", "ETHUSDT"}
    assert report["weights_basis"] == "equal_no_stats"


def test_scan_rejects_bad_inputs():
    with pytest.raises(SignalsError):
        scan_top_signals(object(), "2m", [], {}, limit=8)
    with pytest.raises(SignalsError):
        scan_top_signals(object(), "1m", [], {}, limit=0)


def test_top_signals_api_wiring_and_guards(monkeypatch, tmp_path):
    monkeypatch.setenv("SESSION_TOKEN", "test-secret")
    monkeypatch.setenv("CRYPTO_AI_SCALPER_DATA_DIR", str(tmp_path / "user-data"))
    monkeypatch.setattr(main_module, "_parquet_store", None)
    calls = {}

    async def fake_tickers():
        return {"tickers": {
            "ETHUSDT": {"quote_volume_24h": "100"},
            "BTCUSDT": {"quote_volume_24h": "300"},
            "SOLUSDT": {"quote_volume_24h": "200"},
        }}

    monkeypatch.setattr(main_module.service, "universe_tickers", fake_tickers)

    def fake_scan(_store, interval, candidates, per_model, limit):
        calls.update(interval=interval, candidates=list(candidates), limit=limit)
        return {"mode": "top_signals", "interval": interval, "coins": [],
                "skipped": [], "considered": 0, "candidates_total": len(candidates),
                "weights_basis": "equal_no_stats", "weights": {}, "horizon_bars": 5}

    monkeypatch.setattr(main_module, "scan_top_signals", fake_scan)

    async def run():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            payload = {"interval": "1m", "limit": 2}
            ok = await client.post("/api/signals/top", json=payload, headers=AUTH)
            noauth = await client.post("/api/signals/top", json=payload)
            bad_interval = await client.post(
                "/api/signals/top", json={"interval": "2m", "limit": 2}, headers=AUTH)
            bad_limit = await client.post(
                "/api/signals/top", json={"interval": "1m", "limit": 99}, headers=AUTH)
        return ok, noauth, bad_interval, bad_limit

    ok, noauth, bad_interval, bad_limit = asyncio.run(run())
    assert ok.status_code == 200, ok.text
    assert calls["interval"] == "1m" and calls["limit"] == 2
    assert calls["candidates"][:2] == ["BTCUSDT", "SOLUSDT"]  # за спаданням обсягу
    assert noauth.status_code == 401
    assert bad_interval.status_code == 422
    assert bad_limit.status_code == 422
