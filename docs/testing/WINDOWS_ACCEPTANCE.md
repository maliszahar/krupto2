# Коротка Windows 11 перевірка Source Build

Це smoke/acceptance для локального вихідного дерева; вона не замінює інсталяторний, ACL чи довготривалий тест і не оголошує Windows VERIFIED без отриманого логу. Скрипт запускає тільки `npm run dev` з вказаного checkout, робить повторний запуск, просить своє вікно закритися штатно і перевіряє лише його відстежені процеси.

## Перед запуском

1. Оновіть checkout до актуальної версії гілки й перевірте у `package.json`, що це версія **0.1.14**.
2. Якщо dependencies ще не встановлені, запустіть `SETUP.bat` і дочекайтеся успішного завершення.
3. Закрийте попередні вікна цієї програми вручну, щоб результати були однозначні. Не завершайте процеси через Task Manager лише тому, що назва схожа: скрипт нижче не зупиняє жодного стороннього PID.

## Автоматизований запуск

Від PowerShell у корені checkout:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\WINDOWS_ACCEPTANCE.ps1
```

Опційно можна задати явний root, таймаути та місце звіту:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\WINDOWS_ACCEPTANCE.ps1 `
  -AppRoot (Get-Location).Path `
  -StartupTimeoutSeconds 120 `
  -CloseTimeoutSeconds 30 `
  -LogPath "$env:TEMP\krupto2-windows-check.json"
```

Скрипт перевіряє початкове вікно, рівно один app-owned Uvicorn child, відновлення після контрольованого падіння саме цього child, single-instance lock, штатне закриття та зникнення записаних backend PID. Для crash test він повторно звіряє PID із Uvicorn startup log, поточною таблицею процесів і деревом нащадків test-owned launch, після чого викликає `Process.Kill()` лише для цього конкретного Python/Uvicorn PID. Це навмисне примусове завершення одного відомого дочірнього процесу як симуляція аварії; невідомі процеси, сторонні PID і legacy port `8765` не опитуються й не зупиняються. Вікна закриваються лише через `CloseMainWindow()` нащадкам запусків тесту. Якщо crash target не проходить перевірки власності, скрипт відмовляється його завершувати.

Виходи й підсумок зберігаються як JSON у `%TEMP%` (або у `-LogPath`); поруч створюються `.stdout.log` та `.stderr.log` для кожного launch. Якщо існує `.local\backend-start.log`, його шлях буде у JSON. Надішліть JSON і два журнали запуску після прогону. Перед відправленням можна переглянути файли на локальні імена шляхів; у них не має бути session token.

## Після тесту

- `PASS` підтверджує лише в цьому прогоні старт, контрольоване відновлення одного backend після crash injection із маркером authenticated readiness, single-instance behavior і graceful cleanup у конкретному Windows середовищі. Це не доказ повного production recovery, загального аудиту, installer/signed release чи інших Windows гейтів.
- `FAIL` — збережіть усі логи, не запускайте ще кілька копій і не вбивайте невідомі процеси.
- Для Virtual Wallet наступним окремим гейтом буде створити тестовий баланс, закрити/перезапустити програму, перевірити збереження балансу/журналу та відкриття dated SQLite snapshots на копії тестової БД. Не вводити API keys і не проводити реальні угоди. Real Wallet не реалізований і залишиться вимкненим.
