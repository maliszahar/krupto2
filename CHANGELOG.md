# Зміни

## 0.1.1 — надійний запуск локального сервера

- Electron Main звертається до власного backend напряму через HTTP loopback без системних proxy settings.
- Readiness-перевірка лишається прив'язаною до PID дочірнього процесу та HMAC proof; журнал тепер записує діагностичні прапорці без секрету.
- Додано bounded JSON/timeout обробку локального HTTP клієнта й тест прямого loopback-запиту.

## 0.1.0 — перший робочий фундамент

- Додано український огляд ринку, пояснення простими словами та помітний paper-only банер.
- Додано FastAPI read-only backend із публічними Spot endpoints та системним статусом.
- Додано Electron main/preload із sandbox/context isolation та IPC allowlist.
- Додано scripts для setup/start/tests/diagnostics на Windows.
- Окреслено roadmap і traceability matrix; ML/торгівля не реалізовані.
