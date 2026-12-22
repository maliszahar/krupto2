"""Conditional fee-engine vectors; rates are fixtures, not Binance claims."""
from decimal import Decimal

import pytest

from backend.app.fee_engine import (
    FeeAsset,
    FeeCalculationError,
    FeePolicy,
    Fill,
    Liquidity,
    break_even_exit_price,
    calculate_fill_fee,
    calculate_long_pnl,
    summarize_fees,
)


POLICY = FeePolicy(Decimal("0.001"), Decimal("0.002"), Decimal("0.25"), "conditional test fixture", "2026-12-21")


def test_maker_taker_rates_are_applied_per_partial_fill_and_summed_exactly():
    fills = [
        Fill(Decimal("2"), Decimal("100"), Liquidity.MAKER),
        Fill(Decimal("3"), Decimal("100"), Liquidity.TAKER),
    ]
    summary = summarize_fees(fills, POLICY)
    assert summary.quote_notional == Decimal("500")
    assert summary.fee_quote_equivalent == Decimal("0.8")
    assert summary.fee_bnb == Decimal("0")
    assert summary.fills == 2


def test_bnb_fee_uses_explicit_discount_and_per_fill_conversion_price():
    fill = Fill(
        Decimal("2"), Decimal("100"), Liquidity.TAKER,
        fee_asset=FeeAsset.BNB, bnb_quote_price=Decimal("300"),
        bnb_price_source="conditional test fixture", bnb_price_as_of="2026-12-21",
        bnb_balance=Decimal("0.001"),
    )
    fee = calculate_fill_fee(fill, POLICY)
    assert fee.quote_notional == Decimal("200")
    assert fee.applied_rate == Decimal("0.00150")
    assert fee.fee_quote_equivalent == Decimal("0.30000")
    assert fee.fee_bnb == Decimal("0.001")
    assert fee.assumption_source == "conditional test fixture"
    assert fee.as_of == "2026-12-21"
    assert fee.bnb_price_source == "conditional test fixture"
    assert fee.bnb_price_as_of == "2026-12-21"


def test_long_pnl_counts_entry_and_exit_fees_once_across_partial_fills():
    entries = [
        Fill(Decimal("4"), Decimal("100"), Liquidity.MAKER),
        Fill(Decimal("6"), Decimal("100"), Liquidity.TAKER),
    ]
    exits = [
        Fill(Decimal("2"), Decimal("110"), Liquidity.MAKER),
        Fill(Decimal("8"), Decimal("110"), Liquidity.TAKER),
    ]
    pnl = calculate_long_pnl(entries, exits, POLICY)
    assert pnl.entry_quote == Decimal("1000")
    assert pnl.exit_quote == Decimal("1100")
    assert pnl.entry_fees_quote == Decimal("1.6")
    assert pnl.exit_fees_quote == Decimal("1.98")
    assert pnl.net_pnl_quote == Decimal("96.42")


def test_break_even_requires_explicit_quote_tick_and_rounds_conservatively_up():
    entries = [Fill(Decimal("10"), Decimal("100"), Liquidity.MAKER)]
    assert break_even_exit_price(
        entries, POLICY,
        exit_liquidity=Liquidity.TAKER,
        exit_fee_asset=FeeAsset.QUOTE,
        quote_tick=Decimal("0.01"),
    ) == Decimal("100.31")


def test_fee_engine_rejects_float_incomplete_bnb_and_unclosed_quantity():
    with pytest.raises(FeeCalculationError):
        FeePolicy(0.001, Decimal("0.002"), Decimal("0"), "fixture", "2026-12-21")
    with pytest.raises(FeeCalculationError, match="as_of"):
        FeePolicy(Decimal("0.001"), Decimal("0.002"), Decimal("0"), "fixture", "yesterday")
    with pytest.raises(FeeCalculationError, match="потрібна явна ціна BNB"):
        Fill(Decimal("1"), Decimal("100"), Liquidity.TAKER, FeeAsset.BNB)
    with pytest.raises(FeeCalculationError, match="quantity: значення має бути більше нуля"):
        Fill(Decimal("0"), Decimal("100"), Liquidity.MAKER)
    with pytest.raises(FeeCalculationError, match="кількість base активу має збігатися"):
        calculate_long_pnl(
            [Fill(Decimal("1"), Decimal("100"), Liquidity.MAKER)],
            [Fill(Decimal("0.9"), Decimal("110"), Liquidity.TAKER)],
            POLICY,
        )


