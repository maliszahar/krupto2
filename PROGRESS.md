# Прогрес розробки

## Реалізовано

- Українська темна панель і покрокове пояснення для початківця.
- Read-only Binance Spot API для п'яти пар; сувора перевірка чисел, символу, bid/ask та OHLC, без malformed-to-zero підміни.
- Нестверджений event time для 24hr ticker/bookTicker: `event_time_ms: null`, окремий `local_receive_time`, UI чесно показує невизначеність.
- Batch snapshot із агрегованим `CONNECTED` / `DEGRADED` / `DISCONNECTED`; цикл успішний лише коли всі п'ять котирувань пройшли schema/data-quality перевірки.
- Окремі `poll_interval_seconds` та `stale_after_seconds`; свічки використовують Binance server clock.
- Per-symbol stale/відсутній стан, без статичних декоративних графіків; захист від переплутування пізніх candle-відповідей.
- Electron security: token залишається в Main; preload надає лише `request()`, точний origin allowlist, заблоковані нові вікна.
- Один backend-власник: Electron Main; Vite loopback-only у локальному dev без token-injecting proxy. Public preview роздає лише UI.
- Dev orchestration запускає Electron CLI через Node argv без Windows `.cmd` shell shim; шляхи проєкту з пробілами не розбиваються на частини. Vite автоматично обирає наступний вільний loopback порт, а Electron і CSP отримують саме фактичний `127.0.0.1` origin.
- Authenticated readiness, backend log та bounded supervised restart із backoff 1, 2, 4, 8, 16 секунд (максимум п'ять повторних спроб).
- Етап 03: SQLite double-entry journal на Decimal (атомарні per-asset проводки, idempotency, audit/rebuild). З 0.1.17 журнал підключено як paper-гаманець (Stage 05: API/UI, ручні Market купівля/продаж, історія операцій, відновлення зі снепшотів з 0.1.40).
- Регресійні backend/frontend/security тести й оновлені документи/матриця.
- Golden Financial Cases 01–09 із розділу 18 Master Specification V3.0 як незалежні тести (`backend/tests/test_golden_fee_cases.py`): усі проходять; тарифи в них — умовні параметри специфікації, не тарифи Binance.
- Збереження робочого простору фронтенду (монета, інтервал, меню, сторінка) із валідацією при відновленні.

## Перевірено в sandbox (не Windows, не live Binance)

- Python: 315 tests, Vitest 41, Node 34 (останній прогін 0.1.42 — `docs/testing/TEST_REPORT.md`).
- `npm run typecheck`, `npm run build`, syntax checks; живий backend у sandbox: health 200, без токена 401, ціни без доступу до Binance — чесний DISCONNECTED/UNAVAILABLE.
- Binance live, Electron binary/runtime, Windows GUI та installer не перевірені.

## Важливі обмеження

- Тільки відкриті Spot REST endpoints; event time для ціни/Bid/Ask не підтверджений.
- Немає WebSocket, ML/backtest/Futures (Stage 08+, NOT_STARTED у матриці). Paper wallet, risk-гейт, захисні SL/TP (фоновий цикл), історія/Parquet/датасет/ознаки реалізовані (Stage 05–07, sandbox TESTED; Windows — USER PROVIDED за чеклистом).
- Публічне preview — лише frontend, не запускає backend і не проксить токен.
