# Зміни

## 0.1.19 — Описи меню після 3 секунд наведення

- Пункти бічного меню, кнопка допомоги, згортання меню та оновлення даних отримали описи-підказки: підказка з'являється лише після 3 секунд утримання мишки (CSS transition-delay), раніше забране мишкою — не показується. З клавіатури (focus) підказка з'являється одразу.
- Для ще не реалізованих розділів опис чесно каже «поки готується» — підказки не обіцяють функцій, яких немає. Нативні `title` на цих елементах прибрано, щоб не було двох підказок одночасно.
- Також на цьому скріншоті користувача підтверджено продаж усієї позиції BNB: cash 9999.82, комісії 0.1998, реалізований результат до комісій +0.0221, чистий −0.1778 (USER PROVIDED).

## 0.1.18 — Чесні підписи після появи paper-угод

- Прибрано застарілі тексти «програма лише спостерігає», «торгівля вимкнена» і «функції торгівлі вимкнені»: тепер інтерфейс прямо каже, що доступні лише віртуальні (paper) угоди у гаманці, а реальні біржові ордери програма розміщувати не може.
- Підстава: користувачем підтверджено на Windows (скріншот 2026-12-23) живу купівлю BNB у віртуальному гаманці: 0.22057871 BNB за середньою ціною 452.90, собівартість 99.9001 USDT, комісія 0.0999 USDT, cash 9900.00 — баланси сходяться. Це USER PROVIDED доказ, не VERIFIED у sandbox.

## 0.1.17 — Ручні paper Market купівля/продаж у віртуальному гаманці (Stage 05, крок 2)

- Гаманець уміє віртуально купувати й продавати 5 монет за свіжою публічною ціною Binance (купівля за Ask, продаж за Bid). Кешовані/застарілі ціни для виконання не використовуються — угода чесно відхиляється.
- Усі зміни — тільки проводками Ledger (USDT балансуються окремо від кількості монети через розрахунковий рахунок; собівартість списується за середньою ціною, повний продаж прибирає залишок без пилу округлення). Недостатньо коштів/монети — відмова без жодного запису.
- Комісія розраховується Fee Engine за явними умовними параметрами §17 (taker 0.1%, в USDT); це параметри симуляції, не перевірені тарифи Binance. Оплата комісії в BNB — окремий наступний підкрок.
- Кожна угода має клієнтський ключ ідемпотентності: повторний запит із тим самим ключем повертає оригінальне виконання, а не створює друге.
- UI: форма купівлі/продажу на сторінці гаманця, відкриті позиції (кількість, середня ціна, собівартість), сплачені комісії та чистий результат угод. API: `POST /api/wallet/trades/buy|sell` (session-token; через Electron IPC — лише ці маршрути з валідацією полів у Main).
- Перевірено в sandbox: Python 152 tests, Vitest 21, Node 26, typecheck/build OK; живий smoke-run без Binance чесно повернув 503 і не створив жодного запису. Реальний акаунт Binance не підключається (§56).

## 0.1.16 — Віртуальний Spot-гаманець підключено до програми (Stage 05, крок 1)

- Фінансовий журнал тепер відкривається застосунком: persistent ledger у користувацьких даних (`%LOCALAPPDATA%` на Windows / `CRYPTO_AI_SCALPER_DATA_DIR` для тестів), резервні snapshots до і після першого запису.
- Нові локальні маршрути під session-token: `GET /api/wallet/status`, `POST /api/wallet/initialize` (створення віртуального рахунку; повторна така сама сума ідемпотентна, інша сума — конфлікт 409, баланс мовчки не змінюється).
- Electron IPC: єдиний дозволений POST — `wallet:post` лише на `/api/wallet/initialize` з тілом `{amount_usdt}`; токен renderer не бачить. Решта POST маршрутів, як і раніше, заблоковані.
- UI: сторінка «Віртуальний гаманець» — створення рахунку (100/500/1000 або своя сума), показ доступного/зарезервованого/cash балансу. Купівля/продаж ще відсутні — це наступний крок етапу 05.
- Перевірено в sandbox: Python 143 tests, Vitest 21, Node 25, typecheck/build OK; живий smoke-run backend створив ledger + 2 snapshots. Реальний акаунт Binance не підключається (специфікація §56).

## 0.1.15 — Golden фінансові тести 01–09 та збереження налаштувань

- Додано `backend/tests/test_golden_fee_cases.py`: усі дев'ять еталонних випадків із розділу 18 Master Specification V3.0 (Spot без BNB, Spot з BNB, повний цикл, Futures taker fee як розрахунок, збиткова угода, зміна ціни BNB, повторна транзакція ×10, поповнення не прибуток, break-even) плюс нульовий тариф. Очікувані значення взято з тексту специфікації, а не з коду движка. Усі тарифи — умовні тестові параметри, не актуальні тарифи Binance.
- Фронтенд тепер зберігає робочий простір (вибрана монета, період свічок, згортання меню, сторінка) у localStorage і відновлює після перезапуску; значення валідуються за дозволеними списками, пошкоджений запис ігнорується.
- Перевірено в Linux sandbox: Python 132 tests, Vitest 21, Node 24, typecheck і build — без помилок; backend без Binance чесно відповідає DISCONNECTED/UNAVAILABLE без вигаданих цін. Live Binance, Windows GUI та installer, як і раніше, не перевірені в цьому середовищі.

