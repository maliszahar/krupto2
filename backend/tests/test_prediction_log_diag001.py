"""DIAG-001: cold-start journal rescans (fatal/stall logs 2026-12-27).

Regression context (user logs): every backend restart re-read the whole
prediction journal several times concurrently (status double-scan,
watched_series, resolve_pending per live cycle) because the aggregate
sidecar only matched the journal by an exact (size, mtime) pin — any
append after the last throttled persist invalidated it. On the user's
620k-line journal each scan peaked at ~1.1 GB; overlapping scans preceded
the native access-violation crashes seconds after SESSION_START.

These tests pin the fix: v5 sidecar prefix catch-up, single-scan stats,
agg-based watched_series/resolve_pending, streaming scans.
"""
import hashlib
import json
import os

from backend.app.prediction_journal import _canonical, _fingerprint
from backend.app.prediction_log import PredictionLogStore

NEW_ESS_FIELDS = ("interval", "horizon_bars", "model_version", "bar_index",
                  "bar_open_time_ms", "predicted_direction", "record_strategy")


def _record(**overrides):
    record = {
        "prediction_version": "per-bar-predictions-v1",
        "symbol": "BTCUSDT",
        "interval": "1m",
        "horizon_bars": 5,
        "strategy": "logistic",
        "model_version": "logistic-stdlib-v1",
        "bar_index": 10,
        "bar_open_time_ms": 600_000,
        "predicted_probability_up": 0.7,
        "predicted_direction": "UP",
        "actual_direction": "UP",
        "correct": True,
        "data_sha256": "a" * 64,
        "source_sha256": "b" * 64,
        "app_version": "0.1.83",
    }
    record.update(overrides)
    if "bar_open_time_ms" not in overrides \
            and isinstance(record.get("bar_index"), int) \
            and not isinstance(record.get("bar_index"), bool):
        record["bar_open_time_ms"] = 600_000 + record["bar_index"] * 60_000
    return record


def _pending(bar_index, **overrides):
    return _record(bar_index=bar_index, actual_direction=None, correct=None, **overrides)


def _count_scans(store, monkeypatch):
    calls = {"total": 0, "records": 0, "builds": 0}
    original = store._scan_journal
    original_build = store._scan_and_build

    def wrapper(*, collect_records):
        calls["total"] += 1
        if collect_records:
            calls["records"] += 1
        return original(collect_records=collect_records)

    def build_wrapper(*args, **kwargs):
        calls["total"] += 1
        calls["builds"] += 1
        return original_build(*args, **kwargs)

    monkeypatch.setattr(store, "_scan_journal", wrapper)
    monkeypatch.setattr(store, "_scan_and_build", build_wrapper)
    return calls


def _sidecar_path(store):
    return store.path.with_suffix(".agg.json")


def _read_sidecar(store):
    return json.loads(_sidecar_path(store).read_text(encoding="utf-8"))


def _rewrite_sidecar(store, mutate):
    payload = _read_sidecar(store)
    mutate(payload)
    body = {key: value for key, value in payload.items() if key != "sidecar_sha256"}
    payload["sidecar_sha256"] = _fingerprint(body)
    _sidecar_path(store).write_text(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def test_cold_status_catches_up_without_rescan(tmp_path, monkeypatch):
    store1 = PredictionLogStore(tmp_path)
    store1.append_many([_record(bar_index=i) for i in range(3)])
    assert store1.status() == {"count": 3, "pending": 0, "invalid_lines": 0}
    payload = _read_sidecar(store1)
    assert payload["version"] == 6
    assert payload["prefix_sha256"] == hashlib.sha256(store1.path.read_bytes()).hexdigest()
    # Appends right after the persist: throttled sidecar stays at 3 records.
    store1.append_many([_record(bar_index=i) for i in range(3, 6)])
    assert _read_sidecar(store1)["size"] < store1.path.stat().st_size

    store2 = PredictionLogStore(tmp_path)
    calls = _count_scans(store2, monkeypatch)
    assert store2.status() == {"count": 6, "pending": 0, "invalid_lines": 0}
    assert calls["total"] == 0  # catch-up (hash або chain) + tail parse only
    # DIAG-001o: status() віддав лічильники з кешу/хвоста без catch-up;
    # повний agg-стан (і persist сайдкара) піднімає перший stats-виклик.
    store2.per_symbol_stats()
    refreshed = _read_sidecar(store2)
    assert refreshed["size"] == store1.path.stat().st_size
    # DIAG-001e: catch-up іде ланцюгом без читання префікса, тож refreshed
    # сайдкар може бути без prefix_sha256; коли присутній — він точний.
    assert refreshed.get("prefix_sha256") in (
        None, hashlib.sha256(store1.path.read_bytes()).hexdigest())


def test_cold_status_single_scan_without_sidecar(tmp_path, monkeypatch):
    store1 = PredictionLogStore(tmp_path)
    store1.append_many([_record(bar_index=i) for i in range(6)])
    _sidecar_path(store1).unlink(missing_ok=True)
    store1._counts_cache_path.unlink(missing_ok=True)  # DIAG-001o: і кеш лічильників

    store2 = PredictionLogStore(tmp_path)
    calls = _count_scans(store2, monkeypatch)
    assert store2.status()["count"] == 6
    # DIAG-001 core regression: result + state rebuild used to scan twice.
    # DIAG-001f: один потоковий build-прохід, без списку записів у RAM.
    assert calls["builds"] == 1
    assert calls["records"] == 0
    # State installed: further stats calls need no scan at all.
    store2.per_symbol_stats()
    store2.per_model_stats()
    store2.latest_predictions()
    assert calls["builds"] == 1
    assert calls["records"] == 0


def test_catchup_rejects_tampered_prefix_and_rebuilds_honestly(tmp_path):
    store1 = PredictionLogStore(tmp_path)
    store1.append_many([_record(bar_index=i) for i in range(4)])
    store1.status()  # force-persist v5 sidecar covering the whole journal

    lines = store1.path.read_text(encoding="utf-8").splitlines()
    tampered = json.loads(lines[0])
    tampered["predicted_probability_up"] = 0.9  # record_id no longer matches
    lines[0] = _canonical(tampered)
    store1.path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    # DIAG-001e: симулюємо NTFS — mtime після перезапису змінюється, тож
    # точний пін не збігається і вміст префікса звіряє хеш (той самий
    # розмір файлу). На ФС із грубою зернистістю часу без зміни mtime пін
    # довіряє сайдкару — прийнятий рівень RA-16.
    stat = store1.path.stat()
    os.utime(store1.path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))

    store2 = PredictionLogStore(tmp_path)
    # Prefix hash mismatch -> full rebuild -> damage reported, not hidden.
    # The tampered FIRST line invalidates itself and breaks the hash chain
    # for every following record (prev_fingerprint no longer matches), so
    # the honest rebuild counts all four lines damaged — pre-existing
    # journal chain semantics, unchanged by DIAG-001.
    assert store2.status() == {"count": 0, "pending": 0, "invalid_lines": 4}


