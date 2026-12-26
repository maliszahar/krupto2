"""Stage 06 step 1 API: risk gate blocks NEW entries, never exits.

Market service is faked with fresh tickers (same pattern as
test_wallet_trading_api); the risk store lives in the tmp data dir.
"""
import asyncio
from decimal import Decimal

import pytest
from httpx import ASGITransport, AsyncClient

from backend.app import main as main_module
from backend.app.history import HistoryStore
from backend.app.main import app

AUTH = {"x-session-token": "test-secret"}
FRESH = {
    "symbol": "BTCUSDT", "status": "TIME_UNVERIFIED", "local_receive_age_seconds": 0.0,
    "bid": "99900", "ask": "100000", "quote_volume_24h": "50000000",
}
THIN_BODY = {"risk_per_trade_pct": "0.005", "daily_loss_limit_pct": "0.02",
             "max_drawdown_pct": "0.10", "max_positions": 3,
             "min_quote_volume_24h": "1000000"}


@pytest.fixture()
def risk_client(tmp_path, monkeypatch):
    monkeypatch.setenv("SESSION_TOKEN", "test-secret")
    monkeypatch.setenv("CRYPTO_AI_SCALPER_DATA_DIR", str(tmp_path / "user-data"))
    monkeypatch.setattr(main_module, "_wallet", None)
    monkeypatch.setattr(main_module, "_risk_store", None)
    state = {"ticker": dict(FRESH)}

    async def fake_ticker(symbol):
        return {**state["ticker"], "symbol": symbol}

    monkeypatch.setattr(main_module.service, "ticker", fake_ticker)

    async def run(actions):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            results = []
            for method, route, kwargs in actions:
                results.append(await client.request(method, route, **kwargs))
            return results

    yield state, lambda actions: asyncio.run(run(actions))
    monkeypatch.setattr(main_module, "_wallet", None)
    monkeypatch.setattr(main_module, "_risk_store", None)


def _init(amount="10000"):
    return ("POST", "/api/wallet/initialize", {"headers": AUTH, "json": {"amount_usdt": amount}})


def _buy(symbol="BTCUSDT", amount="1000", key="buy-1"):
    return ("POST", "/api/wallet/trades/buy", {"headers": AUTH, "json": {
        "symbol": symbol, "amount_usdt": amount, "idempotency_key": key}})


def _sell(quantity="0.00999", key="sell-1", symbol="BTCUSDT"):
    return ("POST", "/api/wallet/trades/sell", {"headers": AUTH, "json": {
        "symbol": symbol, "quantity": quantity, "idempotency_key": key}})


def _emergency(action):
    return ("POST", "/api/risk/emergency", {"headers": AUTH, "json": {"action": action}})


def _settings(**overrides):
    body = {
        "risk_per_trade_pct": "0.005",
        "daily_loss_limit_pct": "0.02",
        "max_drawdown_pct": "0.10",
        "max_positions": 3,
    }
    body.update(overrides)
    return ("POST", "/api/risk/settings", {"headers": AUTH, "json": body})


def test_risk_status_defaults_before_and_after_init(risk_client):
    _state, call = risk_client
    before, _created, after = call([
        ("GET", "/api/risk/status", {"headers": AUTH}),
        _init(),
        ("GET", "/api/risk/status", {"headers": AUTH}),
    ])
    assert before.status_code == 200, before.text
    before_body = before.json()
    assert before_body["initialized"] is False
    assert before_body["equity_usdt"] is None
    assert before_body["config"]["risk_per_trade_pct"] == "0.005"
    assert before_body["config"]["daily_loss_limit_pct"] == "0.02"
    assert before_body["config"]["max_drawdown_pct"] == "0.10"
    assert before_body["config"]["max_positions"] == 3
    assert before_body["per_trade_risk_basis"] == "STOP_LOSS_DISTANCE_WHEN_SET"

    after_body = after.json()
    assert after_body["initialized"] is True
    assert Decimal(after_body["equity_usdt"]) == Decimal("10000")
    assert after_body["equity_basis"] == "CASH"
    assert Decimal(after_body["day_start_adjusted_equity_usdt"]) == Decimal("10000")
    assert Decimal(after_body["adjusted_high_water_mark_usdt"]) == Decimal("10000")
    assert after_body["new_entry_allowed_preview"] is True
    # RA-18 (0.2.51): превʼю чесно часткове.
    assert after_body["entry_preview_partial"] is True
    assert after_body["entry_preview_codes"] == []
    assert "LIQUIDITY_UNVERIFIED" in after_body["entry_preview_note"]
    assert "CORRELATION_UNVERIFIED" in after_body["entry_preview_note"]


