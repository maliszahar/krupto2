"""PAPER-001 (0.1.94): autonomous paper cycle — opt-in, paper-only.

The cycle must be a complete no-op while disabled, must trade only
through the shared manual execution path (fresh prices + risk gate +
idempotent journal — here with the price/gate seams stubbed and a REAL
wallet underneath), and must never re-trade the same bar twice.
"""
import asyncio
import time
from decimal import Decimal
from types import SimpleNamespace

import pytest
from httpx import ASGITransport, AsyncClient

from backend.app import main as main_module
from backend.app.main import app
from backend.app.ledger import Ledger
from backend.app.paper_cycle import (
    PaperCycleError,
    PaperCycleStore,
    decide_action,
    validate_settings,
)
from backend.app.prediction_log import PredictionLogStore
from backend.app.wallet import SpotPaperWallet


def _prediction(**overrides):
    record = {
        "prediction_version": "per-bar-predictions-v2",
        "symbol": "BTCUSDT",
        "interval": "1m",
        "horizon_bars": 5,
        "strategy": "logistic",
        "model_version": "logistic-stdlib-v1",
        "bar_index": 10,
        "bar_open_time_ms": 600_000,
        "predicted_probability_up": 0.9,
        "predicted_direction": "UP",
        "actual_direction": None,
        "correct": None,
        "app_version": "0.1.94",
    }
    record.update(overrides)
    # RA-11: різні bar_index — різні свічки (час відкриття за індексом,
    # дефолтний бар 10 лишається на 600_000).
    if "bar_open_time_ms" not in overrides and isinstance(record.get("bar_index"), int) \
            and not isinstance(record.get("bar_index"), bool):
        record["bar_open_time_ms"] = 600_000 + (record["bar_index"] - 10) * 60_000
    return record


def test_validate_settings_ranges_and_types():
    ok = validate_settings({
        "enabled": True, "buy_probability": 0.7,
        "sell_probability": 0.3, "order_percent": 10,
    })
    assert ok == {"enabled": True, "signal_strategy": "logistic",
                  "buy_probability": 0.7, "sell_probability": 0.3,
                  "order_percent": 10.0}
    for bad in (
        {"enabled": "yes", "buy_probability": 0.7, "sell_probability": 0.3, "order_percent": 5},
        {"enabled": True, "buy_probability": True, "sell_probability": 0.3, "order_percent": 5},
        {"enabled": True, "buy_probability": 0.49, "sell_probability": 0.3, "order_percent": 5},
        {"enabled": True, "buy_probability": 0.7, "sell_probability": 0.6, "order_percent": 5},
        {"enabled": True, "buy_probability": 0.7, "sell_probability": 0.7, "order_percent": 5},
        {"enabled": True, "buy_probability": 0.7, "sell_probability": 0.3, "order_percent": 26},
        {"buy_probability": 0.7, "sell_probability": 0.3, "order_percent": 5},
        # 0.2.47 (RA-01): regression не має імовірності; невідомі імені — ні.
        {"enabled": True, "signal_strategy": "regression",
         "buy_probability": 0.7, "sell_probability": 0.3, "order_percent": 5},
        {"enabled": True, "signal_strategy": "momentum",
         "buy_probability": 0.7, "sell_probability": 0.3, "order_percent": 5},
        {"enabled": True, "signal_strategy": 123,
         "buy_probability": 0.7, "sell_probability": 0.3, "order_percent": 5},
    ):
        with pytest.raises(PaperCycleError):
            validate_settings(bad)


def test_decide_action_matrix():
    settings = {"buy_probability": 0.65, "sell_probability": 0.35}
    assert decide_action(0.9, has_position=False, settings=settings) == "BUY"
    assert decide_action(0.9, has_position=True, settings=settings) == "HOLD"
    assert decide_action(0.1, has_position=True, settings=settings) == "SELL"
    assert decide_action(0.1, has_position=False, settings=settings) == "HOLD"
    assert decide_action(0.5, has_position=False, settings=settings) == "HOLD"
    assert decide_action(0.65, has_position=False, settings=settings) == "BUY"
    assert decide_action(0.35, has_position=True, settings=settings) == "SELL"