def test_catchup_counts_tail_damage_and_chain_break(tmp_path, monkeypatch):
    store1 = PredictionLogStore(tmp_path)
    store1.append_many([_pending(i) for i in range(3)])
    store1.status()  # persist (із prefix_sha256: хеш потоково, без скану)

    last = json.loads(store1.path.read_text(encoding="utf-8").splitlines()[-1])
    body = {key: value for key, value in last.items() if key != "record_id"}
    body["prev_fingerprint"] = "0" * 64  # valid self-fingerprint, broken chain
    body["record_id"] = _fingerprint(body)
    with store1.path.open("a", encoding="utf-8") as handle:
        handle.write("this is not json\n")
        handle.write("\n")
        handle.write(_canonical(body) + "\n")

    store2 = PredictionLogStore(tmp_path)
    calls = _count_scans(store2, monkeypatch)
    assert store2.status() == {"count": 3, "pending": 3, "invalid_lines": 3}
    assert calls["total"] == 0  # tail-only catch-up, no full rescan


def test_watched_series_from_agg_state_cold(tmp_path, monkeypatch):
    store1 = PredictionLogStore(tmp_path)
    store1.append_many([
        _pending(1),
        _pending(2, symbol="ETHUSDT", interval="5m", horizon_bars=3),
        _pending(3),
    ])
    store1.status()

    store2 = PredictionLogStore(tmp_path)
    calls = _count_scans(store2, monkeypatch)
    assert store2.watched_series() == [("BTCUSDT", "1m", 5), ("ETHUSDT", "5m", 3)]
    assert calls["total"] == 0


def test_watched_series_v4_sidecar_upgrades(tmp_path):
    store1 = PredictionLogStore(tmp_path)
    store1.append_many([_pending(1), _pending(2, symbol="ETHUSDT", interval="5m")])
    store1.status()

    def downgrade(payload):
        payload["version"] = 4
        payload.pop("prefix_sha256", None)
        payload.pop("series", None)

    _rewrite_sidecar(store1, downgrade)

    store2 = PredictionLogStore(tmp_path)
    assert store2.watched_series() == [("BTCUSDT", "1m", 5), ("ETHUSDT", "5m", 5)]
    assert _read_sidecar(store2)["version"] == 6  # повна перебудова з records = agg v6


def test_resolve_pending_via_agg_cold(tmp_path, monkeypatch):
    store1 = PredictionLogStore(tmp_path)
    store1.append_many([_pending(i) for i in range(3)])
    store1.status()  # persist sidecar incl. full pending ess

    store2 = PredictionLogStore(tmp_path)
    calls = _count_scans(store2, monkeypatch)
    resolved = store2.resolve_pending(
        symbol="BTCUSDT", interval="1m",
        outcomes={600_000: "UP", 660_000: "DOWN"})
    assert resolved == 2
    # Agg path: no records scan (one keys-only streaming pass for dedup in
    # _append_bodies is allowed — it holds no records list in RAM).
    assert calls["records"] == 0
    assert store2.status() == {"count": 3, "pending": 1, "invalid_lines": 0}

    # Equivalence: from-records recomputation on a clean store agrees.
    _sidecar_path(store2).unlink(missing_ok=True)
    store3 = PredictionLogStore(tmp_path)
    assert store3.per_symbol_stats() == store2.per_symbol_stats()
    assert store3.status() == store2.status()


