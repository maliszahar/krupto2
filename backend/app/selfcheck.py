"""Plain-language self-diagnostics (0.1.36).

Every check answers three things for the user: what is wrong (if
anything), in ordinary words, and what to do about it. Checks:

- Binance reachability (server-time ping, 6 s budget);
- coin universe discovery state (from cache — never triggers a fetch);
- featured-five price polling health;
- candle history integrity (checksums, disk budget);
- Parquet export health (pyarrow presence, checksums, staleness);
- paper wallet journal integrity;
- free disk space for all of the above.

The frontend merges two local rows on top (selected coin's price and
candles), because the backend does not know the UI selection.
"""
from __future__ import annotations

import asyncio
import importlib.util
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path

from .history import DEFAULT_MIN_FREE_BYTES

_BINANCE_ADVICE = (
    "Перевірте інтернет. Якщо помилка повторюється кілька хвилин — "
    "Binance може тимчасово обмежувати запити: зачекайте 5–10 хвилин, "
    "програма сама повторить запит."
)


def _check(check_id: str, title: str, status: str, detail: str, advice: str = "") -> dict:
    return {"id": check_id, "title": title, "status": status,
            "detail": detail, "advice": advice}


def _universe_check(market_service) -> dict:
    cached = getattr(market_service, "_universe_cache", None)
    if cached:
        symbols, fetched_at, _discovered_at = cached
        age_hours = (time.monotonic() - fetched_at) / 3600
        return _check(
            "universe", "Список монет (універс)", "ok",
            f"Завантажено {len(symbols)} USDT-пар Binance "
            f"(оновлюється автоматично приблизно раз на годину; стан на момент: {age_hours:.1f} год тому).",
        )
    error = getattr(market_service, "_universe_last_error", None)
    # Холодний старт: запит списку ще не завершився (кеш порожній, помилки
    # ще немає, fallback-мітки немає). Це нормальний прогрів, а не проблема:
    # жовте попередження на старті змушувало чекати повних 30 с автоповтору.
    if error is None and getattr(market_service, "_universe_fallback_at", None) is None:
        return _check(
            "universe", "Список монет (універс)", "ok",
            "Список монет ще завантажується на старті; доступні 5 основних монет, "
            "повний список підтягнеться автоматично.",
        )
    detail = "Поки доступні лише 5 основних монет."
    if error:
        detail += f" Причина: {error}"
    return _check(
        "universe", "Список монет (універс)", "warn", detail,
        "Зачекайте близько хвилини — програма повторить запит сама. "
        "Якщо триває довше — перевірте інтернет і надішліть скріншот.",
    )


def _prices_check(market_service) -> dict:
    try:
        status = market_service.status()
    except Exception as exc:  # діагностика не повинна падати сама
        return _check("prices", "Ціни основних монет", "error",
                      f"Не вдалося прочитати стан цін: {type(exc).__name__}: {exc}"[:220],
                      "Перезапустіть програму через START.bat; якщо повторюється — надішліть скріншот.")
    connection = str(status.get("connection", "")).upper()
    received = status.get("quotes_received", 0)
    total = status.get("quotes_total", 0)
    if connection == "CONNECTED" and received:
        return _check("prices", "Ціни основних монет", "ok",
                      f"Усі {total} монет оновлюються в реальному часі.")
    if connection == "DEGRADED":
        return _check("prices", "Ціни основних монет", "warn",
                      f"Отримано свіжі ціни лише {received} із {total} монет; інші — з кешу.",
                      "Зачекайте кілька секунд і натисніть «Перевірити ще раз». Якщо триває — перевірте інтернет.")
    # 0.2.45: чесна примітка про кеш — відрізняє свіжий збій (кеш теплий,
    # усе відновиться само) від довгої відсутності цін.
    cached = status.get("quotes_cached")
    stale = status.get("quotes_stale")
    cache_note = ""
    if isinstance(cached, int) and isinstance(stale, int):
        cache_note = f" У кеші свіжих котирувань: {cached} монет, застарілих: {stale}."
    return _check("prices", "Ціни основних монет", "error",
                  f"Свіжі ціни зараз не надходять.{cache_note} Якщо це триває хвилинами під час стартового сплеску запитів (універс, тікери, автозапуск тренування) — це короткочасне обмеження Binance, програма сама повторить запит.",
                  "Перевірте інтернет і зачекайте хвилину. " + _BINANCE_ADVICE)