def test_store_defaults_disabled_and_corrupt_file_fails_closed(tmp_path):
    store = PaperCycleStore(tmp_path)
    settings, state = store.get()
    assert settings["enabled"] is False  # ships disabled, always
    assert state["cycles"] == 0

    store.set_settings({
        "enabled": True, "buy_probability": 0.7,
        "sell_probability": 0.3, "order_percent": 5,
    })
    reopened = PaperCycleStore(tmp_path)
    assert reopened.get()[0]["enabled"] is True

    tmp_path.joinpath("paper_cycle.json").write_text("{broken", encoding="utf-8")
    settings, state = PaperCycleStore(tmp_path).get()
    assert settings["enabled"] is False
    assert "пошкоджено" in (state["last_error"] or "")


def test_latest_predictions_picks_newest_per_series(tmp_path):
    log = PredictionLogStore(tmp_path)
    log.append_many([
        _prediction(bar_index=1, predicted_probability_up=0.55),
        _prediction(bar_index=2, predicted_probability_up=0.9),
        _prediction(symbol="ETHUSDT", bar_index=1, predicted_probability_up=0.2,
                    predicted_direction="DOWN"),
    ])
    latest = log.latest_predictions()
    assert latest[("BTCUSDT", "1m", 5)]["probability_up"] == 0.9
    assert latest[("BTCUSDT", "1m", 5)]["bar_index"] == 2
    assert latest[("ETHUSDT", "1m", 5)]["probability_up"] == 0.2


def _cycle_env(monkeypatch, tmp_path, *, enabled=True, gate=None, server_now_ms=900_000):
    ledger = Ledger(tmp_path / "paper.sqlite3")
    wallet = SpotPaperWallet(ledger, tmp_path / "backups")
    wallet.initialize(Decimal("10000"))
    predictions = PredictionLogStore(tmp_path)
    cycle_store = PaperCycleStore(tmp_path)
    if enabled:
        cycle_store.set_settings({
            "enabled": True, "buy_probability": 0.65,
            "sell_probability": 0.35, "order_percent": 5,
        })

    async def fake_prices(symbol, side):
        return Decimal("100"), Decimal("99.9"), Decimal("100")

    async def fake_gate(symbol, amount, key, proposed_risk_usdt=None):
        if gate is not None:
            raise gate

    async def fake_server_time(*, timeout_seconds=None):
        return (server_now_ms, time.monotonic())

    monkeypatch.setattr(main_module.service.client, "_get_server_time_ms", fake_server_time)
    monkeypatch.setattr(main_module, "_get_wallet", lambda: wallet)
    monkeypatch.setattr(main_module, "_get_prediction_log", lambda: predictions)
    monkeypatch.setattr(main_module, "_get_paper_cycle_store", lambda: cycle_store)
    monkeypatch.setattr(main_module, "_fresh_execution_prices", fake_prices)
    monkeypatch.setattr(main_module, "_enforce_risk_gate", fake_gate)
    monkeypatch.setattr(
        main_module, "_get_protective_store",
        lambda: SimpleNamespace(remove=lambda symbol: None, upsert=lambda order: None,
                                list_orders=lambda: ()))
    return wallet, predictions, cycle_store


def test_cycle_disabled_is_complete_noop(monkeypatch, tmp_path):
    wallet, predictions, _store = _cycle_env(monkeypatch, tmp_path, enabled=False)
    predictions.append_many([_prediction()])
    summary = asyncio.run(main_module._paper_cycle_once())
    assert summary["enabled"] is False and summary["decisions"] == 0
    assert summary["skipped"] == 0 and summary["skipped_stale"] == 0
    # FUNNEL-001 (0.3.0): навіть вимкнений цикл називає причину у воронці.
    assert summary["funnel"]["counts"] == {"CYCLE_DISABLED": 1}
    assert not wallet.snapshot().positions


