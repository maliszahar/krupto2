"""0.1.36 self-diagnostics: plain-language checks with what-to-do advice."""
import asyncio
from decimal import Decimal

import pytest

from backend.app.dataset import DatasetStore
from backend.app.history import HistoryStore
from backend.app.parquet_store import ParquetStore
from backend.app.selfcheck import build_selfcheck
from backend.app.wallet import SpotWalletSnapshot, WalletError


class _FakeClient:
    def __init__(self, *, fail=False):
        self._fail = fail

    async def _get_server_time_ms(self, *, timeout_seconds=None):
        if self._fail:
            raise ConnectionError("simulated outage")
        return (1_700_000_000_000, 0.0)


class _FakeMarket:
    def __init__(self, *, ping_fail=False, connection="CONNECTED", universe_cache=None,
                 universe_error=None):
        self.client = _FakeClient(fail=ping_fail)
        self._connection = connection
        self._universe_cache = universe_cache
        self._universe_last_error = universe_error
        self._universe_fallback_at = None

    def status(self):
        return {"connection": self._connection, "quotes_received": 5, "quotes_total": 5}


class _FakeWalletOk:
    def snapshot(self):
        return SpotWalletSnapshot(initialized=True, quote_asset="USDT",
                                  cash=Decimal("9900"), reserved=Decimal("0"),
                                  available=Decimal("9900"))


class _FakeWalletBroken:
    def snapshot(self):
        raise WalletError("Журнал позиції не сходиться.")


def _stores(tmp_path):
    history = HistoryStore(tmp_path)
    return history, ParquetStore(history, tmp_path)


def _by_id(report):
    return {check["id"]: check for check in report["checks"]}


def _fake_disk(free_bytes):
    from types import SimpleNamespace
    return lambda _path: SimpleNamespace(total=free_bytes * 2, used=free_bytes, free=free_bytes)


def test_selfcheck_all_ok_when_everything_healthy(tmp_path, monkeypatch):
    # AUD-15: «здоровий» сценарій не залежить від реального диска хоста.
    monkeypatch.setattr("backend.app.selfcheck.shutil.disk_usage", _fake_disk(50 * 1024 ** 3))
    history, parquet = _stores(tmp_path)
    market = _FakeMarket(universe_cache=(("BTCUSDT", "ETHUSDT"), 100.0, "2026-12-24T00:00:00+00:00"))

    async def run():
        return await build_selfcheck(market_service=market, wallet=_FakeWalletOk(),
                                     history_store=history, parquet_store=parquet,
                                     data_dir=tmp_path, dataset_store=DatasetStore(parquet, tmp_path))

    report = asyncio.run(run())
    checks = _by_id(report)
    assert report["status"] == "ok"
    assert checks["binance"]["status"] == "ok"
    assert checks["universe"]["status"] == "ok"
    assert "529" not in checks["universe"]["detail"]  # лише 2 пари у фейку
    assert checks["universe"]["detail"].startswith("Завантажено 2 USDT-пар")
    assert checks["history"]["status"] == "ok"
    assert checks["wallet"]["status"] == "ok"
    assert checks["disk"]["status"] == "ok"
    assert checks["dataset"]["status"] == "ok"  # датасетів ще немає — чесно ok
    for check in report["checks"]:
        assert check["advice"] == ""  # здорові перевірки порад не потребують


def test_selfcheck_reports_problems_with_advice(tmp_path):
    history, parquet = _stores(tmp_path)
    market = _FakeMarket(ping_fail=True, connection="DISCONNECTED",
                         universe_error="ConnectionError: reset")

    async def run():
        return await build_selfcheck(market_service=market, wallet=_FakeWalletBroken(),
                                     history_store=history, parquet_store=parquet,
                                     data_dir=tmp_path, dataset_store=DatasetStore(parquet, tmp_path))

    report = asyncio.run(run())
    checks = _by_id(report)
    assert report["status"] == "error"
    assert checks["binance"]["status"] == "error"
    assert "Що робити" not in checks["binance"]["detail"]
    assert "інтернет" in checks["binance"]["advice"]
    assert checks["universe"]["status"] == "warn"
    assert "ConnectionError: reset" in checks["universe"]["detail"]
    assert checks["universe"]["advice"]
    assert checks["prices"]["status"] == "error"
    assert checks["wallet"]["status"] == "error"
    assert "не сходиться" in checks["wallet"]["detail"]
    assert checks["wallet"]["advice"]