def _history_check(history_store) -> dict:
    try:
        status = history_store.status()
    except Exception as exc:
        return _check("history", "Історія свічок", "error",
                      f"Не вдалося прочитати історію: {exc}"[:300],
                      "Не видаляйте файли даних вручну. Надішліть скріншот цієї помилки розробнику.")
    mb = status["total_bytes"] / 1024 / 1024
    if not status["all_checksums_ok"]:
        return _check("history", "Історія свічок", "error",
                      "Контрольна сума файлу історії не збігається з маніфестом — дані пошкоджено або змінено вручну.",
                      "Не видаляйте й не правте файли історії вручну. Надішліть скріншот; історію можна дозібрати заново кнопками вище.")
    if status.get("last_error"):
        return _check("history", "Історія свічок", "warn",
                      f"Історія загалом ціла ({status['total_candles']} свічок, {mb:.1f} МБ), але: {status['last_error']}"[:300],
                      "Зверніть увагу на повідомлення; за потреби перезапустіть програму.")
    limit = history_store.disk_limit_bytes
    if limit and status["total_bytes"] / limit > 0.9:
        pct = round(status["total_bytes"] / limit * 100)
        limit_mb = limit / 1024 / 1024
        return _check("history", "Історія свічок", "warn",
                      f"Історія ціла ({status['total_candles']} свічок, {mb:.1f} МБ), але займає {pct}% від внутрішнього ліміту історії програми ({limit_mb:.0f} МБ). Це НЕ ліміт вашого диска.",
                      "Місце на диску тут ні до чого: ліміт — запобіжник програми від надмірного розбухання історії. Нові добори понад нього можуть відхилятися; якщо бачите це знову — надішліть скріншот розробнику, ліміт підніметься.")
    return _check("history", "Історія свічок", "ok",
                  f"Історія ціла: {status['total_candles']:,} свічок, {mb:.1f} МБ.")


_STALE_ROWS_WARN = 1000  # 0.1.87: тривога лише коли експорт відстає суттєво


def _parquet_check(parquet_store) -> dict:
    if importlib.util.find_spec("pyarrow") is None:
        return _check("parquet", "Parquet-експорт", "warn",
                      "Бібліотеку pyarrow не встановлено, експорт недоступний (решта програми працює).",
                      "Один раз запустіть SETUP.bat у папці програми й перезапустіть її через START.bat.")
    try:
        status = parquet_store.status()
    except Exception as exc:
        return _check("parquet", "Parquet-експорт", "error",
                      f"Не вдалося прочитати стан Parquet: {exc}"[:300],
                      "Надішліть скріншот цієї помилки розробнику; вихідна історія від цього не страждає.")
    if not status["all_checksums_ok"]:
        return _check("parquet", "Parquet-експорт", "error",
                      "Контрольна сума Parquet-файлу не збігається з маніфестом.",
                      "Натисніть «Експорт у Parquet» ще раз — файл буде створено заново з цілої історії.")
    rows_behind = int(status.get("stale_rows_behind", 0) or 0)
    if rows_behind >= _STALE_ROWS_WARN:
        return _check("parquet", "Parquet-експорт", "warn",
                      f"Застарілих файлів Parquet: {status['stale_files']} — історія виросла "
                      f"на ~{rows_behind:,} рядків після експорту.",
                      "Експорт оновиться автоматично у фоні (перевірка щохвилини); вручну — кнопками «Експорт у Parquet (інтервал)» або «Зробити все автоматично». (0.2.21)")
    if status["files"] == 0:
        return _check("parquet", "Parquet-експорт", "ok",
                      "Файлів Parquet ще немає — це нормально до першого експорту.")
    stale_note = (f" Застарілих файлів: {status['stale_files']} (~{rows_behind:,} рядків не в експорті) "
                  "— освіжаться наступним експортом."
                  if status["stale_files"] else "")
    return _check("parquet", "Parquet-експорт", "ok",
                  f"Parquet цілий: {status['files']} файлів, {status['total_rows']:,} рядків.{stale_note}")


def _wallet_check(wallet) -> dict:
    try:
        snapshot = wallet.snapshot()
    except Exception as exc:
        return _check("wallet", "Віртуальний гаманець", "error",
                      f"Журнал гаманця не читається або не сходиться: {exc}"[:300],
                      "Не видаляйте файли даних вручну. Надішліть скріншот цієї помилки розробнику.")
    if not snapshot.initialized:
        return _check("wallet", "Віртуальний гаманець", "ok",
                      "Рахунок ще не створено — це нормально до першої купівлі.")
    return _check("wallet", "Віртуальний гаманець", "ok",
                  f"Журнал цілий, баланс сходиться (готівка: {snapshot.cash} USDT).")