def test_cycle_buys_once_per_bar_then_sells_on_flip(monkeypatch, tmp_path):
    wallet, predictions, cycle_store = _cycle_env(monkeypatch, tmp_path)
    predictions.append_many([_prediction()])  # p=0.9 UP, bar t600000

    summary = asyncio.run(main_module._paper_cycle_once())
    assert summary["enabled"] is True and summary["decisions"] == 1
    snapshot = wallet.snapshot()
    assert [p.symbol for p in snapshot.positions] == ["BTCUSDT"]
    assert snapshot.positions[0].quantity > 0
    _settings, state = cycle_store.get()
    assert state["buys"] == 1 and state["cycles"] == 1
    assert state["decisions"][0]["action"] == "BUY"

    # Same bar again next minute: position held + bar already decided —
    # no second trade either way.
    summary = asyncio.run(main_module._paper_cycle_once())
    assert summary["decisions"] == 0
    assert cycle_store.get()[1]["buys"] == 1

    # Newer bar flips the model: p=0.1 → sell the whole position.
    predictions.append_many([_prediction(
        bar_index=11, bar_open_time_ms=660_000,
        predicted_probability_up=0.1, predicted_direction="DOWN")])
    summary = asyncio.run(main_module._paper_cycle_once())
    assert summary["decisions"] == 1
    assert not wallet.snapshot().positions
    state = cycle_store.get()[1]
    assert state["sells"] == 1
    assert state["decisions"][-1]["action"] == "SELL"


def test_cycle_hold_band_and_risk_block_are_recorded_honestly(monkeypatch, tmp_path):
    wallet, predictions, cycle_store = _cycle_env(monkeypatch, tmp_path)
    predictions.append_many([_prediction(predicted_probability_up=0.5)])
    summary = asyncio.run(main_module._paper_cycle_once())
    assert summary["decisions"] == 0
    assert not wallet.snapshot().positions

    blocked_wallet, blocked_predictions, blocked_store = _cycle_env(
        monkeypatch, tmp_path / "blocked",
        gate=main_module.HTTPException(status_code=403, detail="Модуль ризиків блокує новий вхід: ліміт."))
    blocked_predictions.append_many([_prediction()])
    summary = asyncio.run(main_module._paper_cycle_once())
    assert summary["decisions"] == 1
    state = blocked_store.get()[1]
    assert state["blocked"] == 1 and state["buys"] == 0
    assert state["decisions"][0]["action"] == "BLOCKED"
    assert "ризиків" in state["decisions"][0]["detail"]
    assert not blocked_wallet.snapshot().positions

    # BLOCKED bars are not retried blindly next minute: deduped.
    summary = asyncio.run(main_module._paper_cycle_once())
    assert summary["decisions"] == 0 and summary["skipped"] == 1
    assert blocked_store.get()[1]["blocked"] == 1


def test_paper_cycle_api_settings_status_and_run_once(monkeypatch, tmp_path):
    monkeypatch.setenv("SESSION_TOKEN", "test-secret")
    cycle_store = PaperCycleStore(tmp_path / "cycleapi")
    predictions = PredictionLogStore(tmp_path / "predsapi")
    wallet, _preds, _store = _cycle_env(monkeypatch, tmp_path)
    monkeypatch.setattr(main_module, "_get_paper_cycle_store", lambda: cycle_store)
    monkeypatch.setattr(main_module, "_get_prediction_log", lambda: predictions)
    headers = {"x-session-token": "test-secret"}

    async def run():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            status = await client.get("/api/paper-cycle/status", headers=headers)
            saved = await client.post("/api/paper-cycle/settings", headers=headers, json={
                "enabled": True, "buy_probability": 0.7,
                "sell_probability": 0.3, "order_percent": 5})
            bad_range = await client.post("/api/paper-cycle/settings", headers=headers, json={
                "enabled": True, "buy_probability": 0.4,
                "sell_probability": 0.3, "order_percent": 5})
            bad_type = await client.post("/api/paper-cycle/settings", headers=headers, json={
                "enabled": True, "buy_probability": "high",
                "sell_probability": 0.3, "order_percent": 5})
            once = await client.post("/api/paper-cycle/run-once", headers=headers, json={})
            return status, saved, bad_range, bad_type, once

    status, saved, bad_range, bad_type, once = asyncio.run(run())
    assert status.status_code == 200, status.text
    assert status.json()["settings"]["enabled"] is False
    assert status.json()["mode"] == "PAPER_ONLY"
    assert saved.status_code == 200 and saved.json()["settings"]["buy_probability"] == 0.7
    assert bad_range.status_code == 422
    assert bad_type.status_code == 422
    assert once.status_code == 200, once.text
    assert once.json()["summary"]["enabled"] is True
    assert once.json()["summary"]["decisions"] == 0  # no predictions seeded
    assert not wallet.snapshot().positions


