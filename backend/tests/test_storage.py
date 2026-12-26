"""STOR-001 (0.4.0): контроль диска — резерв вільного місця та охоронювана очистка.

Резерв блокує запис історії/Parquet нижче порогу; очистка видаляє лише
похідні дані (старі .tmp, осиротілі/незакріплені Parquet) і ніколи —
гаманець, журнали прогнозів, стан циклу, реєстр ордерів чи JSONL-історію.
"""
import asyncio
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from backend.app import main as main_module
from backend.app.history import HistoryError, HistoryStore
from backend.app.main import app
from backend.app.parquet_store import ParquetError, ParquetStore
from backend.app.storage import (
    PROTECTED_FILES,
    _is_protected,
    perform_cleanup,
    storage_report,
)

AUTH = {"x-session-token": "test-secret"}
STEP = 60_000
BASE = (1_700_000_100_000 // STEP) * STEP
RECEIVED = datetime.fromtimestamp((BASE + 10 * STEP) / 1000, tz=timezone.utc)
HUGE_RESERVE = 1024 ** 6  # більше за будь-який реальний диск


def _candle(open_time: int, close: str = "100") -> dict:
    return {
        "open_time_ms": open_time,
        "close_time_ms": open_time + STEP - 1,
        "open": "99", "high": "105", "low": "95", "close": close, "volume": "10",
    }


def _seed(tmp_path, symbol="BTCUSDT"):
    store = HistoryStore(tmp_path)
    store.append_candles(
        symbol, "1m",
        [_candle(BASE + i * STEP, close=str(100 + i)) for i in range(3)],
        received_at=RECEIVED,
    )
    return store, ParquetStore(store, tmp_path)


def _age_old(path, seconds=7200):
    old = time.time() - seconds
    os.utime(path, (old, old))


# --- резерв вільного місця ---------------------------------------------------

def test_reserve_blocks_history_append(tmp_path):
    store = HistoryStore(tmp_path, min_free_bytes=HUGE_RESERVE)
    with pytest.raises(HistoryError, match="резерву"):
        store.append_candles("BTCUSDT", "1m", [_candle(BASE)], received_at=RECEIVED)
    assert store.status()["total_candles"] == 0
    assert not (tmp_path / "history" / "BTCUSDT_1m.jsonl").exists()


def test_status_reports_reserve_and_budget(tmp_path):
    store, _parquet = _seed(tmp_path)
    status = store.status()
    assert status["min_free_bytes"] > 0
    assert status["free_bytes"] is not None and status["free_bytes"] > 0
    assert status["reserve_ok"] is True
    assert status["budget_used_pct"] is not None and status["budget_used_pct"] < 100


def test_reserve_blocks_parquet_export_but_keeps_jsonl(tmp_path):
    _store, _parquet = _seed(tmp_path)
    strict = HistoryStore(tmp_path, min_free_bytes=HUGE_RESERVE)
    parquet = ParquetStore(strict, tmp_path)
    with pytest.raises(ParquetError, match="резерву"):
        parquet.export("BTCUSDT", "1m")
    # JSONL-джерело не постраждало: читається як раніше.
    assert strict.candle_count("BTCUSDT", "1m") == 3


# --- очистка: лише похідні дані ----------------------------------------------

def _data_dir_with_junk(tmp_path):
    store, parquet = _seed(tmp_path, "BTCUSDT")
    _s2, parquet2 = _seed(tmp_path, "SOLUSDT")
    parquet.export("BTCUSDT", "1m")
    parquet2.export("SOLUSDT", "1m")

    # Датасет закріплює лише BTC Parquet (SHA у маніфесті).
    datasets = tmp_path / "datasets"
    datasets.mkdir(exist_ok=True)
    (datasets / "dataset_test.json").write_text(json.dumps({
        "format": "crypto-ai-scalper-dataset-v1",
        "series": [{"symbol": "BTCUSDT", "interval": "1m", "sha256": "pinned"}],
    }), encoding="utf-8")

    # Осиротілий Parquet: файлу серії в історії немає.
    orphan = tmp_path / "history_parquet" / "ETHUSDT_1m.parquet"
    orphan.write_bytes(b"orphan-bytes")
    manifest_path = tmp_path / "history_parquet" / "parquet_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["files"]["ETHUSDT_1m"] = {
        "symbol": "ETHUSDT", "interval": "1m", "rows": 1,
        "bytes": len(b"orphan-bytes"), "sha256": "x", "source_sha256": "y",
        "exported_at": "2026-01-01T00:00:00+00:00", "checksum_ok": True, "stale": False,
    }
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    # Старі .tmp (планові) і свіжий .tmp (живий запис — не чіпати).
    old_tmp = tmp_path / "history" / "manifest.json.tmp"
    old_tmp.write_text("stale", encoding="utf-8")
    _age_old(old_tmp)
    fresh_tmp = tmp_path / "history_parquet" / "SOLUSDT_1m.parquet.tmp"
    fresh_tmp.write_text("in-progress", encoding="utf-8")

    # Захищене: фінанси та службові стани (включно з .tmp у журналі).
    journal_dir = tmp_path / "prediction_journal"
    journal_dir.mkdir()
    (journal_dir / "predictions.jsonl").write_text("{}\n", encoding="utf-8")
    protected_tmp = journal_dir / "predictions.jsonl.tmp"
    protected_tmp.write_text("stale", encoding="utf-8")
    _age_old(protected_tmp)
    (tmp_path / "paper_cycle.json").write_text("{}", encoding="utf-8")
    (tmp_path / "paper-ledger.sqlite3").write_bytes(b"ledger")
    (tmp_path / "order_states.json").write_text("{}", encoding="utf-8")
    snapshots = tmp_path / "snapshots"
    snapshots.mkdir()
    (snapshots / "snap.sqlite3").write_bytes(b"snap")
    return store, parquet


