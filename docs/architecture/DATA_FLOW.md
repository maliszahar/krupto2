# Потік даних першої версії

1. Electron Renderer викликає лише метод `request()` з вузького sandboxed preload.
2. Electron Main перевіряє sender, маршрут із allowlist і додає локальний session token до GET запиту. Токен не передається до Renderer.
3. Python API слухає тільки `127.0.0.1:8765`; всі `/api/*`, крім несекретного health, вимагають токен і перевірку Origin.
4. `backend/app/market.py` звертається тільки до відкритих Binance Spot REST endpoints: `ticker/24hr`, `bookTicker`, `klines` і `/time` для позначення закритої свічки.
5. Ринкові числові поля проходять сувору Decimal/shape/OHLC перевірку. Некоректний payload відхиляється; його не перетворюють на нуль.
6. Ticker/book payload не мають підтвердженого event timestamp у цьому endpoint наборі: API повертає `event_time_ms: null` і незалежний `local_receive_time`. UI не називає це підтвердженою live ціною.
7. Один batch запит отримує п'ять котирувань. `quotes_received` рахує лише успішні відповіді в поточному циклі: усі п'ять дають `CONNECTED`, частина — `DEGRADED`, нуль — `DISCONNECTED`, навіть якщо показується кеш. Невдала спроба показує `CACHED` поки вік кешу не перевищив `stale_after_seconds`, далі — `STALE`; UI показує ці стани окремо для кожної монети.
8. Локальний Vite у dev слухає loopback і не має API proxy. Public sandbox preview слухає зовнішній preview host лише для frontend; backend і token proxy там не запускаються.
9. Інтерфейс не виконує фінансову бізнес-логіку й не може створювати реальні ордери.

Market API/UI зараз не відкривають SQLite й не використовують ledger. Ізольований SQLite/Decimal ledger foundation описаний у `docs/architecture/LEDGER.md`; він не є частиною live data flow. Немає WebSocket, order engine чи forecasting pipeline. Electron runtime/Windows поведінка ще не перевірені.