def test_stop_entries_blocks_buy_but_sell_still_works(risk_client):
    _state, call = risk_client
    _created, bought, _stopped, blocked_buy, sold = call([
        _init(),
        _buy(),
        _emergency("STOP_ENTRIES"),
        _buy(key="buy-2"),
        _sell(),
    ])
    assert bought.status_code == 200, bought.text
    assert blocked_buy.status_code == 403, blocked_buy.text
    assert "Модуль ризиків блокує новий вхід" in blocked_buy.json()["detail"]
    assert "зупинено аварійним перемикачем" in blocked_buy.json()["detail"]
    # Захисний вихід не блокується жодним лімітом.
    assert sold.status_code == 200, sold.text


def test_observation_mode_blocks_buy_resume_reenables(risk_client):
    _state, call = risk_client
    _created, _obs, blocked, _resumed, bought = call([
        _init(),
        _emergency("OBSERVATION_ON"),
        _buy(key="buy-obs"),
        _emergency("OBSERVATION_OFF"),
        _buy(key="buy-after-obs"),
    ])
    assert blocked.status_code == 403, blocked.text
    assert "режим спостереження" in blocked.json()["detail"]
    assert bought.status_code == 200, bought.text


def test_idempotent_replay_is_not_a_new_entry(risk_client):
    _state, call = risk_client
    _created, bought, _stopped, replayed = call([
        _init(),
        _buy(key="buy-replay"),
        _emergency("STOP_ENTRIES"),
        _buy(key="buy-replay"),
    ])
    assert bought.status_code == 200, bought.text
    # Повтор із тим самим ключем не є новим входом: шлюз пропускає,
    # wallet повертає оригінальний результат без руху коштів.
    assert replayed.status_code == 200, replayed.text
    assert replayed.json()["replayed"] is True
    assert Decimal(replayed.json()["quantity"]) == Decimal(bought.json()["quantity"])


def test_daily_loss_limit_breach_blocks_new_buy(risk_client):
    state, call = risk_client
    call([_init(), _buy()])
    # Тимчасово вузький денний ліміт 0.5%, потім збитковий продаж.
    (settings_response,) = call([_settings(daily_loss_limit_pct="0.005")])
    assert settings_response.status_code == 200, settings_response.text
    state["ticker"] = {**state["ticker"], "bid": "90000", "ask": "90100"}
    _sold, blocked = call([_sell(), _buy(amount="100", key="buy-after-loss")])
    assert _sold.status_code == 200, _sold.text
    # Реалізований збиток ~100.8 USDT > 0.5% від 10000.
    assert blocked.status_code == 403, blocked.text
    assert "Денний ліміт збитку" in blocked.json()["detail"]


def test_max_positions_blocks_fourth_new_symbol(risk_client):
    _state, call = risk_client
    # 0.1.103: без історії 1m кореляційний гейт (ON за замовчуванням) чесно
    # блокував би 2-гу монету — цей тест міряє саме MAX_POSITIONS, тож гейт
    # кореляції тут свідомо вимкнено налаштуванням.
    actions = [_init(), _settings(correlation_threshold="0")]
    for index, symbol in enumerate(["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT"]):
        actions.append(_buy(symbol=symbol, amount="100", key=f"buy-{index}"))
    results = call(actions)
    assert [r.status_code for r in results[2:5]] == [200, 200, 200], [r.text for r in results]
    assert results[5].status_code == 403, results[5].text
    assert "максимум одночасних позицій" in results[5].json()["detail"]


