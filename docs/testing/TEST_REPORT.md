# Звіт перевірки першого вертикального зрізу

**Дата:** 2026-12-21. Це перевірки sandbox, не результат на фізичній Windows-машині.

## Фактично виконано

- Python tests: `8 passed` — market quote Decimal/spread and crossed-book rejection, candle parsing, health, session token, untrusted Origin rejection, stale-cache state, public client has no order methods.
- Frontend tests: `2 passed` — безпечне форматування чисел і missing values.
- `npm run typecheck`: пройшло.
- `npm run build`: пройшло; frontend assets створено локально.
- `npm audit`: `0 vulnerabilities` після оновлення Electron/Vitest і вилучення невикористаного installer dependency.
- `git diff --check`: пройшло.
- Local preview: `GET /` → HTTP 200; local proxy `/api/market/symbols` → HTTP 200; unauthenticated local `/api/market/symbols` → HTTP 401.
- Binance probe: `GET https://api.binance.com/api/v3/ping` не пройшов через `ConnectError: TLS/SSL connection has been closed (EOF)`. API price endpoint повертає HTTP 503 українською, без fake quote.

## Не перевірено

- Прямий Binance доступ на ПК користувача чи із дозволеної мережі.
- Electron runtime запуск: завантаження Electron binary перервалося через TLS certificate verification у sandbox; npm пакети встановлювалися з `--ignore-scripts` лише для web/test перевірок.
- Windows GUI, DPI, `.bat` scripts, Windows Job Object, installer та signed build.
- GPU/CUDA/VRAM/температура користувацького комп’ютера.
- Soak/performance tests.

**Висновок:** фундамент/API і UI збираються та проходять локальні unit/security перевірки. Інтеграційна Binance перевірка заблокована мережевою TLS-помилкою середовища, тому live quotes не позначені як verified.