def test_resolve_pending_legacy_ess_falls_back_to_records(tmp_path):
    store1 = PredictionLogStore(tmp_path)
    store1.append_many([_pending(i) for i in range(2)])
    store1.status()

    def strip_ess_fields(payload):
        for ess in payload["pending_index"].values():
            for field in NEW_ESS_FIELDS:
                ess.pop(field, None)

    _rewrite_sidecar(store1, strip_ess_fields)

    store2 = PredictionLogStore(tmp_path)
    resolved = store2.resolve_pending(
        symbol="BTCUSDT", interval="1m", outcomes={600_000: "UP", 660_000: "FLAT"})
    assert resolved == 2  # records path handled it
    assert store2.status() == {"count": 2, "pending": 0, "invalid_lines": 0}


def test_streaming_read_semantics_blank_crlf_no_trailing_newline(tmp_path):
    store1 = PredictionLogStore(tmp_path)
    store1.append_many([_record(bar_index=i) for i in range(2)])
    raw = store1.path.read_bytes()
    # Blank line + garbage + CRLF copy of last line (chain break -> invalid),
    # and drop the trailing newline so the last line is unterminated.
    last_line = raw.decode("utf-8").splitlines()[-1]
    crafted = raw.decode("utf-8") + "\n" + "garbage\n" + last_line + "\r\n"
    store1.path.write_bytes(crafted.rstrip("\n").encode("utf-8"))

    store2 = PredictionLogStore(tmp_path)
    records, invalid = store2._read_records()
    assert len(records) == 2
    assert invalid == 3  # blank, garbage, chain-broken CRLF duplicate

    store3 = PredictionLogStore(tmp_path)
    _records, keys, invalid3, _hasher = store3._scan_journal(collect_records=False)
    assert invalid3 == 3
    assert keys == store2._keys_cache


def _downgrade_to_v4(store):
    """Rewrite the on-disk sidecar as a legacy v4 (no prefix hash, no series)
    and freeze the in-memory persist throttle so follow-up appends leave
    the v4 sidecar stale — the user's 0.2.83 → fix upgrade scenario."""
    import time as _time

    def downgrade(payload):
        payload["version"] = 4
        payload.pop("prefix_sha256", None)
        payload.pop("series", None)

    _rewrite_sidecar(store, downgrade)
    store._agg_last_persist = _time.monotonic()


def test_v4_sidecar_stale_tail_catches_up_via_chain_without_scan(tmp_path, monkeypatch):
    store1 = PredictionLogStore(tmp_path)
    store1.append_many([_pending(i) for i in range(3)])
    store1.status()
    _downgrade_to_v4(store1)
    store1.append_many([_pending(3), _pending(4)])
    assert _read_sidecar(store1)["version"] == 4
    assert _read_sidecar(store1)["size"] < store1.path.stat().st_size

    store2 = PredictionLogStore(tmp_path)
    # DIAG-001m: без фонового rebuild-потоку store2 детерміновано лишається
    # на agg v5 (інакше потік встигає встановити v6 до порівняння нижче).
    store2._spawn_agg_rebuild = lambda: None
    calls = _count_scans(store2, monkeypatch)
    assert store2.status() == {"count": 5, "pending": 5, "invalid_lines": 0}
    assert calls["records"] == 0  # chain catch-up over the tail only
    # DIAG-001o: status() міг віддати лічильники з кешу/хвоста; апгрейд
    # сайдкара на диску робить перший stats-виклик (agg ensure/catch-up).
    store2.per_symbol_stats()
    upgraded = _read_sidecar(store2)
    assert upgraded["version"] == 5  # agg_version 5 у пам'яті → v5 на диску
    # DIAG-001b: chain catch-up свідомо НЕ хешує префікс на шляху status() —
    # сайдкар лишається без prefix_sha256 до наступної повної перебудови.
    assert "prefix_sha256" not in upgraded

    _sidecar_path(store2).unlink(missing_ok=True)
    store3 = PredictionLogStore(tmp_path)
    # DIAG-001k: store2 — agg v5 (нові поля чесно None), store3 після повної
    # перебудови — agg v6 (поля пораховано). Спільні ключі тотожні.
    stats2 = store2.per_symbol_stats()
    stats3 = store3.per_symbol_stats()
    extended_keys = {"mean_confidence", "pred_up", "pred_down", "flat_actual",
                     "return_mean_pct", "return_profit_factor"}
    for symbol in stats2:
        for key, value in stats2[symbol].items():
            if key in extended_keys:
                assert value is None
            else:
                assert stats3[symbol][key] == value
        assert stats3[symbol]["pred_up"] is not None
    assert store3.status() == store2.status()


def test_v4_chain_catchup_broken_first_link_falls_back_to_scan(tmp_path, monkeypatch):
    store1 = PredictionLogStore(tmp_path)
    store1.append_many([_pending(i) for i in range(3)])
    store1.status()
    _downgrade_to_v4(store1)
    store1.append_many([_pending(3)])

    # Break the tail link externally: valid self-fingerprint, wrong prev.
    lines = store1.path.read_text(encoding="utf-8").splitlines()
    tail = json.loads(lines[-1])
    body = {key: value for key, value in tail.items() if key != "record_id"}
    body["prev_fingerprint"] = "0" * 64
    body["record_id"] = _fingerprint(body)
    lines[-1] = _canonical(body)
    store1.path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    store2 = PredictionLogStore(tmp_path)
    calls = _count_scans(store2, monkeypatch)
    # Honest fallback: prefix counted, broken tail line reported damaged.
    # DIAG-001f: fallback-скан — потоковий build, без списку записів.
    assert store2.status() == {"count": 3, "pending": 3, "invalid_lines": 1}
    assert calls["builds"] == 1
    assert calls["records"] == 0