def test_buy_fee_can_be_charged_in_received_base_asset():
    fill = Fill(Decimal("1"), Decimal("100"), Liquidity.TAKER, fee_asset=FeeAsset.BASE)
    fee = calculate_fill_fee(fill, POLICY)
    assert fee.fee_asset is FeeAsset.BASE
    assert fee.applied_rate == Decimal("0.002")
    assert fee.fee_base == Decimal("0.002")
    assert fee.fee_quote_equivalent == Decimal("0.200")
    assert fee.fee_bnb == Decimal("0")


def test_insufficient_bnb_falls_back_to_full_base_fee_and_exact_balance_uses_discount():
    common = {
        "fee_asset": FeeAsset.BNB,
        "bnb_quote_price": Decimal("300"),
        "bnb_price_source": "conditional test fixture",
        "bnb_price_as_of": "2026-12-21",
    }
    insufficient = Fill(
        Decimal("1"), Decimal("100"), Liquidity.TAKER,
        bnb_balance=Decimal("0.00049"), **common,
    )
    fallback = calculate_fill_fee(insufficient, POLICY)
    assert fallback.fee_asset is FeeAsset.BASE
    assert fallback.applied_rate == Decimal("0.002")
    assert fallback.fee_base == Decimal("0.002")
    assert fallback.fee_quote_equivalent == Decimal("0.200")
    assert fallback.fee_bnb == Decimal("0")

    exactly_enough = Fill(
        Decimal("1"), Decimal("100"), Liquidity.TAKER,
        bnb_balance=Decimal("0.0005"), **common,
    )
    discounted = calculate_fill_fee(exactly_enough, POLICY)
    assert discounted.fee_asset is FeeAsset.BNB
    assert discounted.applied_rate == Decimal("0.00150")
    assert discounted.fee_bnb == Decimal("0.0005")
    assert discounted.fee_quote_equivalent == Decimal("0.15000")


def test_long_pnl_closes_net_acquired_base_after_base_paid_buy_fee():
    entry = Fill(Decimal("1"), Decimal("100"), Liquidity.MAKER, fee_asset=FeeAsset.BASE)
    exit_fill = Fill(Decimal("0.999"), Decimal("110"), Liquidity.TAKER)
    pnl = calculate_long_pnl([entry], [exit_fill], POLICY)
    assert pnl.entry_quote == Decimal("100")
    assert pnl.exit_quote == Decimal("109.890")
    assert pnl.entry_fees_quote == Decimal("0.100")
    assert pnl.exit_fees_quote == Decimal("0.219780")
    assert pnl.net_pnl_quote == Decimal("9.570220")


def test_break_even_uses_net_base_quantity_after_entry_fee_paid_in_base():
    entries = [Fill(Decimal("1"), Decimal("100"), Liquidity.MAKER, fee_asset=FeeAsset.BASE)]
    assert break_even_exit_price(
        entries,
        POLICY,
        exit_liquidity=Liquidity.TAKER,
        exit_fee_asset=FeeAsset.QUOTE,
        quote_tick=Decimal("0.01"),
    ) == Decimal("100.41")


def test_break_even_uses_full_rate_when_exit_bnb_balance_is_insufficient():
    entries = [Fill(Decimal("1"), Decimal("100"), Liquidity.MAKER)]
    common = {
        "exit_liquidity": Liquidity.TAKER,
        "exit_fee_asset": FeeAsset.BNB,
        "quote_tick": Decimal("0.01"),
        "exit_bnb_quote_price": Decimal("300"),
    }
    with pytest.raises(FeeCalculationError, match="потрібні явні баланс"):
        break_even_exit_price(entries, POLICY, **common)
    enough = break_even_exit_price(entries, POLICY, exit_bnb_balance=Decimal("0.001"), **common)
    insufficient = break_even_exit_price(entries, POLICY, exit_bnb_balance=Decimal("0.0004"), **common)
    assert enough == Decimal("100.26")
    assert insufficient == Decimal("100.31")