def _disk_check(data_dir: Path, min_free_bytes: int = DEFAULT_MIN_FREE_BYTES) -> dict:
    # 0.1.89: чесно називаємо том — дані програми, а не диск із файлами програми.
    drive = data_dir.drive or ""
    where = f" (диск {drive}, дані програми)" if drive else " (дані програми)"
    try:
        free_gb = shutil.disk_usage(data_dir).free / 1024 ** 3
    except OSError as exc:
        return _check("disk", "Місце на диску", "error",
                      f"Не вдалося перевірити диск: {exc}"[:220],
                      "Перевірте, чи доступний диск із програмою, і перезапустіть програму.")
    # STOR-001 (0.4.0): пороги — від політики резерву (запис історії і
    # Parquet зупиняється нижче резерву, тож помилка тут — точна, не натяк).
    reserve_gb = min_free_bytes / 1024 ** 3
    if free_gb < reserve_gb:
        return _check("disk", "Місце на диску", "error",
                      f"Вільно лише {free_gb:.1f} ГБ{where} — менше резерву програми ({reserve_gb:.1f} ГБ).",
                      "Звільніть місце на диску: сторінка «Стан системи» → блок «Контроль диска» покаже, які похідні дані можна прибрати. Нижче резерву історія та Parquet не записуватимуться.")
    if free_gb < reserve_gb * 2:
        return _check("disk", "Місце на диску", "warn",
                      f"Вільно лише {free_gb:.1f} ГБ{where} — близько до резерву програми ({reserve_gb:.1f} ГБ).",
                      "Незабаром може забракнути місця для історії; звільніть кілька гігабайтів або приберіть похідні дані в блоці «Контроль диска».")
    return _check("disk", "Місце на диску", "ok",
                  f"Вільно {free_gb:.1f} ГБ{where} — достатньо.")