def test_v4_chain_catchup_bad_sidecar_head_falls_back_to_scan(tmp_path, monkeypatch):
    store1 = PredictionLogStore(tmp_path)
    store1.append_many([_pending(i) for i in range(3)])
    store1.status()

    def corrupt_head(payload):
        payload["version"] = 4
        payload.pop("prefix_sha256", None)
        payload.pop("series", None)
        payload["chain_head"] = "f" * 64

    _rewrite_sidecar(store1, corrupt_head)
    import time as _time
    store1._agg_last_persist = _time.monotonic()
    store1.append_many([_pending(3)])

    store2 = PredictionLogStore(tmp_path)
    calls = _count_scans(store2, monkeypatch)
    assert store2.status() == {"count": 4, "pending": 4, "invalid_lines": 0}
    # DIAG-001o: status() у цьому сценарії віддає лічильники з кешу/хвоста;
    # prefix tail id != sidecar head -> потоковий build-скан на stats-шляху.
    store2.per_symbol_stats()
    assert calls["builds"] == 1
    assert calls["records"] == 0


def _craft_resolution(store, prediction_record_id, outcome="UP"):
    """Append a chain-valid resolution by hand (bypassing store dedup)."""
    lines = store.path.read_text(encoding="utf-8").splitlines()
    lines = [line for line in lines if line.strip()]
    prev = json.loads(lines[-1])["record_id"] if lines else ""
    body = {
        "prediction_version": "per-bar-predictions-v2",
        "kind": "resolution",
        "symbol": "BTCUSDT",
        "interval": "1m",
        "horizon_bars": 5,
        "strategy": "logistic",
        "model_version": "logistic-stdlib-v1",
        "bar_index": 0,
        "bar_open_time_ms": 600_000,
        "prediction_record_id": prediction_record_id,
        "actual_direction": outcome,
        "correct": True if outcome == "UP" else None,
        "app_version": "test",
        "prev_fingerprint": prev,
    }
    body["recorded_at"] = "2026-12-27T00:00:00+00:00"
    stored = {**body, "record_id": _fingerprint(body)}
    with store.path.open("a", encoding="utf-8") as handle:
        handle.write(_canonical(stored) + "\n")
    return stored


def test_recent_streaming_matches_list_path(tmp_path):
    # DIAG-001f: холодний recent_predictions іде потоково (без утримання
    # списку всіх dict-записів) і дає байт-в-байт той самий результат,
    # що спискова логіка (inline + resolution + pending журнали).
    store1 = PredictionLogStore(tmp_path)
    store1.append_many([
        _record(bar_index=0, actual_direction="DOWN", correct=False,
                predicted_probability_up=0.8),
        _pending(1),
        _pending(2, symbol="ETHUSDT", predicted_probability_up=0.3,
                 predicted_direction="DOWN"),
        _record(bar_index=3, actual_direction="UP", correct=True,
                predicted_probability_up=0.6),
    ])
    lines = [line for line in store1.path.read_text(encoding="utf-8").splitlines() if line.strip()]
    pending_id = json.loads(lines[1])["record_id"]
    _craft_resolution(store1, pending_id, outcome="UP")

    store2 = PredictionLogStore(tmp_path)  # холодні кеші
    assert store2._records_cache is None
    streamed = store2._recent_predictions_from_records(limit=10)
    # Потоковий шлях не утримує список записів у кеші.
    assert store2._records_cache is None
    assert streamed["totals"]["count"] == 4
    assert streamed["totals"]["pending"] == 1
    assert streamed["totals"]["resolved"] == 3
    assert streamed["totals"]["scored"] == 3
    assert streamed["totals"]["correct"] == 2
    assert streamed["invalid_lines"] == 0
    rows = {row["record_id"]: row for row in streamed["predictions"]}
    assert rows[pending_id]["resolved"] is True
    assert rows[pending_id]["actual_direction"] == "UP"
    assert rows[pending_id]["correct"] is True
    # Найновіший бар — перший рядок.
    assert streamed["predictions"][0]["bar_index"] == 3

    records, invalid = store2._read_records()
    listed = store2._recent_from_list(records, invalid, limit=10)
    assert streamed == listed


