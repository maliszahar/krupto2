# Відомі проблеми та обмеження

1. **Windows / Electron runtime — UNVERIFIED.** Середовище розробки Linux, а не фізична Windows 11; Electron binary не було завантажено через TLS-помилку sandbox. GUI, DPI, `.bat`-сценарії та дочірній процес на Windows не перевірені.
2. **Binance live — BLOCKED у sandbox.** Прямий probe завершувався TLS EOF. Публічний API з ПК користувача, географічна доступність і live перепідключення не перевірені.
3. **Час ринкової події ticker — невідомий.** Binance 24hr ticker і bookTicker у цьому інтеграційному шляху не надають часу події. Backend повертає `event_time_ms: null`, окремий `local_receive_time`, а UI не називає такий стан live/актуальним.
4. **Публічне preview — лише інтерфейс.** У sandbox preview немає backend і Vite proxy; воно не проксить локальний токен та системний статус. Для функціональної desktop-версії використовується `npm run dev` або `START.bat`.
5. **Windows installer не зібраний.** Backend Python runtime packaging і clean Windows VM acceptance tests ще не зроблені. Не розповсюджувати installer.
6. **Ledger підключено як paper-гаманець (Stage 05).** Decimal double-entry журнал через API/UI у userData; ручні Market купівля/продаж за умовними §17 комісіями в USDT (BNB-оплата та maker/taker-вибір у живому шляху відсутні). Відновлення зі снепшота є (0.1.40, AUD-10). Forecasting/backtester/ML не реалізовані (Stage 08+).
7. **Tamper-evidence обмежена власником файла (AUD-23, задокументовано).** Тригери й fingerprint захищають від випадкових правок; субʼєкт із записом до SQLite може узгоджено переписати історію разом із fingerprintʼами (hash-ланцюга немає). Для локального single-user paper це прийнята межа; LEDGER-003 у матриці це визнає.
8. **Аудит 0.1.38 (AUD-01…23):** HIGH і MEDIUM/LOW закрито у 0.1.39–0.1.40, крім задокументованих: AUD-03 (ручні купівлі без SL дозволені рішенням продукту — чесне попередження в UI), AUD-10 закрито кодом, AUD-23 вище. Повний список — CHANGELOG 0.1.39/0.1.40.
9. Повторювати `npm audit` перед релізом; останній прогін у sandbox показав 0 vulnerabilities.