def test_cycle_skips_stale_signal_from_long_ago(monkeypatch, tmp_path):
    # Бар сигналу відкрився 100 хвилин тому (програма була закрита, історія
    # не росла): за ПОТОЧНОЮ ціною торгувати за ним не можна.
    wallet, predictions, _store = _cycle_env(
        monkeypatch, tmp_path, server_now_ms=600_000 + 100 * 60_000)
    predictions.append_many([_prediction()])  # p=0.9, bar_open_time_ms=600000
    summary = asyncio.run(main_module._paper_cycle_once())
    assert summary["decisions"] == 0
    assert summary["skipped_stale"] == 1
    assert not wallet.snapshot().positions


def test_latest_predictions_by_strategy_ignores_newer_other_models(tmp_path):
    # 0.2.47 (RA-01): новіший запис knn не повинен перебивати сигнал
    # закріпленої стратегії logistic; legacy-виклик без стратегії лишається.
    log = PredictionLogStore(tmp_path)
    log.append_many([
        _prediction(bar_index=1, predicted_probability_up=0.9, strategy="logistic"),
        _prediction(bar_index=2, predicted_probability_up=0.51, strategy="knn"),
    ])
    legacy = log.latest_predictions()
    assert legacy[("BTCUSDT", "1m", 5)]["probability_up"] == 0.51
    logistic = log.latest_predictions("logistic")
    assert logistic[("BTCUSDT", "1m", 5)]["probability_up"] == 0.9
    assert logistic[("BTCUSDT", "1m", 5)]["strategy"] == "logistic"
    assert log.latest_predictions("forest") == {}
    reopened = PredictionLogStore(tmp_path)
    assert reopened.latest_predictions("knn")[("BTCUSDT", "1m", 5)]["probability_up"] == 0.51


def test_store_old_settings_file_defaults_signal_strategy(tmp_path):
    # Старий paper_cycle.json без signal_strategy: logistic за замовчуванням,
    # увімкнення користувача зберігається; невідома стратегія — fail-closed.
    (tmp_path / "paper_cycle.json").write_text(
        '{"settings": {"enabled": true, "buy_probability": 0.7,'
        ' "sell_probability": 0.3, "order_percent": 5}}', encoding="utf-8")
    settings, _state = PaperCycleStore(tmp_path).get()
    assert settings["enabled"] is True
    assert settings["signal_strategy"] == "logistic"

    (tmp_path / "paper_cycle.json").write_text(
        '{"settings": {"enabled": true, "signal_strategy": "regression",'
        ' "buy_probability": 0.7, "sell_probability": 0.3, "order_percent": 5}}',
        encoding="utf-8")
    settings, _state = PaperCycleStore(tmp_path).get()
    assert settings["enabled"] is False


def test_cycle_trades_only_on_configured_strategy(monkeypatch, tmp_path):
    # RA-01-сценарій: knn щойно дав 0.95, logistic лишився на 0.5 —
    # цикл (сигнал logistic) не купує; наступний logistic 0.9 — купує.
    wallet, predictions, cycle_store = _cycle_env(monkeypatch, tmp_path)
    predictions.append_many([
        _prediction(predicted_probability_up=0.5),
        _prediction(strategy="knn", predicted_probability_up=0.95,
                    bar_index=11, bar_open_time_ms=660_000),
    ])
    summary = asyncio.run(main_module._paper_cycle_once())
    assert summary["decisions"] == 0
    assert not wallet.snapshot().positions
    assert cycle_store.get()[1]["buys"] == 0

    predictions.append_many([_prediction(
        predicted_probability_up=0.9, bar_index=12, bar_open_time_ms=720_000)])
    summary = asyncio.run(main_module._paper_cycle_once())
    assert summary["decisions"] == 1
    assert [p.symbol for p in wallet.snapshot().positions] == ["BTCUSDT"]
    decision = cycle_store.get()[1]["decisions"][-1]
    assert decision["action"] == "BUY"
    assert decision["strategy"] == "logistic"
    assert "logistic" in decision["detail"]


