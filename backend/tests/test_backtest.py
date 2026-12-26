"""BACKTEST-001 core: causal rule simulation with fees over past bars."""
from datetime import datetime, timedelta, timezone

import pytest

from backend.app.backtest import BacktestError, backtest_columns

STEP_MS = 60_000
BASE = 1_700_000_100_000


def _columns(closes):
    n = len(closes)
    opens = [closes[max(0, i - 1)] for i in range(n)]
    start = datetime.fromtimestamp(BASE / 1000, tz=timezone.utc)
    return {
        "open_time_ms": [BASE + i * STEP_MS for i in range(n)],
        "close_time_ms": [BASE + (i + 1) * STEP_MS - 1 for i in range(n)],
        "open": opens,
        "high": [c * 1.001 for c in closes],
        "low": [c * 0.999 for c in closes],
        "close": list(closes),
        "volume": [10.0 + (i % 5) for i in range(n)],
        "received_at": [start + timedelta(minutes=i + 1) for i in range(n)],
    }


def test_momentum_on_uptrend_buys_holds_and_pays_fees():
    closes = [100.0 + i for i in range(200)]
    report = backtest_columns(_columns(closes), step_ms=STEP_MS)
    assert report["mode"] == "backtest"
    assert report["strategy"] == "momentum"
    assert report["trades"] == 1
    assert report["wins"] == 1
    assert report["fees_paid"] > 0
    assert report["final_equity"] > report["initial_cash"]
    assert report["liquidated_at_end"] is True
    # правило «сигнал на закритті → угода за відкриттям» не обіцяє ціну закриття
    assert report["total_return_pct"] < report["buy_hold_return_pct"] + 5


def test_momentum_on_downtrend_never_buys():
    closes = [300.0 - i for i in range(200)]
    report = backtest_columns(_columns(closes), step_ms=STEP_MS)
    assert report["trades"] == 0
    assert report["final_equity"] == report["initial_cash"]
    assert report["total_return_pct"] == 0.0
    assert report["fees_paid"] == 0.0


def test_mean_reversion_mirrors_momentum_signal():
    up = backtest_columns(_columns([100.0 + i for i in range(200)]),
                          strategy="mean_reversion", step_ms=STEP_MS)
    assert up["trades"] == 0
    down = backtest_columns(_columns([300.0 - i for i in range(200)]),
                            strategy="mean_reversion", step_ms=STEP_MS)
    assert down["trades"] == 1


def test_fees_reduce_final_equity():
    closes = [100.0 + i for i in range(200)]
    free = backtest_columns(_columns(closes), fee_rate=0.0, step_ms=STEP_MS)
    charged = backtest_columns(_columns(closes), fee_rate=0.001, step_ms=STEP_MS)
    assert charged["fees_paid"] > 0
    assert charged["final_equity"] < free["final_equity"]


def test_unknown_strategy_and_short_series_are_honest_errors():
    with pytest.raises(BacktestError):
        backtest_columns(_columns([100.0 + i for i in range(200)]),
                         strategy="crystal_ball", step_ms=STEP_MS)
    with pytest.raises(BacktestError):
        backtest_columns(_columns([100.0 + i for i in range(50)]), step_ms=STEP_MS)


def test_model_backtest_on_uptrend_constant_model_always_long():
    from backend.app.backtest import backtest_model_columns
    closes = [100.0 + i for i in range(300)]
    report = backtest_model_columns(_columns(closes), step_ms=STEP_MS)
    assert report["strategy"] == "logistic_walkforward"
    assert report["retrains"] >= 1
    assert report["test_bars"] > 0
    # суцільний висхідний ряд: train лише UP → модель завжди «вгору»
    assert report["trades"] == 1
    assert report["wins"] == 1
    assert report["final_equity"] > report["initial_cash"]
    assert report["fees_paid"] > 0


def test_model_backtest_on_pure_noise_completes_honestly():
    import math as _math
    closes = [100.0 + 5.0 * _math.sin(i / 7.0) + (i % 3) for i in range(300)]
    from backend.app.backtest import backtest_model_columns
    report = backtest_model_columns(_columns(closes), step_ms=STEP_MS)
    assert report["mode"] == "backtest"
    assert report["final_equity"] > 0
    assert report["trades"] >= 0


def test_rsi_rule_flat_on_overbought_uptrend_and_long_on_oversold_downtrend():
    # 0.1.104: RSI>70 — flat навіть на зростанні; RSI<30 — long навіть на падінні.
    up = backtest_columns(_columns([100.0 + i for i in range(200)]),
                          strategy="rsi_rule", step_ms=STEP_MS)
    assert up["strategy"] == "rsi_rule"
    assert up["trades"] == 0
    assert up["exposure_pct"] == 0.0

    down = backtest_columns(_columns([300.0 - i for i in range(200)]),
                            strategy="rsi_rule", step_ms=STEP_MS)
    assert down["trades"] == 1  # купив на перепроданому ряді і тримав до кінця
    assert down["final_equity"] < down["initial_cash"]
    assert down["exposure_pct"] > 50.0


def test_exposure_pct_reflects_time_in_market():
    long_report = backtest_columns(_columns([100.0 + i for i in range(200)]),
                                   step_ms=STEP_MS)
    assert 80.0 < long_report["exposure_pct"] <= 100.0
    flat_report = backtest_columns(_columns([300.0 - i for i in range(200)]),
                                   step_ms=STEP_MS)
    assert flat_report["exposure_pct"] == 0.0


def test_forest_model_backtest_on_uptrend_constant_forest_always_long():
    from backend.app.backtest import backtest_model_columns
    closes = [100.0 + i for i in range(300)]
    report = backtest_model_columns(_columns(closes), step_ms=STEP_MS,
                                    model_kind="forest")
    assert report["strategy"] == "forest_walkforward"
    assert report["model"] == "forest"
    assert report["retrains"] >= 1
    assert report["test_bars"] > 0
    # суцільний висхідний ряд: train лише UP → forest завжди «вгору»
    assert report["trades"] == 1
    assert report["wins"] == 1
    assert report["exposure_pct"] > 50.0


def test_unknown_model_kind_is_honest_error():
    from backend.app.backtest import backtest_model_columns
    with pytest.raises(BacktestError):
        backtest_model_columns(_columns([100.0 + i for i in range(300)]),
                               step_ms=STEP_MS, model_kind="neural")


def test_backtest_rerun_on_same_columns_is_identical():
    # BACKTEST-002 (0.1.107): детермінізм — ті самі колонки, ті самі цифри.
    closes = [100.0 + (i % 17) + i * 0.3 for i in range(300)]
    columns = _columns(closes)
    first = backtest_columns(columns, strategy="rsi_rule", step_ms=STEP_MS)
    second = backtest_columns(columns, strategy="rsi_rule", step_ms=STEP_MS)
    assert first == second

    from backend.app.backtest import backtest_model_columns
    model_first = backtest_model_columns(columns, step_ms=STEP_MS, model_kind="forest")
    model_second = backtest_model_columns(columns, step_ms=STEP_MS, model_kind="forest")
    assert model_first == model_second


def test_backtest_result_changes_when_data_changes():
    # BACKTEST-002: інші дані — інші цифри (відбиток sha у API-шарі це покаже).
    base = backtest_columns(_columns([100.0 + i for i in range(200)]), step_ms=STEP_MS)
    changed_closes = [100.0 + i for i in range(200)]
    changed_closes[-1] += 50.0
    changed = backtest_columns(_columns(changed_closes), step_ms=STEP_MS)
    assert changed["final_equity"] != base["final_equity"]