def _dataset_check(dataset_store, history_store=None) -> dict:
    try:
        status = dataset_store.status()
    except Exception as exc:
        return _check("dataset", "Датасет даних (DATA-003)", "error",
                      f"Не вдалося прочитати зібраний датасет: {exc}"[:300],
                      "Надішліть скріншот цієї помилки розробнику; історія та Parquet від цього не страждають.")
    if not status["count"]:
        return _check("dataset", "Датасет даних (DATA-003)", "ok",
                      "Датасетів ще не зібрано — це нормально до першої перевірки якості даних.")
    latest = status["datasets"][0]
    overall = str(latest.get("status") or "OK").upper()
    counts = (f"серій: {latest.get('series_count')}, рядків: {latest.get('total_rows')}, "
              f"валідних: {latest.get('ok_count')}, із прогалинами: {latest.get('degraded_count')}, "
              f"невалідних: {latest.get('invalid_count')}, помилок: {latest.get('error_count')}")
    if latest.get('total_feature_rows') is not None:
        counts += f", рядків із повними ознаками: {latest.get('total_feature_rows')}"
    # 0.2.33: серії без Parquet для інтервалу виключено автоматично — це
    # не помилка і не «неповний датасет», а чесна примітка в деталях.
    # 0.2.43: пари без історії на Binance (реєстр unavailable, SNDKBUSDT)
    # називаємо окремо і не подаємо як задачу «дозберіть історію» — вона для
    # них нездійсненна; це стосується й старих маніфестів, де пара ще в
    # списку SKIPPED.
    skipped_count = int(latest.get('skipped_count') or 0)
    unavailable: set[str] = set()
    interval = str(latest.get("interval") or "")
    if history_store is not None and interval:
        try:
            unavailable = set(history_store.unavailable_pairs(interval))
        except Exception:
            unavailable = set()
    shown = [str(item.get("symbol"))
             for item in (latest.get("first_skipped") or [])[:3]
             if item.get("symbol")]
    unavailable_shown = [s for s in shown if s in unavailable]
    other_shown = [s for s in shown if s not in unavailable]
    all_skipped_unavailable = bool(shown) and not other_shown and skipped_count <= len(shown)
    if skipped_count and not all_skipped_unavailable:
        counts += f", виключено без Parquet: {skipped_count}"
    skipped_note = ""
    if skipped_count:
        if all_skipped_unavailable:
            skipped_note = (" Пари без історії на Binance автоматично пропускаються програмою "
                            f"({', '.join(unavailable_shown)}) — це нормально, дій не треба.")
        elif other_shown:
            skipped_note = (" Автоматично виключено з датасету (немає Parquet для інтервалу): "
                            f"{', '.join(other_shown)}.")
            if unavailable_shown:
                skipped_note += (f" Пари без історії на Binance автоматично пропускаються: "
                                 f"{', '.join(unavailable_shown)}.")
        elif unavailable_shown:
            skipped_note = (" Серії без Parquet автоматично виключено з датасету; серед них — пари без "
                            f"історії на Binance ({', '.join(unavailable_shown)}), їм дій не треба.")
        else:
            skipped_note = " Серії без Parquet автоматично виключено з датасету."
    if overall == "INVALID":
        return _check("dataset", "Датасет даних (DATA-003)", "error",
                      f"Останній датасет НЕВАЛІДНИЙ ({counts}).",
                      "Переекспортуйте Parquet і зберіть датасет ще раз; якщо повторюється — надішліть скріншот.")
    if overall == "INCOMPLETE":
        # 0.2.32: називаємо інтервал і першу монету з помилкою — інакше
        # користувачу ні з чого зрозуміти, яку саме серію робити наново.
        first = (latest.get("first_errors") or [{}])[0] or {}
        error_note = (f" Перша помилка серії: {first.get('symbol')}: {first.get('issue')}"
                      if first.get("symbol") else "")
        return _check("dataset", "Датасет даних (DATA-003)", "warn",
                      f"Останній датасет (інтервал {latest.get('interval') or '—'}) зібрано не повністю ({counts}).{error_note}{skipped_note}",
                      "Натисніть «Зробити все автоматично» ще раз — ПОШКОДЖЕНІ Parquet-серії переекспортуються автоматично; вручну: «Експорт у Parquet» для цього інтервалу, потім «Зібрати датасет». Серії, яких просто немає для цього інтервалу (монета не тягнеться на ньому), автоматично виключаються з датасету і помилками не рахуються.")
    if overall == "DEGRADED":
        degraded = latest.get("degraded_series") or latest.get("first_degraded") or []
        names = ", ".join(
            f"{item.get('symbol')} ({item.get('interval') or '—'}): пропущено свічок {item.get('missing_steps')}"
            for item in degraded[:5] if isinstance(item, dict) and item.get("symbol"))
        more = f" та інші ({len(degraded) - 5} серій)" if len(degraded) > 5 else ""
        degraded_note = f" Серії з прогалинами: {names}{more}." if names else ""
        return _check("dataset", "Датасет даних (DATA-003)", "warn",
                      f"Останній датасет із прогалинами ({counts}; пропущено свічок: {latest.get('total_missing_steps')}).{degraded_note}{skipped_note}",
                      "Дозберіть історію кнопками вище, переекспортуйте в Parquet і зберіть датасет ще раз.")
    return _check("dataset", "Датасет даних (DATA-003)", "ok",
                  f"Останній датасет цілий ({counts}).{skipped_note}")


