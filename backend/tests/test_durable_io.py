"""AUD-P01 regression: safety/financial JSON state is fsynced before rename.

Without fsync, a power loss right after os.replace can leave an empty or
truncated risk.json, silently resetting emergency switches. These tests pin
the order (write -> fsync(file) -> replace -> fsync(dir)) and the content.
"""
import json
import os
from decimal import Decimal
from pathlib import Path

import pytest

from backend.app import durable_io
from backend.app.durable_io import atomic_write_text
from backend.app.fee_settings import FeeSettingsStore
from backend.app.risk import RiskConfig, RiskStore


@pytest.fixture
def trace(monkeypatch):
    """Record the ordering of fsync and replace calls made by durable_io."""
    events: list[str] = []
    real_fsync = os.fsync
    real_replace = os.replace

    def fake_fsync(fd):
        events.append("fsync")
        return real_fsync(fd)

    def fake_replace(src, dst):
        events.append("replace")
        return real_replace(src, dst)

    monkeypatch.setattr(durable_io.os, "fsync", fake_fsync)
    monkeypatch.setattr(durable_io.os, "replace", fake_replace)
    return events


def test_atomic_write_fsyncs_file_before_replace(tmp_path, trace):
    target = tmp_path / "state.json"
    atomic_write_text(target, '{"v": 1}')

    assert target.read_text(encoding="utf-8") == '{"v": 1}'
    assert not (tmp_path / "state.json.tmp").exists()
    # File fsync must come strictly before the rename; directory fsync may follow (POSIX).
    assert trace.index("fsync") < trace.index("replace")


def test_atomic_write_overwrites_existing_content(tmp_path):
    target = tmp_path / "state.json"
    target.write_text("OLD", encoding="utf-8")
    atomic_write_text(target, "NEW")
    assert target.read_text(encoding="utf-8") == "NEW"


def test_risk_switches_are_synced_before_rename(tmp_path, trace):
    store = RiskStore(tmp_path / "risk.json")
    trace.clear()
    state = store.set_switches(entries_stopped=True)

    assert state.entries_stopped is True
    assert trace.index("fsync") < trace.index("replace")
    # Restart simulation: a fresh store reads the persisted switch back.
    assert RiskStore(tmp_path / "risk.json").get()[1].entries_stopped is True


def test_risk_config_round_trip_after_atomic_write(tmp_path):
    path = tmp_path / "risk.json"
    store = RiskStore(path)
    store.set_config(RiskConfig(risk_per_trade=Decimal("0.004")))
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["config"]["risk_per_trade"] == "0.004"
    assert RiskStore(path).get()[0].risk_per_trade == Decimal("0.004")


def test_fee_settings_mode_is_synced_before_rename(tmp_path, trace):
    store = FeeSettingsStore(tmp_path / "fee_settings.json")
    trace.clear()
    store.set_mode("BNB")  # any valid mode from FeeSettings
    assert trace.index("fsync") < trace.index("replace")
    assert json.loads((tmp_path / "fee_settings.json").read_text(encoding="utf-8"))["mode"] == "BNB"


def test_all_safety_stores_use_durable_writer():
    """Static guard: no raw write_text+os.replace left in the four safety stores."""
    root = Path(durable_io.__file__).parent
    for name in ("risk.py", "protective.py", "limit_orders.py", "fee_settings.py"):
        source = (root / name).read_text(encoding="utf-8")
        assert "atomic_write_text(" in source, name
        assert "os.replace(" not in source, name
        assert "tmp_path.write_text(" not in source, name
