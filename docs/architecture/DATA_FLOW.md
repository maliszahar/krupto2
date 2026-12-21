# Потік даних першої версії

1. `frontend` просить тільки дозволені GET маршрути.
2. У Electron Renderer IPC іде через `desktop/preload.cjs` до вузького allowlist у Main; Main додає короткоживучий локальний токен.
3. У браузерному dev режимі Vite proxy додає session token. Python API прив’язаний до `127.0.0.1:8765`.
4. `backend/app/market.py` звертається тільки до публічних Binance Spot REST endpoints: `ticker/24hr`, `ticker/bookTicker`, `klines`.
5. Відповідь парситься у `Decimal`; у мережевому форматі UI точні значення передаються як рядки.
6. API повертає timestamps та джерело. Помилка з’єднання повертає 503/позначений stale стан, не mock ціну.
7. Renderer оновлює дані/стан, не виконує торгову бізнес-логіку.

Наразі немає websocket streams, SQLite, order engine чи forecast pipeline.