async def build_selfcheck(*, market_service, wallet, history_store, parquet_store,
                          data_dir, dataset_store=None, recovery_state=None,
                          resources_state=None, instruments_state=None,
                          environments_state=None) -> dict:
    """Run all checks; the report itself never raises for a failed check."""
    checks: list[dict] = []

    try:
        await market_service.client._get_server_time_ms(timeout_seconds=6.0)
        checks.append(_check("binance", "Зв’язок із Binance", "ok",
                              "Binance відповідає (серверний час отримано щойно)."))
    except Exception as exc:
        checks.append(_check("binance", "Зв’язок із Binance", "error",
                              f"Binance не відповів: {type(exc).__name__}: {exc}"[:300],
                              _BINANCE_ADVICE))

    checks.append(_universe_check(market_service))
    checks.append(_prices_check(market_service))
    # 0.2.29: перевірки сховищ читають/хешують сотні файлів — тільки у
    # потоках, інакше event loop стоїть і запити ринку ловить тайм-аут
    # оболонки («Час очікування локального backend вичерпано»).
    # DIAG-001p (0.2.86): перевірки сховищ незалежні — паралельно (стіна =
    # найповільніша, а не сума). Послідовний ланцюжок під великим журналом/
    # історією не вкладався в бюджет мосту, і панель «Стан системи» вічно
    # лишалася на «перевіряємо…».
    _store_results = await asyncio.gather(
        asyncio.to_thread(_history_check, history_store),
        asyncio.to_thread(_parquet_check, parquet_store),
        asyncio.to_thread(_wallet_check, wallet),
        asyncio.to_thread(_dataset_check, dataset_store, history_store)
        if dataset_store is not None else asyncio.sleep(0, result=None),
    )
    checks.extend(_store_results[:3])
    _dataset_check_result = _store_results[3]
    if recovery_state is not None:  # REC-001 (0.2.15)
        if recovery_state.get("blocked"):
            detail = "; ".join(recovery_state.get("issues") or [])
            checks.append(_check(
                "recovery", "Звірка після відновлення", "error",
                f"Нові купівлі заблоковано до чистої звірки. Проблеми: {detail}"[:300],
                "У гаманці натисніть «Звірити зараз» після усунення причин; продажі доступні завжди."))
        elif recovery_state.get("warnings"):
            detail = "; ".join(recovery_state["warnings"])
            checks.append(_check(
                "recovery", "Звірка після відновлення", "warn",
                f"Нові входи дозволено, але є зауваження: {detail}"[:300],
                "Перегляньте зауваження у гаманці (розділ «Звірка після відновлення»)."))
        else:
            checks.append(_check(
                "recovery", "Звірка після відновлення", "ok",
                "Сховища узгоджені, нові входи дозволено."))
    if resources_state is not None:  # RES-001 (0.2.16)
        label = str(resources_state.get("label_uk") or resources_state.get("profile") or "—")
        workers = resources_state.get("background_workers")
        reserve = resources_state.get("ram_reserve_gb")
        available = resources_state.get("ram_available_gb")
        if resources_state.get("blocked"):
            checks.append(_check(
                "resources", "Ресурсний профіль", "warn",
                f"Профіль «{label}»: вільно {available} ГБ, резерв {reserve} ГБ — "
                "важкі задачі зараз зупиняться RAM-guardʼом.",
                "Звільніть памʼять або оберіть легший профіль у «Стан системи»."))
        else:
            checks.append(_check(
                "resources", "Ресурсний профіль", "ok",
                f"Профіль «{label}»: важкі задачі паралельно — {workers}, "
                f"резерв памʼяті {reserve} ГБ (вільно {available} ГБ)."))
    if instruments_state is not None:  # INSTRUMENT-001 (0.2.17)
        if not instruments_state.get("records"):
            checks.append(_check(
                "instruments", "Реєстр інструментів", "warn",
                "Реєстр порожній: ще не було жодної синхронізації з Binance.",
                "У «Стан системи» натисніть «Синхронізувати реєстр інструментів»."))
        elif instruments_state.get("invalid_lines"):
            checks.append(_check(
                "instruments", "Реєстр інструментів", "warn",
                f"Відомо символів: {instruments_state.get('symbols_known')}, "
                f"снапшотів: {instruments_state.get('snapshots')}, "
                f"пошкоджених рядків: {instruments_state.get('invalid_lines')}.",
                "Пошкоджені рядки пропущено; за потреби зробіть нову синхронізацію."))
        else:
            checks.append(_check(
                "instruments", "Реєстр інструментів", "ok",
                f"Відомо символів: {instruments_state.get('symbols_known')}, "
                f"снапшотів: {instruments_state.get('snapshots')}."))
    if environments_state is not None:  # WALLET-002 (0.2.18)
        if environments_state.get("isolated"):
            checks.append(_check(
                "environments", "Ізоляція середовищ", "ok",
                "Spot / Futures / BNB-резерв / Експерименти — окремі журнали; "
                "торговий контур лише Spot."))
        else:
            checks.append(_check(
                "environments", "Ізоляція середовищ", "error",
                "Кілька середовищ ділять ОДИН журнал — ізоляцію порушено!",
                "Перевірте каталог даних програми; не запускайте кілька копій на одних даних."))
    if dataset_store is not None:
        checks.append(_dataset_check_result)
    checks.append(await asyncio.to_thread(
        _disk_check, Path(data_dir),
        history_store.min_free_bytes if history_store is not None else DEFAULT_MIN_FREE_BYTES))

    overall = ("error" if any(c["status"] == "error" for c in checks)
               else "warn" if any(c["status"] == "warn" for c in checks)
               else "ok")
    return {
        "status": overall,
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "checks": checks,
    }
