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


def _flat_sim(*, highs, lows, opens=None, sl=None, tp=None):
    from backend.app.backtest import _simulate
    n = len(highs)
    return _simulate(opens or [100.0] * n, [100.0] * n, {0: True},
                     start_index=0, fee_rate=0.001, initial_cash=10_000.0,
                     highs=highs, lows=lows, stop_loss_pct=sl, take_profit_pct=tp)


def test_barrier_take_profit_exits_at_target():
    # BACKTEST-003: тік до +2% усередині бару 5 — вихід за тейком, угода в плюс.
    highs = [100.0] * 10
    highs[5] = 103.0
    result = _flat_sim(highs=highs, lows=[99.0] * 10, sl=2.0, tp=2.0)
    assert result["barrier_exits"] == 1
    assert result["ambiguous_exits"] == 0
    assert result["trades"] == 1
    assert result["wins"] == 1
    assert result["final_equity"] > 10_000.0


def test_barrier_ambiguous_bar_resolves_at_stop_conservatively():
    # Обидві межі в одній свічці: порядок невідомий → стоп, і це полічено.
    highs = [100.0] * 10
    lows = [99.0] * 10
    highs[5] = 103.0
    lows[5] = 97.0
    result = _flat_sim(highs=highs, lows=lows, sl=2.0, tp=2.0)
    assert result["barrier_exits"] == 1
    assert result["ambiguous_exits"] == 1
    assert result["losses"] == 1
    assert result["final_equity"] < 10_000.0


def test_barrier_gap_through_stop_fills_at_open_worse_than_stop():
    # Падіння відкриттям нижче стопа: виконання за відкриттям, не за стопом.
    opens = [100.0] * 10
    opens[5] = 90.0
    lows = [99.0] * 10
    lows[5] = 89.0
    gapped = _flat_sim(highs=[100.0] * 10, lows=lows, opens=opens, sl=2.0)
    touched_lows = [99.0] * 10
    touched_lows[5] = 97.0  # той самий стоп, але без гепу
    touched = _flat_sim(highs=[100.0] * 10, lows=touched_lows, sl=2.0)
    assert gapped["barrier_exits"] == 1
    assert gapped["final_equity"] < touched["final_equity"]


def test_no_barriers_means_no_barrier_exits_and_same_result():
    highs = [100.0] * 10
    highs[5] = 103.0
    plain = _flat_sim(highs=highs, lows=[90.0] * 10)
    assert plain["barrier_exits"] == 0
    assert plain["ambiguous_exits"] == 0
    # Без бар'єрів позиція тримається до примусової ліквідації в кінці ряду.
    assert plain["trades"] == 1
    assert plain["liquidated_at_end"] is True


def test_barriers_via_rule_report_and_validation():
    closes = [100.0 + i for i in range(200)]
    report = backtest_columns(_columns(closes), step_ms=STEP_MS,
                              stop_loss_pct=0.5, take_profit_pct=0.5)
    assert report["stop_loss_pct"] == 0.5
    assert report["take_profit_pct"] == 0.5
    assert report["barrier_exits"] >= 1  # тісні бар'єри спрацьовують на тренді
    plain = backtest_columns(_columns(closes), step_ms=STEP_MS)
    assert plain["stop_loss_pct"] is None
    assert plain["barrier_exits"] == 0
    assert plain["ambiguous_exits"] == 0

    with pytest.raises(BacktestError):
        backtest_columns(_columns(closes), step_ms=STEP_MS, stop_loss_pct=0)
    with pytest.raises(BacktestError):
        backtest_columns(_columns(closes), step_ms=STEP_MS, take_profit_pct=60)
    with pytest.raises(BacktestError):
        backtest_columns(_columns(closes), step_ms=STEP_MS, stop_loss_pct="2")


def test_backtest_result_changes_when_data_changes():
    # BACKTEST-002: інші дані — інші цифри (відбиток sha у API-шарі це покаже).
    base = backtest_columns(_columns([100.0 + i for i in range(200)]), step_ms=STEP_MS)
    changed_closes = [100.0 + i for i in range(200)]
    changed_closes[-1] += 50.0
    changed = backtest_columns(_columns(changed_closes), step_ms=STEP_MS)
    assert changed["final_equity"] != base["final_equity"]


def test_decimal_kernel_matches_decimal_expectation_within_a_cent():
    # BACKTEST-001 (0.9.0): симуляція переїхала на Decimal-ядро simulation-v1;
    # float64 лишається лише джерелом вхідних цін Parquet. Звіт чесно маркує
    # арифметику як decimal і несе примітку про конверсію входу.
    from decimal import Decimal

    from backend.app.backtest import _simulate

    opens = [100.0 + i for i in range(200)]
    closes = [101.0 + i for i in range(200)]
    want_long = {i: True for i in range(200)}
    result = _simulate(opens, closes, want_long, start_index=0,
                       fee_rate=0.001, initial_cash=10_000.0)
    # Decimal-еталон тієї самої угоди: сигнал i=0 → купівля за opens[1],
    # ліквідація за closes[-1], комісія 0.1% з кожного боку.
    fee = Decimal("0.001")
    gross = Decimal("10000") / (Decimal(1) + fee)
    qty = gross / Decimal("101")
    expected = qty * Decimal("300") * (Decimal(1) - fee)
    assert abs(Decimal(str(result["final_equity"])) - expected) <= Decimal("0.01")

    report = backtest_columns(_columns([100.0 + i for i in range(200)]), step_ms=STEP_MS)
    assert report["arithmetic"] == "decimal"
    assert "Decimal" in report["precision_note"]
    assert "float64" in report["precision_note"]  # лише як джерело вхідних цін