def test_close_all_sells_every_position(risk_client):
    _state, call = risk_client
    # 0.1.103: кореляційний гейт вимкнено — тест про CLOSE_ALL, не про кореляцію.
    _created, _settings_done, _b1, _b2, closed = call([
        _init(),
        _settings(correlation_threshold="0"),
        _buy(key="buy-btc"),
        _buy(symbol="ETHUSDT", key="buy-eth"),
        _emergency("CLOSE_ALL"),
    ])
    assert closed.status_code == 200, closed.text
    body = closed.json()
    assert body["failed"] == []
    assert {item["symbol"] for item in body["closed"]} == {"BTCUSDT", "ETHUSDT"}
    (status,) = call([("GET", "/api/wallet/status", {"headers": AUTH})])
    assert status.json()["positions"] == []


def test_close_all_reports_stale_symbol_without_faking_success(risk_client):
    state, call = risk_client
    call([_init(), _buy()])
    state["ticker"] = {**state["ticker"], "status": "CACHED", "local_receive_age_seconds": 3.0}
    (closed,) = call([_emergency("CLOSE_ALL")])
    assert closed.status_code == 200, closed.text
    body = closed.json()
    assert body["closed"] == []
    assert len(body["failed"]) == 1
    assert body["failed"][0]["symbol"] == "BTCUSDT"
    (status,) = call([("GET", "/api/wallet/status", {"headers": AUTH})])
    assert status.json()["positions"], "позиція не повинна зникнути без виконання"


def test_settings_validation_and_unknown_emergency_action(risk_client):
    _state, call = risk_client
    call([_init()])
    zero_positions, huge_risk, zero_pct, unknown_action = call([
        _settings(max_positions=0),
        _settings(risk_per_trade_pct="0.5"),
        _settings(daily_loss_limit_pct="0"),
        _emergency("NUKE"),
    ])
    assert zero_positions.status_code == 422
    assert huge_risk.status_code == 422
    assert zero_pct.status_code == 422
    assert unknown_action.status_code == 422


def test_buy_blocked_when_open_position_cannot_be_freshly_valued(risk_client, monkeypatch):
    # AUD-05: позиція без свіжої ціни → капітал за собівартістю маскує збиток;
    # нові входи fail-closed (403 EQUITY_UNVERIFIED), продаж — ні.
    state, call = risk_client
    call([_init(), _buy(key="buy-btc")])

    async def per_symbol_ticker(symbol):
        base = dict(FRESH)
        if symbol == "BTCUSDT":
            base["status"] = "STALE"  # відкриту позицію свіжо не оцінити
        return {**base, "symbol": symbol}

    monkeypatch.setattr(main_module.service, "ticker", per_symbol_ticker)
    (blocked,) = call([_buy(symbol="ETHUSDT", key="buy-eth")])
    assert blocked.status_code == 403, blocked.text
    assert "EQUITY_UNVERIFIED" in blocked.json()["detail"]

    # Продаж ніколи не блокується гейтом: повертаємо свіжий BTC — продаж проходить.
    monkeypatch.setattr(main_module.service, "ticker", lambda symbol: _fresh(symbol))
    (sold,) = call([_sell()])
    assert sold.status_code == 200, sold.text


async def _fresh(symbol):
    return {**FRESH, "symbol": symbol}


def test_parallel_buys_cannot_both_pass_max_positions(risk_client):
    # AUD-21: max_positions=1; два паралельні POST на різні монети — рівно один проходить.
    _state, call = risk_client
    call([_init(), _settings(max_positions="1")])

    async def run_parallel():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            return await asyncio.gather(
                client.post("/api/wallet/trades/buy", headers=AUTH, json={
                    "symbol": "ETHUSDT", "amount_usdt": "100", "idempotency_key": "par-eth"}),
                client.post("/api/wallet/trades/buy", headers=AUTH, json={
                    "symbol": "SOLUSDT", "amount_usdt": "100", "idempotency_key": "par-sol"}),
            )

    results = asyncio.run(run_parallel())
    assert sorted(r.status_code for r in results) == [200, 403]


def _liq_settings(min_volume="1000000"):
    return ("POST", "/api/risk/settings", {"headers": AUTH, "json": {
        "risk_per_trade_pct": "0.005", "daily_loss_limit_pct": "0.02",
        "max_drawdown_pct": "0.10", "max_positions": 3,
        "min_quote_volume_24h": min_volume}})


