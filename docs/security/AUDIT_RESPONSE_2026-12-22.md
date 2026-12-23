# Відповідь на незалежний аудит 0.1.14

Цей документ фіксує виконані дії за вибраними findings звіту `AUDIT_REPORT-3.md`. Він не є повторним повним аудитом і не змінює загальний audit verdict на PASS.

## Усунення розбіжності HEAD/ZIP (AUD-011)

З вихідного архіву 0.1.14 синхронізовано source tree до поточної робочої гілки: `package.json` і `package-lock.json`, backend/frontend/Electron код, lock-файли, тести, acceptance harness і документацію. Архіви перебудовані з цього ж source tree. Версія 0.1.14 доступна безпосередньо в Git source; її не слід вважати лише окремим ZIP.

## AUD-008 — reserve не віднімається двічі

`CASH` та `RESERVED` є окремими asset accounts. Коли резерв уже перенесено з CASH, доступна сума дорівнює балансу CASH; повторне віднімання `RESERVED` занижувало доступний баланс і помилково відхиляло стан `cash=400, reserved=600`. Валідатор тепер вимагає невід'ємні balances, а `available = cash`. Додано snapshot regressions для reserve 0/100/600/1000 USDT із загального opening balance 1000.

Обмеження: reserve/order transitions досі не реалізовані; wallet блокує невідомі journal entries. Цей fix виправляє account invariant, але не означає прийняття Stage 05.

## AUD-010 — base fee та BNB exhaustion

Умовна модель fill тепер уміє fee у BASE, QUOTE та BNB. Для BNB fill вимагає явний доступний баланс та BNB/quote ціну. Якщо BNB не вистачає, застосовується повна undiscounted fee у BASE; коли вистачає — BNB discount застосовується до fee. Long PnL і break-even враховують net base quantity після entry fee у BASE; для BNB break-even потрібні явні BNB balance та ціна. Додані golden regressions на умовних ставках для BUY 1 @ 100, точного/недостатнього BNB та net-position PnL.

Це не повна Binance fee implementation: відсутні офіційні Master Specification cases 01–09, tax/special fee treatment, біржові precision/step/min-notional rules та live fee validation. Stage 04 лишається IN_PROGRESS; ставки тестів — conditional fixtures.

## AUD-012 та AUD-026 — package acceptance і матричні статуси

`RUN_WINDOWS_ACCEPTANCE.bat` приведено до CRLF. Повний Python suite успішно пройшов і в source tree, і після розпакування перебудованого ZIP. Вимога evidence посилена: тест матриці перевіряє точний перелік `VERIFIED` IDs (`SYS-002`, `SYS-006`) та наявність checked-in Windows evidence з SHA-256 архіву; довільне збільшення VERIFIED більше не приймається.

## Перевірки поточного source tree та архіву

- Python: `backend/tests` — 112 passed.
- npm: Vitest 16 passed; Node 22 passed.
- `npm run typecheck` і `npm run build` — успішно.
- Повторено Python, npm, typecheck і build із розпакованого ZIP; усі пройшли.
- `scripts/check_requirements.py` — 99 IDs; VERIFIED 2; перелік обмежено evidence test-ом.
- Windows source-build 0.1.14 controlled crash/restart — два користувацькі PASS прогони: `docs/testing/evidence/WINDOWS_ACCEPTANCE_2026-12-22.md`.

## Залишаються відкритими

AUD-013 кодово усунуто в поточній робочій гілці: watchdog та application shutdown застосовують SIGTERM із 1.5-секундним grace, потім SIGKILL лише до Main-owned child; Node integration підтверджує SIGKILL для SIGTERM-ігноруючого процесу, контрольований restart реального Python/Uvicorn child після watchdog trigger і cleanup перед app quit. Це автоматизований Linux/runtime доказ, не фізичний Windows/Electron GUI acceptance; ця зміна ще не є частиною ZIP 0.1.14 попередніх користувацьких Windows acceptance прогонів. AUD-016 кодово усунуто в поточній гілці: перевірка `closeTime` проти Binance server time відхиляє ticker, де остання угода старша за 15 секунд; candles API вимагає точну кількість, маркує `EMPTY`/`INCOMPLETE`/`STALE`, передає вік і expected/received counts, а UI показує ці діагностики. Регресії покривають вік свічок 1, 2 і 1440 інтервалів та порожні/короткі набори. Доказ обмежений mock-controlled локальними тестами; реальний Binance та Windows GUI не перевірялися. AUD-018 кодово усунуто в цій гілці: послідовні exchange `/time` і `/klines` запити мають спільний 6.5-секундний budget, менший за 8-секундний Electron IPC timeout; ASGI integration перевіряє повільні відповіді 3/5/7 секунд і повернення даних або контрольованого 503 до IPC deadline. Це не повний Electron Main process timing run. Загальний аудит лишається FAIL. AUD-005/006 (tamper evidence для локальної БД), AUD-007 (повна Decimal/precision proof для PnL), AUD-009 (надійний retry/restore після невдалої backup копії) та інші findings лишаються відкритими. Installer, userData ACL/backup-restore, repeated restart exhaustion, soak, Binance live, офіційна повна специфікація та загальна production readiness не підтверджені. Не переходити до Stage 05, доки попередні критерії не пройдено.