def test_cycle_fails_closed_without_server_time(monkeypatch, tmp_path):
    # RA-09 (0.2.50): серверний час недоступний -> гард свіжості не працює,
    # тож прохід пропущено повністю (0 угод), причина — у стані циклу.
    wallet, predictions, cycle_store = _cycle_env(monkeypatch, tmp_path)

    async def unreachable_server_time(*, timeout_seconds=None):
        raise RuntimeError("network down")

    monkeypatch.setattr(main_module.service.client, "_get_server_time_ms",
                        unreachable_server_time)
    predictions.append_many([_prediction()])  # p=0.9 — свіжий на вигляд сигнал
    summary = asyncio.run(main_module._paper_cycle_once())
    assert summary["decisions"] == 0
    assert "Серверний час" in summary["error"]
    assert not wallet.snapshot().positions
    _settings, state = cycle_store.get()
    assert state["buys"] == 0 and state["sells"] == 0
    assert "Серверний час" in (state.get("last_error") or "")


def test_funnel_hold_reasons_are_recorded_per_series(monkeypatch, tmp_path):
    # FUNNEL-001 (0.3.0): HOLD більше не мовчить — кожна серія проходу
    # отримує фактичний код причини у воронці стану циклу.
    _wallet, predictions, cycle_store = _cycle_env(monkeypatch, tmp_path)
    predictions.append_many([_prediction(predicted_probability_up=0.5)])
    summary = asyncio.run(main_module._paper_cycle_once())
    assert summary["decisions"] == 0
    funnel = cycle_store.get()[1]["funnel"]
    assert funnel["counts"] == {"HOLD_NEUTRAL_ZONE": 1}
    assert funnel["series"][0]["symbol"] == "BTCUSDT"
    assert funnel["series"][0]["reason_code"] == "HOLD_NEUTRAL_ZONE"

    # Сигнал продажу без позиції — своя причина, не "нічого не відбулося".
    _w2, predictions2, store2 = _cycle_env(monkeypatch, tmp_path / "sellzone")
    predictions2.append_many([_prediction(
        predicted_probability_up=0.1, predicted_direction="DOWN")])
    asyncio.run(main_module._paper_cycle_once())
    assert store2.get()[1]["funnel"]["counts"] == {"HOLD_NO_POSITION": 1}


def test_funnel_already_long_after_executed_buy(monkeypatch, tmp_path):
    # FUNNEL-001 (0.3.0): цикл купив, наступного проходу та сама сильна
    # імовірність — HOLD_ALREADY_LONG (цикл не докуповує в позицію).
    _wallet, predictions, cycle_store = _cycle_env(monkeypatch, tmp_path)
    predictions.append_many([_prediction()])  # p=0.9
    asyncio.run(main_module._paper_cycle_once())
    assert cycle_store.get()[1]["funnel"]["counts"] == {"EXECUTED_BUY": 1}
    asyncio.run(main_module._paper_cycle_once())
    assert cycle_store.get()[1]["funnel"]["counts"] == {"HOLD_ALREADY_LONG": 1}


def test_funnel_risk_blocked_and_stale_reasons(monkeypatch, tmp_path):
    # FUNNEL-001 (0.3.0): BLOCKED-рішення несе reason_code разом із деталлю
    # гейту; застарілий сигнал у воронці — STALE_SIGNAL, а не тиша.
    _wallet, predictions, cycle_store = _cycle_env(
        monkeypatch, tmp_path,
        gate=main_module.HTTPException(status_code=403, detail="Модуль ризиків блокує новий вхід [MAX_POSITIONS]: ліміт."))
    predictions.append_many([_prediction()])
    asyncio.run(main_module._paper_cycle_once())
    state = cycle_store.get()[1]
    assert state["decisions"][0]["reason_code"] == "RISK_BLOCKED"
    assert state["funnel"]["counts"] == {"RISK_BLOCKED": 1}

    _w2, predictions2, store2 = _cycle_env(
        monkeypatch, tmp_path / "stale", server_now_ms=600_000 + 100 * 60_000)
    predictions2.append_many([_prediction()])
    asyncio.run(main_module._paper_cycle_once())
    assert store2.get()[1]["funnel"]["counts"] == {"STALE_SIGNAL": 1}
