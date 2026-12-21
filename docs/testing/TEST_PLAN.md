# План перевірки першого вертикального зрізу

## Автоматичні перевірки

- Python: strict Decimal parsing; malformed/NaN/Infinity/negative data; OHLC/time checks; Decimal spread independent value; public API scope; stale cache; recovery after failed batch; aggregate state; session/origin guards; poll/stale thresholds.
- Frontend: formatting; candle response selection guards for symbol/timeframe; out-of-order response guard.
- Desktop/security Node tests: API allowlist; exact origin; packaged file URL; bounded restart backoff; loopback Vite, public preview without backend proxy, token not exposed in preload, single backend owner.
- Strict TypeScript, Vite production build, npm dependency audit.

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
