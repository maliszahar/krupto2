"""MY SIGNALS API (0.2.89): settings, list and voting-rights endpoints."""
import asyncio

import pytest
from httpx import ASGITransport, AsyncClient

from backend.app import main as main_module
from backend.app.main import app
from backend.app.my_signals import SignalEngine, build_gate

AUTH = {"x-session-token": "test-secret"}


@pytest.fixture()
def signals_client(tmp_path, monkeypatch):
    monkeypatch.setenv("SESSION_TOKEN", "test-secret")
    monkeypatch.setenv("CRYPTO_AI_SCALPER_DATA_DIR", str(tmp_path / "user-data"))
    monkeypatch.setattr(main_module, "_signal_engine_instance", None)
    monkeypatch.setattr(main_module, "_signal_settings_store_instance", None)
    monkeypatch.setattr(main_module, "_prediction_log", None)

    async def run(actions):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            results = []
            for method, route, kwargs in actions:
                results.append(await client.request(method, route, **kwargs))
            return results

    def call(actions):
        return asyncio.run(run(actions))

    return call


def test_signals_settings_defaults_and_update(signals_client):
    (initial,) = signals_client([("GET", "/api/signals/settings", {"headers": AUTH})])
    assert initial.status_code == 200
    body = initial.json()
    assert body["min_accuracy_pct"] == 60
    assert body["gate_min_scored"] == 100
    assert body["notifications"]["enabled"] is True
    assert set(body["notifications"]["types"]) == {
        "new", "strong", "strengthened", "weakened", "invalidated", "tp", "sl", "completed"}

    (updated,) = signals_client([("POST", "/api/signals/settings", {
        "headers": AUTH,
        "json": {"min_accuracy_pct": 75, "notifications": {"types": {"tp": False}}}})])
    assert updated.status_code == 200
    assert updated.json()["min_accuracy_pct"] == 75
    assert updated.json()["notifications"]["types"]["tp"] is False
    assert updated.json()["notifications"]["types"]["sl"] is True

    (reloaded,) = signals_client([("GET", "/api/signals/settings", {"headers": AUTH})])
    assert reloaded.json()["min_accuracy_pct"] == 75  # збережено між запитами


def test_signals_settings_reject_invalid_values(signals_client):
    for payload in ({"min_accuracy_pct": 49}, {"min_accuracy_pct": 96},
                    {"notifications": {"types": {"bogus": True}}},
                    {"notifications": {"enabled": "yes"}}):
        (response,) = signals_client([("POST", "/api/signals/settings", {
            "headers": AUTH, "json": payload})])
        assert response.status_code == 400, payload


def test_signals_list_empty_shape(signals_client):
    (response,) = signals_client([("GET", "/api/signals", {"headers": AUTH})])
    assert response.status_code == 200
    body = response.json()
    assert body["signals"] == [] and body["history"] == []
    assert body["active_count"] == 0 and body["history_total"] == 0
    assert body["min_accuracy_pct"] == 60
    assert body["assumptions"]["tp1_atr_mult"] == 2.0


def test_signals_list_returns_formed_signal(signals_client):
    engine = main_module._get_signal_engine()
    assert isinstance(engine, SignalEngine)
    cells = [{"strategy": name, "symbol": "BTCUSDT", "interval": "1m",
              "horizon_bars": 5, "scored": 200, "correct": 140}
             for name in ("logistic", "forest")]
    gate = build_gate(cells, True, 60)
    now = 1_700_100_000_000
    latest = {name: {("BTCUSDT", "1m", 5): {
        "direction": "UP", "probability_up": 0.7, "bar_open_time_ms": now}}
        for name in ("logistic", "forest")}
    engine.evaluate(latest_by_strategy=latest, gate=gate, gate_ready=True,
                    prices={"BTCUSDT": 100_000.0}, atr_by_key={("BTCUSDT", "1m"): 500.0},
                    now_ms=now, min_accuracy_pct=60)
    (response,) = signals_client([("GET", "/api/signals", {"headers": AUTH})])
    assert response.status_code == 200
    body = response.json()
    assert body["active_count"] == 1
    signal = body["signals"][0]
    assert signal["symbol"] == "BTCUSDT" and signal["direction"] == "LONG"
    assert signal["status"] == "NEW" and signal["entry_price"] == 100_000.0
    assert "_last_votes_for" not in signal  # публічний вигляд без внутрішніх полів


def test_signals_voting_on_empty_journal(signals_client):
    (response,) = signals_client([("GET", "/api/signals/voting?symbol=BTCUSDT&interval=1m",
                                   {"headers": AUTH})])
    assert response.status_code == 200
    body = response.json()
    assert len(body["rows"]) == 7
    assert body["admitted_count"] == 0
    assert body["gate_min_scored"] == 100
    assert all(row["admitted"] is False for row in body["rows"])
    assert {row["strategy"] for row in body["rows"]} == {
        "logistic", "forest", "knn", "regression", "multi_1m5m", "boosting", "book_agent"}


def test_signals_voting_rejects_bad_interval(signals_client):
    (response,) = signals_client([("GET", "/api/signals/voting?symbol=BTCUSDT&interval=15m",
                                   {"headers": AUTH})])
    assert response.status_code == 422