def test_thin_pair_is_blocked_by_liquidity_gate(risk_client):
    # RISK-004 (0.1.97): 24h обсяг 50 тис. при мінімумі 1 млн → 403
    # LIQUIDITY_GATE; продажі (після ручного дозволу) не блокуються гейтом.
    state, run = risk_client
    state["ticker"]["quote_volume_24h"] = "50000"
    (init, settings, blocked) = run([_init("10000"), _liq_settings(), _buy()])
    assert init.status_code == 200
    assert settings.status_code == 200
    assert settings.json()["config"]["min_quote_volume_24h"] == "1000000"
    assert blocked.status_code == 403
    assert "LIQUIDITY_GATE" in blocked.json()["detail"]


def test_unverified_liquidity_fails_closed_for_new_entries(risk_client):
    # Обсяг не знайдено/не свіжий — FAIL-CLOSED для нового входу з окремим
    # кодом LIQUIDITY_UNVERIFIED (не тихий дозвіл).
    state, run = risk_client
    del state["ticker"]["quote_volume_24h"]
    (init, blocked) = run([_init("10000"), _buy(key="liq-unknown")])
    assert init.status_code == 200
    assert blocked.status_code == 403
    assert "LIQUIDITY_UNVERIFIED" in blocked.json()["detail"]


def test_liquidity_gate_can_be_disabled_by_setting_zero(risk_client):
    # Свідоме 0 у налаштуваннях: гейт вимкнено — купівля тонкої пари проходить
    # і ticker навіть не потрібен для обсягу.
    state, run = risk_client
    state["ticker"]["quote_volume_24h"] = "10"
    (init, settings, bought) = run([_init("10000"), _liq_settings("0"), _buy(key="liq-off")])
    assert init.status_code == 200
    assert settings.status_code == 200
    assert bought.status_code == 200


def _seed_history(tmp_path, monkeypatch, eth_mode="same"):
    """120 спільних хвилинних свічок BTC/ETH у tmp-сховищі історії.

    eth_mode: "same" — ETH = 2×BTC (доходності тотожні, corr=+1);
    "inverse" — ETH рухається проти BTC (corr≈−1);
    "independent" — детермінований LCG-шум (corr≈0).
    """
    store = HistoryStore(tmp_path / "user-data")
    monkeypatch.setattr(main_module, "_history_store", store)
    base_ms = 1704067200000  # 2024-01-01T00:00:00Z, кратне 60000
    btc_candles, eth_candles = [], []
    seed = 42
    for index in range(120):
        moment = base_ms + index * 60000
        btc_close = 100 + (index % 7)
        if eth_mode == "same":
            eth_close = btc_close * 2
        elif eth_mode == "inverse":
            eth_close = 200 - (index % 7)
        else:
            seed = (seed * 1103515245 + 12345) % (2 ** 31)
            eth_close = 50 + (seed % 1000) / 100
        btc_candles.append({
            "open_time_ms": moment, "close_time_ms": moment + 59999,
            "open": str(btc_close), "high": str(btc_close + 1),
            "low": str(btc_close - 1), "close": str(btc_close), "volume": "10",
        })
        eth_candles.append({
            "open_time_ms": moment, "close_time_ms": moment + 59999,
            "open": str(eth_close), "high": str(eth_close + 1),
            "low": str(eth_close - 1), "close": str(eth_close), "volume": "10",
        })
    store.append_candles("BTCUSDT", "1m", btc_candles)
    store.append_candles("ETHUSDT", "1m", eth_candles)
    return store


def test_correlated_second_coin_is_blocked_by_gate(risk_client, tmp_path, monkeypatch):
    # RISK-004 (0.1.103): ETH із доходностями як у BTC (corr=+1) при відкритій
    # BTC-позиції не проходить у нову позицію.
    _seed_history(tmp_path, monkeypatch, eth_mode="same")
    _state, call = risk_client
    _init_done, bought_btc, blocked_eth = call([
        _init("10000"),
        _buy(key="corr-btc"),
        _buy(symbol="ETHUSDT", key="corr-eth"),
    ])
    assert bought_btc.status_code == 200, bought_btc.text
    assert blocked_eth.status_code == 403, blocked_eth.text
    assert "CORRELATION_GATE" in blocked_eth.json()["detail"]
    assert "BTCUSDT" in blocked_eth.json()["detail"]


