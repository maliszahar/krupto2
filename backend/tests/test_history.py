"""Stage 07 step 1: history store invariants (closed-only, dedupe, gaps, checksums)."""
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from backend.app.history import HistoryError, HistoryStore

STEP = 60_000
BASE = 1_700_000_100_000  # aligned to 1m grid: divisible by 60_000? verified below
BASE = (BASE // STEP) * STEP
RECEIVED = datetime.fromtimestamp((BASE + 10 * STEP) / 1000, tz=timezone.utc)


def _candle(open_time: int, close: str = "100", volume: str = "10") -> dict:
    return {
        "open_time_ms": open_time,
        "close_time_ms": open_time + STEP - 1,
        "open": "99", "high": "101", "low": "98", "close": close, "volume": volume,
    }


def _store(tmp_path, **kwargs):
    return HistoryStore(tmp_path, **kwargs)


def test_append_closed_candles_and_status(tmp_path):
    store = _store(tmp_path)
    report = store.append_candles(
        "BTCUSDT", "1m",
        [_candle(BASE), _candle(BASE + STEP), _candle(BASE + 2 * STEP)],
        received_at=RECEIVED,
    )
    assert report.added == 3
    assert report.skipped_forming == 0
    status = store.status()
    entry = next(item for item in status["entries"]
                 if item["symbol"] == "BTCUSDT" and item["interval"] == "1m")
    assert entry["candles"] == 3
    assert entry["first_open_time_ms"] == BASE
    assert entry["last_open_time_ms"] == BASE + 2 * STEP
    assert entry["gaps_total"] == 0
    assert entry["checksum_ok"] is True
    assert status["total_candles"] == 3
    assert store.watermark("BTCUSDT", "1m") == BASE + 2 * STEP


def test_forming_candle_is_never_stored(tmp_path):
    store = _store(tmp_path)
    future = BASE + 20 * STEP  # close_time >= received -> still forming at RECEIVED
    report = store.append_candles("BTCUSDT", "1m", [_candle(future)], received_at=RECEIVED)
    assert report.added == 0
    assert report.skipped_forming == 1
    assert store.watermark("BTCUSDT", "1m") is None


def test_duplicates_and_conflicts_keep_first_record(tmp_path):
    store = _store(tmp_path)
    store.append_candles("BTCUSDT", "1m", [_candle(BASE, close="100")], received_at=RECEIVED)
    report = store.append_candles(
        "BTCUSDT", "1m",
        [_candle(BASE, close="100"), _candle(BASE, close="100.5")],  # identical, then conflicting
        received_at=RECEIVED,
    )
    assert report.added == 0
    assert report.duplicates == 1
    assert report.conflicts == 1
    lines = (tmp_path / "history" / "BTCUSDT_1m.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    assert json.loads(lines[0])["close"] == "100"  # перший запис перемагає


def test_gaps_are_detected_and_reported(tmp_path):
    store = _store(tmp_path)
    store.append_candles(
        "ETHUSDT", "1m",
        [_candle(BASE), _candle(BASE + STEP), _candle(BASE + 3 * STEP)],
        received_at=RECEIVED,
    )
    entry = next(item for item in store.status()["entries"]
                 if item["symbol"] == "ETHUSDT" and item["interval"] == "1m")
    assert entry["gaps_total"] == 1
    assert entry["gaps"] == [BASE + 2 * STEP]


def test_manifest_checksum_detects_tampering(tmp_path):
    store = _store(tmp_path)
    store.append_candles("BTCUSDT", "1m", [_candle(BASE)], received_at=RECEIVED)
    path = tmp_path / "history" / "BTCUSDT_1m.jsonl"
    data = path.read_bytes()
    entry = next(item for item in store.status()["entries"]
                 if item["symbol"] == "BTCUSDT" and item["interval"] == "1m")
    assert entry["sha256"] == hashlib.sha256(data).hexdigest()
    path.write_bytes(data + b'{"tampered":true}\n')
    status = store.status()
    entry = next(item for item in status["entries"]
                 if item["symbol"] == "BTCUSDT" and item["interval"] == "1m")
    assert entry["checksum_ok"] is False
    assert status["all_checksums_ok"] is False


def test_manifest_candle_counts_come_from_manifest(tmp_path):
    # 0.2.29: статуси не повинні вантажити індекси серій заради лічильника.
    store = _store(tmp_path)
    store.append_candles(
        "BTCUSDT", "1m", [_candle(BASE), _candle(BASE + STEP)], received_at=RECEIVED)
    assert store.manifest_candle_counts()["BTCUSDT_1m"] == 2
    store._indexes.clear()
    assert store.manifest_candle_counts()["BTCUSDT_1m"] == 2


def test_disk_limit_refuses_batch_wholesale(tmp_path):
    store = _store(tmp_path, disk_limit_bytes=10)
    with pytest.raises(HistoryError):
        store.append_candles("BTCUSDT", "1m", [_candle(BASE)], received_at=RECEIVED)
    assert not (tmp_path / "history" / "BTCUSDT_1m.jsonl").exists()


def test_off_grid_or_bad_ohlc_rejected(tmp_path):
    store = _store(tmp_path)
    with pytest.raises(HistoryError):
        store.append_candles("BTCUSDT", "1m", [_candle(BASE + 1)], received_at=RECEIVED)
    bad = _candle(BASE)
    bad["high"] = "1"  # high below open/close range
    with pytest.raises(HistoryError):
        store.append_candles("BTCUSDT", "1m", [bad], received_at=RECEIVED)


def test_corrupt_manifest_raises_instead_of_reset(tmp_path):
    store = _store(tmp_path)
    store.append_candles("BTCUSDT", "1m", [_candle(BASE)], received_at=RECEIVED)
    Path(tmp_path / "history" / "manifest.json").write_text("{broken", encoding="utf-8")
    with pytest.raises(HistoryError):
        _store(tmp_path).status()


def test_conflicts_survive_restart_and_conflict_only_batches(tmp_path):
    # AUD-14: конфліктна свічка в пакеті без нових записів однаково
    # персистить лічильник; новий екземпляр сховища його бачить.
    store = HistoryStore(tmp_path)
    store.append_candles("BTCUSDT", "1m", [_candle(BASE)], received_at=RECEIVED)
    changed = _candle(BASE, close="101")
    report = store.append_candles("BTCUSDT", "1m", [changed], received_at=RECEIVED)
    assert report.conflicts == 1

    reopened = HistoryStore(tmp_path)
    status_entry = next(
        e for e in reopened.status()["entries"]
        if e["symbol"] == "BTCUSDT" and e["interval"] == "1m"
    )
    assert status_entry["conflicts"] == 1
    # І запис лишився першим (конфлікт не перезаписує).
    assert reopened.read_records("BTCUSDT", "1m")[0]["close"] == "100"


def test_file_sha256_cached_but_invalidated_on_change(tmp_path):
    # AUD-11: повторний виклик без змін — той самий хеш; після допису — новий.
    store = HistoryStore(tmp_path)
    store.append_candles("BTCUSDT", "1m", [_candle(BASE)], received_at=RECEIVED)
    first = store.file_sha256("BTCUSDT", "1m")
    assert first == store.file_sha256("BTCUSDT", "1m")
    store.append_candles("BTCUSDT", "1m", [_candle(BASE + STEP)], received_at=RECEIVED)
    second = store.file_sha256("BTCUSDT", "1m")
    assert second is not None and second != first


def test_status_mtime_pin_survives_restart_without_rehash(tmp_path, monkeypatch):
    # DIAG-001h: після першої повної звірки статус наступних запусків
    # звіряє файл за точним піном із маніфесту (bytes + mtime_ns) без
    # читання; legacy-запис без піна хешується один раз і пін записується.
    store = HistoryStore(tmp_path)
    store.append_candles("BTCUSDT", "1m", [_candle(BASE)], received_at=RECEIVED)
    manifest_path = tmp_path / "history" / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    entry = manifest["files"]["BTCUSDT_1m"]
    assert entry["mtime_ns"] is not None

    # Legacy: прибираємо пін — статус хешує один раз і дописує пін.
    del entry["mtime_ns"]
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    reopened = HistoryStore(tmp_path)
    status_entry = next(
        e for e in reopened.status()["entries"]
        if e["symbol"] == "BTCUSDT" and e["interval"] == "1m"
    )
    assert status_entry["checksum_ok"] is True
    manifest_after = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest_after["files"]["BTCUSDT_1m"]["mtime_ns"] is not None

    # Наступний «рестарт»: жодного читання файла для хешу (пін працює),
    # але зміна вмісту зі зміною size одразу ловиться.
    reads = {"count": 0}
    original = HistoryStore._sha256_of

    def counting(self, path):
        reads["count"] += 1
        return original(self, path)

    monkeypatch.setattr(HistoryStore, "_sha256_of", counting)
    fresh = HistoryStore(tmp_path)
    status_entry = next(
        e for e in fresh.status()["entries"]
        if e["symbol"] == "BTCUSDT" and e["interval"] == "1m"
    )
    assert status_entry["checksum_ok"] is True
    assert reads["count"] == 0
    # file_sha256 так само йде через пін.
    assert fresh.file_sha256("BTCUSDT", "1m") == manifest_after["files"]["BTCUSDT_1m"]["sha256"]
    assert reads["count"] == 0


def test_status_hashing_does_not_block_appends(tmp_path, monkeypatch):
    # DIAG-001i: status() хешує файли БЕЗ лока історії — append свічок
    # графіка не чекає на повну хеш-звірку (раніше тримав _lock, і
    # відповідь свічок зривала 30-с таймаут оболонки на старті).
    import threading
    import time as _time

    store = HistoryStore(tmp_path)
    store.append_candles("BTCUSDT", "1m", [_candle(BASE)], received_at=RECEIVED)
    # Legacy без піна: статус мусить хешувати файл сам.
    manifest_path = tmp_path / "history" / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    del manifest["files"]["BTCUSDT_1m"]["mtime_ns"]
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    original = HistoryStore._sha256_of
    slept = {"done": False}

    def slow(self, path):
        if path.name == "BTCUSDT_1m.jsonl" and not slept["done"]:
            slept["done"] = True
            _time.sleep(1.5)
        return original(self, path)

    monkeypatch.setattr(HistoryStore, "_sha256_of", slow)
    reopened = HistoryStore(tmp_path)
    result = {}

    def run_status():
        result["status"] = reopened.status()

    thread = threading.Thread(target=run_status)
    thread.start()
    _time.sleep(0.3)  # статус уже всередині повільного хешу
    started = _time.monotonic()
    reopened.append_candles("BTCUSDT", "1m", [_candle(BASE + STEP)], received_at=RECEIVED)
    append_elapsed = _time.monotonic() - started
    thread.join(timeout=10)
    assert not thread.is_alive()
    assert slept["done"] is True
    assert append_elapsed < 1.0  # append НЕ чекав на хешування статусу
    entry = next(
        e for e in result["status"]["entries"]
        if e["symbol"] == "BTCUSDT" and e["interval"] == "1m"
    )
    # Знімок статусу — до append (1 свічка); checksum_ok тут не assert'имо:
    # файл змінився під час звірки, тож хеш очікувано не збігся зі знімком.
    assert entry["candles"] == 1
    # Append встиг у manifest під час звірки: пін зі знімка не застосовано
    # поверх нового запису, а нова свічка в історії є.
    assert reopened.watermark("BTCUSDT", "1m") == BASE + STEP


def test_incremental_manifest_digest_matches_file_bytes(tmp_path):
    """DIAG-001k: manifest sha/bytes — з інкрементного хешера індексу;
    після кількох append'ів (і рестарту store) digest == SHA-256 файла,
    а статус звіряється піном без перехешування."""
    store = _store(tmp_path)
    store.append_candles("BTCUSDT", "1m", [_candle(BASE), _candle(BASE + STEP)], received_at=RECEIVED)
    later = datetime.fromtimestamp((BASE + 20 * STEP) / 1000, tz=timezone.utc)
    store.append_candles("BTCUSDT", "1m", [_candle(BASE + 2 * STEP)], received_at=later)
    # рестарт: новий інстанс — хешер стартує від фактичних байтів диска
    reopened = _store(tmp_path)
    reopened.append_candles("BTCUSDT", "1m", [_candle(BASE + 3 * STEP)], received_at=later)
    raw = (tmp_path / "history" / "BTCUSDT_1m.jsonl").read_bytes()
    manifest = json.loads((tmp_path / "history" / "manifest.json").read_text(encoding="utf-8"))
    entry = manifest["files"]["BTCUSDT_1m"]
    assert entry["bytes"] == len(raw)
    assert entry["sha256"] == hashlib.sha256(raw).hexdigest()
    status = reopened.status()
    item = next(e for e in status["entries"] if e["symbol"] == "BTCUSDT" and e["interval"] == "1m")
    assert item["candles"] == 4 and item["checksum_ok"] is True


def test_conflicts_only_refresh_keeps_digest(tmp_path):
    """DIAG-001k: пакет лише з конфліктом (без нових рядків) перераховує
    маніфест із того самого інкрементного хешера — digest не змінюється."""
    store = _store(tmp_path)
    store.append_candles("BTCUSDT", "1m", [_candle(BASE)], received_at=RECEIVED)
    report = store.append_candles("BTCUSDT", "1m", [_candle(BASE, close="101")], received_at=RECEIVED)
    assert report.added == 0 and report.conflicts == 1
    raw = (tmp_path / "history" / "BTCUSDT_1m.jsonl").read_bytes()
    manifest = json.loads((tmp_path / "history" / "manifest.json").read_text(encoding="utf-8"))
    entry = manifest["files"]["BTCUSDT_1m"]
    assert entry["candles"] == 1 and entry["conflicts"] == 1
    assert entry["bytes"] == len(raw)
    assert entry["sha256"] == hashlib.sha256(raw).hexdigest()
