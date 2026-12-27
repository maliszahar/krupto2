"""BACKTEST-001 (0.9.0): спільне Decimal-ядро симуляції simulation-v1.

Перевіряємо причинний цикл (сигнал на закритті -> угода за наступним
відкриттям), бар'єри та головне — що in-memory backtest venue і venue
поверх живого paper-гаманця дають той самий результат на тих самих
барах: одна економіка, квантування комісії/кількості спільне.
"""
from decimal import Decimal

import pytest

from backend.app.fee_engine import FeePolicy
from backend.app.ledger import Ledger
from backend.app.simulation import (Bar, InMemoryVenue, PaperWalletVenue,
                                    SimulationError, run_simulation)
from backend.app.wallet import SpotPaperWallet

D = Decimal
POLICY = FeePolicy(D("0.001"), D("0.001"), D("0"), "conditional test fixture", "2026-12-23")
RATE = D("0.001")


def _bars(opens, closes, highs=None, lows=None):
    return [Bar(i, D(str(opens[i])),
                D(str(highs[i])) if highs else D(str(closes[i])),
                D(str(lows[i])) if lows else D(str(closes[i])),
                D(str(closes[i])))
            for i in range(len(closes))]


def _memory_report(bars, signals, **kw):
    venue = InMemoryVenue(D("10000"), POLICY)
    return run_simulation(venue, bars, signals, fee_rate=RATE,
                          initial_cash=D("10000"), **kw)


def test_signal_executes_at_next_bar_open_not_signal_bar():
    bars = _bars([100, 100, 100, 100], [100, 110, 110, 120])
    report = _memory_report(bars, {0: True})
    # Купівля за opens[1]=100 (не closes[0]): qty q8 = 99.90009990, ноціональ
    # 9990.00999000, комісія входу 9.99000999; ліквідація за closes[-1]=120:
    # брутто 11988.01198800, комісія 11.98801198 -> фінал 11976.02.
    assert report["trades"] == 1
    assert report["wins"] == 1
    assert report["final_equity"] == 11976.02
    assert report["fees_paid"] == 21.98
    assert report["liquidated_at_end"] is True
    assert report["simulation_kernel"] == "simulation-v1"


def test_callable_signals_match_dict_signals():
    bars = _bars([100, 100, 100, 100], [100, 110, 110, 120])
    by_dict = _memory_report(bars, {0: True})
    by_callable = _memory_report(bars, lambda i, bar: True if i == 0 else None)
    assert by_callable["final_equity"] == by_dict["final_equity"]
    assert by_callable["trades"] == by_dict["trades"]


def test_ambiguous_barrier_bar_resolves_at_stop(tmp_path):
    # Вхід за opens[1]=100; SL 5% -> 95, TP 5% -> 105. Бар 2 торкає обидва:
    # неоднозначно -> продаж за стопом 95 (open 100 вищий за стоп).
    bars = _bars([100, 100, 100, 100], [100, 100, 100, 100],
                 highs=[100, 100, 106, 100], lows=[100, 100, 94, 100])
    report = _memory_report(bars, {0: True},
                            stop_loss_pct=D("5"), take_profit_pct=D("5"))
    assert report["ambiguous_exits"] == 1
    assert report["barrier_exits"] == 1
    assert report["trades"] == 1
    assert report["liquidated_at_end"] is False  # позицію закрито бар'єром, не ліквідацією


def test_start_index_skips_earlier_bars():
    bars = _bars([100, 100, 100, 100], [100, 110, 110, 120])
    report = _memory_report(bars, {0: True, 2: True}, start_index=2)
    # Сигнал бара 0 поза вікном ігнорується; сигнал бара 2 -> виконання за
    # opens[3]=100 і ліквідація за closes[-1]=120 — та сама економіка.
    assert report["trades"] == 1
    assert report["final_equity"] == 11976.02


def test_empty_bars_and_bad_start_index_rejected():
    venue = InMemoryVenue(D("10000"), POLICY)
    with pytest.raises(SimulationError):
        run_simulation(venue, [], {}, fee_rate=RATE, initial_cash=D("10000"))
    bars = _bars([100], [100])
    with pytest.raises(SimulationError):
        run_simulation(venue, bars, {}, start_index=1, fee_rate=RATE,
                       initial_cash=D("10000"))


def test_paper_wallet_venue_matches_in_memory_venue(tmp_path):
    bars = _bars([100, 100, 100, 102, 104], [100, 110, 110, 103, 120])
    signals = {0: True, 2: False, 3: True}

    memory = _memory_report(bars, signals)

    ledger = Ledger(tmp_path / "sim.sqlite3")
    wallet = SpotPaperWallet(ledger, tmp_path / "backups")
    wallet.initialize(D("10000"))
    venue = PaperWalletVenue(wallet, "BTCUSDT", POLICY, run_id="test-run")
    paper = run_simulation(venue, bars, signals, fee_rate=RATE,
                           initial_cash=D("10000"))

    for key in ("final_equity", "fees_paid", "trades", "wins", "losses",
                "total_return_pct", "max_drawdown_pct", "exposure_pct"):
        assert paper[key] == memory[key], key
    # Кожне виконання ядра — справжній запис журналу гаманця.
    keys = [entry.idempotency_key for entry in ledger.entries()
            if entry.idempotency_key.startswith("paper-trade:sim-")]
    assert keys == ["paper-trade:sim-test-run-buy-1", "paper-trade:sim-test-run-sell-2",
                    "paper-trade:sim-test-run-buy-3", "paper-trade:sim-test-run-sell-4"]
    assert wallet.snapshot().cash == D(str(memory["final_equity"])).quantize(D("0.01")) \
        or abs(wallet.snapshot().cash - D(str(memory["final_equity"]))) <= D("0.01")
