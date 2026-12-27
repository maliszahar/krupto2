"""LAB-001 (0.2.64): mode race laboratory on equal virtual budgets + API wiring."""
import asyncio
import math

import pytest
from httpx import ASGITransport, AsyncClient

from backend.app import main as main_module
from backend.app.lab import MODES, LabError, race_lab_columns
from backend.app.main import app

AUTH = {"x-session-token": "test-secret"}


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


def test_race_runs_all_modes_on_equal_budget():
    columns, step = _synthetic_columns()
    report = race_lab_columns(columns, budget_usdt=10000.0, horizon=5, step_ms=step)
    names = [mode["name"] for mode in report["modes"]]
    assert names == list(MODES)
    for mode in report["modes"]:
        assert mode["final_equity"] > 0
        assert mode["fees_paid"] >= 0
        assert mode["wins"] + mode["losses"] == mode["trades"]
        expected_net = round((mode["final_equity"] / 10000.0 - 1) * 100, 2)
        assert mode["net_pct"] == expected_net
    assert set(report["leaders"]) == {"total", "day", "week", "month"}
    assert report["leaders"]["total"] in names
    votes = report["combo_votes"]
    assert votes is not None
    for component in ("trend", "momentum", "rsi_rule", "sr_bounce", "candle_pattern",
                      "volume_breakout", "whale_flow", "logistic", "forest", "boosting"):
        assert votes[component] in (-1, 0, 1)
    assert votes["combo"] in (-1, 0, 1)


def test_race_is_deterministic():
    columns, step = _synthetic_columns(700)
    first = race_lab_columns(columns, budget_usdt=5000.0, horizon=5, step_ms=step)
    second = race_lab_columns(columns, budget_usdt=5000.0, horizon=5, step_ms=step)
    assert [(m["name"], m["final_equity"], m["trades"]) for m in first["modes"]] == \
        [(m["name"], m["final_equity"], m["trades"]) for m in second["modes"]]


def test_race_rejects_short_series_and_bad_inputs():
    columns, step = _synthetic_columns(120)
    with pytest.raises(LabError):
        race_lab_columns(columns, step_ms=step)
    columns, step = _synthetic_columns(400)
    with pytest.raises(LabError):
        race_lab_columns(columns, budget_usdt=-5, step_ms=step)
    with pytest.raises(LabError):
        race_lab_columns(columns, horizon=0, step_ms=step)


def test_lab_race_api_wiring_and_guards(monkeypatch, tmp_path):
    monkeypatch.setenv("SESSION_TOKEN", "test-secret")
    monkeypatch.setenv("CRYPTO_AI_SCALPER_DATA_DIR", str(tmp_path / "user-data"))
    monkeypatch.setattr(main_module, "_parquet_store", None)
    fake_report = {
        "symbol": "BTCUSDT", "interval": "1m", "mode": "lab_race",
        "budget_usdt": 5000.0, "horizon_bars": 5, "fee_rate_each_side": 0.001,
        "bars": 900, "labeled_rows": 895, "excluded_flat": 0,
        "excluded_gap_rows": 0, "start_bar": 447,
        "modes": [{"name": "combo", "final_equity": 5102.77, "net_pct": 2.06,
                   "fees_paid": 10.0, "trades": 3, "wins": 2, "losses": 1,
                   "win_rate_pct": 66.67, "max_drawdown_pct": 0.5,
                   "exposure_pct": 30.0, "best_day_usdt": 50.0,
                   "best_week_usdt": 80.0, "best_month_usdt": 102.77}],
        "leaders": {"total": "combo", "day": "combo", "week": "combo", "month": "combo"},
        "combo_votes": {"combo": 1, "bar_index": 894, "open_time_ms": 1700053640000},
    }
    calls = {}

    def fake_race(_store, symbol, interval, *, budget_usdt, horizon):
        calls.update(symbol=symbol, interval=interval,
                     budget_usdt=budget_usdt, horizon=horizon)
        return dict(fake_report)

    monkeypatch.setattr(main_module, "evaluate_parquet_lab_race", fake_race)

    async def run():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            payload = {"symbol": "BTCUSDT", "interval": "1m", "budget_usdt": 5000, "horizon": 5}
            ok = await client.post("/api/lab/race", json=payload, headers=AUTH)
            noauth = await client.post("/api/lab/race", json=payload)
            bad_budget = await client.post(
                "/api/lab/race", json={**payload, "budget_usdt": -5}, headers=AUTH)
            bad_symbol = await client.post(
                "/api/lab/race", json={**payload, "symbol": "BTC"}, headers=AUTH)
        return ok, noauth, bad_budget, bad_symbol

    ok, noauth, bad_budget, bad_symbol = asyncio.run(run())
    assert ok.status_code == 200, ok.text
    assert ok.json()["modes"][0]["name"] == "combo"
    assert calls == {"symbol": "BTCUSDT", "interval": "1m", "budget_usdt": 5000.0, "horizon": 5}
    assert noauth.status_code == 401
    assert bad_budget.status_code == 422
    assert bad_symbol.status_code == 400
