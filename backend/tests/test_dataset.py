"""Stage 07 step 3 (DATA-003): dataset validation/build over Parquet.

The JSONL store already refuses bad candles at append time, so INVALID
verdicts here are defense-in-depth (tampered/hand-edited Parquet or
future sources) — covered by feeding synthetic columns straight into
the pure validator. Build-level tests use real seeded Parquet.
"""
import json
from datetime import datetime, timezone

import pytest

from backend.app.dataset import DatasetError, DatasetStore, validate_columns
from backend.app.history import HistoryStore
from backend.app.parquet_store import ParquetStore

STEP = 60_000
BASE = (1_700_000_100_000 // STEP) * STEP
RECEIVED = datetime.fromtimestamp((BASE + 20 * STEP) / 1000, tz=timezone.utc)
RECEIVED_LATER = datetime.fromtimestamp((BASE + 30 * STEP) / 1000, tz=timezone.utc)


def _candle(open_time: int, close: str = "100") -> dict:
    return {
        "open_time_ms": open_time,
        "close_time_ms": open_time + STEP - 1,
        "open": "99", "high": "105", "low": "95", "close": close, "volume": "10",
    }


def _seeded(tmp_path, *, gap=False):
    store = HistoryStore(tmp_path)
    offsets = [0, 1, 3] if gap else [0, 1, 2]
    store.append_candles(
        "BTCUSDT", "1m",
        [_candle(BASE + i * STEP, close=str(100 + i)) for i in offsets],
        received_at=RECEIVED,
    )
    parquet = ParquetStore(store, tmp_path)
    parquet.export("BTCUSDT", "1m")
    return store, parquet


def _columns(*, opens=None, closes=None, ohlc=None, received=None, volumes=None):
    opens = opens if opens is not None else [BASE, BASE + STEP, BASE + 2 * STEP]
    rows = len(opens)
    ohlc = ohlc or [(99.0, 105.0, 95.0, 100.0)] * rows
    received_ms = int(RECEIVED.timestamp() * 1000)
    return {
        "open_time_ms": opens,
        "close_time_ms": closes if closes is not None else [o + STEP - 1 for o in opens],
        "open": [r[0] for r in ohlc], "high": [r[1] for r in ohlc],
        "low": [r[2] for r in ohlc], "close": [r[3] for r in ohlc],
        "volume": volumes if volumes is not None else [10.0] * rows,
        "received_at": received if received is not None else [received_ms] * rows,
    }


# -- pure validator ---------------------------------------------------------

def test_validator_ok_for_clean_series():
    result = validate_columns("BTCUSDT", "1m", _columns())
    assert result["status"] == "OK"
    assert result["rows"] == 3
    assert result["missing_steps"] == 0
    assert result["coverage_pct"] == 100.0
    assert result["issues"] == []


def test_validator_degraded_for_gap():
    cols = _columns(opens=[BASE, BASE + STEP, BASE + 3 * STEP])
    result = validate_columns("BTCUSDT", "1m", cols)
    assert result["status"] == "DEGRADED"
    assert result["missing_steps"] == 1
    assert result["expected_rows"] == 4
    assert result["coverage_pct"] == 75.0


@pytest.mark.parametrize("mutate, code", [
    (lambda c: c["high"].__setitem__(0, 90.0), "ohlc_range"),
    (lambda c: c["close"].__setitem__(1, float("nan")), "non_finite"),
    (lambda c: c["volume"].__setitem__(0, -1.0), "bad_volume"),
    (lambda c: c["open"].__setitem__(0, 0.0), "bad_price"),
    (lambda c: c["close_time_ms"].__setitem__(0, c["close_time_ms"][0] + STEP), "close_time_mismatch"),
    (lambda c: c["received_at"].__setitem__(0, c["open_time_ms"][0]), "received_before_close"),
    (lambda c: c["received_at"].__setitem__(0, None), "missing_received_at"),
    (lambda c: c["open_time_ms"].__setitem__(1, c["open_time_ms"][0]), "non_monotonic"),
    (lambda c: c["open_time_ms"].__setitem__(1, c["open_time_ms"][1] + 1000), "irregular_spacing"),
])
def test_validator_invalid_cases(mutate, code):
    cols = _columns()
    mutate(cols)
    result = validate_columns("BTCUSDT", "1m", cols)
    assert result["status"] == "INVALID", result
    assert result["issue_counts"][code] >= 1


def test_validator_missing_column_is_invalid():
    cols = _columns()
    del cols["volume"]
    result = validate_columns("BTCUSDT", "1m", cols)
    assert result["status"] == "INVALID"
    assert any("volume" in text for text in result["issues"])


# -- build / status -----------------------------------------------------------

def test_build_ok_pins_versioned_manifest_and_is_deterministic(tmp_path):
    _store, parquet = _seeded(tmp_path)
    datasets = DatasetStore(parquet, tmp_path)

    report = datasets.build(["BTCUSDT"], "1m", single=True)
    assert report["status"] == "OK"
    assert report["ok_count"] == 1
    assert report["total_rows"] == 3
    assert report["total_feature_rows"] == 0  # 3 бари — усередині прогріву ознак
    series = report["series"][0]
    assert series["features"]["rows_total"] == 3
    assert len(series["features"]["names"]) == 11
    assert series["sha256"] == parquet.manifest_entry("BTCUSDT", "1m")["sha256"]
    assert series["source_sha256"]

    path = tmp_path / "datasets" / f"dataset_{report['dataset_id']}.json"
    assert path.exists()
    on_disk = json.loads(path.read_text(encoding="utf-8"))
    assert on_disk["dataset_id"] == report["dataset_id"]

    again = datasets.build(["BTCUSDT"], "1m", single=True)
    assert again["dataset_id"] == report["dataset_id"]  # same content → same id

    status = datasets.status()
    assert status["count"] == 1
    assert status["datasets"][0]["status"] == "OK"


def test_build_degraded_when_gap(tmp_path):
    _store, parquet = _seeded(tmp_path, gap=True)
    datasets = DatasetStore(parquet, tmp_path)
    report = datasets.build(["BTCUSDT"], "1m", single=True)
    assert report["status"] == "DEGRADED"
    assert report["total_missing_steps"] == 1
    assert report["series"][0]["coverage_pct"] == 75.0
    # DIAG-001r (0.2.88): серія з прогалиною названа на ймення.
    assert report["first_degraded"] == [
        {"symbol": "BTCUSDT", "interval": "1m", "missing_steps": 1, "rows": 3}
    ]
    entry = datasets.status()["datasets"][0]
    assert entry["degraded_series"][0]["symbol"] == "BTCUSDT"
    assert entry["first_degraded"][0]["missing_steps"] == 1


def test_build_as_of_excludes_rows_received_later(tmp_path):
    store, parquet = _seeded(tmp_path)
    # Четверта свічка, отримана пізніше: зріз «як було на RECEIVED» її не бачить.
    store.append_candles("BTCUSDT", "1m", [_candle(BASE + 3 * STEP)], received_at=RECEIVED_LATER)
    parquet.export("BTCUSDT", "1m")
    datasets = DatasetStore(parquet, tmp_path)

    as_of_ms = int(RECEIVED.timestamp() * 1000)
    report = datasets.build(["BTCUSDT"], "1m", as_of_ms=as_of_ms, single=True)
    series = report["series"][0]
    assert series["rows"] == 3
    assert series["excluded_after_as_of"] == 1
    assert series["last_open_time_ms"] == BASE + 2 * STEP
    assert report["total_excluded_after_as_of"] == 1
    assert report["status"] == "OK"  # зріз сам по собі безперервний; виключення чесно пораховані


def test_build_single_missing_parquet_errors(tmp_path):
    store = HistoryStore(tmp_path)
    parquet = ParquetStore(store, tmp_path)
    datasets = DatasetStore(parquet, tmp_path)
    with pytest.raises(DatasetError, match="відсутній|експортуйте"):
        datasets.build(["BTCUSDT"], "1m", single=True)


def test_build_all_missing_everything_errors(tmp_path):
    store = HistoryStore(tmp_path)
    parquet = ParquetStore(store, tmp_path)
    datasets = DatasetStore(parquet, tmp_path)
    with pytest.raises(DatasetError, match="Немає жодної серії"):
        datasets.build(["BTCUSDT", "ETHUSDT"], "1m")


def test_build_all_tampered_series_is_error_not_silent(tmp_path):
    _store, parquet = _seeded(tmp_path)
    path = tmp_path / "history_parquet" / "BTCUSDT_1m.parquet"
    data = bytearray(path.read_bytes())
    data[-10] ^= 0xFF
    path.write_bytes(bytes(data))

    datasets = DatasetStore(parquet, tmp_path)
    # ETHUSDT теж додаємо справжню серію, щоб збірка мала хоч одну валідну.
    store = _store
    store.append_candles("ETHUSDT", "1m", [_candle(BASE + i * STEP) for i in range(2)],
                         received_at=RECEIVED)
    parquet.export("ETHUSDT", "1m")

    report = datasets.build(["BTCUSDT", "ETHUSDT"], "1m")
    by_symbol = {s["symbol"]: s for s in report["series"]}
    assert by_symbol["BTCUSDT"]["status"] == "ERROR"
    assert "Контрольна сума" in by_symbol["BTCUSDT"]["issues"][0]
    assert by_symbol["ETHUSDT"]["status"] == "OK"
    assert report["status"] == "INCOMPLETE"
    assert report["error_count"] == 1


def test_build_all_missing_parquet_is_skipped_not_error(tmp_path):
    """0.2.33 (SNDKBUSDT 1h на Windows): монета не тягнеться на одному
    інтервалі — серія автоматично виключається (SKIPPED), датасет лишається
    OK, а не вічно INCOMPLETE із примусовим переекспортом при кожній автоматиці."""
    _store, parquet = _seeded(tmp_path)
    datasets = DatasetStore(parquet, tmp_path)
    report = datasets.build(["BTCUSDT", "ETHUSDT"], "1m")  # ETH без Parquet
    by_symbol = {s["symbol"]: s for s in report["series"]}
    assert by_symbol["BTCUSDT"]["status"] == "OK"
    assert by_symbol["ETHUSDT"]["status"] == "SKIPPED"
    assert "відсутній" in by_symbol["ETHUSDT"]["issues"][0]
    assert report["status"] == "OK"
    assert report["error_count"] == 0
    assert report["skipped_count"] == 1
    assert report["first_skipped"][0]["symbol"] == "ETHUSDT"
    entry = datasets.status()["datasets"][0]
    assert entry["skipped_count"] == 1
    assert entry["first_skipped"][0]["symbol"] == "ETHUSDT"
    assert entry["error_count"] == 0


def test_build_rejects_bad_symbol_and_interval(tmp_path):
    store, parquet = _seeded(tmp_path)
    datasets = DatasetStore(parquet, tmp_path)
    with pytest.raises(DatasetError, match="USDT-пара"):
        datasets.build(["BTC"], "1m", single=True)
    with pytest.raises(DatasetError, match="інтервал"):
        datasets.build(["BTCUSDT"], "30m", single=True)


def test_build_reports_feature_completeness_on_longer_series(tmp_path):
    store = HistoryStore(tmp_path)
    longer = []
    for i in range(30):
        candle = _candle(BASE + i * STEP, close=str(100 + i))
        candle["high"] = str(102 + i)  # тримати OHLC межі при зростаючому close
        candle["volume"] = str(10 + (i % 5))  # сталий обсяг → vol_z_20 завжди None (std=0)
        longer.append(candle)
    # RECEIVED = BASE+20 кроків: свічки 20..29 були б «ще формуються» — беремо пізніший момент.
    received_later = datetime.fromtimestamp((BASE + 40 * STEP) / 1000, tz=timezone.utc)
    store.append_candles("BTCUSDT", "1m", longer, received_at=received_later)
    parquet = ParquetStore(store, tmp_path)
    parquet.export("BTCUSDT", "1m")
    datasets = DatasetStore(parquet, tmp_path)

    report = datasets.build(["BTCUSDT"], "1m", single=True)
    series = report["series"][0]
    assert series["status"] == "OK"
    assert series["features"]["rows_complete"] == 5  # 30 барів мінус прогрів до 25
    assert report["total_feature_rows"] == 5
    status = datasets.status()
    assert status["datasets"][0]["total_feature_rows"] == 5


def test_validator_rejects_off_grid_open_times():
    # AUD-08: зсув на :30 (30000 мс) при кроці 60000 — поза сіткою, INVALID.
    cols = _columns(opens=[BASE + 30_000 + i * STEP for i in range(3)],
                    closes=[BASE + 30_000 + i * STEP + STEP - 1 for i in range(3)])
    result = validate_columns("BTCUSDT", "1m", cols)
    assert result["status"] == "INVALID"
    assert result["issue_counts"]["off_grid"] == 3


def test_build_isolates_series_whose_feature_step_fails(tmp_path, monkeypatch):
    """0.1.43: one bad series -> ERROR row; the whole build must not 500."""
    import backend.app.dataset as dataset_module
    from backend.app.features import FeatureError

    store, parquet = _seeded(tmp_path)

    def poisoned_candle(open_time: int, close: int) -> dict:
        return {
            "open_time_ms": open_time,
            "close_time_ms": open_time + STEP - 1,
            "open": str(close - 1), "high": str(close + 105),
            "low": str(close - 95), "close": str(close), "volume": "10",
        }

    store.append_candles(
        "ETHUSDT", "1m",
        [poisoned_candle(BASE + i * STEP, 2_000_000_000 + i) for i in range(3)],
        received_at=RECEIVED,
    )
    parquet.export("ETHUSDT", "1m")

    original = dataset_module.compute_features

    def flaky(columns, step_ms=None, **_kw):
        if columns["close"] and float(columns["close"][0]) > 10 ** 9:
            raise FeatureError("отруєна серія")
        return original(columns, step_ms=step_ms)

    monkeypatch.setattr(dataset_module, "compute_features", flaky)
    datasets = DatasetStore(parquet, tmp_path)

    # DOGEUSDT (немає Parquet) іде першим у списку цілей -- first_errors
    # все одно має назвати отруєну ETHUSDT, а не відсутню серію (0.1.45).
    report = datasets.build(["DOGEUSDT", "BTCUSDT", "ETHUSDT"], "1m")
    by_symbol = {s["symbol"]: s for s in report["series"]}
    assert by_symbol["BTCUSDT"]["status"] == "OK"
    assert by_symbol["ETHUSDT"]["status"] == "ERROR"
    assert "отруєна серія" in by_symbol["ETHUSDT"]["issues"][0]
    assert report["first_errors"][0]["symbol"] == "ETHUSDT"
    assert "отруєна серія" in report["first_errors"][0]["issue"]
    status_entry = datasets.status()["datasets"][0]
    assert status_entry["first_errors"][0]["symbol"] == "ETHUSDT"
    assert "отруєна серія" in status_entry["first_errors"][0]["issue"]

    with pytest.raises(DatasetError, match="отруєна серія"):
        datasets.build(["ETHUSDT"], "1m", single=True)


def test_build_no_surviving_series_names_first_reasons(tmp_path, monkeypatch):
    """0.1.44: the no-series error must carry per-series reasons to the UI."""
    import backend.app.dataset as dataset_module
    from backend.app.features import FeatureError

    _store, parquet = _seeded(tmp_path)

    def always_fails(columns, step_ms=None, **_kw):
        raise FeatureError("отруєна серія")

    monkeypatch.setattr(dataset_module, "compute_features", always_fails)
    datasets = DatasetStore(parquet, tmp_path)
    with pytest.raises(DatasetError) as caught:
        datasets.build(["BTCUSDT"], "1m")
    message = str(caught.value)
    assert "Немає жодної серії" in message
    assert "BTCUSDT" in message
    assert "отруєна серія" in message


def test_build_wrong_interval_names_available_exports(tmp_path):
    """0.1.52: exporting only 1m but building 5m must say so plainly."""
    _store, parquet = _seeded(tmp_path)  # BTCUSDT 1m exported
    datasets = DatasetStore(parquet, tmp_path)
    with pytest.raises(DatasetError) as caught:
        datasets.build(["BTCUSDT"], "5m")
    message = str(caught.value)
    assert "інтервалу 5m" in message
    assert "наявні експорти: 1m" in message
    assert "Експорт у Parquet (5m)" in message


def test_build_records_triple_barrier_label_totals(tmp_path):
    store = HistoryStore(tmp_path)
    candles = []
    for i in range(80):
        candle = _candle(BASE + i * STEP, close=str(100 + i))
        candle["high"] = str(102 + i)
        candle["volume"] = str(10 + (i % 5))
        candles.append(candle)
    received_later = datetime.fromtimestamp((BASE + 100 * STEP) / 1000, tz=timezone.utc)
    store.append_candles("BTCUSDT", "1m", candles, received_at=received_later)
    parquet = ParquetStore(store, tmp_path)
    parquet.export("BTCUSDT", "1m")
    datasets = DatasetStore(parquet, tmp_path)

    report = datasets.build(["BTCUSDT"], "1m", single=True)
    series = report["series"][0]
    labels = series["labels"]
    assert labels["version"] == "triple-barrier-v1"
    assert labels["rows_total"] == 80
    assert labels["labeled_rows"] > 0
    assert labels["labeled_rows"] + sum(labels["excluded"].values()) == 80
    assert sum(labels["counts"].values()) == labels["labeled_rows"]
    assert report["label_version"] == "triple-barrier-v1"
    assert report["label_params"] == {"tp_mult": 2.0, "sl_mult": 1.0, "vertical_bars": 30}
    assert report["total_labeled_rows"] == labels["labeled_rows"]
    assert report["label_counts"] == labels["counts"]
    assert sum(report["label_counts"].values()) == report["total_labeled_rows"]

    status = datasets.status()
    assert status["datasets"][0]["total_labeled_rows"] == labels["labeled_rows"]
    assert status["datasets"][0]["label_counts"] == labels["counts"]
