"""Stage 06 step 2: protective SL/TP trigger boundaries and store.

Hand-computed expectations; Decimal only, no network.
"""
from decimal import Decimal

import pytest

from backend.app.protective import (
    ProtectiveError,
    ProtectiveStore,
    new_order,
    position_risk_usdt,
)


def _order(stop="99000", take="101000", reference="99900"):
    return new_order(
        "BTCUSDT",
        Decimal(stop) if stop else None,
        Decimal(take) if take else None,
        Decimal(reference),
    )


# --- trigger boundaries (bid == level triggers) ---

def test_stop_loss_triggers_at_and_below_stop():
    order = _order()
    assert order.trigger_for(Decimal("99000")) == "STOP_LOSS"
    assert order.trigger_for(Decimal("98999.99")) == "STOP_LOSS"
    assert order.trigger_for(Decimal("99000.01")) is None


def test_take_profit_triggers_at_and_above_target():
    order = _order()
    assert order.trigger_for(Decimal("101000")) == "TAKE_PROFIT"
    assert order.trigger_for(Decimal("101000.01")) == "TAKE_PROFIT"
    assert order.trigger_for(Decimal("100999.99")) is None


def test_only_stop_or_only_take_profit():
    stop_only = _order(take=None)
    assert stop_only.trigger_for(Decimal("200000")) is None
    assert stop_only.trigger_for(Decimal("99000")) == "STOP_LOSS"
    take_only = _order(stop=None)
    assert take_only.trigger_for(Decimal("1")) is None
    assert take_only.trigger_for(Decimal("101000")) == "TAKE_PROFIT"


def test_order_without_levels_rejected():
    with pytest.raises(ProtectiveError):
        new_order("BTCUSDT", None, None, Decimal("100"))


def test_position_risk_math():
    # 0.00999 BTC, avg cost 100000, stop 99000 -> 9.99 USDT at risk.
    risk = position_risk_usdt(Decimal("0.00999"), Decimal("100000"), Decimal("99000"))
    assert risk == Decimal("9.99")


# --- store ---

def test_store_upsert_replace_remove_roundtrip(tmp_path):
    store = ProtectiveStore(tmp_path / "protective.json")
    store.upsert(_order())
    reloaded = ProtectiveStore(tmp_path / "protective.json")
    loaded = reloaded.get("BTCUSDT")
    assert loaded is not None
    assert loaded.stop_loss_price == Decimal("99000")
    assert loaded.take_profit_price == Decimal("101000")

    store.upsert(_order(stop="99500", take=None))
    replaced = reloaded.get("BTCUSDT")
    assert replaced.stop_loss_price == Decimal("99500")
    assert replaced.take_profit_price is None
    assert len(reloaded.list_orders()) == 1

    assert store.remove("BTCUSDT") is True
    assert store.remove("BTCUSDT") is False
    assert reloaded.list_orders() == ()


def test_corrupt_protective_file_raises(tmp_path):
    path = tmp_path / "protective.json"
    path.write_text("[broken", encoding="utf-8")
    with pytest.raises(ProtectiveError):
        ProtectiveStore(path).list_orders()