def test_inconsistent_journal_fallback_cached_not_rescanned(tmp_path, monkeypatch):
    # DIAG-001b: журнал із дубльованою резолюцією ніколи не будує агрегат.
    # Раніше КОЖЕН status() сканував його наново (620 тис. рядків у
    # користувача -> вічні таймаути 30 с на кожен поллінг).
    store1 = PredictionLogStore(tmp_path)
    store1.append_many([_pending(0)])
    prediction_id = json.loads(
        store1.path.read_text(encoding="utf-8").splitlines()[-1])["record_id"]
    _craft_resolution(store1, prediction_id)   # валідна резолюція
    _craft_resolution(store1, prediction_id)   # дублікат -> агрегат не будується

    store2 = PredictionLogStore(tmp_path)
    calls = _count_scans(store2, monkeypatch)
    assert store2.status() == {"count": 1, "pending": 0, "invalid_lines": 0}
    assert calls["records"] == 1
    # Повторні виклики: fallback із кешу за stat, без нових сканів.
    assert store2.status() == {"count": 1, "pending": 0, "invalid_lines": 0}
    assert store2.per_symbol_stats()["BTCUSDT"]["predictions"] == 1
    assert store2.per_symbol_stats()["BTCUSDT"]["resolved"] == 1
    assert store2.latest_predictions()[("BTCUSDT", "1m", 5)]["direction"] == "UP"
    assert calls["records"] == 1

    # Append працює і не запускає дорогий catch-up на незмінному сайдкарі;
    # новий stat -> fallback перераховується один раз (з кешу записів).
    assert store2.append_many([_record(bar_index=77, actual_direction="UP")]) == 1
    assert store2.status() == {"count": 2, "pending": 0, "invalid_lines": 0}
    assert calls["records"] == 1


def test_inconsistent_status_disk_cache_cold(tmp_path, monkeypatch):
    # DIAG-001d: після рестарту status() несумісного журналу віддається з
    # дискового кешу (той самий stat) без скану; підправлений кеш ігнорується.
    store1 = PredictionLogStore(tmp_path)
    store1.append_many([_pending(0)])
    prediction_id = json.loads(
        store1.path.read_text(encoding="utf-8").splitlines()[-1])["record_id"]
    _craft_resolution(store1, prediction_id)
    _craft_resolution(store1, prediction_id)  # дублікат -> несумісний журнал

    store2 = PredictionLogStore(tmp_path)
    assert store2.status() == {"count": 1, "pending": 0, "invalid_lines": 0}

    store3 = PredictionLogStore(tmp_path)
    calls = _count_scans(store3, monkeypatch)
    assert store3.status() == {"count": 1, "pending": 0, "invalid_lines": 0}
    assert calls["records"] == 0  # disk hit, no scan at cold start

    cache_path = store3.path.with_suffix(".status.json")
    payload = json.loads(cache_path.read_text(encoding="utf-8"))
    payload["count"] = 999  # без перерахунку sha256 -> має ігноруватись
    cache_path.write_text(json.dumps(payload), encoding="utf-8")

    store4 = PredictionLogStore(tmp_path)
    calls4 = _count_scans(store4, monkeypatch)
    assert store4.status() == {"count": 1, "pending": 0, "invalid_lines": 0}
    assert calls4["records"] == 1  # чесний перерахунок після ігнору кешу


def test_append_lf_bytes_and_prefix_hash_invariant(tmp_path):
    store1 = PredictionLogStore(tmp_path)
    store1.append_many([_record(bar_index=i) for i in range(3)])
    store1.status()
    data = store1.path.read_bytes()
    assert b"\r\n" not in data
    payload = _read_sidecar(store1)
    assert payload["prefix_sha256"] == hashlib.sha256(data).hexdigest()

    store1.append_many([_record(bar_index=i) for i in range(3, 5)])
    store2 = PredictionLogStore(tmp_path)
    assert store2.status()["count"] == 5  # catch-up over the new tail
    store2.per_symbol_stats()  # DIAG-001o: persist refreshed сайдкара — на stats-шляху
    payload2 = _read_sidecar(store2)
    # DIAG-001e: chain catch-up не читає префікс, тож prefix_sha256 може
    # бути відсутній у refreshed сайдкарі; коли присутній — точний.
    assert payload2.get("prefix_sha256") in (
        None, hashlib.sha256(store1.path.read_bytes()).hexdigest())


def test_recent_from_agg_state_without_rescan(tmp_path, monkeypatch):
    # DIAG-001j: сторінка «Битва AI» на великому журналі обслуговується
    # інкрементним станом (totals/bins/рядки + вибірка калібрування),
    # без повного проходу файлу на кожен запит.
    store1 = PredictionLogStore(tmp_path)
    store1.append_many([
        _record(bar_index=0, actual_direction="DOWN", correct=False,
                predicted_probability_up=0.8),
        _pending(1),
        _record(bar_index=2, actual_direction="UP", correct=True,
                predicted_probability_up=0.6),
    ])
    pending_id = json.loads(
        store1.path.read_text(encoding="utf-8").splitlines()[1])["record_id"]
    _craft_resolution(store1, pending_id, outcome="UP")

    store2 = PredictionLogStore(tmp_path)
    calls = _count_scans(store2, monkeypatch)
    first = store2._recent_predictions_from_records(limit=10)
    assert first["totals"]["count"] == 3
    assert first["totals"]["resolved"] == 3
    assert first["totals"]["correct"] == 2
    assert first["predictions"][0]["bar_index"] == 2
    rows = {row["record_id"]: row for row in first["predictions"]}
    assert rows[pending_id]["actual_direction"] == "UP"
    assert rows[pending_id]["resolved"] is True
    scans_after_first = calls["total"]
    # Другий виклик: стан готовий — жодного нового скану журналу.
    second = store2._recent_predictions_from_records(limit=10)
    assert calls["total"] == scans_after_first
    assert second == first
    # І потокова чесна логіка дає той самий результат.
    records, invalid = store2._read_records()
    assert first == store2._recent_from_list(records, invalid, limit=10)