def test_inversely_correlated_second_coin_is_also_blocked(risk_client, tmp_path, monkeypatch):
    # Сильна від'ємна кореляція — той самий спільний ризик (abs).
    _seed_history(tmp_path, monkeypatch, eth_mode="inverse")
    _state, call = risk_client
    _init_done, bought_btc, blocked_eth = call([
        _init("10000"),
        _buy(key="corr-btc"),
        _buy(symbol="ETHUSDT", key="corr-eth-inv"),
    ])
    assert bought_btc.status_code == 200, bought_btc.text
    assert blocked_eth.status_code == 403, blocked_eth.text
    assert "CORRELATION_GATE" in blocked_eth.json()["detail"]


def test_uncorrelated_second_coin_passes_gate(risk_client, tmp_path, monkeypatch):
    _seed_history(tmp_path, monkeypatch, eth_mode="independent")
    _state, call = risk_client
    _init_done, bought_btc, bought_eth = call([
        _init("10000"),
        _buy(key="corr-btc"),
        _buy(symbol="ETHUSDT", key="corr-eth-free"),
    ])
    assert bought_btc.status_code == 200, bought_btc.text
    assert bought_eth.status_code == 200, bought_eth.text


def test_correlation_unverified_fails_closed(risk_client, tmp_path, monkeypatch):
    # Позиція відкрита, історії для пари немає → FAIL-CLOSED
    # CORRELATION_UNVERIFIED (не тихий дозвіл), як ліквідність.
    monkeypatch.setattr(
        main_module, "_history_store", HistoryStore(tmp_path / "user-data"))
    _state, call = risk_client
    _init_done, bought_btc, blocked_eth = call([
        _init("10000"),
        _buy(key="corr-btc"),
        _buy(symbol="ETHUSDT", key="corr-eth-unverified"),
    ])
    assert bought_btc.status_code == 200, bought_btc.text
    assert blocked_eth.status_code == 403, blocked_eth.text
    assert "CORRELATION_UNVERIFIED" in blocked_eth.json()["detail"]


def test_correlation_settings_roundtrip_keep_when_omitted_and_validate(risk_client):
    _state, call = risk_client
    (saved,) = call([_settings(correlation_threshold="0.70", max_correlated_positions=2)])
    assert saved.status_code == 200, saved.text
    assert saved.json()["config"]["correlation_threshold"] == "0.70"
    assert saved.json()["config"]["max_correlated_positions"] == 2

    # Старе тіло без нових полів лишає збережені значення кореляції.
    (kept,) = call([_settings()])
    assert kept.status_code == 200, kept.text
    assert kept.json()["config"]["correlation_threshold"] == "0.70"
    assert kept.json()["config"]["max_correlated_positions"] == 2

    (bad_threshold,) = call([_settings(correlation_threshold="0.49")])
    assert bad_threshold.status_code == 422, bad_threshold.text
    (bad_limit,) = call([_settings(max_correlated_positions=21)])
    assert bad_limit.status_code == 422, bad_limit.text


def test_entry_preview_fails_closed_on_cost_basis_equity(risk_client):
    # RA-18 (0.2.51): капітал за собівартістю (немає свіжих цін) — превʼю
    # входу False з кодом EQUITY_UNVERIFIED, як і реальний гейт.
    state, call = risk_client
    _created, bought = call([_init(), _buy()])
    assert bought.status_code == 200, bought.text
    state["ticker"] = {**state["ticker"], "status": "CACHED",
                       "local_receive_age_seconds": 3.0}
    (status,) = call([("GET", "/api/risk/status", {"headers": AUTH})])
    assert status.status_code == 200, status.text
    body = status.json()
    assert body["equity_basis"] == "COST"
    assert body["new_entry_allowed_preview"] is False
    assert "EQUITY_UNVERIFIED" in body["entry_preview_codes"]
    assert any("EQUITY_UNVERIFIED" in reason for reason in body["entry_preview_reasons"])
