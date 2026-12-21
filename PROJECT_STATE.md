# Поточний стан проєкту

- **Версія:** 0.1.0, перший вертикальний зріз.
- **Гілка:** `arena/1a032086-krupto2`.
- **Режим:** тільки читання публічних Binance Spot даних. Реальні ордери, гаманці, паперова торгівля й ML відсутні.
- **Пари:** BTCUSDT, ETHUSDT, SOLUSDT, BNBUSDT, XRPUSDT.
- **Backend:** FastAPI тільки на `127.0.0.1:8765`, локальна сесія для всіх API крім health; системний статус містить окремі poll/stale інтервали.
- **Чесність часу:** ticker/book REST відповіді мають `event_time_ms: null`; backend віддає `local_receive_time` окремо, а UI повідомляє, що час ринкової події невідомий. Точна свіжість цін не VERIFIED.
- **Стан пакета котирувань:** одна відповідь для 5 пар, aggregate `CONNECTED` / `DEGRADED` / `DISCONNECTED`, успішний цикл лише якщо всі дані пройшли quality gate.
- **Electron:** один власник backend — Main; токен не відкривається Renderer; preload надає тільки `request()`. Electron runtime у цьому середовищі не запущений.
- **Dev/network boundary:** локальний Vite слухає loopback і не проксить токен. Public preview слухає потрібний sandbox host, але віддає тільки frontend — без backend, системних даних і proxy.
- **Докази:** `docs/testing/TEST_REPORT.md`; статус вимог — `REQUIREMENTS_MATRIX.md`; аудит-знахідки та відповіді — `docs/testing/AUDIT_REMEDIATION.md`.
- **Обмеження:** прямий Binance probe заблокований TLS EOF sandbox; фізична Windows/GPU, installer і desktop запуск не перевірені. Віртуальний ledger, trading engine, risk, ML і backtest не реалізовані.
