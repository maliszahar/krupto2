"""Stage 07 step 2: Parquet export of the JSONL history (derived artifact).

JSONL stays the exact source of truth; Parquet files must round-trip the
stored candles, carry the source SHA-256, go stale when JSONL moves on,
and refuse to load when their bytes no longer match the manifest.
"""
from datetime import datetime, timezone
from pathlib import Path

import pyarrow.parquet as pq
import pytest

from backend.app.history import HistoryError, HistoryStore
from backend.app.parquet_store import ParquetError, ParquetStore, pylist_columns

STEP = 60_000
BASE = (1_700_000_100_000 // STEP) * STEP
RECEIVED = datetime.fromtimestamp((BASE + 10 * STEP) / 1000, tz=timezone.utc)


def _candle(open_time: int, close: str = "100", volume: str = "10") -> dict:
    return {
        "open_time_ms": open_time,
        "close_time_ms": open_time + STEP - 1,
        "open": "99", "high": "105", "low": "95", "close": close, "volume": volume,
    }


def _seeded(tmp_path):
    store = HistoryStore(tmp_path)
    store.append_candles(
        "BTCUSDT", "1m",
        [_candle(BASE + i * STEP, close=str(100 + i)) for i in range(3)],
        received_at=RECEIVED,
    )
    return store, ParquetStore(store, tmp_path)


def test_export_writes_parquet_round_trip_and_manifest(tmp_path):
    store, parquet = _seeded(tmp_path)
    entry = parquet.export("BTCUSDT", "1m")
    assert entry["rows"] == 3
    assert entry["bytes"] > 0
    assert entry["source_sha256"] == store.file_sha256("BTCUSDT", "1m")

    path = tmp_path / "history_parquet" / "BTCUSDT_1m.parquet"
    assert path.exists()
    table = pq.read_table(path)
    assert table.column_names == [
        "open_time_ms", "close_time_ms", "open", "high", "low", "close", "volume", "received_at",
    ]
    assert table.column("open_time_ms").to_pylist() == [BASE, BASE + STEP, BASE + 2 * STEP]
    assert table.column("close").to_pylist() == [100.0, 101.0, 102.0]
    assert table.column("volume").to_pylist() == [10.0, 10.0, 10.0]
    # received_at = available_at: UTC timestamps equal to the receive moment.
    received = table.column("received_at").to_pylist()
    assert received[0].tzinfo is not None
    assert int(received[0].timestamp() * 1000) == int(RECEIVED.timestamp() * 1000)
    metadata = table.schema.metadata
    assert metadata[b"crypto-ai-scalper.symbol"] == b"BTCUSDT"
    assert metadata[b"crypto-ai-scalper.source_sha256"] == entry["source_sha256"].encode()

    status = parquet.status()
    item = next(e for e in status["entries"] if e["symbol"] == "BTCUSDT" and e["interval"] == "1m")
    assert item["rows"] == 3
    assert item["checksum_ok"] is True
    assert item["stale"] is False
    assert status["files"] == 1
    assert status["all_checksums_ok"] is True


def test_export_empty_series_errors_and_export_many_skips(tmp_path):
    store, parquet = _seeded(tmp_path)
    with pytest.raises(ParquetError, match="Немає збережених свічок"):
        parquet.export("ETHUSDT", "1m")

    report = parquet.export_many(["BTCUSDT", "ETHUSDT"], "1m")
    assert [item["symbol"] for item in report["results"]] == ["BTCUSDT"]
    assert [item["symbol"] for item in report["skipped"]] == ["ETHUSDT"]
    assert report["failed"] == []


def test_status_goes_stale_after_jsonl_append_and_load_refuses_tampering(tmp_path):
    store, parquet = _seeded(tmp_path)
    parquet.export("BTCUSDT", "1m")

    # Нова свічка в JSONL → Parquet застарів, доки не переекспортувати.
    store.append_candles("BTCUSDT", "1m", [_candle(BASE + 3 * STEP)], received_at=RECEIVED)
    status = parquet.status()
    item = next(e for e in status["entries"] if e["symbol"] == "BTCUSDT" and e["interval"] == "1m")
    assert item["stale"] is True
    assert status["stale_files"] == 1
    assert item["rows_behind"] == 1
    assert status["stale_rows_behind"] == 1

    # Переекспорт знімає застарілість; load() віддає перевірену таблицю.
    parquet.export("BTCUSDT", "1m")
    table = parquet.load("BTCUSDT", "1m")
    assert table.num_rows == 4

    # Підміна байтів файлу ловиться контрольною сумою в load() і в статусі.
    # DIAG-001h: статус іде точним піном (size+mtime_ns із маніфесту) —
    # підміна зі збереженим stat статус свідомо не бачить (налаштування
    # довіри як у DIAG-001e), але верифіковане читання хешує завжди.
    # Звичайний перезапис змінює mtime — тут імітуємо його явно.
    import os
    path = tmp_path / "history_parquet" / "BTCUSDT_1m.parquet"
    raw = bytearray(path.read_bytes())
    raw[10] ^= 0xFF
    path.write_bytes(bytes(raw))
    stat_result = path.stat()
    os.utime(path, ns=(stat_result.st_atime_ns, stat_result.st_mtime_ns + 2_000_000_000))
    with pytest.raises(ParquetError, match="Контрольна сума"):
        parquet.load("BTCUSDT", "1m")
    item = next(e for e in parquet.status()["entries"]
                if e["symbol"] == "BTCUSDT" and e["interval"] == "1m")
    assert item["checksum_ok"] is False


def test_export_validation_and_disk_budget(tmp_path):
    store, parquet = _seeded(tmp_path)
    with pytest.raises(ParquetError, match="USDT-пара"):
        parquet.export("BTCUSD", "1m")
    with pytest.raises(ParquetError, match="інтервал"):
        parquet.export("BTCUSDT", "30m")

    # Бюджет диска спільний із JSONL: мізерний ліміт відхиляє експорт
    # і прибирає щойно написаний файл (JSONL не чіпається).
    tiny_dir = tmp_path / "tiny"
    HistoryStore(tiny_dir).append_candles("BTCUSDT", "1m", [_candle(BASE)], received_at=RECEIVED)
    tiny = HistoryStore(tiny_dir, disk_limit_bytes=1)
    tiny_parquet = ParquetStore(tiny, tiny_dir)
    with pytest.raises(ParquetError, match="бюджет диска"):
        tiny_parquet.export("BTCUSDT", "1m")
    assert not (tmp_path / "tiny" / "history_parquet" / "BTCUSDT_1m.parquet").exists()
    assert tiny.watermark("BTCUSDT", "1m") == BASE


def test_read_records_and_file_sha256(tmp_path):
    store, _parquet = _seeded(tmp_path)
    records = store.read_records("BTCUSDT", "1m")
    assert [r["open_time_ms"] for r in records] == [BASE, BASE + STEP, BASE + 2 * STEP]
    assert records[0]["received_at"]  # provenance збережено для available_at
    assert store.file_sha256("BTCUSDT", "1m")
    assert store.file_sha256("ETHUSDT", "1m") is None
    with pytest.raises(HistoryError, match="USDT-пара"):
        store.read_records("BTC", "1m")
    assert Path(tmp_path, "history").exists()


def test_pylist_columns_avoids_pyarrow_tz_localization(tmp_path):
    """Windows without tzdata: pyarrow to_pylist() on tz-aware timestamps
    raises "The zoneinfo module or pytz package must be installed"
    (root cause of every dataset series failing on the user's PC).
    pylist_columns casts to int64 instead and rebuilds aware UTC values."""
    import pyarrow as pa

    precise = datetime(2026, 12, 23, 21, 56, 30, 123456, tzinfo=timezone.utc)
    table = pa.table(
        {
            "open_time_ms": pa.array([BASE, BASE + STEP], type=pa.int64()),
            "received_at": pa.array([precise, None], type=pa.timestamp("us", tz="UTC")),
        }
    )
    columns = pylist_columns(table)
    assert columns["open_time_ms"] == [BASE, BASE + STEP]
    assert columns["received_at"] == [precise, None]
    assert columns["received_at"][0].tzinfo is not None


def test_load_missing_interval_names_available_intervals(tmp_path):
    """0.1.52: load() for a missing interval lists the symbol's real ones."""
    _store, parquet = _seeded(tmp_path)
    parquet.export("BTCUSDT", "1m")
    with pytest.raises(ParquetError, match="наявні інтервали BTCUSDT: 1m"):
        parquet.load("BTCUSDT", "5m")