## 0.1.14 — ELC-1 bind-collision regression

- Додано контрольований collision test: справжній Uvicorn child стикається лише з test-owned fake listener на випадковому loopback-порту.
- Main завершує старт із помилкою і не надсилає listener жодного запиту чи session token.
- Legacy port 8765 і сторонні процеси не опитуються; Windows acceptance лишається окремою перевіркою.

## 0.1.13 — runtime integration перевірка ELC-1

- Додано інтеграційну перевірку справжнього `desktop/main.cjs` з реальним Python/Uvicorn child на тимчасовому випадковому loopback-порту.
- Перевіряється автентифікований read-only IPC, відсутність session token у файлах, журналі й відповіді Renderer, а також штатне завершення створеного тестом child.
- Electron native GUI, Windows acceptance, поведінка при скватері на невідомому порту та live Binance не перевірялися.

## 0.1.12 — безпечні Python залежності

- Оновлено FastAPI, Starlette і pytest до версій без відомих advisories за поточним pip-audit.
- Додано окремі hash-pinned runtime/dev Python lock-файли; звичайний Windows SETUP ставить лише runtime, RUN_TESTS за потреби додає dev-залежності з перевіркою хешів.
- Локальні автотести не замінюють Windows acceptance чи live Binance перевірку; аудит лишається незавершеним.

## 0.1.11 — регресійні перевірки readiness proof

- Винесено HMAC readiness protocol у тестований helper: request signature, response proof і звірка nonce, підписаного PID/ancestry та child PID.
- Додано сталі test vectors і негативні сценарії для підробленого proof, іншого nonce/token та неавторизованого PID chain.
- Це unit-level proof перевірки; актуальний Electron/Windows squatter runtime scenario ще не запускався.


## 0.1.10 — узгодженість станів ринкового кешу (2026-12-21)

- Усунуто MKT-6: неуспішне оновлення не видає кеш за свіжу відповідь; до порога показується `CACHED`, після 15 секунд — `STALE`.
- `/api/market/prices` і `/api/market/status` тепер узгоджують статус з’єднання та підрахунки. Якщо в поточному циклі немає свіжих котирувань, стан — `DISCONNECTED`, навіть коли на екрані лишається кеш.
- UI показує окрему зрозумілу мітку кешу; heartbeat/browser runtime перевірки не зачіпалися.


## 0.1.9 — перевірка heartbeat і статуси аудиту (2026-12-21)

- Додано регресійний unit test heartbeat monitor: threshold, reset лічильника після успішної відповіді та зупинка після перевищення threshold. Supervisor перевірений Node syntax та тестами; фактичне Electron/Windows recovery не перевірене.
- Актуалізовано звіт перевірок, вимоги та стан аудиту, відокремлюючи local code evidence від Windows/runtime та повного незалежного аудиту.
- Python suite 95, frontend Vitest 14, Node 19, production build і npm audit 0 vulnerabilities проходять у Linux sandbox.

## 0.1.8 — фінансова точність Ledger

- Усунуто Decimal-context rounding у природному балансі (точна зміна знака через `copy_negate`) і додано регресії з Fraction oracle та заниженим precision.
- SQLite тригери тепер відхиляють `INSERT OR REPLACE` для існуючих journal headers/account types; додано regressions. Це не криптографічний захист від прямої зміни файлу/схеми.
- Незалежний аудит передав повідомлення про FIN-01…FIN-04; усі чотири сценарії відтворено локально й додано регресії. Також виправлено межу свічки, Electron production asset paths, локальну видачу чутливих файлів через Vite, heartbeat supervisor, IPC response/error handling, архівацію SQLite sidecars та кілька UI-staleness/axis/resource індикаторів.
- Перевірено Linux unit/build/security suite; Windows Electron runtime, повний незалежний аудит і cryptographic tamper-evidence лишаються UNVERIFIED.

## 0.1.7 — Windows setup batch flow

- Виправлено `scripts/SETUP.bat`: `npm install` викликається через `call`, щоб batch-файл продовжував виконання, показував фінальне повідомлення й перевіряв код npm.
- Потрібна перевірка на Windows; локальний source build користувача наразі 0.1.3 і не містить цього виправлення.

## 0.1.6 — persistent paper-ledger snapshot foundation

- Додано consistent SQLite backup через backup API з integrity check і захистом від overwrite; перший paper-wallet opening balance отримує pre-write та post-write snapshots.
- Додано вузькі тести snapshot retention/non-overwrite та Windows 11 source-build acceptance helper. Windows прогін не виконувався; повний Virtual Wallet lifecycle ще не реалізований.

## 0.1.5 — локальна сесія та ізольований paper-wallet foundation

- Додано процесний watchdog і сесійну перевірку локального API; UI/API залишаються read-only для ринкових даних.
- Додано умовний Decimal Fee Engine та одноразовий opening balance foundation без paper trading чи реального біржового доступу.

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
