"""Golden Financial Test Cases 01-09 from Master Specification V3.0, section 18.

Every expected value below is copied from the specification text itself, not
computed by the code under test. All rates/prices are conditional fixtures
from section 18 - they are NOT claimed to be current Binance tariffs.
"""
from decimal import Decimal

from backend.app.fee_engine import (
    FeeAsset,
    FeePolicy,
    Fill,
    Liquidity,
    break_even_exit_price,
    calculate_fill_fee,
    calculate_long_pnl,
    summarize_fees,
)
from backend.app.ledger import AccountType, Ledger, Posting

D = Decimal
AS_OF = "2026-12-23"  # fixture date only; not a market-data claim


def _bnb_fill(quantity: str, price: str, bnb_price: str, balance: str = "1") -> Fill:
    return Fill(
        D(quantity), D(price), Liquidity.TAKER,
        fee_asset=FeeAsset.BNB, bnb_quote_price=D(bnb_price),
        bnb_price_source="conditional test fixture", bnb_price_as_of=AS_OF,
        bnb_balance=D(balance),
    )


# --- TEST 01. SPOT WITHOUT BNB -------------------------------------------------
# Execution 1000 USDT, fee rate 0.1% -> expected fee 1.00 USDT equivalent.

def test_case_01_spot_without_bnb():
    policy = FeePolicy(D("0.001"), D("0.001"), D("0"), "conditional test fixture", AS_OF)
    fee = calculate_fill_fee(Fill(D("10"), D("100"), Liquidity.TAKER), policy)
    assert fee.quote_notional == D("1000")
    assert fee.fee_quote_equivalent == D("1.00")
    assert fee.fee_bnb == D("0")


# --- TEST 02. SPOT WITH BNB ----------------------------------------------------
# 1000 USDT, 0.1%, discount 25%, BNB price 600
# -> fee 0.75 USDT, BNB 0.00125, savings 0.25 USDT.

def test_case_02_spot_with_bnb():
    policy = FeePolicy(D("0.001"), D("0.001"), D("0.25"), "conditional test fixture", AS_OF)
    fee = calculate_fill_fee(_bnb_fill("10", "100", "600"), policy)
    assert fee.fee_quote_equivalent == D("0.75")
    assert fee.fee_bnb == D("0.00125")
    assert D("1.00") - fee.fee_quote_equivalent == D("0.25")  # savings vs case 01


# --- TEST 03. FULL SPOT CYCLE WITH BNB -----------------------------------------
# Qty 10, entry 100, exit 100.50, fee 0.075% each, BNB 600.
# Entry notional 1000, exit 1005, gross 5, entry fee 0.75, exit fee 0.75375,
# total 1.50375, net 3.49625, BNB used 0.00250625. No spread/slippage.

def test_case_03_full_spot_cycle_with_bnb():
    policy = FeePolicy(D("0.001"), D("0.001"), D("0.25"), "conditional test fixture", AS_OF)
    entry = _bnb_fill("10", "100", "600")
    exit_ = _bnb_fill("10", "100.50", "600")
    pnl = calculate_long_pnl([entry], [exit_], policy)
    assert pnl.entry_quote == D("1000")
    assert pnl.exit_quote == D("1005")
    assert pnl.exit_quote - pnl.entry_quote == D("5")  # gross profit
    assert pnl.entry_fees_quote == D("0.75")
    assert pnl.exit_fees_quote == D("0.75375")
    assert pnl.entry_fees_quote + pnl.exit_fees_quote == D("1.50375")
    assert pnl.net_pnl_quote == D("3.49625")
    bnb_used = summarize_fees([entry, exit_], policy).fee_bnb
    assert bnb_used == D("0.00250625")


# --- TEST 04. FUTURES TAKER WITH BNB (fee calculation only) --------------------
# Notional 3000, rate 0.05%, discount 10%, BNB 600 -> fee 1.35, BNB 0.00225.
# NOTE: the per-fill fee math is market-neutral; a Futures paper engine
# (margin/funding/liquidation) does NOT exist yet and is not claimed here.

def test_case_04_futures_taker_fee_with_bnb():
    policy = FeePolicy(D("0.0002"), D("0.0005"), D("0.10"), "conditional test fixture", AS_OF)
    fee = calculate_fill_fee(_bnb_fill("30", "100", "600"), policy)  # notional 3000
    assert fee.quote_notional == D("3000")
    assert fee.fee_quote_equivalent == D("1.35")
    assert fee.fee_bnb == D("0.00225")


# --- TEST 05. LOSING SPOT TRADE WITH BNB ---------------------------------------
# Qty 10, entry 100, exit 99, applied rate 0.075% each.
# Gross -10, entry fee 0.75, exit fee 0.7425, total 1.4925, net -11.4925.

def test_case_05_losing_spot_trade_with_bnb():
    policy = FeePolicy(D("0.001"), D("0.001"), D("0.25"), "conditional test fixture", AS_OF)
    pnl = calculate_long_pnl(
        [_bnb_fill("10", "100", "600")],
        [_bnb_fill("10", "99", "600")],
        policy,
    )
    assert pnl.exit_quote - pnl.entry_quote == D("-10")  # gross PnL
    assert pnl.entry_fees_quote == D("0.75")
    assert pnl.exit_fees_quote == D("0.7425")
    assert pnl.entry_fees_quote + pnl.exit_fees_quote == D("1.4925")
    assert pnl.net_pnl_quote == D("-11.4925")