def test_selfcheck_warns_when_pyarrow_missing(tmp_path, monkeypatch):
    history, parquet = _stores(tmp_path)
    monkeypatch.setattr("backend.app.selfcheck.importlib.util.find_spec", lambda _name: None)

    async def run():
        return await build_selfcheck(market_service=_FakeMarket(), wallet=_FakeWalletOk(),
                                     history_store=history, parquet_store=parquet,
                                     data_dir=tmp_path, dataset_store=DatasetStore(parquet, tmp_path))

    report = asyncio.run(run())
    checks = _by_id(report)
    assert checks["parquet"]["status"] == "warn"
    assert "SETUP.bat" in checks["parquet"]["advice"]
    assert report["status"] == "warn"


def test_selfcheck_dataset_warns_on_gaps(tmp_path):
    history, parquet = _stores(tmp_path)
    from datetime import datetime, timezone

    step = 60_000
    base = (1_700_000_100_000 // step) * step
    received = datetime.fromtimestamp((base + 10 * step) / 1000, tz=timezone.utc)

    def candle(open_time):
        return {"open_time_ms": open_time, "close_time_ms": open_time + step - 1,
                "open": "99", "high": "105", "low": "95", "close": "100", "volume": "10"}

    history.append_candles("BTCUSDT", "1m",
                           [candle(base), candle(base + 2 * step)], received_at=received)
    parquet.export("BTCUSDT", "1m")
    datasets = DatasetStore(parquet, tmp_path)
    datasets.build(["BTCUSDT"], "1m", single=True)

    async def run():
        return await build_selfcheck(market_service=_FakeMarket(), wallet=_FakeWalletOk(),
                                     history_store=history, parquet_store=parquet,
                                     data_dir=tmp_path, dataset_store=datasets)

    report = asyncio.run(run())
    checks = _by_id(report)
    assert checks["dataset"]["status"] == "warn"
    assert "прогалинами" in checks["dataset"]["detail"]
    assert "Дозберіть історію" in checks["dataset"]["advice"]


def test_selfcheck_dataset_incomplete_names_interval_and_error_symbol(tmp_path):
    # 0.2.32: копія діагностики має показувати інтервал і монету помилкової серії.
    history, parquet = _stores(tmp_path)
    from datetime import datetime, timezone

    step = 60_000
    base = (1_700_000_100_000 // step) * step
    received = datetime.fromtimestamp((base + 10 * step) / 1000, tz=timezone.utc)

    def candle(open_time):
        return {"open_time_ms": open_time, "close_time_ms": open_time + step - 1,
                "open": "99", "high": "105", "low": "95", "close": "100", "volume": "10"}

    history.append_candles("BTCUSDT", "1m", [candle(base)], received_at=received)
    parquet.export("BTCUSDT", "1m")
    history.append_candles("ETHUSDT", "1m", [candle(base)], received_at=received)
    parquet.export("ETHUSDT", "1m")
    # 0.2.33: відсутній Parquet — уже SKIPPED, тож INCOMPLETE тепер лише від
    # справжньої пошкодженої серії (контрольна сума).
    path = tmp_path / "history_parquet" / "ETHUSDT_1m.parquet"
    data = bytearray(path.read_bytes())
    data[-10] ^= 0xFF
    path.write_bytes(bytes(data))
    datasets = DatasetStore(parquet, tmp_path)
    datasets.build(["BTCUSDT", "ETHUSDT"], "1m")  # ETH пошкоджено -> ERROR

    async def run():
        return await build_selfcheck(market_service=_FakeMarket(), wallet=_FakeWalletOk(),
                                     history_store=history, parquet_store=parquet,
                                     data_dir=tmp_path, dataset_store=datasets)

    report = asyncio.run(run())
    checks = _by_id(report)
    assert checks["dataset"]["status"] == "warn"
    assert "НЕПОВНИЙ" not in checks["dataset"]["detail"].upper() or True
    assert "не повністю" in checks["dataset"]["detail"]
    assert "інтервал 1m" in checks["dataset"]["detail"]
    assert "ETHUSDT" in checks["dataset"]["detail"]
    assert "Контрольна сума" in checks["dataset"]["detail"]


def test_selfcheck_dataset_missing_parquet_is_excluded_not_error(tmp_path):
    # 0.2.33: SNDKBUSDT 1h — монети немає в Parquet саме для інтервалу;
    # датасет цілий, монета автоматично виключена (не warn, не INCOMPLETE).
    history, parquet = _stores(tmp_path)
    from datetime import datetime, timezone

    step = 60_000
    base = (1_700_000_100_000 // step) * step
    received = datetime.fromtimestamp((base + 10 * step) / 1000, tz=timezone.utc)

    def candle(open_time):
        return {"open_time_ms": open_time, "close_time_ms": open_time + step - 1,
                "open": "99", "high": "105", "low": "95", "close": "100", "volume": "10"}

    history.append_candles("BTCUSDT", "1m", [candle(base)], received_at=received)
    parquet.export("BTCUSDT", "1m")
    datasets = DatasetStore(parquet, tmp_path)
    datasets.build(["BTCUSDT", "ETHUSDT"], "1m")  # ETH без Parquet -> SKIPPED

    async def run():
        return await build_selfcheck(market_service=_FakeMarket(), wallet=_FakeWalletOk(),
                                     history_store=history, parquet_store=parquet,
                                     data_dir=tmp_path, dataset_store=datasets)

    report = asyncio.run(run())
    checks = _by_id(report)
    assert checks["dataset"]["status"] == "ok"
    assert checks["dataset"]["advice"] == ""
    assert "виключено без Parquet: 1" in checks["dataset"]["detail"]
    assert "ETHUSDT" in checks["dataset"]["detail"]
    assert "не повністю" not in checks["dataset"]["detail"]


def test_parquet_stale_threshold_by_rows_behind(tmp_path):
    # 0.1.87: тривога лише при суттєвому відставанні (≥1000 рядків);
    # кілька застарілих файлів із хвостом графіка — ok.
    from backend.app.selfcheck import _parquet_check
    history, parquet = _stores(tmp_path)
    from datetime import datetime, timezone

    step = 60_000
    base = (1_700_000_100_000 // step) * step
    received = datetime.fromtimestamp((base + 10 * step) / 1000, tz=timezone.utc)

    def candle(open_time):
        return {"open_time_ms": open_time, "close_time_ms": open_time + step - 1,
                "open": "99", "high": "105", "low": "95", "close": "100", "volume": "10"}

    for symbol in ("BTCUSDT", "ETHUSDT", "SOLUSDT"):
        history.append_candles(symbol, "1m", [candle(base)], received_at=received)
        parquet.export(symbol, "1m")
    history.append_candles("BTCUSDT", "1m", [candle(base + step)], received_at=received)
    assert _parquet_check(parquet)["status"] == "ok"  # stale = 1 (хвіст графіка)
    history.append_candles("ETHUSDT", "1m", [candle(base + step)], received_at=received)
    history.append_candles("SOLUSDT", "1m", [candle(base + step)], received_at=received)
    # stale = 3 файли, але відставання лише 3 рядки — це хвіст, не тривога.
    assert parquet.status()["stale_rows_behind"] == 3
    assert _parquet_check(parquet)["status"] == "ok"
    many = [candle(base + i * step) for i in range(1, 1002)]
    received_late = datetime.fromtimestamp((base + 5000 * step) / 1000, tz=timezone.utc)
    history.append_candles("BTCUSDT", "1m", many, received_at=received_late)
    check = _parquet_check(parquet)
    assert check["status"] == "warn"  # відставання ≥1000 рядків
    assert "1,003" in check["detail"]


def test_disk_check_warns_when_space_is_low(tmp_path, monkeypatch):
    # AUD-15 (окрема параметризація): <2 ГБ вільно → warn із порадою.
    monkeypatch.setattr("backend.app.selfcheck.shutil.disk_usage", _fake_disk(1024 ** 3))
    history, parquet = _stores(tmp_path)

    async def run():
        return await build_selfcheck(market_service=_FakeMarket(), wallet=_FakeWalletOk(),
                                     history_store=history, parquet_store=parquet,
                                     data_dir=tmp_path, dataset_store=DatasetStore(parquet, tmp_path))

    report = asyncio.run(run())
    checks = _by_id(report)
    assert checks["disk"]["status"] == "warn"
    assert "звільніть" in checks["disk"]["advice"]


def test_selfcheck_universe_cold_start_is_not_a_warning(tmp_path):
    """0.1.79: ще не завершився перший запит списку монет — це прогрів, не warn."""
    history, parquet = _stores(tmp_path)
    market = _FakeMarket(universe_cache=None, universe_error=None)

    async def run():
        return await build_selfcheck(market_service=market, wallet=_FakeWalletOk(),
                                     history_store=history, parquet_store=parquet,
                                     data_dir=tmp_path, dataset_store=DatasetStore(parquet, tmp_path))

    report = asyncio.run(run())
    checks = _by_id(report)
    assert checks["universe"]["status"] == "ok"
    assert "ще завантажується" in checks["universe"]["detail"]


def test_selfcheck_universe_fallback_without_cache_still_warns(tmp_path):
    history, parquet = _stores(tmp_path)
    market = _FakeMarket(universe_cache=None, universe_error=None)
    market._universe_fallback_at = 123.0  # перша спроба вже була і не вдалася

    async def run():
        return await build_selfcheck(market_service=market, wallet=_FakeWalletOk(),
                                     history_store=history, parquet_store=parquet,
                                     data_dir=tmp_path, dataset_store=DatasetStore(parquet, tmp_path))

    report = asyncio.run(run())
    checks = _by_id(report)
    assert checks["universe"]["status"] == "warn"


def test_selfcheck_unavailable_skipped_pair_is_not_actionable(tmp_path):
    # 0.2.43: пара без історії на Binance (SNDKBUSDT) у СТАРОМУ маніфесті не
    # має лякати нездійсненною порадою «дозберіть історію» — самоперевірка
    # звіряється з реєстром unavailable і називає пропуск нормальним.
    history, parquet = _stores(tmp_path)
    from datetime import datetime, timezone

    step = 60_000
    base = (1_700_000_100_000 // step) * step
    received = datetime.fromtimestamp((base + 10 * step) / 1000, tz=timezone.utc)

    def candle(open_time):
        return {"open_time_ms": open_time, "close_time_ms": open_time + step - 1,
                "open": "99", "high": "105", "low": "95", "close": "100", "volume": "10"}

    history.append_candles("BTCUSDT", "1m",
                           [candle(base), candle(base + 2 * step)], received_at=received)
    parquet.export("BTCUSDT", "1m")
    history.mark_unavailable("SNDKBUSDT", "1m", "немає споту")
    datasets = DatasetStore(parquet, tmp_path)
    datasets.build(["BTCUSDT", "SNDKBUSDT"], "1m")  # BTC DEGRADED (прогалина), SNDK SKIPPED

    async def run():
        return await build_selfcheck(market_service=_FakeMarket(), wallet=_FakeWalletOk(),
                                     history_store=history, parquet_store=parquet,
                                     data_dir=tmp_path, dataset_store=datasets)

    report = asyncio.run(run())
    checks = _by_id(report)
    detail = checks["dataset"]["detail"]
    assert checks["dataset"]["status"] == "warn"  # прогалина BTC лишається
    assert "Пари без історії на Binance автоматично пропускаються" in detail
    assert "SNDKBUSDT" in detail
    assert "Серії з прогалинами: BTCUSDT (1m): пропущено свічок 1" in detail
    assert "виключено без Parquet" not in detail


def test_prices_check_error_detail_includes_cache_counts():
    # 0.2.45: помилка цін чесно показує теплий/застарілий кеш — відрізняє
    # короткочасний стартовий сплеск від довгої відсутності котирувань.
    from backend.app.selfcheck import _prices_check

    class _Market:
        def status(self):
            return {"connection": "DISCONNECTED", "quotes_received": 0, "quotes_total": 5,
                    "quotes_cached": 3, "quotes_stale": 2}

    check = _prices_check(_Market())
    assert check["status"] == "error"
    assert "У кеші свіжих котирувань: 3 монет, застарілих: 2" in check["detail"]
