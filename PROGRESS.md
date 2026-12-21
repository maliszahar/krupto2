# Прогрес розробки

## Реалізовано в першому циклі

- Початкова документація, roadmap, матриця вимог і hardware profile.
- Українська темна панель із мобільним/віконним layout, сповіщенням про paper-only режим і довідкою для новачка.
- Python API: health, system status, whitelisted symbols, ticker, candles.
- Публічні Binance Spot endpoints із Decimal spread, джерелом та timestamp.
- API loopback/auth guard і Electron preload IPC allowlist.
- Періодичне оновлення в інтерфейсі, no-data/stale UX.
- Windows helper `.bat` scripts і локальне Python virtualenv.
- Свічковий графік реалізовано локальним SVG; зовнішніх шрифтів і mock-spakrline немає.
- npm dependency audit після видалення невикористаного installer tool: 0 vulnerabilities.

## Фактично пройшло перевірки

- 6 Python unit/security tests, 2 frontend tests.
- TypeScript strict check та Vite production build.
- `npm audit`: 0 vulnerabilities.
- Локальний Vite preview і token-auth API перевірені curl.

## Ще не підтверджено

- Інтеграційне з’єднання Binance з sandbox (TLS EOF; public API повертає контрольований 503).
- Запуск Electron (Electron binary install перервався через TLS сертифікат).
- Windows запуск/GUI/installer.
- Тести, typecheck та production build — виконати до позначення статусу.
