"""Explicit-input Spot fee and long-position break-even simulator.

This module contains no exchange rates, fee tiers, symbol filters, or network
client. Callers must supply scenario-specific assumptions. It is not an order
executor and its result does not imply a live Binance fee quote.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal, localcontext
from enum import Enum
from typing import Iterable


class FeeCalculationError(ValueError):
    """Invalid or incomplete fee assumptions."""


class Liquidity(str, Enum):
    MAKER = "MAKER"
    TAKER = "TAKER"


class FeeAsset(str, Enum):
    BASE = "BASE"
    QUOTE = "QUOTE"
    BNB = "BNB"


def _require_iso_date(value: object, label: str) -> None:
    if not isinstance(value, str):
        raise FeeCalculationError(f"{label}: потрібна дата у форматі YYYY-MM-DD.")
    try:
        parsed = date.fromisoformat(value)
    except ValueError as exc:
        raise FeeCalculationError(f"{label}: потрібна дата у форматі YYYY-MM-DD.") from exc
    if parsed.isoformat() != value:
        raise FeeCalculationError(f"{label}: потрібна дата у форматі YYYY-MM-DD.")


def _require_decimal(value: object, label: str, *, positive: bool = False, rate: bool = False) -> Decimal:
    if not isinstance(value, Decimal) or not value.is_finite():
        raise FeeCalculationError(f"{label}: потрібне скінченне Decimal значення.")
    if positive and value <= 0:
        raise FeeCalculationError(f"{label}: значення має бути більше нуля.")
    if rate and not Decimal("0") <= value < Decimal("1"):
        raise FeeCalculationError(f"{label}: ставка має бути в діапазоні [0, 1).")
    if not positive and not rate and value < 0:
        raise FeeCalculationError(f"{label}: значення не може бути від'ємним.")
    return value


def _exact_sum(values: Iterable[Decimal]) -> Decimal:
    supplied = tuple(values)
    nonzero = tuple(value for value in supplied if value != 0)
    if not nonzero:
        return Decimal("0")
    min_exponent = min(value.as_tuple().exponent for value in nonzero)
    max_adjusted = max(value.adjusted() for value in nonzero)
    precision = max(1, max_adjusted - min_exponent + len(str(len(nonzero))) + 2)
    with localcontext() as context:
        context.prec = precision
        return sum(supplied, Decimal("0"))


def _exact_product(left: Decimal, right: Decimal) -> Decimal:
    precision = len(left.as_tuple().digits) + len(right.as_tuple().digits) + 2
    with localcontext() as context:
        context.prec = max(1, precision)
        return left * right


def _ratio(value: Decimal) -> tuple[int, int]:
    """Return the exact non-negative integer ratio represented by a Decimal."""
    parts = value.as_tuple()
    coefficient = int("".join(str(digit) for digit in parts.digits) or "0")
    if parts.sign:
        coefficient = -coefficient
    if parts.exponent >= 0:
        return coefficient * (10 ** parts.exponent), 1
    return coefficient, 10 ** (-parts.exponent)


def _ceil_fraction_to_tick(numerator_value: Decimal, denominator_value: Decimal, tick: Decimal) -> Decimal:
    value_num, value_den = _ratio(numerator_value)
    denominator_num, denominator_den = _ratio(denominator_value)
    tick_num, tick_den = _ratio(tick)
    numerator = value_num * denominator_den * tick_den
    denominator = value_den * denominator_num * tick_num
    ticks = (numerator + denominator - 1) // denominator
    return _exact_product(tick, Decimal(ticks))


@dataclass(frozen=True, slots=True)
class FeePolicy:
    """Caller-supplied fee assumptions; rates are fractions, not percentages."""

    maker_rate: Decimal
    taker_rate: Decimal
    bnb_discount: Decimal
    assumption_source: str
    as_of: str

    def __post_init__(self) -> None:
        _require_decimal(self.maker_rate, "maker_rate", rate=True)
        _require_decimal(self.taker_rate, "taker_rate", rate=True)
        _require_decimal(self.bnb_discount, "bnb_discount", rate=True)
        if not isinstance(self.assumption_source, str) or not self.assumption_source.strip():
            raise FeeCalculationError("Для FeePolicy потрібно вказати джерело припущень.")
        _require_iso_date(self.as_of, "as_of")

    def rate_for(self, liquidity: Liquidity) -> Decimal:
        try:
            kind = Liquidity(liquidity)
        except (TypeError, ValueError) as exc:
            raise FeeCalculationError("Невідомий тип виконання maker/taker.") from exc
        return self.maker_rate if kind is Liquidity.MAKER else self.taker_rate


@dataclass(frozen=True, slots=True)
class Fill:
    quantity: Decimal
    price: Decimal
    liquidity: Liquidity
    fee_asset: FeeAsset = FeeAsset.QUOTE
    bnb_quote_price: Decimal | None = None
    bnb_price_source: str | None = None
    bnb_price_as_of: str | None = None
    bnb_balance: Decimal | None = None

    def __post_init__(self) -> None:
        _require_decimal(self.quantity, "quantity", positive=True)
        _require_decimal(self.price, "price", positive=True)
        try:
            Liquidity(self.liquidity)
            FeeAsset(self.fee_asset)
        except (TypeError, ValueError) as exc:
            raise FeeCalculationError("Некоректний тип виконання або активу комісії.") from exc
        if FeeAsset(self.fee_asset) is FeeAsset.BNB:
            if self.bnb_quote_price is None:
                raise FeeCalculationError("Для комісії в BNB потрібна явна ціна BNB у валюті котирування.")
            _require_decimal(self.bnb_quote_price, "bnb_quote_price", positive=True)
            if not isinstance(self.bnb_price_source, str) or not self.bnb_price_source.strip():
                raise FeeCalculationError("Для конвертації BNB потрібне явне джерело ціни.")
            _require_iso_date(self.bnb_price_as_of, "bnb_price_as_of")
            if self.bnb_balance is None:
                raise FeeCalculationError("Для вибору BNB-комісії потрібен явний доступний баланс BNB.")
            _require_decimal(self.bnb_balance, "bnb_balance")
        elif self.bnb_quote_price is not None:
            _require_decimal(self.bnb_quote_price, "bnb_quote_price", positive=True)
        elif self.bnb_balance is not None:
            _require_decimal(self.bnb_balance, "bnb_balance")

    @property
    def quote_notional(self) -> Decimal:
        return _exact_product(self.quantity, self.price)


@dataclass(frozen=True, slots=True)
class FillFee:
    quote_notional: Decimal
    fee_quote_equivalent: Decimal
    fee_base: Decimal
    fee_bnb: Decimal
    applied_rate: Decimal
    fee_asset: FeeAsset
    assumption_source: str
    as_of: str
    bnb_price_source: str | None
    bnb_price_as_of: str | None


@dataclass(frozen=True, slots=True)
class FeeSummary:
    quote_notional: Decimal
    fee_quote_equivalent: Decimal
    fee_base: Decimal
    fee_bnb: Decimal
    fills: int
    assumption_source: str
    as_of: str


@dataclass(frozen=True, slots=True)
class LongPnl:
    entry_quote: Decimal
    exit_quote: Decimal
    entry_fees_quote: Decimal
    exit_fees_quote: Decimal
    net_pnl_quote: Decimal


def calculate_fill_fee(fill: Fill, policy: FeePolicy) -> FillFee:
    """Calculate quote-, base-, or BNB-paid fees from explicit fill assumptions.

    If the requested BNB balance cannot cover the discounted fee, the full
    undiscounted fee is charged in the base asset. Exchange-specific precision
    and minimum-step rounding remain caller-supplied/unmodeled assumptions.
    """
    notional = fill.quote_notional
    rate = policy.rate_for(fill.liquidity)
    effective_asset = FeeAsset(fill.fee_asset)
    quote_fee = Decimal("0")
    base_fee = Decimal("0")
    bnb_fee = Decimal("0")
    if effective_asset is FeeAsset.BNB:
        assert fill.bnb_quote_price is not None and fill.bnb_balance is not None
        discounted_rate = _exact_product(rate, Decimal("1") - policy.bnb_discount)
        discounted_quote_fee = _exact_product(notional, discounted_rate)
        with localcontext() as context:
            context.prec = 50
            required_bnb = discounted_quote_fee / fill.bnb_quote_price
        if fill.bnb_balance < required_bnb:
            effective_asset = FeeAsset.BASE
            base_fee = _exact_product(fill.quantity, rate)
            quote_fee = _exact_product(base_fee, fill.price)
        else:
            rate = discounted_rate
            quote_fee = discounted_quote_fee
            bnb_fee = required_bnb
    elif effective_asset is FeeAsset.BASE:
        base_fee = _exact_product(fill.quantity, rate)
        quote_fee = _exact_product(base_fee, fill.price)
    else:
        quote_fee = _exact_product(notional, rate)
    return FillFee(
        notional, quote_fee, base_fee, bnb_fee, rate, effective_asset,
        policy.assumption_source, policy.as_of, fill.bnb_price_source, fill.bnb_price_as_of,
    )


def summarize_fees(fills: Iterable[Fill], policy: FeePolicy) -> FeeSummary:
    calculated = tuple(calculate_fill_fee(fill, policy) for fill in fills)
    return FeeSummary(
        quote_notional=_exact_sum(item.quote_notional for item in calculated),
        fee_quote_equivalent=_exact_sum(item.fee_quote_equivalent for item in calculated),
        fee_base=_exact_sum(item.fee_base for item in calculated),
        fee_bnb=_exact_sum(item.fee_bnb for item in calculated),
        fills=len(calculated),
        assumption_source=policy.assumption_source,
        as_of=policy.as_of,
    )


def calculate_long_pnl(entry_fills: Iterable[Fill], exit_fills: Iterable[Fill], policy: FeePolicy) -> LongPnl:
    """Net quote PnL for a fully closed long, with quote-equivalent fees.

    BNB-paid fees are valued using the explicit per-fill BNB/quote price. This
    simple Stage 04 operation requires exactly matching entry and exit base
    quantities; partial exits are handled by supplying complete fill sets whose
    quantities sum to the same amount.
    """
    entries = tuple(entry_fills)
    exits = tuple(exit_fills)
    if not entries or not exits:
        raise FeeCalculationError("Для PnL потрібні щонайменше один entry та exit fill.")
    entry_fees_by_fill = tuple(calculate_fill_fee(fill, policy) for fill in entries)
    exit_fees_by_fill = tuple(calculate_fill_fee(fill, policy) for fill in exits)
    entry_qty = _exact_sum(fill.quantity for fill in entries)
    exit_qty = _exact_sum(fill.quantity for fill in exits)
    entry_base_fees = _exact_sum(fee.fee_base for fee in entry_fees_by_fill)
    exit_base_fees = _exact_sum(fee.fee_base for fee in exit_fees_by_fill)
    entry_received = _exact_sum((entry_qty, -entry_base_fees))
    exit_consumed = _exact_sum((exit_qty, exit_base_fees))
    if entry_received != exit_consumed:
        raise FeeCalculationError("Для закритого long позиції отримана й продана кількість base активу має збігатися.")
    entry_fees = summarize_fees(entries, policy)
    exit_fees = summarize_fees(exits, policy)
    exit_quote = _exact_sum(fill.quote_notional for fill in exits)
    gross_entry = entry_fees.quote_notional
    net = _exact_sum((exit_quote, -gross_entry, -entry_fees.fee_quote_equivalent, -exit_fees.fee_quote_equivalent))
    return LongPnl(gross_entry, exit_quote, entry_fees.fee_quote_equivalent, exit_fees.fee_quote_equivalent, net)


def break_even_exit_price(
    entry_fills: Iterable[Fill],
    policy: FeePolicy,
    *,
    exit_liquidity: Liquidity,
    exit_fee_asset: FeeAsset,
    quote_tick: Decimal,
    exit_bnb_balance: Decimal | None = None,
    exit_bnb_quote_price: Decimal | None = None,
) -> Decimal:
    """Conservative long break-even price rounded upward to an explicit tick."""
    entries = tuple(entry_fills)
    if not entries:
        raise FeeCalculationError("Для розрахунку break-even потрібен хоча б один entry fill.")
    _require_decimal(quote_tick, "quote_tick", positive=True)
    entry_summary = summarize_fees(entries, policy)
    total_entry_cost = _exact_sum((entry_summary.quote_notional, entry_summary.fee_quote_equivalent))
    exit_rate = policy.rate_for(exit_liquidity)
    try:
        normalized_fee_asset = FeeAsset(exit_fee_asset)
    except (TypeError, ValueError) as exc:
        raise FeeCalculationError("Невідомий актив списання комісії.") from exc
    discounted_exit_rate = _exact_product(exit_rate, Decimal("1") - policy.bnb_discount)
    if normalized_fee_asset is FeeAsset.BNB:
        if exit_bnb_balance is None or exit_bnb_quote_price is None:
            raise FeeCalculationError("Для BNB exit-комісії потрібні явні баланс і BNB/quote ціна.")
        _require_decimal(exit_bnb_balance, "exit_bnb_balance")
        _require_decimal(exit_bnb_quote_price, "exit_bnb_quote_price", positive=True)
        exit_rate = discounted_exit_rate
    # Entry fees charged in base reduce the quantity actually available to sell.
    entry_base_fees = _exact_sum(calculate_fill_fee(fill, policy).fee_base for fill in entries)
    total_quantity = _exact_sum((
        _exact_sum(fill.quantity for fill in entries), -entry_base_fees,
    ))
    if total_quantity <= 0:
        raise FeeCalculationError("Entry-комісія в base активі поглинає всю кількість.")
    # Compute the rational quotient exactly from Decimal coefficients before
    # rounding to the caller-provided instrument tick. No assumed tick is stored.
    denominator = _exact_product(total_quantity, Decimal("1") - exit_rate)
    candidate = _ceil_fraction_to_tick(total_entry_cost, denominator, quote_tick)
    if normalized_fee_asset is FeeAsset.BNB:
        assert exit_bnb_balance is not None and exit_bnb_quote_price is not None
        required_quote_fee = _exact_product(_exact_product(total_quantity, candidate), discounted_exit_rate)
        with localcontext() as context:
            context.prec = 50
            required_bnb = required_quote_fee / exit_bnb_quote_price
        if exit_bnb_balance < required_bnb:
            full_rate_denominator = _exact_product(total_quantity, Decimal("1") - policy.rate_for(exit_liquidity))
            candidate = _ceil_fraction_to_tick(total_entry_cost, full_rate_denominator, quote_tick)
    return candidate