def test_recent_legacy_sidecar_rebuilds_incremental_fields(tmp_path):
    # DIAG-001j/001l: сайдкар без нових полів — recent ВІДРАЗУ віддає
    # рядки з хвоста + totals зі стану (без скану під локом), а поля
    # перебудує фоновий rebuild; далі — повний сайдкар без сканів.
    store1 = PredictionLogStore(tmp_path)
    store1.append_many([_record(bar_index=i) for i in range(5)])
    store1.status()  # встановлює v6-сайдкар із новими полями

    def strip_new_fields(payload):
        for field in ("reliability_bins", "pair_sample", "recent_rows", "seq", "pair_seen", "per_joint"):
            payload.pop(field, None)

    _rewrite_sidecar(store1, strip_new_fields)
    store2 = PredictionLogStore(tmp_path)
    result = store2._recent_predictions_from_records(limit=10)
    assert result["totals"]["count"] == 5
    assert result["totals"]["scored"] == 5
    assert len(result["predictions"]) == 5  # tail rows, без чекання скану
    # фонова перебудова (потік або прямий виклик — результат той самий)
    thread = getattr(store2, "_rebuild_thread", None)
    if thread is not None:
        thread.join(timeout=10)
    assert store2._rebuild_agg_fields() is True
    payload = _read_sidecar(store2)
    assert payload["reliability_bins"] is not None
    assert payload["pair_sample"] is not None
    assert payload["recent_rows"] is not None
    assert payload["pair_seen"] == 5
    assert payload["per_joint"] is not None


def test_pair_sample_reservoir_is_bounded(tmp_path):
    # DIAG-001j: вибірка калібрування не росте за межу (інакше fit на
    # повному журналі користувача — хвилини на кожен запит сторінки).
    from backend.app.prediction_log import _PAIR_SAMPLE_CAP

    store = PredictionLogStore(tmp_path)
    state = store._agg_empty_state(0)
    for index in range(_PAIR_SAMPLE_CAP + 5_000):
        store._agg_record_outcome(state, 0.3 + (index % 7) * 0.05, "UP" if index % 3 else "DOWN")
    assert len(state["pair_sample"]) == _PAIR_SAMPLE_CAP
    assert state["pair_seen"] == _PAIR_SAMPLE_CAP + 5_000
    assert sum(b["count"] for b in state["reliability_bins"]) == _PAIR_SAMPLE_CAP + 5_000


def test_joint_stats_match_from_records(tmp_path):
    # DIAG-001k (0.2.82): joint agg (стан) == joint підрахунок із записів;
    # напрями/FLAT/впевненість/знакові повернення — дзеркальні в обох шляхах.
    store = PredictionLogStore(tmp_path)
    store.append_many([
        _record(bar_index=1, strategy="logistic", predicted_direction="UP",
                predicted_probability_up=0.8, actual_direction="UP", correct=True,
                predicted_return_pct=0.5, actual_return_pct=1.2),
        _record(bar_index=2, strategy="logistic", predicted_direction="DOWN",
                predicted_probability_up=0.3, actual_direction="UP", correct=False,
                predicted_return_pct=-0.4, actual_return_pct=1.2),
        _record(bar_index=3, strategy="forest", interval="5m", predicted_direction="UP",
                predicted_probability_up=0.6, actual_direction="UP", correct=True,
                predicted_return_pct=0.1, actual_return_pct=-0.5),
        _pending(4, strategy="forest", interval="5m", predicted_direction="DOWN",
                 predicted_probability_up=0.4),
        _pending(5, strategy="logistic"),
    ])
    # FLAT чинний лише як resolution: закриваємо bar4 через resolve_pending.
    resolved = store.resolve_pending(
        symbol="BTCUSDT", interval="5m", outcomes={840_000: "FLAT"})
    assert resolved == 1
    joint = store.per_joint_stats()
    assert joint["ready"] is True
    cells = {(c["symbol"], c["strategy"], c["interval"], c["horizon_bars"]): c
             for c in joint["cells"]}
    log = cells[("BTCUSDT", "logistic", "1m", 5)]
    assert (log["predictions"], log["scored"], log["correct"], log["wrong"], log["pending"]) == (3, 2, 1, 1, 1)
    assert (log["pred_up"], log["pred_down"], log["flat_actual"]) == (2, 1, 0)
    assert log["mean_confidence"] == round((0.8 + 0.7) / 2, 4)  # max(p, 1-p)
    assert log["return_mean_pct"] == 0.0  # +1.2 (UP) і -1.2 (DOWN-прогноз)
    assert log["return_profit_factor"] == 1.0
    assert log["confidence_level"]["key"] == "insufficient"
    forest = cells[("BTCUSDT", "forest", "5m", 5)]
    assert (forest["predictions"], forest["scored"], forest["correct"], forest["flat_actual"]) == (2, 1, 1, 1)
    assert forest["return_mean_pct"] == -0.5
    # fallback-шлях (прямий from-records) тотожний agg-шляху
    records, _invalid = store._read_records()
    from_records = {(c["symbol"], c["strategy"], c["interval"], c["horizon_bars"]): c
                    for c in store._per_joint_stats_from_records(records)}
    assert from_records == cells


