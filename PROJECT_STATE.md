# Поточний стан проєкту

- **Версія:** 0.1.0, ранній етап розробки.
- **Гілка:** `arena/1a032086-krupto2`.
- **Поточна контрольна точка:** Етап 01 реалізований; Етап 02 реалізований у коді, Binance live інтеграція заблокована TLS EOF у sandbox; Windows/Electron перевірки ще не виконані.
- **Продуктовий режим:** лише читання публічних Binance Spot даних. Торгівлі, паперового гаманця та ML ще немає.
- **Початкові пари:** BTCUSDT, ETHUSDT, SOLUSDT, BNBUSDT, XRPUSDT.
- **Інтерфейс:** українська панель із даними, Bid/Ask/spread, свічковим графіком, health/system показниками та довідкою для початківця.
- **Backend:** FastAPI на `127.0.0.1:8765`; захист локальною сесією; Binance public REST; stale-status.
- **Desktop:** Electron із context isolation, sandbox, обмеженим IPC та запуском Python child process у режимі розробки.
- **Поточні докази:** див. `PROGRESS.md`, `docs/testing/TEST_REPORT.md`.
- **Важливі обмеження:** поточне середовище Linux, не фізичний Windows; реальний Binance API може бути недоступний через мережеві обмеження sandbox; інсталятор Windows не перевірений; Python backend пакування в installer ще не зроблено.
