# Відомі проблеми та обмеження

1. **Windows / Electron runtime — UNVERIFIED.** Середовище розробки Linux, а не фізична Windows 11; Electron binary не було завантажено через TLS-помилку sandbox. GUI, DPI, `.bat`-сценарії та дочірній процес на Windows не перевірені.
2. **Binance live — BLOCKED у sandbox.** Прямий probe завершувався TLS EOF. Публічний API з ПК користувача, географічна доступність і live перепідключення не перевірені.
3. **Час ринкової події ticker — невідомий.** Binance 24hr ticker і bookTicker у цьому інтеграційному шляху не надають часу події. Backend повертає `event_time_ms: null`, окремий `local_receive_time`, а UI не називає такий стан live/актуальним.
4. **Публічне preview — лише інтерфейс.** У sandbox preview немає backend і Vite proxy; воно не проксить локальний токен та системний статус. Для функціональної desktop-версії використовується `npm run dev` або `START.bat`.
5. **Windows installer не зібраний.** Backend Python runtime packaging і clean Windows VM acceptance tests ще не зроблені. Не розповсюджувати installer.
6. **Ledger — лише ізольований foundation.** Decimal double-entry журнал має unit/golden тести, але ще не підключений до API/UI/userData і не є wallet. BNB fee engine, paper-order engine, risk engine, forecasting і backtester не реалізовані. Перевагу не перевіряли.
7. Повторювати `npm audit` перед релізом; останній прогін у sandbox показав 0 vulnerabilities.
