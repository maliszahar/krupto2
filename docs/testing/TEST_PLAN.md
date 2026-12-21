# План перевірки першого вертикального зрізу

## Автоматичні перевірки

- Python: strict Decimal parsing; malformed/NaN/Infinity/negative data; OHLC/time checks; Decimal spread independent value; public API scope; stale cache; recovery after failed batch; aggregate state; session/origin guards; poll/stale thresholds.
- Frontend: formatting; candle response selection guards for symbol/timeframe; out-of-order response guard.
- Desktop/security Node tests: API allowlist; exact origin; packaged file URL; bounded restart backoff; loopback Vite, public preview without backend proxy, token not exposed in preload, single backend owner.
- Strict TypeScript, Vite production build, npm dependency audit.

## Етап 03 — Ledger

- Golden vectors із зафіксованими очікуваними Decimal балансами: opening entry та внутрішнє резервування з 8 fractional digits.
- Дебет/кредит балансується окремо за кожним активом; активи різних валют ніколи не взаємозаліковуються.
- Відхилити float, NaN/Infinity, від'ємний/нульовий/надмірний масштаб, duplicate account/asset, невідомий тип рахунку та незбалансований запис без побічних змін.
- Повторний і конкурентний idempotency key не впливає на баланс удруге; той самий ключ з іншим payload має conflict.
- Журнал і рахунки append-only; перевірити rollback при account-type conflict.
- Пошкодити тільки похідний balance projection, підтвердити невдалий audit, rebuild із незмінного журналу, закрити/відкрити БД і повторно звірити balances.
- Звірити high-precision Decimal golden value без float/округлення.

Поточний набір цих перевірок — `backend/tests/test_ledger.py`. Це автоматичні тести SQLite-модуля, не Windows E2E, не wallet UI, не fee engine та не approval для торгівлі.

## Інтеграційні перевірки (вимагають дозволеної Binance мережі)

1. `GET /api/health` доступний без токена.
2. Інші API маршрути повертають 401 без локального session token.
3. `/api/system/status` із локальним токеном віддає різні `poll_interval_seconds` і `stale_after_seconds`.
4. Отримати snapshot для п’яти пар; для кожної відповіді перевірити shape, позитивні ціни, Bid ≤ Ask та volumes.
5. Не тлумачити `local_receive_time` як event time: ticker/book `event_time_ms` залишити null.
6. Відтворити partial failures: окремі stale/missing стани; aggregate `DEGRADED`; `last_cycle_success=false`.
7. Після відновлення мережі запустити новий цикл і перевірити відновлення без перезапуску process.
8. Переконатися, що preview UI не відкриває системний endpoint через Vite proxy.

## Electron / Windows — поки UNVERIFIED

- Перевірити один backend process, authenticated readiness, startup log, п’ять обмежених restart attempts, backend failure dialog, завершення дочірнього процесу.
- Перевірити preload IPC, точне порівняння origin, deny window-open, CSP.
- Перевірити Windows userData ACL, DPI, шляхи з пробілами, українські символи та installer packaging у чистій Windows VM.

## Не перевірено

Жодних тестів реальної торгівлі: таких функцій немає. Binance live, Windows Electron GUI, installer, soak/performance — не пройдені.