def test_joint_not_ready_on_legacy_sidecar(tmp_path):
    # DIAG-001k: стан зі старого сайдкара (без per_joint) — матриця чесно
    # недоступна (ready=False); фонова перебудова її вмикає.
    store1 = PredictionLogStore(tmp_path)
    store1.append_many([_record(bar_index=1), _record(bar_index=2)])
    store1.status()

    def strip(payload):
        payload.pop("per_joint", None)

    _rewrite_sidecar(store1, strip)
    store2 = PredictionLogStore(tmp_path)
    assert store2.per_joint_stats() == {"ready": False, "cells": []}
    model = store2.per_model_stats()["logistic"]
    assert model["scored"] == 2 and model["pred_up"] is None and model["mean_confidence"] is None
    thread = getattr(store2, "_rebuild_thread", None)
    if thread is not None:
        thread.join(timeout=10)
    assert store2._rebuild_agg_fields() is True
    assert store2.per_joint_stats()["ready"] is True


def test_legacy_symbol_and_model_stats_spawn_rebuild(tmp_path, monkeypatch):
    # DIAG-001m (0.2.83): репро на скаргу «лонг і шортс не показує» —
    # сторінка монет читає per_symbol_stats; на legacy-сайдкарі він
    # віддавав None і НЕ запускав перебудову (її спавнили лише joint/recent).
    store1 = PredictionLogStore(tmp_path)
    store1.append_many([_record(bar_index=1), _record(bar_index=2)])
    store1.status()

    def strip(payload):
        payload.pop("per_joint", None)

    _rewrite_sidecar(store1, strip)
    store2 = PredictionLogStore(tmp_path)
    spawns = []
    monkeypatch.setattr(store2, "_spawn_agg_rebuild", lambda: spawns.append(True))
    symbol_row = store2.per_symbol_stats()["BTCUSDT"]
    assert symbol_row["scored"] == 2
    assert symbol_row["pred_up"] is None and symbol_row["mean_confidence"] is None
    assert spawns == [True]
    model_row = store2.per_model_stats()["logistic"]
    assert model_row["pred_up"] is None
    assert spawns == [True, True]


def test_status_cold_start_uses_counts_cache_without_scan(tmp_path, monkeypatch):
    # DIAG-001o (0.2.85): холодний status() не парсить великий сайдкар і не
    # сканує журнал — крихітний кеш лічильників для того самого stat.
    store1 = PredictionLogStore(tmp_path)
    store1.append_many([_record(bar_index=1), _record(bar_index=2), _pending(3)])
    assert store1.status() == {"count": 3, "pending": 1, "invalid_lines": 0}

    store2 = PredictionLogStore(tmp_path)
    calls = _count_scans(store2, monkeypatch)
    assert store2.status() == {"count": 3, "pending": 1, "invalid_lines": 0}
    assert calls["total"] == 0


def test_status_tail_delta_after_appends_without_persist(tmp_path, monkeypatch):
    # DIAG-001o: журнал виріс після persist'у (патч не переписав сайдкар) —
    # status() дораховує лише валідований хвіст, без повного скану.
    store1 = PredictionLogStore(tmp_path)
    store1.append_many([_record(bar_index=1), _record(bar_index=2)])
    assert store1.status() == {"count": 2, "pending": 0, "invalid_lines": 0}
    store1.append_many([_pending(3), _record(bar_index=4)])

    store2 = PredictionLogStore(tmp_path)
    calls = _count_scans(store2, monkeypatch)
    assert store2.status() == {"count": 4, "pending": 1, "invalid_lines": 0}
    assert calls["builds"] == 0 and calls["records"] == 0


def test_live_tail_catch_up_after_external_appends_without_scan(tmp_path, monkeypatch):
    # DIAG-001p (0.2.86): живий стан НЕ відкидається при зміні файлу —
    # ensure доігрує хвіст інкрементно, без скану і без перепарсингу сайдкара.
    store1 = PredictionLogStore(tmp_path)
    store1.append_many([_record(bar_index=i) for i in range(3)])
    assert store1.status() == {"count": 3, "pending": 0, "invalid_lines": 0}

    store2 = PredictionLogStore(tmp_path)
    store2.per_symbol_stats()  # живий стан встановлено точно
    store3 = PredictionLogStore(tmp_path)
    store3.append_many([_pending(3), _pending(4)])  # appends поза станом store2

    calls = _count_scans(store2, monkeypatch)
    stats = store2.per_symbol_stats()
    assert calls["builds"] == 0 and calls["records"] == 0
    assert sum(e["predictions"] for e in stats.values()) == 5
    assert store2.status() == {"count": 5, "pending": 2, "invalid_lines": 0}


