# Зміни

## 0.1.3 — час отримання котирувань і версійований ZIP

- Картки показують місцевий час отримання відповіді; графік фіксує час завантаження саме свічок.
- Додано створення ZIP `Crypto AI Scalper Pro  2 Z v<version>.zip` через `PACKAGE.bat`.
- Оновлено назву програми до Crypto AI Scalper Pro  2 Z.

## 0.1.2 — перевірка PID дочірнього процесу Uvicorn

- Readiness proof підписує PID backend і його ланцюжок батьківських PID.
- Electron приймає точний дочірній PID або автентифікований Uvicorn-процес, якщо він є нащадком запущеного процесу Python.
- Збережено HMAC-перевірку та перевірку активного ChildProcess; додано тести прямого і вкладеного PID сценаріїв.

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
