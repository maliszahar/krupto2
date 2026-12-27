"""BACKTEST-001 (0.9.0): спільне event-driven ядро симуляції paper/backtest.

Один причинний цикл для історичних свічок і (через venue-адаптер) для
paper-гаманця: сигнал за закриттям свічки `i` виконується за відкриттям
свічки `i+1`, ніколи за цінами сигнальної свічки. Комісії рахуються
`fee_engine` і квантуються до 8 знаків активу тим самим хелпером, що й
живий гаманець (`wallet._quantized_fee_amounts`), тож backtest і paper
Wallet бачать однакову економіку угоди — включно з квантуванням кількості.

Ядро (`run_simulation`) володіє лише циклом, бар'єрами SL/TP та звітом;
виконання делегує `Venue`:
* `InMemoryVenue` — Decimal-портфель у пам'яті (бектест, детермінований);
* `PaperWalletVenue` — той самий цикл поверх живого `SpotPaperWallet`
  (кожне виконання — справжній журналний запис гаманця зі своїм
  ідемпотентним ключем). Живий paper-цикл лишається price-event шляхом
  поверх того самого гаманця; барний режим через це ядро — суміжна
  можливість без зміни його поведінки.

Всередині — суцільна Decimal-арифметика. Вхідні float64-ціни Parquet
конвертуються через найкоротший рядковий repr (`Decimal(str(x))`), тож
похибка входу лишається float64-джерела (~1e-16 відносно), а обчислення
відтворювані та звірювані з wallet-Decimal еталонами.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_DOWN, localcontext
from typing import Callable, Protocol

from .fee_engine import FeePolicy, Fill, Liquidity, calculate_fill_fee
from .wallet import SpotPaperWallet, _quantized_fee_amounts

SIMULATION_KERNEL_VERSION = "simulation-v1"
_QUANTUM_8DP = Decimal("0.00000001")


class SimulationError(ValueError):
    """Порожній ряд або некоректні параметри симуляції."""


@dataclass(frozen=True, slots=True)
class Bar:
    index: int
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal


@dataclass(frozen=True, slots=True)
class FillResult:
    quantity: Decimal
    price: Decimal
    gross_notional_usdt: Decimal
    fee_usdt: Decimal  # квантований USDT-еквівалент фактично списаної комісії


ZERO_FILL = FillResult(Decimal("0"), Decimal("0"), Decimal("0"), Decimal("0"))


class Venue(Protocol):
    """Виконання для ядра: all-in купівля за готівку та повний продаж."""

    def cash(self) -> Decimal: ...
    def quantity(self) -> Decimal: ...
    def equity(self, close: Decimal) -> Decimal:
        return self.cash() + self.quantity() * close
    def buy_all_in(self, price: Decimal) -> FillResult: ...
    def sell_all(self, price: Decimal) -> FillResult: ...


class InMemoryVenue:
    """Детермінований Decimal-портфель: дзеркальна економіка гаманця.

    Купівля повторює `wallet.buy_market` крок у крок: цільовий ноціональ
    `cash/(1+rate)`, кількість квантується вниз до 8dp, комісія — через
    `fee_engine` із тим самим квантуванням; залишок готівки < комісії
    лишається на рахунку, як у журналі гаманця.
    """

    def __init__(self, initial_cash: Decimal, fee_policy: FeePolicy) -> None:
        if initial_cash <= 0:
            raise SimulationError("Початкова готівка симуляції має бути додатною.")
        self._cash = initial_cash
        self._quantity = Decimal("0")
        self._fee_policy = fee_policy

    def cash(self) -> Decimal:
        return self._cash

    def quantity(self) -> Decimal:
        return self._quantity

    def equity(self, close: Decimal) -> Decimal:
        return self._cash + self._quantity * close

    def buy_all_in(self, price: Decimal) -> FillResult:
        if price <= 0 or self._cash <= 0:
            return ZERO_FILL
        rate = self._fee_policy.rate_for(Liquidity.TAKER)
        with localcontext() as context:
            context.prec = 50
            target_notional = self._cash / (Decimal("1") + rate)
            quantity = (target_notional / price).quantize(_QUANTUM_8DP, rounding=ROUND_DOWN)
        if quantity <= 0:
            return ZERO_FILL
        notional = quantity * price
        fee = calculate_fill_fee(Fill(quantity, price, Liquidity.TAKER), self._fee_policy)
        fee_equiv_q, _, _ = _quantized_fee_amounts(fee, price, None)
        self._cash -= notional + fee_equiv_q
        self._quantity = quantity
        return FillResult(quantity, price, notional, fee_equiv_q)

    def sell_all(self, price: Decimal) -> FillResult:
        if price <= 0 or self._quantity <= 0:
            return ZERO_FILL
        quantity = self._quantity
        gross = quantity * price
        fee = calculate_fill_fee(Fill(quantity, price, Liquidity.TAKER), self._fee_policy)
        fee_equiv_q, _, _ = _quantized_fee_amounts(fee, price, None)
        self._cash += gross - fee_equiv_q
        self._quantity = Decimal("0")
        return FillResult(quantity, price, gross, fee_equiv_q)


class PaperWalletVenue:
    """Той самий цикл поверх живого paper-гаманця (журнальні угоди).

    Кожне виконання ядра — справжній запис журналу з ключем
    `sim-<run_id>-buy-<n>` / `-sell-<n>`; повторний прогін із тим самим
    run_id чесно replay-сумісний на рівні гаманця. `equity()` робить один
    snapshot на бар — для довгих рядів це дорого; режим призначений для
    коротких/контрольних прогонів і майбутнього барного paper-режиму.
    """

    def __init__(self, wallet: SpotPaperWallet, symbol: str,
                 fee_policy: FeePolicy, run_id: str) -> None:
        self._wallet = wallet
        self._symbol = symbol
        self._fee_policy = fee_policy
        self._run_id = run_id
        self._executions = 0

    def _snapshot(self):
        return self._wallet.snapshot()

    def cash(self) -> Decimal:
        snapshot = self._snapshot()
        return snapshot.cash + snapshot.reserved

    def quantity(self) -> Decimal:
        for position in self._snapshot().positions:
            if position.symbol == self._symbol:
                return position.quantity
        return Decimal("0")

    def equity(self, close: Decimal) -> Decimal:
        snapshot = self._snapshot()
        quantity = Decimal("0")
        for position in snapshot.positions:
            if position.symbol == self._symbol:
                quantity = position.quantity
                break
        return snapshot.cash + snapshot.reserved + quantity * close

    def buy_all_in(self, price: Decimal) -> FillResult:
        amount = self.cash()
        if amount <= 0 or price <= 0:
            return ZERO_FILL
        self._executions += 1
        result = self._wallet.buy_market(
            self._symbol, amount, price, self._fee_policy,
            f"sim-{self._run_id}-buy-{self._executions}")
        return FillResult(result.quantity, result.price,
                          result.gross_notional_usdt, result.fee_usdt)

    def sell_all(self, price: Decimal) -> FillResult:
        quantity = self.quantity()
        if quantity <= 0 or price <= 0:
            return ZERO_FILL
        self._executions += 1
        result = self._wallet.sell_market(
            self._symbol, quantity, price, self._fee_policy,
            f"sim-{self._run_id}-sell-{self._executions}")
        return FillResult(result.quantity, result.price,
                          result.gross_notional_usdt, result.fee_usdt)


def run_simulation(venue: Venue, bars: list[Bar],
                   signals: dict[int, bool] | Callable[[int, Bar], bool | None],
                   *, start_index: int = 0,
                   fee_rate: Decimal, initial_cash: Decimal,
                   stop_loss_pct: Decimal | None = None,
                   take_profit_pct: Decimal | None = None,
                   collect_equity: bool = False) -> dict:
    """All-in long/flat цикл: сигнал на закритті -> угода за наступним відкриттям.

    Бар'єри SL/TP (як у попередньому float-ядрі): перевіряються за high/low
    власної свічки щойно відкритої або чинної позиції; свічка, що торкнулася
    обох, неоднозначна й вирішується консервативно за стопом; розрив крізь
    бар'єр виконується за відкриттям свічки (гірше за бар'єрну ціну).
    Позиція наприкінці ліквідується за останнім закриттям.
    """
    if not bars:
        raise SimulationError("Порожній ряд свічок для симуляції.")
    if not 0 <= start_index < len(bars):
        raise SimulationError("start_index поза межами ряду свічок.")
    if fee_rate < 0 or initial_cash <= 0:
        raise SimulationError("fee_rate має бути невід'ємним, початкова готівка — додатною.")

    def signal_at(index: int, bar: Bar) -> bool | None:
        if callable(signals):
            return signals(index, bar)
        return signals.get(index)

    fees_paid = Decimal("0")
    trades = wins = losses = 0
    barrier_exits = 0
    ambiguous_exits = 0
    exposed_bars = 0
    entry_cost = Decimal("0")  # брутто + комісія входу: усе сплачене за відкриття
    entry_price = Decimal("0")
    peak_equity = initial_cash
    max_drawdown = Decimal("0")
    equity_curve: list[list] = []
    pending: bool | None = None

    def sell_all(price: Decimal) -> None:
        nonlocal fees_paid, trades, wins, losses, entry_cost, entry_price
        fill = venue.sell_all(price)
        if fill.quantity <= 0:
            return
        proceeds = fill.gross_notional_usdt - fill.fee_usdt
        fees_paid += fill.fee_usdt
        trades += 1
        if proceeds > entry_cost:
            wins += 1
        else:
            losses += 1
        entry_cost = Decimal("0")
        entry_price = Decimal("0")

    for pos in range(start_index, len(bars)):
        bar = bars[pos]
        if pending is True and venue.quantity() == 0:
            fill = venue.buy_all_in(bar.open)
            if fill.quantity > 0:
                entry_cost = fill.gross_notional_usdt + fill.fee_usdt
                entry_price = fill.price
                fees_paid += fill.fee_usdt
        elif pending is False and venue.quantity() > 0:
            sell_all(bar.open)
        pending = None
        if venue.quantity() > 0 and entry_price > 0 \
                and (stop_loss_pct is not None or take_profit_pct is not None):
            sl_price = entry_price * (Decimal("1") - stop_loss_pct / 100) \
                if stop_loss_pct is not None else None
            tp_price = entry_price * (Decimal("1") + take_profit_pct / 100) \
                if take_profit_pct is not None else None
            hit_sl = sl_price is not None and bar.low <= sl_price
            hit_tp = tp_price is not None and bar.high >= tp_price
            if hit_sl and hit_tp:
                # Неоднозначна свічка: порядок усередині невідомий — стоп першим.
                ambiguous_exits += 1
                barrier_exits += 1
                sell_all(bar.open if bar.open < sl_price else sl_price)
            elif hit_sl:
                barrier_exits += 1
                sell_all(bar.open if bar.open < sl_price else sl_price)
            elif hit_tp:
                barrier_exits += 1
                sell_all(bar.open if bar.open > tp_price else tp_price)
        pending = signal_at(bar.index, bar)
        equity = venue.equity(bar.close)
        if venue.quantity() > 0:
            exposed_bars += 1
        if equity > peak_equity:
            peak_equity = equity
        if peak_equity > 0:
            drawdown = (peak_equity - equity) / peak_equity
            if drawdown > max_drawdown:
                max_drawdown = drawdown
        if collect_equity:
            equity_curve.append([bar.index, round(float(equity), 2)])

    liquidated_at_end = venue.quantity() > 0
    if liquidated_at_end:
        sell_all(bars[-1].close)

    final_cash = venue.cash()
    with localcontext() as context:
        context.prec = 50
        bh_gross = initial_cash / (Decimal("1") + fee_rate)
        bh_qty = bh_gross / bars[start_index].open
        bh_final = bh_qty * bars[-1].close * (Decimal("1") - fee_rate)


    report = {
        "initial_cash": round(float(initial_cash), 2),
        "final_equity": round(float(final_cash), 2),
        "total_return_pct": round(float(final_cash / initial_cash - 1) * 100, 2),
        "buy_hold_return_pct": round(float(bh_final / initial_cash - 1) * 100, 2),
        "trades": trades,
        "wins": wins,
        "losses": losses,
        "win_rate_pct": round(100.0 * wins / trades, 2) if trades else None,
        "fees_paid": round(float(fees_paid), 2),
        "max_drawdown_pct": round(float(max_drawdown * 100), 2),
        "exposure_pct": round(
            100.0 * exposed_bars / max(1, len(bars) - start_index), 2),
        "barrier_exits": barrier_exits,
        "ambiguous_exits": ambiguous_exits,
        "liquidated_at_end": liquidated_at_end,
        "simulation_kernel": SIMULATION_KERNEL_VERSION,
    }
    if collect_equity:
        report["equity_curve"] = equity_curve
    return report