def test_apply_tail_from_waits_for_partial_last_line(tmp_path):
    # DIAG-001s (0.2.90): частковий останній рядок конкурентного запису не
    # споживається як пошкоджений і не ковтається — хвіст доігрується,
    # коли рядок дописано цілком.
    store1 = PredictionLogStore(tmp_path)
    store1.append_many([_record(bar_index=i) for i in range(2)])
    assert store1.status() == {"count": 2, "pending": 0, "invalid_lines": 0}

    store2 = PredictionLogStore(tmp_path)
    store2.per_symbol_stats()  # живий стан на 2 записах
    covered = store2._agg_state_stat[0]

    store3 = PredictionLogStore(tmp_path)
    store3.append_many([_pending(2)])
    full = store2.path.read_bytes()
    last_line = full.splitlines(keepends=True)[-1]
    partial_size = covered + len(last_line) // 2
    store2.path.write_bytes(full[:partial_size])
    try:
        with store2._lock:
            assert store2._apply_tail_from(store2._agg_state, covered) is None
    finally:
        store2.path.write_bytes(full)

    with store2._lock:
        assert store2._agg_live_tail_catch_up() is True
    assert store2.status() == {"count": 3, "pending": 1, "invalid_lines": 0}


def test_recent_fallback_cached_for_incompatible_journal(tmp_path, monkeypatch):
    # DIAG-001s (0.2.90): несумісний журнал на тому самому stat більше не
    # перескановується на кожен recent_predictions під тренуванням.
    store1 = PredictionLogStore(tmp_path)
    store1.append_many([_pending(0)])
    prediction_id = json.loads(
        store1.path.read_text(encoding="utf-8").splitlines()[-1])["record_id"]
    _craft_resolution(store1, prediction_id)
    _craft_resolution(store1, prediction_id)  # дублікат -> агрегат не будується

    store2 = PredictionLogStore(tmp_path)
    calls = _count_scans(store2, monkeypatch)
    first = store2._recent_predictions_from_records(limit=10)
    assert first["totals"]["count"] == 1
    scans_after_first = calls["total"]
    second = store2._recent_predictions_from_records(limit=10)
    assert second == first
    assert calls["total"] == scans_after_first


def test_status_answers_from_counts_cache_while_lock_held(tmp_path):
    # DIAG-001p: status() із кешу лічильників не чекає _lock (живий цикл
    # тримає його на append/persist саме тоді, коли UI опитує статус).
    import threading
    store1 = PredictionLogStore(tmp_path)
    store1.append_many([_record(bar_index=1), _pending(2)])
    assert store1.status() == {"count": 2, "pending": 1, "invalid_lines": 0}

    store2 = PredictionLogStore(tmp_path)
    store2._lock.acquire()
    box: dict = {}

    def _run():
        try:
            box["result"] = store2.status()
        except Exception as exc:  # pragma: no cover - журнал для assert
            box["error"] = exc

    worker = threading.Thread(target=_run)
    worker.start()
    worker.join(timeout=10)
    try:
        assert not worker.is_alive()
    finally:
        store2._lock.release()
    worker.join(timeout=5)
    assert box.get("result") == {"count": 2, "pending": 1, "invalid_lines": 0}


def test_keys_snapshot_scans_without_main_lock(tmp_path, monkeypatch):
    # DIAG-001p: холодна побудова кешу ключів сканує журнал БЕЗ _lock —
    # перший append після рестарту більше не вішає читачів на хвилини.
    import threading
    store1 = PredictionLogStore(tmp_path)
    store1.append_many([_record(bar_index=i) for i in range(3)])

    store2 = PredictionLogStore(tmp_path)
    scanned = threading.Event()
    original = store2._scan_journal

    def _spy(*args, **kwargs):
        scanned.set()
        return original(*args, **kwargs)

    monkeypatch.setattr(store2, "_scan_journal", _spy)
    store2._lock.acquire()
    box: dict = {}

    def _run():
        try:
            box["invalid"] = store2._ensure_keys_snapshot()
        except Exception as exc:  # pragma: no cover - журнал для assert
            box["error"] = exc

    worker = threading.Thread(target=_run)
    worker.start()
    try:
        assert scanned.wait(timeout=10)  # скан іде, хоча _lock зайнятий
    finally:
        store2._lock.release()
    worker.join(timeout=10)
    assert not worker.is_alive()
    assert box.get("invalid") == 0
    assert store2._cache_valid
    # Dedup на готовому кеші: той самий бар повторно не пишеться.
    assert store2.append_many([_record(bar_index=0)]) == 0


def test_sidecar_head_pin_matches_persisted_stat(tmp_path):
    # DIAG-001p: (size, mtime_ns) читаються з заголовка сайдкара без парсингу.
    store1 = PredictionLogStore(tmp_path)
    store1.append_many([_record(bar_index=1)])
    store1.status()
    payload = _read_sidecar(store1)
    assert store1._sidecar_head_pin() == (payload["size"], payload["mtime_ns"])


def test_confidence_levels():
    from backend.app.stats_math import confidence_level

    assert confidence_level(0)["key"] == "insufficient"
    assert confidence_level(99)["key"] == "insufficient"
    assert confidence_level(100)["key"] == "preliminary"
    assert confidence_level(499)["rank"] == 1
    assert confidence_level(500)["key"] == "verified"
    assert confidence_level(1999)["rank"] == 2
    assert confidence_level(2000)["key"] == "high"