def test_cleanup_removes_only_derived_and_keeps_pinned(tmp_path):
    store, parquet = _data_dir_with_junk(tmp_path)
    report = perform_cleanup(tmp_path, store, parquet)
    assert report["applied"] is True
    assert report["deleted_files"] >= 2  # старий .tmp + осиротілий Parquet

    # Видалено: старий tmp і осиротілий Parquet (+ запис маніфесту).
    assert not (tmp_path / "history" / "manifest.json.tmp").exists()
    assert not (tmp_path / "history_parquet" / "ETHUSDT_1m.parquet").exists()
    manifest = json.loads(
        (tmp_path / "history_parquet" / "parquet_manifest.json").read_text(encoding="utf-8"))
    assert "ETHUSDT_1m" not in manifest["files"]

    # НЕ чіпано: свіжий .tmp, закріплений і незакріплений Parquet (без прапора),
    # JSONL-історія, усі фінансові/службові файли.
    assert (tmp_path / "history_parquet" / "SOLUSDT_1m.parquet.tmp").exists()
    assert (tmp_path / "history_parquet" / "BTCUSDT_1m.parquet").exists()
    assert (tmp_path / "history_parquet" / "SOLUSDT_1m.parquet").exists()
    assert (tmp_path / "history" / "BTCUSDT_1m.jsonl").exists()
    assert (tmp_path / "prediction_journal" / "predictions.jsonl").exists()
    assert (tmp_path / "prediction_journal" / "predictions.jsonl.tmp").exists()
    assert (tmp_path / "paper_cycle.json").exists()
    assert (tmp_path / "paper-ledger.sqlite3").exists()
    assert (tmp_path / "order_states.json").exists()
    assert (tmp_path / "snapshots" / "snap.sqlite3").exists()
    assert (tmp_path / "datasets" / "dataset_test.json").exists()

    # З прапором: незакріплений SOL Parquet зникає, закріплений BTC — лишається.
    report2 = perform_cleanup(tmp_path, store, parquet, include_unpinned_parquet=True)
    assert report2["deleted_files"] >= 1
    assert not (tmp_path / "history_parquet" / "SOLUSDT_1m.parquet").exists()
    assert (tmp_path / "history_parquet" / "BTCUSDT_1m.parquet").exists()
    assert (tmp_path / "history" / "SOLUSDT_1m.jsonl").exists()  # джерело ціле


def test_cleanup_plan_never_includes_protected_paths(tmp_path):
    store, parquet = _data_dir_with_junk(tmp_path)
    report = storage_report(tmp_path, store, parquet, include_unpinned_parquet=True)
    planned = [f["path"] for c in report["cleanup"]["categories"] for f in c["files"]]
    for rel in planned:
        path = tmp_path / rel
        assert not _is_protected(tmp_path, path), rel
        assert not rel.endswith(".jsonl") and not rel.endswith(".sqlite3"), rel
        assert Path(rel).name not in PROTECTED_FILES, rel
        assert "prediction_journal" not in rel and "snapshots" not in rel, rel
    assert report["used_bytes"] > 0
    assert report["reserve_ok"] is True
    assert "ніколи" in report["protected_note"]


def test_is_protected_outside_data_dir(tmp_path):
    assert _is_protected(tmp_path, tmp_path.parent / "elsewhere" / "x.tmp") is True
    assert _is_protected(tmp_path, tmp_path / "history" / "manifest.json.tmp") is False


# --- API ---------------------------------------------------------------------

@pytest.fixture()
def storage_client(tmp_path, monkeypatch):
    monkeypatch.setenv("SESSION_TOKEN", "test-secret")
    monkeypatch.setenv("CRYPTO_AI_SCALPER_DATA_DIR", str(tmp_path / "user-data"))
    monkeypatch.setattr(main_module, "_history_store", None)
    monkeypatch.setattr(main_module, "_parquet_store", None)
    monkeypatch.setattr(main_module, "_dataset_store", None)
    return tmp_path / "user-data"


def test_storage_endpoints_dry_run_then_apply(tmp_path, storage_client):
    data_dir = storage_client

    async def scenario():
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test",
                               headers=AUTH) as client:
            report = await client.get("/api/system/storage")
            assert report.status_code == 200, report.text
            payload = report.json()
            assert payload["budget_bytes"] > 0
            assert payload["used_bytes"] == 0
            assert payload["cleanup"]["total_reclaimable_bytes"] == 0

            dry = await client.post("/api/system/storage/cleanup", json={})
            assert dry.status_code == 200 and "applied" not in dry.json()

            bad = await client.post("/api/system/storage/cleanup",
                                    json={"apply": "yes"})
            assert bad.status_code == 422

            # Сміття, яке очистка має прибрати через API.
            (data_dir / "history").mkdir(parents=True, exist_ok=True)
            junk = data_dir / "history" / "manifest.json.tmp"
            junk.write_text("stale", encoding="utf-8")
            _age_old(junk)
            applied = await client.post("/api/system/storage/cleanup",
                                        json={"apply": True})
            assert applied.status_code == 200, applied.text
            assert applied.json()["deleted_files"] == 1
            assert not junk.exists()

    asyncio.run(scenario())