# --- TEST 06. BNB PRICE CHANGE --------------------------------------------------
# Entry fee 0.75 USDT at BNB 600 -> 0.00125 BNB.
# Exit fee 0.75 USDT at BNB 500 -> 0.0015 BNB.
# Total 0.00275 BNB; fees at charge-time equivalent total 1.50 USDT.

def test_case_06_bnb_price_change_between_entry_and_exit():
    policy = FeePolicy(D("0.001"), D("0.001"), D("0.25"), "conditional test fixture", AS_OF)
    entry = _bnb_fill("10", "100", "600")
    exit_ = _bnb_fill("10", "100", "500")
    assert calculate_fill_fee(entry, policy).fee_bnb == D("0.00125")
    assert calculate_fill_fee(exit_, policy).fee_bnb == D("0.0015")
    summary = summarize_fees([entry, exit_], policy)
    assert summary.fee_bnb == D("0.00275")
    assert summary.fee_quote_equivalent == D("1.50")


# --- TEST 07. REPEATED PROCESSING OF THE SAME TRANSACTION ----------------------
# One 100 USDT financial event submitted 10 times -> balance changed once.

def test_case_07_repeated_transaction_changes_balance_once(tmp_path):
    ledger = Ledger(tmp_path / "golden-07.sqlite3")
    postings = [
        Posting("ASSET:SPOT:CASH", AccountType.ASSET, "USDT", debit=D("100")),
        Posting("EQUITY:OPENING", AccountType.EQUITY, "USDT", credit=D("100")),
    ]
    first_id = None
    for _ in range(10):
        entry = ledger.post("golden:case07:event", "OPENING", postings)
        if first_id is None:
            first_id = entry.entry_id
        assert entry.entry_id == first_id
    assert len(ledger.entries()) == 1
    assert ledger.balance("ASSET:SPOT:CASH", "USDT") == D("100")
    assert ledger.audit().balanced is True
    ledger.close()


# --- TEST 08. TOP-UP IS NOT PROFIT ---------------------------------------------
# Start 1000, external top-up 500, no trades.
# Balance 1500; trading PnL 0; trading return 0%.
# Ledger-level proof: the top-up is credited to EQUITY (external capital),
# not to INCOME, and no trading entries exist.

def test_case_08_top_up_is_not_profit(tmp_path):
    ledger = Ledger(tmp_path / "golden-08.sqlite3")
    ledger.post("golden:case08:opening", "OPENING", [
        Posting("ASSET:SPOT:CASH", AccountType.ASSET, "USDT", debit=D("1000")),
        Posting("EQUITY:OPENING", AccountType.EQUITY, "USDT", credit=D("1000")),
    ])
    ledger.post("golden:case08:topup", "EXTERNAL_TOPUP", [
        Posting("ASSET:SPOT:CASH", AccountType.ASSET, "USDT", debit=D("500")),
        Posting("EQUITY:EXTERNAL", AccountType.EQUITY, "USDT", credit=D("500")),
    ])
    assert ledger.balance("ASSET:SPOT:CASH", "USDT") == D("1500")
    # No income was recorded anywhere: top-up is external capital, not profit.
    assert ledger.balance("INCOME:TRADING", "USDT") == D("0")
    assert ledger.balance("EQUITY:OPENING", "USDT") == D("1000")
    assert ledger.balance("EQUITY:EXTERNAL", "USDT") == D("500")
    trading_kinds = [e.kind for e in ledger.entries() if "TRADE" in e.kind or "PnL" in e.kind]
    assert trading_kinds == []  # => trading PnL 0, trading return 0%
    assert ledger.audit().balanced is True
    ledger.close()


# --- TEST 09. BREAK-EVEN SPOT ---------------------------------------------------
# Entry 100, entry rate 0.075%, exit rate 0.075%, fees paid from a separate
# reserve, no spread/slippage.
# Break-even = 100 * 1.00075 / 0.99925 ~= 100.1501125844 USDT before rounding.

def test_case_09_break_even_price():
    policy = FeePolicy(D("0.001"), D("0.001"), D("0.25"), "conditional test fixture", AS_OF)
    entries = [_bnb_fill("1", "100", "600")]
    result = break_even_exit_price(
        entries, policy,
        exit_liquidity=Liquidity.TAKER,
        exit_fee_asset=FeeAsset.BNB,
        quote_tick=D("0.0000000001"),  # tiny tick: result is the unrounded value rounded up explicitly
        exit_bnb_balance=D("1"),
        exit_bnb_quote_price=D("600"),
    )
    expected_from_spec = D("100.1501125844")
    assert abs(result - expected_from_spec) <= D("0.000000001")
    assert result >= expected_from_spec  # conservative: rounded up, never below break-even


# --- Extra boundary from section 18 list: zero fee ------------------------------

def test_extra_zero_fee_rate_charges_nothing():
    policy = FeePolicy(D("0"), D("0"), D("0.25"), "conditional test fixture", AS_OF)
    fee = calculate_fill_fee(Fill(D("10"), D("100"), Liquidity.TAKER), policy)
    assert fee.fee_quote_equivalent == D("0")
    assert fee.fee_bnb == D("0")
