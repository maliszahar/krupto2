# Відомі проблеми та обмеження

1. Середовище розробки Linux, а не фізична Windows 11; Windows GUI, GPU і installer не перевірені.
2. Під час першого `npm install` Electron не зміг завантажити платформний binary через `unable to verify the first certificate`. Залежності встановлено повторно з `--ignore-scripts` лише для frontend build/tests; Electron runtime не готовий у цьому sandbox. Не вимикали перевірку TLS.
3. Доступність Binance API з sandbox не підтверджена. Поточні помилки мають відображатися без вигаданих чисел.
4. Windows installer не реалізується на цьому кроці: немає Windows GUI/runtime у sandbox; окрім того, Python runtime packaging ще не готовий. Не розповсюджувати build.
5. Графік наразі показує area-лінію закриття, а не японські свічки; це обмеження UI першого етапу.
6. У меню є майбутні розділи, які не реалізовані: вони показують чесне повідомлення «ще готується».
7. Після вилучення невикористаного Electron Builder та оновлення Electron/Vitest до актуальних сумісних версій, `npm audit` показав 0 vulnerabilities. Повторювати аудит перед релізом.
