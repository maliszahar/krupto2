# План перевірки першого вертикального зрізу

## Автоматичні перевірки

- Python: парсинг формату Binance ticker/book ticker, Decimal spread, whitelist символів, формат свічок, незахищений health, token guard.
- TypeScript: strict typecheck.
- Frontend: Vitest для форматування UI.
- Frontend production build.

## Інтеграційні перевірки (вимагають Binance доступу)

1. `GET /api/health` доступний.
2. З токеном прочитати whitelist symbols.
3. Запросити п’ять ticker і відповідні candles.
4. Перевірити позитивні/валідні timestamps і ціну, Bid, Ask.
5. Переконатися, що spread = Ask − Bid.
6. Від’єднати мережу/підмінити HTTP error у тесті: UI показує помилку або позначений stale cache, а не старий live badge.
7. Перевірити повторне отримання після відновлення з’єднання.

## Electron / Windows — поки заблоковано середовищем

- Перевірити старт/вихід Python child process, повний UI у Windows, DPI, шлях з пробілами, українські символи.
- Перевірити локальний preload IPC allowlist, відхилення неперевірених URL, контент-сек’юріті та жодного прямого доступу renderer до Node.
- Пакувати backend разом із Python залежностями, потім тестувати інсталятор/оновлення/збереження user data на чистій Windows VM.

## Не перевірено

Жодних тестів реальної торгівлі: у коді такі функції заборонені й відсутні.
