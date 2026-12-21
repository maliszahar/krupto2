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
- Етап 03: ізольований SQLite double-entry journal на Decimal — атомарні per-asset проводки, унікальні idempotency keys, незмінні journal rows, audit/rebuild похідних балансів і reopen recovery. Немає trading API, exchange інтеграції чи UI інтеграції.
- Регресійні backend/frontend/security тести й оновлені документи/матриця.

## Перевірено в sandbox (не Windows, не live Binance)

- Python: 35 tests, з них 11 для ledger (останній прогін — `docs/testing/TEST_REPORT.md`).
- Frontend: 5 тестів; Desktop/security: 9 Node tests.
- `npm run typecheck`, `npm run build`, `npm audit` (0 vulnerabilities), syntax checks.
- Binance live, Electron binary/runtime, Windows GUI та installer не перевірені.

## Важливі обмеження

- Тільки відкриті Spot REST endpoints; event time для ціни/Bid/Ask не підтверджений.
- Немає WebSocket, інтегрованого paper wallet/order simulator, комісійного engine, risk, ШІ чи Futures. Ledger — лише ізольоване ядро без користувацького гаманця.
- Публічне preview — лише frontend, не запускає backend і не проксить токен.
