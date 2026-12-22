# Поточний стан проєкту

- **Версія:** 0.1.3, час отримання даних і версійований ZIP-пакет.
- **Гілка:** `arena/1a032086-krupto2`.
- **Режим:** застосунок UI поки тільки читає публічні Binance Spot дані. Реальні ордери відсутні. Додано ізольоване ядро віртуального double-entry ledger (етап 03); воно не інтегроване в API/UI, wallet, fees чи paper trading.
- **Пари:** BTCUSDT, ETHUSDT, SOLUSDT, BNBUSDT, XRPUSDT.
- **Backend:** FastAPI тільки на `127.0.0.1:8765`, локальна сесія для всіх API крім health; системний статус містить окремі poll/stale інтервали.
- **Чесність часу:** ticker/book REST відповіді мають `event_time_ms: null`; UI показує місцевий час отримання, а графік — час відкриття свічок та окремий час завантаження. Час самої ринкової угоди для ticker не повертається, тому точна свіжість ціни не VERIFIED.
- **Стан пакета котирувань:** одна відповідь для 5 пар, aggregate `CONNECTED` / `DEGRADED` / `DISCONNECTED`, успішний цикл лише якщо всі дані пройшли quality gate.
- **Electron:** один власник backend — Main; токен не відкривається Renderer; preload надає тільки `request()`. Electron runtime у цьому середовищі не запущений.
- **Dev/network boundary:** локальний Vite слухає loopback і не проксить токен. Public preview слухає потрібний sandbox host, але віддає тільки frontend — без backend, системних даних і proxy.
- **Докази:** `docs/testing/TEST_REPORT.md`, `docs/architecture/LEDGER.md`; статус вимог — `REQUIREMENTS_MATRIX.md`; обмеження — `KNOWN_ISSUES.md`.
- **Обмеження:** прямий Binance probe заблокований TLS EOF sandbox; фізична Windows/GPU, installer і desktop запуск не перевірені. Після ledger foundation торговий engine, wallet/fees, risk, ML і backtest ще не реалізовані.
