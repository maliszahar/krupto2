# Звіт перевірки поточного зрізу






## 0.2.67 — SNDKBUSDT прибрано з універсу (за проханням користувача)

- Python 723 passed (без змін лічильника; оновлено тести універсу/тікерів), Vitest 139 passed (лише версія), Node-security 36 passed; build OK. Лог користувача на 0.2.66: самоперевірка щоразу попереджала «Автоматично виключено з датасету (немає Parquet): SNDKBUSDT» — у пари немає спот-історії, тож вона вічно потрапляла в цілі збору й ніколи не збиралася. Додано `EXCLUDED_UNIVERSE_SYMBOLS` у `market.py` (SNDKBUSDT): пара відсіюється в парсері універсу й у тікерному кеші сканера, тож зникає з цілей історії/датасету/масового тренування/сигналів і з попереджень. Файли історії пари на диску (якщо були) не чіпаються — лише прибрано з обробки.

## 0.2.66 — SIG-001: обʼєднані сигнали топ-монет («шанс угору зараз»)

- Python 723 passed (+9 тестів сигналів); Vitest 139 passed (+1 UI-тест панелі сигналів); Node-security 36 passed; build OK. За побажанням користувача («сигнали для мене»: кожна модель каже свій %, іноді хтось каже падіння — як обʼєднати в один чесний відсоток і побачити топ монет на цю хвилину) додано `backend/app/signals.py` (`signals-stdlib-v1`) і панель «Сигнали зараз» на «Стан системи». Кандидати — найбільші за 24h обсягом USDT-пари (кеш універсу Binance), для кожної з історією ≥300 свічок моделі арени (Genri/Orest/Kum/Hrom/Knyha, Bliz за 5m-історії) тренуються на розмічених барах мінус ембарго хвоста (як live) і передбачають останню закриту свічку. Обʼєднання: зважене середнє ймовірностей, вага = ``max(accuracy−50, 0)`` з арени журналу (≥30 оцінених; без статистики — рівні ваги з чесною міткою `equal_no_stats`); Krok не входить у відсоток (прогнозує % ходу) і показується поруч. Незгода моделей не ховається: міра згоди (зважена частка голосів угору) + мітки «Сильний угору/Слабкий угору/Сильний униз/Слабкий униз/Суперечка моделей»; рейтинг топу — за score = перевага шансу × згода. Ендпоїнт `POST /api/signals/top` (+allowlist мосту з валідатором). Заодно перегенеровано підсумок REQUIREMENTS_MATRIX (був розсинхронізований ще з 0.2.64 — ловить тепер повний прогін до коміту).

## 0.2.65 — LAB-002: AI7 · Knyha — модель на книжкових ознаках і лідері гонки

- Python 714 passed (+8 тестів AI7), Vitest 138 passed (арена +рядок AI7 і підказка), Node-security 36 passed; build OK. За побажанням користувача («7-й агент, навчений разом із книжковими ознаками, але вчиться на кращих результатах гонки») додано сьому модель арени **AI7 · Knyha** (`backend/app/agent7.py`, `book-agent-stdlib-v1`): логістична регресія на розширених причинних ознаках — 11 базових + 4 книжкові сигнали (`book_sr/book_candle/book_breakout/book_whale`) + `leader_vote`. Лідер гонки обирається на кожному перетренуванні лише за тренувальним вікном (із ембарго): найвища точність напряму серед правил-кандидатів (momentum/mean_reversion/RSI + 4 книжкові + always_up; ≥20 прогнозів, тай-брейк за покриттям і сталим порядком); його сигнал — ознака наступного блоку. Підключено всюди, як інші моделі: STRATEGIES walk-forward/спліт (+Brier, калібрування, режими, pooled), горизонтне порівняння, per-bar арена (записи AI7 у журнал; skip-шлях mass-run тепер вимагає й AI7-записів), вид бектесту `book_agent` (`book_agent_walkforward`), 13-й режим лабораторії (у COMBO не голосує — голос лише довідково в combo_votes). UI: імʼя й 3-секундна підказка в арені, опція селекта бектесту, підпис режиму лабораторії.

## 0.2.64 — LAB-001: лабораторія змагань режимів на віртуальних грошах

- Python 706 passed (+10 лабораторних), Vitest 138 passed (+1 лабораторний UI-тест), Node-security 36 passed; build OK. За побажанням користувача додано друге джерело знань — книжкові правила технічного аналізу (`backend/app/book_rules.py`, усі причинні, перевірено на префіксах): відскок від рівнів підтримки/опору (50 барів, допуск 0.25×ATR14), свічкові патерни (поглинання, молот, падаюча зірка), пробій із підтвердженням обсягом (z ≥ 1.0 за 20 барів), потік великих гравців за обсягом свічок (великі бари z ≥ 1.5 за останні 5; саме проксі за обсягом, не стакан ордерів). Лабораторія (`backend/app/lab.py`, `lab-stdlib-v1`, ендпоїнт `POST /api/lab/race`) проганяє 12 режимів на ОДНАКОВОМУ віртуальному бюджеті через ізольовані in-memory Decimal-портфелі симулятора з комісією паперового гаманця: COMBO (більшість із тренду, імпульсу, правила RSI, 4 книжкових правил і 3 ML-моделей; нічия — флет), Genri/Orest/Hrom (причинне перетренування на зростаючому вікні з ембарго = горизонт), прості правила та книжкові режими окремо, наївне «завжди вгору». Звіт: фінал і чистий % після комісії, виграші/програші, комісії, просадка, експозиція та найкращі день/тиждень/місяць (UTC) за кривою капіталу; лідери за кожним горизонтом; останні голоси COMBO. Справжній гаманець лабораторія ніколи не чіпає. Панель «Лабораторія режимів» на сторінці «Стан системи» (бюджет і горизонт налаштовуються), маршрут додано в allowlist Electron-мосту з валідатором тіла.

## 0.2.63 — підказки моделей арени за наведенням (3 с)

- Python 696 passed (без змін); Vitest 137 passed (+ассерти підказок в арені); Node-security 36 passed; build OK. За побажанням користувача: наведення мишки на імʼя моделі в арені й утримання 3 с показує короткий опис, як вона працює (`has-tooltip` із вбудованою затримкою 3 с у CSS). Тексти `arenaModelHint`: Genri — лінійна модель із 11 ознак; Orest — ліс із 25 дерев; Kum — найближчі схожі свічки; Krok — відсоток ходу замість шансу; Bliz — дві хвилинки одразу; Hrom — 60 раундів виправлення помилок.

## 0.2.62 — імена моделей арени (Genri, Orest, Kum, Krok, Bliz, Hrom)

- Python 696 passed (без змін); Vitest 137 passed (лише підписи арени/селектів); Node-security 36 passed; build OK. За побажанням користувача моделі арени отримали імена: AI1 · Genri (logistic), AI2 · Orest (forest), AI3 · Kum (k-NN), AI4 · Krok (відстань %), AI5 · Bliz (1m+5m спільна), AI6 · Hrom (boosting). Імена видно в таблиці арени, вердикті лідера, абзаці-поясненні, селекті моделі бектесту та селекті стратегії панелі гаманця; технічні коди стратегій (logistic/forest/…) у журналі й API незмінні.

## 0.2.61 — ML-001: boosting-модель (AI6) та ізотонічне калібрування

- Python 696 passed (+10: 7 boosting, 3 ізотонічні); Vitest 137 passed (без змін лічильника, оновлені моки арени/калібрування); Node-security 36 passed; build OK. Нова сімʼя моделей `backend/app/boosting.py` (`boosting-stdlib-v1`): градієнтний бустинг на логістичній втраті, дерева глибини 2, Newton-листя, shrinkage 0.12, 60 раундів, детерміновано без RNG (квантильні пороги); контракт як у logreg/forest — чесне «не знаю» на битих ознаках, деградація в константу на малих/однокласових даних, зупинка на голому пріорі без сигналу. Підключено в STRATEGIES walk-forward (+режими, pooled Brier), горизонтне порівняння, per-bar арени як **AI6** (модель у кожній свічці поруч із AI1–AI4) і як вид моделі бектесту (`boosting_walkforward`). Калібрування (`calibration.py`): ізотонічна регресія PAVA паралельно з Platt; `calibration_correction` тепер міряє обидва чесним split-half і називає кращий метод за другою половиною (`best_method` + `suggested_isotonic`); UI сторінки «Прогнози» та нота Walk-forward показують ізотонічну гілку. Виправлено порядок сортування в PAVA (лише за імовірністю, стабільно — інакше групи за результатом ламали карту).

## 0.2.60 — тихий автозапуск тренування на свіжій базі (фікс за логом користувача)

- Python 686 passed (без змін); Vitest 137 passed (+1: автозапуск пропускається без монет із 300+ свічок); Node-security 36 passed; build OK. Лог користувача: стек-трейси `wallet:post` «Немає монет із щонайменше 300 свічок на інтервалі 1m/3m…» — автозапуск тренування при старті на свіжій базі по кожному інтервалу отримував чесну 422 від `/api/history/per-bar-all`, а `wallet:post` (на відміну від `market:get` з 0.2.46) пробрасував помилку зі стеком у консоль. Тепер: 1) `wallet:post` у `desktop/main.cjs` — чисті помилки без стек-трейсу (інтерфейс отримує той самий текст); 2) автозапуск у `App.tsx` спершу перевіряє статус історії тим самим правилом, що backend (`_per_bar_bulk_symbols`: ≥300 свічок), і на порожній базі пропускається з однією нотою-підказкою; статус недоступний — попередній шлях (повний цикл). Ручний масовий прогін кнопкою — без змін (422 із підказкою показується в ноті).

## 0.2.59 — allowlist Electron-мосту наздогнав API (фікс за логом користувача)

- Python 686 passed (без змін); Vitest 136 passed (без змін, лише версія); Node-security 36 passed (+1 регресійний тест мосту); build OK. Живий лог користувача на zip 0.9.0: повторювані «Цей запит не дозволений» для `market:get` кожні ~5 с — allowlist у `desktop/security.cjs` відставав від API з часів STOR-001 (0.4.0): не було notifications (поллінг UI), storage + cleanup, limit-orders (+evaluate/cancel), fee-settings, topup, reset; через Electron IPC усі вони падали (у браузері — ні). Додано GET/POST маршрути + валідатори тіл (topup/reset/fee-settings/notifications-test; нові `isAllowedStoragePostBody` та `isAllowedLimitOrderPostBody`) і гілки диспетчеризації в `desktop/main.cjs`. Аудит api.ts↔allowlist чистий.

## 0.2.58 — дружній запуск dev без залежностей (DX-fix за звітом користувача)

- Python 686 passed (без змін); Vitest 136 passed (без змін, лише версія); Node-security 35 passed; build OK. `scripts/dev.mjs` більше не падає сирим `ERR_MODULE_NOT_FOUND` без `npm install`: перевіряє `node_modules/vite/package.json` до імпорту й друкує пряму інструкцію (SETUP.bat / npm install). Перевірено живим запуском копії скрипта без node_modules (exit 1, чисте повідомлення) та ассертами в test/security.test.mjs.

## 0.2.57 — скидання віртуального гаманця з архівом журналу (WALLET-001 reset)

- Python 686 passed; Vitest 136 passed; Node-security 35 passed; typecheck/build OK. Нові регресії `backend/tests/test_wallet_reset.py` (9): скидання архівує журнал (paper-ledger.reset-*.sqlite3 відкривається й містить попередні записи), гаманець неініціалізований із нульовими сумами, reinitialize+торгівля після скидання працюють, повторне скидання порожнього гаманця — no-op без другого архіву, порожній ключ — відмова; RiskStore.reset_anchors чистить якірний стан зі збереженням конфігурації та повторне заякорення відкриття; API: без confirm=true — 422, щасливий шлях (initialized=false), повтор — 200 no-op, блок 409 за активного захисного ордера, блок 409 за увімкненого paper-циклу, без токена 401. Vitest: кнопка скидання заблокована до галочки підтвердження, після кліку кличе API з ключем.

## 0.2.56 — поповнення віртуального балансу гаманця (WALLET-001 top-up)

- Python 677 passed; Vitest 135 passed; Node-security 35 passed; typecheck/build OK. Нові регресії `backend/tests/test_wallet_topup.py` (7): поповнення збільшує готівку та EQUITY:TOPUP на суму, replay тим самим ключем і сумою — no-op, той самий ключ з іншою сумою — WalletError-конфлікт без зміни балансу, накопичення кількох поповнень, угоди після поповнення працюють (журнал знає PAPER_TOPUP), відмова до ініціалізації та на нуль/мінус/float/порожній ключ; API: 409 до створення рахунку, щасливий шлях (cash 1500, topups_total 500), replay без подвоєння, конфлікт суми 409, битий запит 422, без токена 401. Vitest: форма поповнення в панелі гаманця кличе API з сумою та ідемпотентним ключем.

## 0.2.55 — спільне ядро симуляції simulation-v1: Decimal backtest і paper venue (BACKTEST-001; перенумеровано з 0.9.0)

- Python 670 passed; Vitest 134 passed; Node-security 35 passed; typecheck/build OK (frontend лише версія). Нові регресії `backend/tests/test_simulation.py` (6): сигнал виконується за наступним відкриттям (еталонні числа Decimal вручну), callable-сигнали еквівалентні dict, неоднозначна бар'єрна свічка закривається за стопом, start_index ігнорує ранні сигнали, порожній ряд/позамежний start_index — відмова, PaperWalletVenue на тих самих барах дає ідентичний звіт із InMemoryVenue і лишає журнальні ключі sim-&lt;run&gt;-buy/sell-*. Існуючі 19 тестів backtest збережено без зміни числових очікувань, крім маркера arithmetic (float64 -> decimal) і примітки про точність (float64 лишається лише джерелом вхідних цін).

## 0.8.0 — округлення комісій до точності активу та вектори без подвійного списання (FEE-002/FEE-003)

- Python 664 passed; Vitest 134 passed; Node-security 35 passed; typecheck/build OK (frontend без змін логіки, лише версія). Нові регресії `backend/tests/test_fee_rounding.py` (7): USDT-комісія квантується ROUND_DOWN до 8dp (0.999000996 → 0.99900099, залишок у готівці), BNB-комісія квантується в монеті, а еквівалент похідний від списаної монети (ціна 601: точна 0.001247920133… → 0.00124792, еквівалент 0.74999992), BASE-відкат квантує fee_base і зменшує базис на квантований еквівалент; FEE-003 ledger-вектори: BNB-купівля/продаж не торкаються USDT-комісії (готівка рівно ноціональ/брутто), BASE-відкат рахується у звітності рівно один раз попри подвійне валютне відображення, USDT-купівля — базова лінія одного списання. Оновлено залишкові очікування FEE-001 тестів під квантування сіду.

## 0.7.0 — комісії в BNB у paper-гаманці (FEE-001)

- Python 657 passed; Vitest 134 passed; Node-security 35 passed; typecheck/build OK. Нові регресії `backend/tests/test_fee_bnb.py` (11): купівля з комісією в BNB (знижка 25% симуляційної політики, повний спенд у ноціональ, списання саме BNB-позиції), відкат у базовий актив за нестачі BNB (купівля й продаж; базис зменшено на еквівалент комісії), продаж із BNB-комісією зберігає AUD-04 чистий результат, replay не списує BNB вдруге, відсутність явної ціни BNB — відмова, історія/memo несуть fee_asset/fee_bnb/fee_base (старі memo без полів replay-сумісні), стор налаштувань (дефолт, персистентність, валідація, гучна помилка пошкодженого файлу), API GET/POST fee-settings + 401 без токена + fee_payment_mode у статусі гаманця. Vitest: перемикач режиму комісії в гаманці кличе settings API; історія показує BNB-суму комісії.

## 0.6.0 — сповіщення зі звуком і налаштуваннями (NOTIFY-001)

- Python 646 passed; Vitest 132 passed; Node-security 35 passed; typecheck/build OK. Нові регресії `backend/tests/test_notifications.py` (6): кільце+дедуп-вікно за інжектованим годинником, ліміт кільця, валідація рівня, успішна купівля → одне success-сповіщення (replay не дублює), невдала купівля → одне error на ключ ідемпотентності, лімітне виконання → категорія limit, тестовий ендпоїнт і курсор after_id. Vitest: тост із polling показується й закривається; перемикачі вми/звук персистяться в localStorage і блокують залежні контролі при вимкненні.

## 0.5.0 — лімітні ордери paper-гаманця (стояння, maker-fill за лімітною ціною)

- Python 640 passed; Vitest 130 passed; Node-security 35 passed; typecheck/build OK. Нові регресії `backend/tests/test_limit_orders.py` (10): стояння до перетину і виконання саме за лімітною ціною, негайне виконання ринкового ліміту при постановці, валідація коштів/сторони/полів, sell-limit за Bid-перетином, правила скасування (PLACED→CANCELLED, повторне 409, невідомий 404), відмова ризик-гейта на виконанні → REJECTED із причиною, брак готівки на момент виконання → REJECTED, maker-ставка комісії (окремі ставки в політиці), персистентність після «перезапуску», пошкоджений стор — голосна помилка без тихого скидання. Vitest: постановка лімітної купівлі з форми гаманця + скасування зі списку.

## 0.4.0 — контроль диска: резерв вільного місця + охоронювана очистка (STOR-001)

- Python 630 passed; Vitest 129 passed; Node-security 35 passed; typecheck/build OK. Нові регресії `backend/tests/test_storage.py` (7): резерв блокує append історії та експорт Parquet (файли незмінні), очистка видаляє лише старі .tmp і осиротілі Parquet, закріплені датасетом Parquet не чіпає навіть із прапором unpinned, фінансові шляхи (гаманець/журнали/цикл/ордери/снепшоти) ніколи не потрапляють у план, API сухий звіт → apply, валідація тіла 422. Vitest: блок «Контроль диска» в системній панелі + клік очистки.

## 0.3.0 — сканер (SCAN-002) і «чому не торгує» (FUNNEL-001)

- Python 623 passed; Vitest 128 passed; Node-security 35 passed; typecheck OK. Нові регресії: `test_opportunity_components_scale_and_bounds` + SCAN-002-assertions у сканерному тесті; воронка — HOLD-причини по серіях, HOLD_ALREADY_LONG після купівлі, RISK_BLOCKED/STALE_SIGNAL коди (`test_paper_cycle.py`). Перший прогін спинив старе точне очікування summary вимкненого циклу (тепер із funnel) — оновлено під нову поведінку.

## 0.2.51 — закриття залишку аудиту: журнали, ордери, UI-ризик, DATA-003 у ML, live-тренування (RA-11…RA-22)

- Python 619 passed; Vitest 128 passed; Node-security 35 passed; typecheck/build OK; повний прогін чистий (єдиний фейл першого повного прогону — фікстура `test_paper_cycle` із однаковим часом свічки за різних індексів, виправлено виведенням часу з індексу).
- RA-11: дедуп усередині `append_many` під локом сховища (повторний батч → 0 записаних, дубль усередині батчу згортається, той самий бар під зсунутим індексом — дубль за часом).
- RA-12: встановлення захисного стопа fail-closed на COST/MIXED-базисі капіталу (403 EQUITY_UNVERIFIED), як і входи.
- RA-14: `/api/system/status` деградує поштучно (диск на відсутньому каталозі даних → батьківський том, решта метрик жива); тести герметичні (monotonic-відносний час у parquet-auto).
- RA-15: валідатор матриці вимагає рівно 5 комірок; 4 биті рядки (ML-004/CAL-001/AI-001/STAT-003) злито в одну комірку доказу; докази TEST-001 (604→619), STOR-001 (8 GiB), WALLET-001 (partial fills), BINANCE-001 (універс TRADING) освіжено.
- RA-16: hash-chain `prev_fingerprint` в обох журналах прогнозів (перепис із перерахованими відбитками ламає ланцюг); сайдкар агрегатів v4 — хеш вмісту + chain_head хвоста журналу (підміна того ж size/mtime відхиляється й перебудовується). Межа tamper-evidence єдина: виявлення випадкового пошкодження й наївної правки, не автентичність проти локального переписувача з повним перерахунком.
- RA-17: стани ордерів (останні 200) персистяться в `order_states.json` і переживають перезапуск; CLOSE_ALL закриває позиції через `_execute_sell` (реєстр станів SELL).
- RA-18: одна пігулка ризику зі списком причин (backend `entry_preview_reasons`); превʼю входу чесно часткове (`entry_preview_note`: без суми/ліквідності/кореляції/стоп-ризику) і fail-closed на COST-базисі.
- RA-19: `_load_parquet_columns` проганяє `validate_columns` — INVALID відхиляється з причиною, DEGRADED іде в звіт як `data_quality`; INVALID helper-серія AI5 пропускається з `multi_helper_warning`, а не отруює прогін мовчки.
- RA-20 (INFO): бектест-звіти називають межу float64 (`arithmetic`/`precision_note`, у журналі теж); регресія звіряє float64-симуляцію з Decimal-очікуванням у межах 1 цента.
- RA-21 (INFO): live-модель тренується на всіх розмічених барах за хвостовим ембарго horizon (`train_policy`, `model_trained_through_open_time_ms`); live-цикл рахує пропуски/відкладення/помилки й віддає останній прохід у `/api/predictions/status` (`live_cycle`).
- RA-22 (INFO): triple-barrier модель показує `decisive_share_pct`/`decisive_rows` поруч із точністю — у звіті, журналі PRED-001 і UI-ноті, з `accuracy_scope_note`.

## 0.2.50 — виконання й журнали: свіжі плани, venue-фільтри, ідентичність за часом (RA-05…RA-10)

- Python 604 passed (нові регресійні: RA-05 книга змінюється між первинним планом і гейтом → у ledger свіжа середня ціна; RA-06 amount=10000/топ=100/стоп=99/avg=101 при капіталі 30000 → 403 RISK_PER_TRADE, позиції немає; RA-07 ключ `bench-buy-1` із чужим символом/сумою → конфлікт без руху коштів, ті самі параметри за іншої ціни → replay; RA-08 еталон 0.00999000 за кроку 0.001 → 0.009, minQty/minNotional-відмови, API-прапор `venue_filters_applied`; RA-09 недоступний серверний час → 0 угод, причина в стані циклу; RA-10 резолюція pending за часом після зсуву індексів gap-fill'ом); Vitest 127 passed; Node-security 35 passed; typecheck/build OK повний прогін чистий; відомий флакійний таймінг-тест `test_market` під навантаженням може блимати — ізольовано зелений.
- RA-05/RA-06: план купівлі перераховується під `_buy_lock` безпосередньо перед проводкою; ризик стопа для гейту 0.5% рахується від запланованої середньої ціни та кількості після book-walk (`_planned_stop_risk`); стоп, уже пробитий свіжою ціною виконання, скасовує купівлю 422.
- RA-07: ідемпотентний replay звіряє відбиток запиту (символ+сума/кількість; ціна свідомо поза відбитком) — невідповідність → 409, гроші не рухаються.
- RA-08: виконання застосовує stepSize/minQty/minNotional з point-in-time реєстру інструментів, коли його синхронізовано; без синхронізації — чесні 8dp із `venue_filters_applied=false` у payload.
- RA-09: paper-цикл без підтвердженого серверного часу пропускає прохід fail-closed із причиною в стані.
- RA-10: ідентичність прогнозу — `bar_open_time_ms` (dedup-ключі, резолюція pending, `known_outcomes`); позиційний `bar_index` лишається лише legacy-fallback для записів без часу.

## 0.2.49 — чесна статистика монет і значущий вердикт переваги (RA-03/RA-04)

- Python 594 passed (нові регресійні: 40 барів × 4 стратегії, усі правильні → per-symbol `scored=160`, але `effective_bars=40` і `accuracy_ci95=[91.2, 100.0]` — ціна за свічками, не за записами (`[97.7, 100.0]`); те саме в totals списку та `coin_stats`; pending-резолюція на мульти-модельній свічці рахує бар один раз; сайдкар v3 із `scored_bars` переживає рестарт; RA-04: +0.01 п.п. на 30 рядках → `ADVANTAGE_NOT_CONFIRMED`, перевага 95% на 500 → `ADVANTAGE_CONFIRMED`). Повний прогін мав 1 флакійний таймінг-фейл `test_market` (ізольовано проходить; файл змін не стосується). Vitest 127 passed; Node-security 35 passed; typecheck/build OK.
- RA-03: pooled-рядок монети сумує всі стратегії на тих самих свічках, тож його Wilson/Bonferroni-інтервали (`effective_ci95_pct`/`effective_adjusted_ci95_pct` у `stats_math`) ціняться за `effective_bars` — унікальним свічкам (ключ: символ|інтервал|горизонт|час відкриття бара). Per-strategy рядки арени без змін (кожна модель — свої записи на бар).
- RA-04: `ADVANTAGE_CONFIRMED` додатково вимагає значущості: Bonferroni-adjusted ДІ Вілсона (сімейство = протестовані імовірнісні моделі) цілком вище за тестову точність majority; поряд із вердиктом — `advantage_significant`, `accuracy_ci95_adjusted`, `scored`.

## 0.2.48 — мітки напряму не перетинають прогалини свічок (RA-02)

- Python 590 passed (нові: синтетична серія з 60-хвилинною дірою після бара 149 — рівно 5 барів, чиє вікно горизонту перетинає діру, вилучено з міток split/live/per-bar із лічильником `excluded_gap_rows=5`; `known_outcomes` живих прогнозів їх не містить; на суцільній серії лічильник 0, поведінка незмінна); Vitest 127 passed; Node-security 35 passed; typecheck/build OK.
- Застосовано до `_build_labeled` (split/walk-forward/per-bar/backtest-модель), `_build_rows` (live-мітки + `known_outcomes`) і `_actual_return_pct` (regression/AI5). Патерн `bad_step` — той самий, що в triple-barrier (`labels.py`): крок сітки ≠ `step_ms` у вікні → виключення з окремим рахунком.

## 0.2.47 — стратегія сигналу paper-циклу закріплена в налаштуваннях (RA-01)

- Python 588 passed (нові: `latest_predictions(strategy)` не перебивається новішою чужою моделлю — у пам'яті, з журналу й після перезапуску із сайдкаром v2; валідація `signal_strategy` відкидає regression/невідомі імена; старий `paper_cycle.json` без поля → logistic, невідома стратегія у файлі → fail-closed вимкнено; цикл за сценарієм RA-01: knn 0.95 при logistic 0.5 не купує, logistic 0.9 купує з позначкою стратегії в рішенні); Vitest 127 passed; Node-security 35 passed; typecheck/build OK.
- Сумісність: сайдкар агрегатів формату 1 на першому запуску нової версії перебудовується з журналу (формат 2 із `latest_by_strategy`); ключі дедупу рішень циклу містять стратегію, ідемпотентні ключі леджера без змін.

## 0.2.46 — ціни/статуси без тайм-аутів під фоновим навантаженням; чисті логи

- Python 585 passed (нові: кеш серверного часу живе 30 с і протухає після неї; паралельні снапшоти цін коалесуються в один політ, послідовні йдуть у мережу самі; бюджет live-циклу ротує серії між проходами); Vitest 127 passed; Node-security 35 passed (за наявного `.venv`, як на машині користувача; без нього 2 тести середовища падають на імпорті uvicorn — відома умова RA-14); typecheck/build OK.
- Sandbox не відтворює Windows-навантаження користувача (автозапуск тренування на сотнях серій): потрібна реверифікація на ПК — ціни/свічки без серій «Час очікування…/бюджет…с» під час тренування та консоль без стектрейсів `market:get`.

## 0.2.45 — поріг стабільних відмов і кеш у помилці цін

- Python 582 passed (нові: повторні некоректні відповіді → після 6-ї спроби пара skipped без запитів; мережеві помилки порогу не досягають і лишаються failed; лічильник скидається успіхом; деталь помилки цін містить кеш-лічильники); Vitest 127 passed; Node-security 35 passed; typecheck/build OK.

## 0.2.44 — бюджет свічок і старт автозапуску

- Python 578 passed (бюджетний тест перераховано під 10 с: затримки 2→200, 6→503, 11→503); Vitest 127 passed (launch-тест із fake-таймерами: пауза 20 с + інтервали); Node-security 35 passed (бюджет 10 с < інтерактивний IPC 30 с); typecheck/build OK.

## 0.2.43 — unavailable-пари в самоперевірці датасету

- Python 578 passed (новий тест: DEGRADED-датасет + SKIPPED SNDKBUSDT у маніфесті + позначка unavailable → warn лишається через прогалини, але примітка про пару — «це нормально, дій не треба», без «виключено без Parquet»); Vitest 127 passed; Node-security 35 passed; typecheck/build OK.

## 0.2.42 — автозапуск тренування

- Python 577 passed; Vitest 127 passed (новий тест: на старті фронт сам викликає масовий прогін для 1m/3m/5m/15m/1h і пише підсумок «Автозапуск тренування завершено»); Node-security 35 passed; typecheck/build OK.

## 0.2.41 — крок тренування в автоматиці та unavailable-пари

- Python 577 passed (нові: invalid-символ позначається й пропускається без повторних запитів; одиночний запит такої пари — skipped, не 503; тимчасова мережева помилка лишається failed і ретраїться; порожня історія позначається; TTL-протухання реєстру); Vitest 126 passed (новий тест: автоматика сама викликає масовий прогін тренування на обраному інтервалі); Node-security 35 passed; typecheck/build OK.

## 0.2.40 — персистентні агрегати журналу

- Python 572 passed (нові тести: сайдкар переживає «рестарт» без жодного _read_records; перший append після рестарту лишається інкрементним; застарілий/підроблений сайдкар ігнорується й перебудовується); Vitest 125 passed; Node-security 35 passed; typecheck/build OK. Бенчмарк: журнал 200k записів — холодний status із сайдкаром 0.19 с (було повне перечитування+хешування).

## 0.2.39 — свіжі серії без перекачування

- Python 569 passed (новий тест: свіжа повна серія — нуль запитів до Binance; прогалини й далі ремонтуються); Vitest 125 passed (автоматика лікує DEGRADED із прогалинами, готові інтервали пропускає); Node-security 35 passed; typecheck/build OK.

## 0.2.38 — очікування готовності backend і стеля кешу

- Python 568 passed (новий тест стелі кешу: скидання понад ліміт, статистика коректна); Vitest 125 passed; Node-security 35 passed (heartbeat 8 с × 4, waitForBackendAvailable); typecheck/build OK.

## 0.2.37 — кеш журналу прогнозів і тайм-аути оболонки

- Python 567 passed (новий тест: статистика відображає власні дописи після прогріву кешу, мутація повернутого об'єкта не отруює кеш, зовнішнє пошкодження інвалідовує кеш); Vitest 125 passed; Node-security 35 passed (інтерактивний таймаут 30 с, heartbeat 5 с, маршрут у тайм-ауті); typecheck/build OK.
- Замір: холодне per_model_stats на 20 000 записів — 0.43 с один раз, повторні виклики ~0 с; власні append-и подовжують кеш без перечитування.

## 0.2.36 — AI5 спільна 1m+5m модель

- Python 566 passed (нові: запис AI5 із імовірністю+відсотком приймається журналом, арена рахує Brier і MAE; мутаційний тест відсутності підглядання — зміна майбутніх 5m свічок не змінює прогнози минулих хвилинок; без помічника/з крихітним помічником AI5 відсутня; API-міст 1m+5m у звіт і арену); Vitest 125 passed (рядок AI5 в арені); Node-security 35 passed; typecheck/build OK.
- Замір (синтетика, серія 4664 хвилинок): per-bar 3.1 с без AI5 → 5.0 с з AI5.

## 0.2.35 — фоновий масовий прогін + швидкості kNN/журналу

- Python 562 passed (нові: фоновий прогін per-bar-all дописує всі 4 моделі в арену, повторний прогін пропускає готову монету без тренування (skipped_done), валідація/скасування без запуску; кеш ключів журналу бачить зовнішній допис і блокує сміттєвий рядок); Vitest 125 passed (кнопка стартує backend-задачу одним викликом); Node-security 35 passed (нові маршрути per-bar-all у allowlist: тіло стартy лише interval+horizon, cancel — порожнє тіло); typecheck/build OK.
- Заміри (синтетика): per-bar серія 4664 свічок 5.65 с → 2.59 с; 1500 → 0.55 с; 3000 → 1.33 с.

## 0.2.34 — AI4 регресія відстані

- Python 559 passed (нові: ridge вчиться знаковому % ходу, відмова на пропусках, fallback на середнє; запис AI4 у журналі та його валідація; MAE арени; Brier монет/підсумків не розріджується записами без імовірності); Vitest 125 passed (арена з рядком AI4); Node-security 35 passed; typecheck/build OK.


## 0.2.33 — SKIPPED-серії датасету

- Python 545 passed (нові: відсутній Parquet у ALL = SKIPPED без INCOMPLETE; самоперевірка показує виключену монету як ok; INCOMPLETE-тест переведено на справжнє пошкодження); Vitest 125 passed; Node-security 35 passed; typecheck/build OK.


## 0.2.32 — лікування помилкових серій датасету

- Python 543 passed (новий тест: самоперевірка називає інтервал і монету ERROR-серії); Vitest 125 passed (автоматика не зламалася на новому порядку статусів); Node-security 35 passed; typecheck/build OK.


## 0.2.31 — підпапка data при виборі папки програми

- Vitest 125 passed; Python 542 passed; Node-security 35 passed (асерт на перенаправлення в data); typecheck/build OK.


## 0.2.30 — перенесення папки даних у папку програми

- Vitest 125 passed (новий тест блоку папки даних у налаштуваннях); Python 542 passed (статус системи віддає data_dir); Node-security 35 passed (вказівник data-folder.txt, env до backend, IPC); typecheck/build OK.


## 0.2.29 — статуси поза event loop (фікс market:get timeout)

- Python 542 passed (новий тест manifest_candle_counts; тести історії/Parquet/selfcheck/API без змін проходить); Vitest 124 passed (прогін показує інтервал); Node-security 35 passed (нові довгі маршрути статусів у тесті тайм-аутів); typecheck/build OK.


## 0.2.28 — бейдж «ЗАГРУЗКА»

- Vitest оновлено: тест активної задачі тепер очікує бейдж «ЗАГРУЗКА» і тонку лінію процесу. Python 541 passed; Vitest 124 passed; Node-security 35 passed; typecheck/build OK.


## 0.2.27 — ліміт історії 8 ГБ + чесний текст попередження

- Python 541 passed (тести історії/Parquet із явними малими лімітами не зачеплені); Vitest 124 passed; Node-security 35 passed; typecheck/build OK.


## 0.2.26 — підпис інтервалу 3m

- Vitest 124 passed; Python 541 passed; Node-security 35 passed; typecheck/build OK.


## 0.2.25 — автоматика по всіх інтервалах + 3m на графіку

- Vitest 124 passed (тест автоматики оновлено: backfill/Parquet/датасет викликаються для кожного з інтервалів 1m, 3m, 5m, 15m, 1h; підпис кнопки — «усі інтервали»). Python 541 passed; Node-security 35 passed; typecheck/build OK.


## 0.2.24 — індикатор фонової задачі (лінія + бейдж ПРАЦЮЄ)

- Vitest 124 passed (+1: невирішений backfill тримає `.system-busy-line` і бейдж «ПРАЦЮЄ», у спокої їх немає). Python 541 passed; Node-security 35 passed; typecheck/build OK.


## 0.2.23 — масовий прогін прогнозів по свічках (усі монети)

- Vitest 123 passed (+1: кнопка масового прогону викликає прогін лише для монет із ≥300 свічок поточного інтервалу, пропускає малі/інші інтервали, показує підсумок із сумою нових записів). Python 541 passed; Node-security 35 passed; typecheck/build OK.


## 0.2.22 — баланс ізоляції з 2 знаками

- Python: 541 passed; Vitest 122 passed; Node-security 35 passed; typecheck/build OK.


## 0.2.21 — Parquet auto-refresh + дрібні UX-правки

- Python: 541 passed (+6 нових у `test_parquet_auto.py`): цілі автооновлення групуються за інтервалами лише для застарілих серій із відставанням; `due` спрацьовує на порозі 1000 і поважає мін. 120 с між спробами; `_maybe_auto_export_parquet` експортує лише застарілі, записує стан, пропускає нижче порогу, не падає на помилках сховища/диска; `GET /api/history/parquet/status` містить `auto_refresh`.
- Vitest 122 passed (оновлено очікування тексту застарілого Parquet у панелі — «озновиться автоматично у фоні»); Node-security 35 passed; typecheck/build OK.


## 0.2.20 — EXEC-002 (часткові наповнення, вплив, безпечне скасування)

- Python: 535 passed (+6 нових у `test_execution.py`): парсинг глибини (толерантний до битих рядків), повне book-walk наповнення з ненульовим impact, часткова купівля (гроші лишаються, залишок скасовано, ланцюг RECEIVED→RISK_CHECKED→PARTIALLY_FILLED→CANCELLED), частковий продаж (решта позиції не чіпається), fallback-чесність (impact 0, режим top-price-fallback), подвійне скасування захисного ордера — нуль дубля.
- Vitest 122 passed; Node-security 35 passed; typecheck/build OK.


**Дата основного автоматичного прогону:** 2026-12-21 (Linux sandbox). Окремий фізичний Windows source-build acceptance follow-up — 2026-12-22, обмежений scope описано нижче. Жоден прогін не підтверджує відповідність повній Master Specification.

## Автоматичні перевірки — пройшли

- `npm run typecheck` — успішно.
- `npm test` — успішно: frontend Vitest **16/16**, Node security/orchestration **22/22**.
- `.venv/bin/python -m pytest -q backend/tests` — **112 passed**, включно з новими тестами окремих cash/reserved accounts, base-asset fees і fallback при нестачі BNB.
- `npm run build` — успішно; Vite production bundle зібраний.
- `npm audit --audit-level=high` — **0 vulnerabilities** у прогоні поточної версії 0.1.14.
- `.venv/bin/python -m pip_audit -r backend/requirements-lock.txt -r backend/requirements-dev-lock.txt` — **No known vulnerabilities found** для runtime і dev lock-файлів; обидва встановлюються з `--require-hashes`.
- `node --check` для всіх `desktop/*.cjs`, `scripts/*.mjs`, `test/*.mjs` і `python -m py_compile` для `backend/app/*.py`, `scripts/*.py` — успішно.
- `python3 scripts/check_requirements.py` — успішно після Windows acceptance follow-up: 99 унікальних ID; IMPLEMENTED 16, TESTED 19, IN_PROGRESS 6, NOT_STARTED 35, DEFERRED 20, BLOCKED 2, VERIFIED 1 (`SYS-002` лише для source-build startup scope).
- `git diff --check` — успішно.

## Етап 03 — Ledger

`backend/app/ledger.py` — ізольований SQLite/Decimal double-entry foundation. `backend/tests/test_ledger.py` — 27 passing tests:

- Незалежні зафіксовані golden balances для opening entry та внутрішнього резервування з малою дробовою точністю.
- Перевірки точного Decimal без float, балансу дебет/кредит окремо для кожного активу, природного боку типізованих рахунків.
- Відхилення malformed, zero, negative, non-finite, float, duplicate account/asset і незбалансованих проводок без запису часткового journal.
- Idempotent повтор, конфлікт змісту при повторному ключі та конкурентна спроба з двома SQLite connections.
- Append-only journal/account triggers, відхилення пізнього SQL INSERT у вже закомічений запис, legacy-схема migration зі збереженням committed entries; регресія також відхиляє `INSERT OR REPLACE` для існуючих journal headers, idempotency keys і account types.
- FIN-01 відтворено й виправлено: `copy_negate()` замість контекстно-округлюваного унарного мінуса; Fraction-oracle тести проходять при Decimal precision 8 і 28. До фікса хибна проєкція могла бути узгоджена з тим самим journal.
- FIN-03: чисельно однакові Decimal scales й змінений порядок проводок в idempotency повторі тепер повертають той самий запис.
- FIN-04: orphan postings тепер викликають `balanced=False` та блокують нові проводки до розбору пошкодження.
- Startup reconciliation відновлює розійдену похідну projection лише з fingerprint-перевіреного журналу; audit використовує консистентний SQLite snapshot і переводить SQLite помилки у структурований негативний результат.
- `balances()` має стабільний sparse-контракт (лише ненульові пари) до/після rebuild; бухгалтерський примітив документовано не як wallet/risk policy.
- Round-trip межових Decimal сум: 60 цілих цифр приймаються після повторного відкриття; `1e60` відхиляється до будь-якого запису.

Це доводить лише поведінку модуля в unit/SQLite тестах. Ledger не підключений до API/UI/userData, не є wallet і не створює ордерів. Повний tamper-evidence для прямої зміни SQLite-файлу, backup/restore wallet workflow, Windows ACL, реальне аварійне відновлення та повторний незалежний аудит відкритих карток не завершені. Реальні транзакції і реальні кошти відсутні.

## Інші підтверджені кодові перевірки

- Market feed не вигадує event time, malformed числа не перетворюються на нуль; MKT-6 freshness regression окремо перевіряє `CACHED` до 15 секунд, `STALE` після порога та узгоджені `/prices` і `/market/status`: 0 успішних відповідей означає `DISCONNECTED`, частковий успіх — `DEGRADED`. AUD-016 тепер звіряє 24h ticker `closeTime` з coalesced Binance `/api/v3/time` (вік угоди понад 15 секунд відхиляє котирування); свічки звіряються з exchange time, вимагають точно запитані count і відхиляються як `EMPTY`, `INCOMPLETE` або `STALE`, якщо набір порожній/короткий або вік останньої закритої свічки перевищує один інтервал + 250 мс. Успішна відповідь API містить `latest_age_seconds`, `expected_count`, `received_count`; UI показує вік/count і передає пояснення API, якщо оновлення відхилене. Регресії охоплюють 1, 2 і 1440 інтервалів, порожній та короткий набір і застарілий ticker `closeTime`. Це mock-controlled code evidence; live Binance лишається неперевіреним. MKT-4 status filter і MKT-5 Retry-After також мають MockTransport тести.
- Electron route/origin helpers, single-instance helper, authenticated PID/readiness checks і heartbeat threshold мають тести. Node integration test виконує реальний `desktop/main.cjs` у VM з мокнутим лише Electron API, запускає реальний Python/Uvicorn child на випадковому loopback-порту, проходить захищений IPC route і перевіряє відсутність токена у файлі, журналі та IPC-відповіді. Новий AUD-013 runtime regression використовує контрольований watchdog callback: старий test-owned backend завершується, Main запускає новий child і підтверджує його authenticated readiness; тест також викликає `before-quit` і чекає завершення нового child перед виходом. Окремий справжній Node child ігнорує SIGTERM, після 100 мс grace завершується сигналом SIGKILL; перевірено сам сигнал, один виклик escalation та відсутність signal errors. Діти створені harness-ом. Другий тест створює лише власний HTTP listener на рандомному порту, який примусово створює bind collision: Main показує startup failure, до listener не йде жодного запиту й токен не витікає. Порт 8765 не використовується. Це Linux/runtime code evidence, не GUI/Windows acceptance і не перевірка невідомого/зовнішнього процесу.
- Vite production build використовує `base: './'`; зібраний `dist/index.html` посилається на `./assets/...`, що усуває абсолютні `/assets` шляхи для `file://`. Build перевірено, але Electron production GUI не запускався.
- Vite fallback port протестовано в sandbox: коли 5173 зайнятий, сервер обрав наступний доступний loopback port. Це не Windows Electron GUI прогін.
- Vite integration test підтверджує, що `.local/session.token` і `.local/backend-start.log` повертають 403; session token залишається в пам'яті Main. Dev CSP дозволяє Vite React Fast Refresh inline preamble лише на loopback; production CSP не містить `unsafe-inline` чи `unsafe-eval`.
- Свічка, що відкрилася між `/time` і `/klines`, приймається як формуюча на основі monotonic request window; timestamp за її межами й далі відхиляється. Перевірено mock clock, live Binance поведінка лишається UNVERIFIED.
- IPC local response limit піднято до 512 KiB для дозволеного 500-candle API; масив validation errors форматується читабельно. Пакувальник ZIP та `.gitignore` відхиляють SQLite/WAL/SHM/journal і `.env` artifacts із regression tests.
- Табличні `.bat` закінчення CRLF контролюються `.gitattributes` і regression test.

Це автоматичні перевірки коду. Вони **не** доводять фактичне блокування через OS ACL/firewall, поведінку Electron на Windows чи live біржову свіжість.

## AUD-016/AUD-018 follow-up — локальна перевірка

- AUD-016 перевіряє вік ticker `closeTime`, точний candle count та вік останньої свічки; details віддаються UI/API.
- AUD-018 обмежує суму послідовних `/api/v3/time` + `/api/v3/klines` одним 6.5-секундним budget; Electron IPC лишається 8 секунд. Кожному зовнішньому виклику передається залишок бюджету, а загальний `asyncio.timeout` завершує операцію контрольованим HTTP 503 до IPC deadline.
- Контрольований ASGI/MockTransport regression затримує **кожен** запит на 3/5/7 секунд: 3+3 дає успішні дані; 5+5 і 7+7 завершуються одним зрозумілим budget error до 8 секунд. Node test перевіряє, що Main використовує 8000 мс і вони довші за backend budget.
- Поточний Python suite: 122 passed; frontend: 17 Vitest та 24 Node tests passed.
- `npm run typecheck` і `npm run build` пройшли.
- Перебудований source ZIP 0.1.14 перевірено окремо: npm tests, typecheck, build і 122 Python tests з розпакованої копії пройшли. Для цього sandbox використано наявні `node_modules` і `.venv` через symlink, не включені до ZIP.
- Це mock-controlled локальне підтвердження, не повний Electron Main→backend timing run, live Binance чи Windows GUI acceptance.

## Фізичний Windows source-build acceptance — PASS (обмежений scope)

2026-12-22, source build 0.1.14: користувач надав два повні Windows acceptance результати зі статусом `overall: PASS` і exit code 0. У першому JSON: реальне GUI, один app-owned Uvicorn PID `16904`, контрольоване завершення цього revalidated child, replacement PID `12016` і authenticated readiness. У повторному прогоні: GUI PID `1020`, backend PID `2028` → `10024` і readiness PASS. Обидва прогони також підтвердили single-instance rejection, відсутність другого вікна/backend і graceful cleanup backend-ів та двох launch roots. Setup пройшов, `npm audit` — 0 vulnerabilities. Це фізичний proof лише для контрольованого crash/restart одного app-owned backend у source build на конкретному Windows середовищі; невідомі PID та legacy port `8765` не таргетувалися.

Не охоплено: packaged installer/signed release, OS ACL і userData persistence/backup-restore, повторні невдалі restart attempts/вичерпання ліміту, soak/performance, live Binance. Загальний audit verdict лишається FAIL; цей PASS не означає прийняття всіх Windows чи production вимог.

## Не перевірено / заблоковано

- Binance live: sandbox probe раніше заблокований TLS/SSL EOF. Доступ із ПК користувача та live reconnect не підтверджені.
- Windows production gates поза виконаним source-build acceptance: DPI/visual acceptance, userData ACL/persistence/backup-restore, packaged installer/signed release, repeated-restart exhaustion та soak/performance.
- GPU/CUDA/VRAM/температура, soak/performance.
- Fee Engine має лише conditional Decimal foundation без official vectors/real rates; Virtual Wallet має лише opening-balance foundation. Повний paper trading/orders, risk controls, backtest, forecasting, ML і будь-яка статистична перевага не реалізовані.

## Перевірка зовнішнього аудиту Ledger від 2026-12-22

З прикріпленого `AUDIT_REPORT-2.md` локально відтворені FIN-01…FIN-04 до виправлень; усі чотири мають регресії у 27-тестовому Ledger наборі у версії 0.1.8 (поточна 0.1.14). Також усунені з кодовими регресіями DATA-01 (межа свічки), MKT-6 (узгоджені свіжість кешу й aggregate status), REL-01 (relative production assets; build-only), SEC-01 (Vite блокує локальні секретні файли), REL-02 (authenticated heartbeat helper; лише unit-tested, не Windows/runtime-tested), API-01 (розмір IPC відповіді й формат помилок) та HYG-01 (SQLite WAL sidecars у ZIP/git).

Це локальні техніч follow-ups, не повторний незалежний аудит усіх тверджень. Source-build Windows GUI/process acceptance пройшов лише в описаному вище вузькому сценарії; production Electron render, installer і решта Windows acceptance не перевірені. Інші finding-и звіту лишаються відкритими.

Межа: звичайний SQLite `INSERT OR REPLACE` тепер блокується тригерами, але в Ledger немає криптографічного tamper-evident chain проти особи, яка може змінювати сам файл/схему. Інші finding-и прикріпленого звіту окремо не перевірені. Stage 04/05 не прийняті.

## Висновок

## Аудиторські регресії — проміжний статус

Історичний review попереднього аудиторського звіту та межі його доказів — `docs/security/AUDIT_REVIEW.md`. Новий `AUDIT_REPORT-2.md` має початковий вердикт FAIL; наведені вище локальні фікси не змінюють цей незалежний вердикт. Starlette advisories, повний перелік решти findings, Windows Electron runtime та Binance live лишаються `UNVERIFIED`.

Stage 03 має **TESTED isolated ledger core**, але не інтегрований застосунок і не VERIFIED target environment. Це частковий технічний результат, не повний аудит і не Master Specification PASS.

## Прогін 2026-12-23 (версія 0.1.15, Linux sandbox сесії розробки)

Самоперевірка агента (не незалежний аудит). Середовище: Linux x86_64, Node v22.22.3, Python 3.11.2 у локальному `.venv`, `nvidia-smi` відсутній, прямий probe `https://api.binance.com/api/v3/time` завершився SSL-помилкою — live Binance BLOCKED/UNVERIFIED у цьому середовищі.

Фактично виконано:

- `.venv/bin/python -m pytest backend/tests -q` — **132 passed** (раніше 122; додано 10: Golden Cases 01–09 + нульовий тариф).
- `backend/tests/test_golden_fee_cases.py` окремо — **10 passed**. Очікувані значення скопійовано з розділу 18 Master Specification V3.0; тарифи є умовними параметрами специфікації, не твердженням про тарифи Binance. Випадок 04 перевіряє лише математику комісії за виконання; Futures engine не існує.
- `npm test` — Vitest **21 passed** (3 файли; додано 4 тести збереження налаштувань UI-007), Node tests **24 passed**.
- `npm run typecheck` — OK; `npm run build` — OK.
- Живий backend (Uvicorn на loopback, тимчасовий порт тестового запуску): `GET /api/health` → 200 `trading_mode: PAPER_ONLY`; запит цін без токена → 401; із токеном при заблокованому Binance → `status: DISCONNECTED`, усі котирування `UNAVAILABLE` з помилкою-описом, без жодних вигаданих чисел; `GET /api/system/status` → реальні CPU/RAM/disk метрики, GPU «Не перевірено в цьому середовищі».
- `python3 scripts/check_requirements.py --update` — матриця валідна: 100 ID (IMPLEMENTED 15; TESTED 20; IN_PROGRESS 6; NOT_STARTED 35; DEFERRED 20; BLOCKED 2; VERIFIED 2).

Не перевірено: live Binance (мережа sandbox), Windows GUI/Electron runtime, installer, userData ACL/persistence, GPU/CUDA фізичного ПК користувача, soak. Статуси Stage 04/05 лишаються IN_PROGRESS.

## Прогін 2026-12-23 (версія 0.1.16, Linux sandbox сесії розробки)

Самоперевірка агента (не незалежний аудит). Stage 05 крок 1: віртуальний Spot paper-гаманець підключено до застосунку.

Фактично виконано:

- `.venv/bin/python -m pytest backend/tests -q` — **143 passed** (додано 11 тестів wallet API: без токена 401, uninitialized→initialize 1000, ідемпотентний повтор, конфлікт 409 на іншу суму, 8 невалідних сум → 422 без створення рахунку, persistent reopen з тим самим балансом).
- `npm test` — Vitest **21 passed**, Node **25 passed** (новий тест: єдиний дозволений POST через IPC — `/api/wallet/initialize`; GET на цей шлях, POST на інші маршрути та DELETE — заблоковані).
- `npm run typecheck` — OK; `npm run build` — OK.
- Живий smoke-run backend (Uvicorn, тимчасовий порт, `CRYPTO_AI_SCALPER_DATA_DIR=/tmp/...`): status до створення `initialized:false`; initialize без токена → 401; initialize 1000 → cash/available 1000; повторна сума 500 → 409 із детальним повідомленням; на диску створено `paper-ledger.sqlite3` (+WAL) і 2 snapshots (до/після першого запису).
- `python3 scripts/check_requirements.py --update` у цій сесії не змінював статуси: WALLET-001/FEE-001 лишаються IN_PROGRESS.

Не перевірено: Electron GUI/IPC runtime на Windows (зміни в `main.cjs`/`preload.cjs` покрито лише Node allowlist-тестами та typecheck/build), Windows userData ACL, live Binance, купівля/продаж (етап 05 крок 2 ще не реалізовано), installer, GPU. Реальний акаунт Binance не підключався і не підключається (§56).

## Прогін 2026-12-23 (версія 0.1.17, Linux sandbox сесії розробки)

Самоперевірка агента (не незалежний аудит). Stage 05 крок 2: ручні paper Market купівля/продаж.

Фактично виконано:

- `.venv/bin/python -m pytest backend/tests -q` — **152 passed** (додано 5 тестів wallet-трейдингу з незалежними фіксованими сумами: купівля 1000 USDT @100000 → qty 0.00999, комісія 0.999; частковий продаж за середньою собівартістю; повний продаж без пилу; ідемпотентний replay; відмови без записів — та 4 API-тести зі свіжою/кешованою ціною Binance).
- `npm test` — Vitest **21 passed**, Node **26 passed** (новий тест валідації полів POST wallet-тіл у Main).
- `npm run typecheck` — OK; `npm run build` — OK.
- Живий smoke-run backend (тимчасовий порт і data dir): initialize 1000 OK; спроба купівлі в sandbox без Binance → **503 «Не вдалося отримати свіжу перевірену ціну Binance»**, статус після цього: cash 1000, позицій немає (жодного запису в журнал). Тестовий процес зупинено.
- Урахування під час розробки: знайдено й виправлено баг раннього виклику угоди до обробки помилок (тест `test_buy_before_account_creation_is_conflict_not_500`).

Не перевірено: реальне виконання купівлі/продажу за живою ціною Binance (sandbox без мережі до Binance), Electron GUI/IPC runtime на Windows (покрито Node-тестами allowlist/тіла), Windows userData ACL, installer, GPU, Limit/partial fills, BNB-оплата комісій. Stage 05 лишається IN_PROGRESS.

## Прогін 2026-12-23 (версія 0.1.19, Linux sandbox сесії розробки)

Самоперевірка агента. Описи меню після 3 с наведення (UI-008): Vitest 22 passed (новий тест атрибутів `data-tooltip` і CSS-правила з `ease 3s`), Node 26 passed, typecheck/build OK. Візуальне відображення підказки в браузері/Electron цим не доведено — потрібна перевірка користувачем на Windows (навести мишку на пункт меню на 3 секунди).

## Прогін 2026-12-23 (версія 0.1.20, Linux sandbox сесії розробки)

Самоперевірка агента. Кнопка «Продати все»: новий компонентний тест `WalletPanel.test.tsx` доводить, що клік продає точну кількість із балансу (`0.22057871` BNB) одним викликом. Vitest 23 passed, Node 26 passed, typecheck/build OK. Backend для цього не змінювався (sell за точною quantity вже існував і покритий Python-тестами).

## Прогін 2026-12-23 (версія 0.1.21 — Stage 06 крок 1, Linux sandbox сесії розробки)

Самоперевірка агента. Модуль ризиків: `test_risk.py` 27 passed (межі денного ліміту 2% і просадки 10% рівно на ліміті та на 0.01 нижче, зовнішні рухи не маскують збиток і не рахуються прибутком, макс. позицій, per-trade ризик 50/50.01 при капіталі 10000, плече 1x, перемикачі, персистентність risk.json, пошкоджений файл → RiskError без тихого скидання, Київська дата). `test_risk_api.py` 9 passed (403 на купівлю при STOP_ENTRIES/OBSERVATION/денному ліміті/4-й позиції; продаж і CLOSE_ALL проходять; CLOSE_ALL при застарілій ціні чесно звітує failed; ідемпотентний replay не блокується). Vitest 24 passed (новий тест секції ризиків), Node 28 passed (allowlist і точні тіла risk POST), typecheck/build OK. Повний Python-прогін: 188 passed. Живий smoke-run (uvicorn, порт 8799, тимчасовий data dir): initialize створює risk.json із якорями 10000 і датою за Києвом, STOP_ENTRIES зберігається, preview входу стає false; тестовий сервер зупинено, порт звільнено. Вікно Electron на Windows цим не доведено — перевірка користувача за NEXT_TASK п.1.

## Прогін 2026-12-23 (версія 0.1.22 — Stage 06 крок 2 SL/TP, Linux sandbox сесії розробки)

Самоперевірка агента. Захисні ордери: `test_protective.py` (межі тригерів рівно на стопі/тейку, лише SL або лише TP, ризик позиції, персистентність/заміна/видалення, пошкоджений файл → помилка без тихого скидання) та `test_protective_api.py` 9 тестів (встановлення та MONITORING статус; 409 без позиції; 422 для рівнів по хибний бік ринку та без жодного рівня; 403 при ризику стопа понад 0.5% капіталу; спрацювання SL і TP за свіжим Bid із закриттям позиції; купівля зі стопом створює ордер, далекий стоп блокує купівлю; ручний повний продаж прибирає ордер; cancel; застаріла ціна → failed у звіті та стан NO_FRESH_PRICE, ордер зберігається). Vitest 25 passed (нова перевірка рядка позиції з SL/TP і скасування), Node 30 passed (allowlist protective маршрутів, купівля з необов'язковими рівнями, точні тіла), typecheck/build OK. Повний Python-прогін: 204 passed. Живий smoke-run (порт 8799, тимчасовий data dir): protective status порожній чесно, evaluate без ордерів порожній, встановлення без позиції — 409, сервер зупинено. Користувач підтвердив на Windows роботу кроку 1 (STOP_ENTRIES блокує купівлі, RESUME відновлює) — USER PROVIDED; твердження про поведінку продажу під зупинкою входів не змінює архітектури: backend-гейт на продажі відсутній (тести), відмова продажу можлива лише через свіжу ціну/кількість із видимою причиною в помилці. Вікно Electron/SL-спрацювання на Windows цим не доведено.

## Прогін 2026-12-23 (версія 0.1.23 — правки інтерфейсу за відгуком, Linux sandbox сесії розробки)

Самоперевірка агента. Зміни: `cursor:wait` вимкнених кнопок замінено на `cursor:not-allowed` (причина «мишка крутиться» над «Встановити/Скасувати» та «Закрити всі позиції» у вимкненому стані); повідомлення RISK_PER_TRADE/LEVERAGE_LIMIT містять суми USDT ризику, ліміту та капіталу; помилки угод у WalletPanel переведено в окремий `tradeError` рядок під формою (panel-банер лишається лише для недоступності гаманця); верхня панель отримала компактний `RAM X із Y ГБ · CPU Z%`, картка стану системи зменшена до одного рядка без плиток (Metric-хелпер і зайві іконки прибрано); інтервальна SL/TP-перевірка гейтиться наявністю ордерів. Vitest 27 passed (нові: рядок помилки угоди замість банера; компактний RAM у верхній панелі), Node 30 passed, Python 204 passed, typecheck/build OK. Поведінка на Windows Electron цими тестами не доведена.

## Прогін 2026-12-23 (версія 0.1.24 — віджет системи, sticky-панель, кома, Linux sandbox сесії розробки)

Самоперевірка агента. Віджет: `SysBar` круглі бари CPU (`cpu_percent`), RAM (used/total), GPU (`gpu_percent`), VRAM (`vram_percent`), HDD (disk used/total) + BINANCE glow-крапка за станом підключення (зелений/жовтий/червоний із свіченням); `position: sticky` верхньої панелі. Backend: `disk_total_gb`, `_gpu_metrics()` через `nvidia-smi --query-gpu=name,utilization.gpu,memory.used,memory.total` (фіксований список аргументів, без shell; парсинг протестовано фейком: 42% GPU, 25% VRAM; відсутність nvidia-smi → чесні null). Кома: `normalizeAmount` у всіх числових полях WalletPanel + очищення buyStop/buyTp після успішної купівлі. Vitest 28 passed (віджет із 1%/6%/42%/58%/92% і glow-dot; кома «10,5»→«10.5»), Node 30 passed, Python 206 passed, typecheck/build OK. На Windows nvidia-smi наявність/відповідь цими перевірками не доведено — якщо драйвер не віддає дані, бари GPU/VRAM покажуть «—».

## Прогін 2026-12-23 (версія 0.1.25, Linux sandbox сесії розробки)

Самоперевірка агента. За скріншотом користувача: видалено текстову пігулку підключення праворуч угорі (`.top-right .connection`), підпис віджета змінено на «BINANCE API»; Vitest 28 passed (оновлений тест віджета: підпис + відсутність пігулки), typecheck/build OK; backend GPU fallback на повний шлях nvidia-smi покрито наявними `test_gpu_metrics_*` (40 passed у test_market.py). Зауваження: на скріншоті користувача GPU/VRAM/HDD показали «—/порожньо», що відповідає ще не перезапущеному backend зі старим кодом (frontend підхопився через HMR без перезапуску застосунку) — потрібен повний перезапуск програми після оновлення.

## Підтвердження користувача 2026-12-23 (версія 0.1.25, Windows)

Користувач повідомив, що оновлений інтерфейс (віджет системи з барами, зафіксована верхня панель, підпис BINANCE API) на його Windows працює — USER PROVIDED. Окреме спрацювання SL/TP на живому ринку цим повідомленням не підтверджено і не спростовано.

## Прогін 2026-12-23 (версія 0.1.26 — Stage 07 крок 1 історія, Linux sandbox сесії розробки)

Самоперевірка агента. Сховище: `test_history.py` (лише закриті свічки — формована пропускається; дедуплікація ідентичних; конфлікт іншої ціни — перший запис перемагає; прогалини часової сітки; SHA-256 маніфесту ловить підміну файлу; пакет понад ліміт диска відхиляється цілком і файл не створюється; поза сіткою/зламане OHLC → помилка; пошкоджений маніфест → помилка без тихого скидання). API: `test_history_api.py` (порожній статус = 15 комбінацій і 0 свічок; добір додає закриті свічки й продовжує від watermark+крок; ALL продовжує повз лімітну монету з failed-записом; валідація/401; свічки графіка зберігають лише закриті). Сторінковий метод клієнта `get_klines_page` додано до allowlist security-тесту як суто читаючий. Vitest 29 passed (блок історії в картці системи + кнопка), Node 31 passed (allowlist історії), повний Python 219 passed, typecheck/build OK. Живий smoke-run: статус порожньої історії чесний; backfill ALL в заблокованій sandbox-мережі повернув усі 5 монет у failed без жодної вигаданої свічки; сервер зупинено. Перший добір на Windows користувача ще попереду.

## Прогін 2026-12-23 (версія 0.1.27 — універс USDT-пар, Linux sandbox сесії розробки)

Самоперевірка агента. Універс: `test_market.py` додає discovery через фейковий exchangeInfo (TRADING spot USDT включно зі щойно випущеною монетою; леверидж-токени UP/DOWN, BREAK, не-USDT і не-spot виключені), fallback на основні 5 при недоступному Binance і кеш discovery на годину; валідація символів тепер форматна (SCAMUSDT проходить, SCAM/USDTUSDT/нижній регістр відхиляються клієнтом). Гаманець: DOGEUSDT валідна пара (тест на невалідний формат), нова угода PEPEUSDT купується/продається й з'являється в позиціях; позиції виводяться з балансів журналу. Історія: інтервали 1m/3m/5m/15m/1h (порожній статус = 25 комбінацій для основних 5), ALL через універс із продовженням повз недоступні монети. Main: перевірки symbol у buy/sell/protective/history замінено на `is_usdt_pair`; маршрут `GET /api/market/universe`. Electron: allowlist маршрутів цін/свічок універсалізувано (`[A-Z0-9]{2,20}USDT`), тіла wallet/protective/history вимагають USDT-пару ≠ USDTUSDT, історія приймає 3m/5m. Фронт: пошук монети по універсу в таблиці, лічильник пар, ціна немуніципальної пари одним запитом, дві кнопки добору історії (основні 5 окремо по монетах / весь універс), поле монети в гаманці з datalist, відновлення збереженого символу для будь-якої USDT-пари. Повний Python 223 passed, Vitest 29 passed, Node 31 passed, typecheck/build OK. Живий smoke-run на порту 8799: `/api/market/universe` чесно повернув FALLBACK_FEATURED_5 (Binance із sandbox недоступний); статус історії — 25 комбінацій; сервер зупинено, порт звільнено. Перший живий добір універсу та вибір не-основної монети на Windows користувача ще попереду — Stage 07 лишається IN_PROGRESS.

## Прогін 2026-12-23 (версія 0.1.28 — історія операцій, Linux sandbox сесії розробки)

Самоперевірка агента. Backend: `test_wallet_trading.py` — історія гаманця на ручних числах (купівля 1000 @100000, продаж 0.00499 @110000: валовий 49.9, чистий 49.3511, рівно 9.89% від бази 499; найновіші першими; порожній/неініціалізований гаманець → порожній список), `test_wallet_trading_api.py` — GET /api/wallet/trades (401 без токена; продаж нижче входу дає від’ємні чистий результат і відсоток; купівля — null). Electron: GET /api/wallet/trades дозволено, POST — ні (Node security). Фронт: `TradeHistoryPanel.test.tsx` — плюс/мінус і відсотки від входу в рядках, зведення (50.0% успішних, +29.05 USDT на фікстурі), таблиця за монетами (BTC вище ETH), фільтри «плюси/мінуси» ховають протилежні продажі та купівлі, порожній стан. Повний Python 226 passed, Vitest 32 passed, Node 31 passed, typecheck/build OK. Сторінка на Windows Electron ще не підтверджена користувачем.

## Підтвердження користувача 2026-12-23 (версія 0.1.28, Windows)

Користувач повідомив, що оновлення працює («все робе») — USER PROVIDED. Підтверджено працездатність зібраної програми на Windows після 0.1.28 (універс USDT-пар із 0.1.27 та сторінка «Історія операцій» із відсотками й фільтрами з 0.1.28). Деталі окремих сценаріїв (добір історії всього універсу, угода по не-основній монеті) користувачем окремо не звірялися і лишаються непідтвердженими.

## Прогін 2026-12-23 (версія 0.1.29 — Stage 07 крок 2 Parquet, Linux sandbox сесії розробки)

Самоперевірка агента. Залежність: pyarrow 27.0.0 додано в runtime-вимоги; lock-файли перезібрано pip-compile із хешами — diff лише +pyarrow (52 рядки хешів коліс), `pip install --require-hashes --dry-run` проходить. Сховище: `test_parquet.py` 5 тестів (round-trip експорту: схема колонок, float-ціни, UTC received_at, метадані з SHA-256 джерела; порожня серія — помилка, export_many її пропускає; статус stale після дописування в JSONL і зняття переекспортом; підміна байтів ловиться контрольною сумою в load() і статусі; валідація пари/інтервалу; експорт понад спільний бюджет диска прибирає файл і не чіпає JSONL; read_records/file_sha256). API: `test_parquet_api.py` 3 тести (порожній статус = 25 комбінацій і 0 рядків; експорт однієї монети + ALL із skipped для порожніх; 401/400/422 та чесна 422 без свічок). Імпорт pyarrow лінивий — без нього застосунок працює, Parquet-ручки відповідають 503 із підказкою SETUP.bat (перевірено архітектурно: імпорт лише в _load_pyarrow). Vitest 33 passed (кнопка Parquet у блоці історії + мок статусу), Node 31 passed (allowlist parquet-маршрутів і тіл), повний Python 234 passed, typecheck/build OK. На Windows pyarrow встановиться лише після SETUP.bat; перший живий експорт — USER PROVIDED попереду. Stage 07 лишається IN_PROGRESS (DATA-003 — далі).

## Прогін 2026-12-23 (версія 0.1.30 — деталі історії + keep-awake, Linux sandbox сесії розробки)

Самоперевірка агента. За запитом користувача («де історію подивитись чи загрузилась»): кнопка «Деталі історії» у блоці історії розгортає таблицю завантажених серій (монета/інтервал/кількість/остання свічка за Києвом/прогалини) з перезавантаженням статусу при відкритті; порожня історія показує підказку. Vitest: новий тест деталей (BTCUSDT 1m, 1,500 у рядку). За проханням «щоб ПК не засинав, тільки екран, коли буде обучатись»: перемикач у картці системи → localStorage-прапор + IPC `power:set-keep-awake` (лише boolean) → `desktop/keep-awake.cjs` поверх Electron `powerSaveBlocker('prevent-app-suspension')`, зняття при before-quit і при вимкненні; застосовується повторно після перезапуску. Юніт-тести `test/keep-awake.test.mjs` (3): старт один раз без дублів, stop no-op, відсутній blocker не ламає main, лише строгий true вмикає. Vitest 35 passed (деталі + персистентність перемикача), Node 34 passed (включно з electron-runtime VM-завантаженням main.cjs із новим keep-awake.cjs), typecheck/build OK; Python без змін (234). Реальне блокування сну на Windows цим не доведено — USER PROVIDED попереду; саме навчання моделей зʼявиться на Stage 08+.

## Підтвердження користувача 2026-12-24 (версія 0.1.30, Windows — скріншот)

Користувач надіслав скріншот програми 0.1.30 на своєму Windows — USER PROVIDED. Підтверджено візуально: (1) «Деталі історії» працюють — BNBUSDT/ETHUSDT/SOLUSDT/XRPUSDT по 1,502 свічки 1m, остання 24.12 12:35, прогалин немає; BTCUSDT — лише 139 свічок (перший добір для BTC неповний; користувачу підказано повторити добір основних 5 — продовжить від watermark). (2) Телеметрія Windows тепер показує реальні значення: GPU «NVIDIA GeForce RTX 5060 Ti», GPU 0%, VRAM 6%, CPU/RAM/HDD відсотки у верхній панелі та картці системи (раніше GPU/VRAM лишалися UNVERIFIED попри загальне «все робе»). (3) Універс на скріншоті — «5 USDT-пар» (fallback): миттєвий збій першого exchangeInfo залипав до перезапуску; виправлено у 0.1.31 (60-секундний негативний кеш + повторне опитування). Parquet на скріншоті — 0 файлів (експорт ще не запускався); перемикач «ПК не засинає» видимий у картці системи.

## Підтвердження користувача 2026-12-24 (другий скріншот, ~12:40) + виправлення в 0.1.32

На другому скріншоті користувача (орієнтовно версія 0.1.30, рядок версії в кадрі нечитабельний): BTCUSDT — 143 свічки 1m (проти 1,506 в інших монет; приріст ~1/хв — лише від збереження свічок графіка), універс досі «5 USDT-пар», Parquet порожній. Діагностика за кодом: (1) resume-добір ішов лише вперед від watermark — неповні серії ніколи не закривали прогалину в минулому; виправлено в 0.1.32 (старт від initial_start доки count < 1500; тест `test_backfill_fills_past_gap_when_count_below_initial_window`, оновлено очікування resume-тесту: дублі перекриття замість 0). (2) `exchangeInfo` успадковував 6-секундний тайм-аут клієнта — великий JSON на Windows міг падати по тайм-ауту; тепер 30 с, а payload універсу містить `error` (причина) — `FALLBACK_FEATURED_5` у підписі таблиці монет тепер чесно позначено як тимчасову недоступність. Повний Python 236 passed, Vitest 35, Node 34, build OK після оновлення мока універсу (поле error). Наступний скріншот має показати справжній універс і BTC ≈1,500 після повторного добору — USER PROVIDED попереду.

## Підтвердження користувача 2026-12-24 (третій скріншот, версія 0.1.32) + діагностика в 0.1.33

Скріншот 13:11 на версії 0.1.32 — USER PROVIDED. Підтверджено: (1) gap-fill працює — BTCUSDT 1,500 свічок 1m, інші по 1,536, примітка «Завантажено свічок 1m: +1,447», всього 7,644 свічки 1m; (2) чесний підпис «Універс тимчасово недоступний — показано основні 5» відображається. Але універс на Windows користувача досі недоступний попри 30-сек тайм-аут і автоповтори, тоді як ticker/klines Binance працюють. У 0.1.33: текст помилки універсу тепер видно в картці системи (рядок «Універс Binance недоступний: …»), парсер толерантний до формату (spot-фільтр не залежить від одного прапора), друга спроба exchangeInfo із `permissions=SPOT`. Тести: толерантний парсинг і retry-шлях у test_market.py; повний Python 238 passed, Vitest 35, Node 34, build OK. Наступний скріншот має показати або справжній універс, або точний текст помилки для подальшої діагностики.

## Підтвердження користувача 2026-12-24 (четвертий скріншот, версія 0.1.33) — корінь знайдено

Картка системи на скріншоті показала точну помилку: «Універс Binance недоступний: market service недоступний» — USER PROVIDED. Це внутрішня заглушка маршруту `/api/market/universe` на випадок відсутнього `app.state.market_service`; у проді цей атрибут ніколи не встановлюється (справжній сервіс — модульна змінна `service`, як в інших маршрутах), тож універс на Windows ніколи не доходив до Binance, а всі попередні гіпотези (тайм-аут великого payload) були хибними. Виправлено в 0.1.34 хелпером `_market_service()` для маршруту універсу та обох ALL-доборів (історія + Parquet); регресійний тест `test_universe_route_uses_module_service_when_app_state_unset`. Там же на скріншоті: BTCUSDT 1,534 свічки й продовжує рости, історія 1m загалом 7,678. Повний Python 239 passed, Vitest 35, Node 34, build OK. Очікується: після оновлення до 0.1.34 універс на Windows покаже справжню кількість пар або вже справжню мережеву помилку Binance.

## Підтвердження користувача 2026-12-24 (версія 0.1.34, чиста перевстановка, Windows — скріншот)

Користувач повністю зніс папку проєкту («начудив з папками»), розпакував свіжу копію гілки з GitHub, прогнав SETUP.bat і START.bat — і надіслав скріншот. Підтверджено візуально (USER PROVIDED): (1) **універс працює — «Універс Binance: 529 USDT-пар»**, кнопка «Історія всього універсу (529)»; кореневе виправлення 0.1.34 розвʼязує проблему. (2) Дані пережили чисту перевстановку: історія 1m на місці (BTCUSDT 1,546 і росте від графіка, BNBUSDT 1,536; загалом 7,690 свічок), тобто %LOCALAPPDATA%-сховище справді поза папкою проєкту. (3) SETUP.bat на чистій папці створює .venv і ставить залежності включно з pyarrow. Parquet на скріншоті досі 0 файлів (експорт не запускався).

## Прогін 2026-12-24 (версія 0.1.36 — самоперевірка, Linux sandbox сесії розробки)

Самоперевірка агента. За проханням користувача («програма сама перевіряла і писала помилку і що робити — і так усім, де перестає працювати»): новий `backend/app/selfcheck.py` — 7 перевірок (Binance пінг серверного часу ≤6 с; універс із кешу без мережевих викликів; ціни основних 5 за станом полінгу; історія SHA-256/ліміт диска; Parquet pyarrow find_spec/SHA-256/stale; гаманець snapshot-аудит; вільний диск), кожна з advice людською мовою; загальний статус = найгірший. API `GET /api/system/selfcheck`, Electron allowlist GET. Фронт: блок «Самоперевірка» в картці системи (автооновлення 30 с, кнопка «Перевірити ще раз») + локальні рядки ціни/свічок вибраної монети (випадок PEPE). Тести: `test_selfcheck.py` 3 (здоровий набір без порад; зламані Binance/ціни/гаманець дають error+advice, універс warn із причиною; відсутній pyarrow → warn із SETUP.bat), API-тест у test_parquet_api.py (401, форма, advice у кожної не-ok), Vitest 37 (рендер warn-рядка з «Що робити:»), Node 34. Повний Python 243 passed, build OK. На Windows поведінку доведеться підтвердити скріншотом картки системи.

## Прогін 2026-12-24 (версія 0.1.37 — DATA-003 датасет, Linux sandbox сесії розробки)

Самоперевірка агента, поки користувач відсутній біля ПК (його Windows-перевірка PEPE/самоперевірки перенесена на пізніше). Реалізовано Stage 07 крок 3: `backend/app/dataset.py` — чиста валідація колонок (8 колонок схеми; скінченні додатні ціни; обсяг ≥0; OHLC межі; сітка close=open+step−1; монотонність; прогалини/покриття; received_at≥close як анти-look-ahead), вердикти OK/DEGRADED/INVALID/ERROR; `DatasetStore.build` читає лише checksum-verified Parquet, застосовує point-in-time зріз as_of (received_at≤as_of, виключені рахуються), пінить SHA-256 у версійний маніфест `datasets/dataset_<id>.json` (детермінований id із вмісту); статус спискує маніфести. API POST/GET `/api/history/dataset`, Electron allowlist із точним тілом. Фронт: кнопка «Зібрати датасет (інтервал)», рядок статусу датасету, нота з підсумком. Самоперевірка: 8-ма перевірка датасету. Тести: `test_dataset.py` 19 (чистий валідатор: OK/DEGRADED-gap/9 параметризованих INVALID-кейсів/відсутня колонка; build: детермінований id+маніфест, gap→DEGRADED 75%, as_of-зріз, missing single/all→DatasetError, tampered→ERROR/INCOMPLETE, відхилення символ/інтервал), `test_dataset_api.py` 5 (401, singe OK+status, ALL із ERROR, 400/422/as_of-парсинг), selfcheck dataset-warn тест, Vitest 38 (клік кнопки → нота «є прогалини»), Node 34. Повний Python 268 passed, build OK. Windows: USER PROVIDED попереду (експорт + «Зібрати датасет» + скріншот).

## Прогін 2026-12-24 (версія 0.1.38 — DATA-005 ознаки, Linux sandbox сесії розробки)

Самоперевірка агента за командою «роби далі» (користувач не біля ПК; його Windows-чеклист — NEXT_TASK.md п.12, накопичується). Реалізовано Stage 07 крок 4: `backend/app/features.py` — `compute_features` (11 причинних ознак: ret_1/3/5/15, vol_15 pop-std logret, ma_z_20, range_pct, atr_pct_14, vol_z_20, RSI-14 Wilder із конвенціями 50/100/0, ema_gap_12_26 із бара 25; прогрів=None; std=0→None) + `feature_completeness`. Інваріанти тестами: префіксна тотожність (prefix==full для спільних барів, бінарно точно), несприйнятливість до змін майбутніх барів, received_at_ms у рядках, відхилення кривих колонок/нульових цін/NaN. Інтеграція: DatasetStore.build рахує повноту для OK/DEGRADED-серій (INVALID/ERROR → нулі), звіт+маніфест+status несуть total_feature_rows; нота кнопки «Повних рядків ознак: N»; самоперевірка дописує кількість у рядок датасету. Виправлено під час прогону: синтаксичну помилку в selfcheck (ламала старт backend у electron-runtime Node-тестах — catch: завжди проганяти Node після backend-правок самоперевірки). Тести: `test_features.py` 9, dataset +2, повний Python 278, Vitest 38, Node 34, build OK. Windows: той самий чеклист NEXT_TASK п.12 (кнопка датасету тепер показує і рядки ознак).

## Прогін 2026-12-24 (версія 0.1.39 — ремонт HIGH-знахідок аудиту, Linux sandbox сесії розробки)

Незалежний аудитор (READ ONLY, гілка 0.1.38, HEAD 0e85f3d) дав FAIL щодо Stage 08: AUD-01…04 HIGH. Кожну перевірено по коду перед правкою. Виправлено: AUD-01 — `_evaluate_protective_now` під спільним локом + фоновий цикл у lifespan (тік лише за наявності ордерів; тест `test_background_tick_executes_stop_without_http_evaluate`); AUD-02 — `RiskState.last_adjusted_equity`, rollover-якір від учорашнього останнього значення (тест: учора 10000 → сьогодні перший refresh 9000 → anchor 10000, daily 10%, DAILY_LOSS_LIMIT); AUD-16 — `_kyiv_fallback_offset` за EU-правилом переходів (тести меж березня/жовтня); AUD-04 — розподіл вхідних комісій у `trade_history` (net=48.8521, allocated=0.499 у фікстурі) і `snapshot` (net_result_closed + buy_fees_open; звірка sum(history)==net_result_closed у тесті, повне закриття == gross−усі комісії); AUD-05 — гейт 403 EQUITY_UNVERIFIED при COST/MIXED з відкритими позиціями (тест: stale-позиція блокує купівлю ETH, продаж проходить); AUD-03 — рішення продукту (ручні no-SL купівлі дозволено, чесне попередження у формі; обовʼязковий SL — лише явним рішенням власника). Оновлено очікування в test_wallet_trading_api (net −1.4995, buy_fees_open 0.499) і TradeHistoryPanel.test (48.85/9.78%/сума 28.55). Повний Python 283, Vitest 38, Node 34, build OK. Залишок аудиту (AUD-06…15, 17…23) — партія 0.1.40; Stage 08 заблоковано до її закриття.

## Прогін 2026-12-24 (версія 0.1.40 — решта аудиту + restore, Linux sandbox сесії розробки)

Самоперевірка агента після незалежного аудиту 0.1.38. Закрито: AUD-06 (server-time вікно/гард добору; тест із серверним часом у середині свічки), AUD-07 (сегментні ознаки при step_ms; шов ret_1=None, rows_complete 10 замість 35 на фікстурі), AUD-08 (off_grid INVALID), AUD-09 (ротація снепшотів ≤20), AUD-10 (list_snapshots + restore_from_snapshot: verify-copy → safety backup → swap → reopen; RiskStore.reanchor; API GET/POST + security allowlist; UI «Резервні копії журналу»; тести roundtrip, bad-name, tampered-page), AUD-11 (sha-кеш size+mtime у HistoryStore/ParquetStore статусів; load() хешує свіжо — знайдено тестом підміни на грубій гранулярності mtime; LRU-ліміт індексів 64), AUD-14 (conflicts із маніфесту при відкритті + запис маніфесту в conflict-only пакетах), AUD-15 (мок диска в selfcheck-тестах + warn-кейс), AUD-17 (compare_digest), AUD-18 (CACHE-маркер універсу в UI + Vitest), AUD-19 (SL-валідація від Bid; тест SL у спреді → 422), AUD-21 (_buy_lock навколо гейт+виконання; паралельний тест max_positions=1 → рівно один 200), AUD-22 (protective_warning у payload замість 503; after-write snapshot failure не фатальна, last_snapshot_error). Документація AUD-12/13/20: PROGRESS/KNOWN_ISSUES/ROADMAP/PROJECT_STATE синхронізовано, VERIFIED scope звужено, ручні кількості ID прибрано, DATA-004→TESTED, STOR-001/TIME-001→IN_PROGRESS, REC-002→TESTED (матриця: TESTED 27, IN_PROGRESS 8). Повний Python 298, Vitest 39, Node 34, build OK. Windows-чеклист користувача (NEXT_TASK п.12) доповнюється пунктами 0.1.39/0.1.40 (фоновий SL/TP, новий Net-формат, відновлення) при наступному заході до ПК.

## Прогін 2026-12-24 (версія 0.1.41 — ML-003 бейзлайни, Linux sandbox сесії розробки)

Самоперевірка агента, поки користувач не біля ПК (його чеклист накопичується в NEXT_TASK.md, тепер включно з кнопкою «Бейзлайн»). Реалізовано Stage 08 крок 1: `backend/app/baselines.py` — 5 правил (always_up, majority, momentum=sign(ret_1), mean_reversion=−sign(ret_5), rsi_rule) на причинних ознаках із сегментами за сіткою; хронологічний спліт 70/30 з ембарго = horizon (train purging), flat-label виключення з лічильником; метрики accuracy/balanced/confusion лише на тесті. API POST /api/history/baselines (одна монета, horizon 1–60) + Electron allowlist + кнопка в блоці історії (Vitest: нота «momentum X% проти наївного Y%»). Тести: `test_baselines.py` 5 (uptrend: always/momentum 100%, balanced None; sawtooth: mean_reversion 100% vs momentum 0%; спліт/ембарго; flat-виключення; відхилення малого обсяму/horizon), `test_baselines_api.py` 3 (200 uptrend, 422/400/401 валідації, missing parquet 422), Node security. Повний Python 306, Vitest 40, Node 34, build OK. ML-003 → TESTED (sandbox); ML-002 walk-forward попереду. Windows: кнопка «Бейзлайн» — USER PROVIDED за чеклистом.

## Прогін 2026-12-24 (версія 0.1.42 — ML-002 walk-forward + логістична регресія, Linux sandbox сесії розробки)

Самоперевірка агента, поки користувач не біля ПК (його чеклист накопичується в NEXT_TASK.md, тепер включно з кнопкою «Walk-forward»). Реалізовано Stage 08 кроки 2–3: expanding walk-forward в `baselines.evaluate_columns(folds>=1)` — старт тренування 50%, N блоків, ембарго=horizon перед кожним, пул+пофолдні метрики; нова `backend/app/logreg.py` — детермінована логістична регресія (чистий stdlib, нульова ініціалізація, стандартизація лише тренуванням, неповні ознаки→None), стратегія `logistic` із Brier score у спліті й walk-forward. API: `folds` 0–12, strict ConfigDict (bool→422, тест підтвердив фікс коерсії pydantic), Electron allowlist, кнопка «Walk-forward <монета>». Тести: `test_logreg.py` 4 (сепарабельна задача, детермінізм weights/bias, missing→None, однокласовість→constant), walk-forward у `test_baselines.py` 3 (uptrend пул 100%, sawtooth mean-reversion 100%/momentum 0%, валідації), API 2 (mode/folds/brier, folds=13/bool→422), Node security folds. Повний Python 315, Vitest 41 (нова UI-нота walk-forward), Node 34, build OK наступним кроком. ML-002 → TESTED (sandbox), ML-001 → IN_PROGRESS. Windows: ноти обох кнопок — USER PROVIDED за чеклистом.

## Прогін 2026-12-24 (версія 0.1.43 — виправлення за USER PROVIDED скріншотом, Linux sandbox сесії розробки)

Користувач надав перший Windows-скріншот (PEPE): свічки 90/90 свіжі, останньої ціни немає, повторний запит кожні 5 с, цифри миготять у «—»; самоперевірка «є проблеми» (ціна PEPEUSDT) + «є зауваження» (3 застарілі Parquet); під Parquet — криптична Electron-помилка «некоректний JSON … Internal Server Error» (plain-text 500). Діагноз за кодом: (1) `get_ticker` відкидає тикер, коли остання угода старша за 15 с — для тонкої PEPE це вічний «немає ціни», хоча klines свіжі; (2) `loadPrices` замінював словник цін цілком кожні 5 с (App і WalletPanel) — миготіння/стирання; (3) `dataset.build` не ізолював серії після load — необроблений виняток валив увесь запит plain-text 500 (точний тригер на даних користувача з sandbox не підтверджено, тому ізоляція + ERROR-рядки). Виправлення: display-grace 600 с лише для `/api/market/prices/{symbol}` зі статусом STALE+вік (виконання/захисний шлях не змінено, потрібен TIME_UNVERIFIED); мердж цін без стирання в App і WalletPanel; per-series try/except у `dataset.build` (ERROR-маніфест або DatasetError для single); глобальний JSON-500 handler + `logger.exception`; Electron показує HTTP+snippet; FeatureError→BaselineError(422). Тести: market display (STALE@120с, строгий шлях без грейсу), dataset poisoned-series ізоляція, Node plain-text-500 повідомлення, Vitest «keeps previous price». Повний Python 317, Vitest 42, Node 34, build наступним кроком. USER PROVIDED підтвердження фіксів — пункт 19 чеклиста NEXT_TASK.

## Прогін 2026-12-24 (версія 0.1.44 — fmtPrice + видимі причини датасету, Linux sandbox сесії розробки)

За другим USER PROVIDED скріншотом: PEPE ціна з'явилася, самоперевірка зелена, але ціна рендерилася як 0.00000 (фіксований money(...,5)), а «Зібрати датасет» чесно повідомив «немає жодної серії» без причин (per-series issues ховалися в маніфесті, який через падіння не записувався). Виправлення: `fmtPrice` в presentation.ts (адаптивна кількість знаків: >=1→2, >=0.1→4, >=0.01→6, інакше 8; мінімум 2) застосовано до останньої ціни (шапка графіка, картки, таблиця) та high/low; Bid/Ask/spread без змін. Датасет: `first_errors` у звіті (перші 3 ERROR із причинами), нота UI їх показує, помилка «немає жодної серії» називає причини посимвольно, винятки ізоляції логуються. Корінь помилок серій на реальних даних користувача буде названо за наступним скріншотом із текстом ноти (чеклист п.20). Тести: Python 318 (dataset reasons), Vitest 45 (fmtPrice x3), Node 34, build OK.

## Прогін 2026-12-24 (версія 0.1.45 — представницькі помилки датасету + читабельні падіння Parquet, Linux sandbox сесії розробки)

За наступними USER PROVIDED скріншотами: гаманець підтверджено (капітал 9,999.80, 0/3 позицій, входи дозволено, список копій журналу з 2 файлів по 48.0 КБ); PEPE ціна у fmtPrice (0.000039); експорт Parquet успішний (6 файлів, 9,711 рядків, 523 пропущено без свічок). Нота датасету показала причини лише відсутніх серій (0GUSDT тощо) — перші 3 ERROR із 529 цілей; наявні 6 серій досі падають, а одна з кнопок Бейзлайн/Walk-forward дала JSON-500 (необроблений виняток у шляху оцінки). Виправлення: `_representative_errors` віддає перевагу серіям із даними, що впали (missing-file — запасний варіант) і в повідомленні, і в `first_errors`; `parquet_store.load` загортає читання/колонки в ParquetError; `baselines.evaluate_parquet` — відсутня колонка → BaselineError; обчислення ознак ловить ширший клас винятків → BaselineError(422 із причиною). Тест: DOGE-first порядок цілей у poisoned-тесті (first_errors називає ETHUSDT), fake-таблиця без колонок → BaselineError. Повний Python 319, Vitest 45, Node 34, build OK. Точна причина на даних користувача — за наступною нотою (п.21 чеклиста).

## Прогін 2026-12-24 (версія 0.1.46 — UI-прибирання дублювання, Linux sandbox сесії розробки)

За відгуком користувача зі скріншотом форми купівлі: (1) іконки меню «Віртуальний гаманець» ShieldCheck→Wallet та «Історія операцій» Database→History; (2) прибрано пункт меню «Ринок зараз» (дубль головної панелі; збережене значення сторінки валідатор налаштувань сам мігрує в дефолт); (3) секції market-overview/content-grid/bottom-grid загорнуто в `activePage==='Панель керування'` — ринок більше не рендериться під гаманцем та історією (саме це користувач бачив як «Ринок зараз» в історії); (4) плейсхолдери поля монети («напр. PEPEUSDT») і стоп/тейку нейтральні. Тести: оновлено очікування кількості пунктів меню (7→6), додано Vitest «market sections only on dashboard» (немає nav «Ринок зараз»; market-overview присутній на головній і відсутній у гаманці/історії). Повний Python 319, Vitest 46, Node 34, typecheck/build OK. Подальше прибирання (заглушки, дублі карток/таблиці, BarChart3) — на вибір користувача, записано в NEXT_TASK п.22.

## Прогін 2026-12-24 (версія 0.1.47 — ціна в гаманці, синхронізація монети, огляд універсу з фільтрами, Linux sandbox сесії розробки)

За відгуком користувача: у формі купівлі/продажу не було видно ціни вибраної монети (PEPE поза топ-5 сніпшоту), а перемикання сторінок скидало монету до BTC і вимагало повторного пошуку (ціна встигала втекти). Виправлення: WalletPanel тягне окремий `api.price(tradeSymbol)` кожні 5 с для валідної USDT-пари, показує fmtPrice ціну + Bid/Ask + маркер свіжості (виконання незмінно серверне); `tradeSymbol` ініціалізується з `activeSymbol` головної панелі і при повному символі одразу перемикає графік (workspace-персистенція покриває і перезапуск). Огляд монет: `GET /api/market/universe-tickers` (MarketService.universe_tickers: один /api/v3/ticker/24hr, USDT-фільтр, біті рядки пропускаються, кеш 60 с; display-only) + Electron allowlist; таблиця показує featured-first ∪ універс по 20 із «Показати ще 20» і лічильником, пошук/фільтр скидають пагінацію; фільтри Зростають/Падають/Обсяг · 24г сортують за тикерами універсу, рядки без живої котировки беруть ціну/зміну/обсяг із universe-tickers. Тиждень/місяць відкладено до Stage 09 (немає довгих агрегатів у даних). Тести: market universe_tickers (фільтр/кеш), Node allowlist, Vitest losers-sort/pagination/wallet-sync+price. Повний Python 320, Vitest 49, Node 35, build OK.


## Прогін 2026-12-24 (версія 0.1.48 — швидкі SL/TP пресети, автопідвантаження огляду, фільтр напрям × період, Linux sandbox сесії розробки)

За відгуками користувача: (1) пресети стопу/тейку в гаманці — кнопки «стоп від Bid −0,5/−1/−2/−5%» і «тейк від Ask +1/+2/+5/+10%» пишуть готову абсолютну ціну в поле за живим Bid/Ask (той самий полінг, що й підказка ціни), плюс степери −/+ із кроком 0,5%; (2) кнопка «Показати ще 20» в огляді замінена IntersectionObserver: наступні 20 рядків підвантажуються при прокрутці донизу; (3) фільтри розділено на напрям (▲ Зростання / ▼ Падіння / За обсягом) і період (24г активний; 7д/30д/1г disabled із підказкою до Stage 09 — довгих агрегатів у даних ще немає). Тести: Vitest пресетів (PEPE Bid 0.00000388 → стоп −2% = 0.0000038024; тейк +5% = 0.0000040845; «+» ×1,005) і автопідвантаження (IntersectionObserver-стаб: 20 → 30 рядків). Повний Python 320, Vitest 50, Node 35, build OK.


## Прогін 2026-12-24 (версія 0.1.49 — позиції угорі кожної сторінки, клік по монеті відкриває графік, Linux sandbox сесії розробки)

За скріншотами користувача (купівля PEPE пройшла, але позиція — внизу гаманця, а ціни крихітної монети рендерилися як 0.00) і проханням «позиції у самому верху на кожній вкладці; клік по назві монети відкриває графік»: App опитує walletStatus/protectiveStatus (15 с) і показує компактний блок відкритих позицій угорі кожної сторінки, крім гаманця (там детальний блок із продажем/SL-TP переїхав перед картки балансу); `openCoin` (вибір монети + головна панель + scrollIntoView до #coin-chart) підключено до карток, рядків огляду, символів у гаманці та історії; ціни позицій/нот угод — fmtPrice. Тести: Vitest — порядок «позиції перед балансом», PEPE fmtPrice (0.00000389, не 0.00), клік по символу в гаманці викликає onOpenCoin, блок угорі панелі + клік відкриває графік PEPE/USDT і зберігає вибір. Повний Python 320, Vitest 52, Node 35, build OK.


## Прогін 2026-12-24 (версія 0.1.50 — адаптивна ціна в історії, Linux sandbox сесії розробки)

За Windows-скріншотом 0.1.49 (історія операцій): блок відкритих позицій угорі сторінки працює, ціни ZIL у ньому адаптивні; лишалася єдина крихітна ціна-нуль — колонка «Ціна» в історії (локальний shortPrice із 5 знаками рендерив PEPE як 0.00000). TradeHistoryPanel тепер використовує fmtPrice; Vitest: PEPE-угода показує 0.00000389 USDT без 0.00000. Повний Python 320, Vitest 53, Node 35, build OK.


## Прогін 2026-12-24 (версія 0.1.51 — Windows tzdata root cause, Linux sandbox сесії розробки)

За дослівною нотою користувача (п.20–26 замикається): усі серії датасету падали з "The zoneinfo module or pytz package must be installed" — на Windows немає tz-бази, а pyarrow to_pylist() на tz-aware received_at її вимагає. Виправлення: parquet_store.pylist_columns() (cast timestamp→int64, відновлення aware UTC datetime точно до мікросекунди) для dataset.py і baselines.py; tzdata==2026.6 у requirements.txt і обох lock-ах (хеші wheel+sdist звірено реальним pip install --require-hashes). Тест: pylist_columns із precisely-µs часом і None. Повний Python 321, Vitest 53, Node 35, build OK. На Windows очікується збірка датасету без перевстановлення; SETUP.bat додатково поставить tzdata.


## Прогін 2026-12-24 (версія 0.1.52 — зелена поточна ціна + інтервальні підказки, Linux sandbox сесії розробки)

За скріншотами користувача: (1) поточна ціна відкритої позиції тепер .position-current-price (зелена жирна) у верхньому блоці позицій і в гаманці — Vitest перевіряє елемент; (2) помилки «не той інтервал» (датасет 5m за наявного експорту 1m; бейзлайн ZILUSDT 5m без файлу) тепер називають наявні інтервали/експорти з маніфесту і точні кроки — тести: dataset all-missing-5m («наявні експорти: 1m»), parquet load missing interval. Повний Python 323, Vitest 53, Node 35, build OK.


## Прогін 2026-12-24 (версія 0.1.53 — wheel/scroll fallback огляду + компактний банер, Linux sandbox сесії розробки)

За повідомленням і скріншотом користувача: монети в огляді переставали підвантажуватися понад 20 (IntersectionObserver на його Windows/Electron не спрацьовував), а банер безпеки займав забагато вертикалі. Виправлення: до IntersectionObserver додано window wheel/scroll capture-слухачі з rect-перевіркою (низ таблиці в межах viewport+240px → наступні 20, кламп до довжини списку); sentinel висотою 1px; .safety-banner компактно перевизначено в CSS. Vitest: подія wheel зі стабованим rect → 20→30 рядків без IntersectionObserver. Повний Python 323, Vitest 54, Node 35, build OK.


## Прогін 2026-12-24 (версія 0.1.54 — data-prep guide, Linux sandbox сесії розробки)

За зверненням користувача («не розумію, коли що натискати»): у панелі системи додано .data-guide — кроки підготовки даних із готовністю за фактичними станами (history entries, parquet entries+stale, datasets) для поточного інтервалу та guideNext із назвою наступної кнопки. Vitest: замокані стани (історія 1m є, Parquet немає) → підказка «Зараз: натисніть Експорт у Parquet (1m)». Повний Python 323, Vitest 55, Node 35, build OK.


## Прогін 2026-12-24 (версія 0.1.55 — кнопки дій у підказці даних, Linux sandbox сесії розробки)

За повідомленням користувача (підказка висіла на кроці 2 «застарілі» після вибору 1m): кроки підказки отримали кнопки дій, «Зараз головне» — велика кнопка наступного кроку; застарілий Parquet більше не пріоритетний блокер (next=датасет). Vitest: Now-клік викликає historyParquetExport('ALL','1m'); stale-сценарій дає Now=«Зібрати датасет (1m)» і disabled бейзлайн до датасету; 3 старі тести кнопок уточнено на головні кнопки панелі. Повний Python 323, Vitest 56, Node 35, build OK.


## Прогін 2026-12-24 (версія 0.1.56 — автоматичний ланцюжок підготовки даних, Linux sandbox сесії розробки)

За проханням користувача («натискати 1m чи 5m, а решта сама; при помилці писати, що натиснути»): кнопка .data-guide-auto запускає runAutoPipeline — історія (skip якщо є) → Parquet (skip якщо свіжий) → датасет (skip якщо готовий) → бейзлайн+walk-forward; ноти прогресу кроків у historyNote; помилка → «Автоматика зупинилася: …» із ручною підказкою. Vitest: повний прогін замоканого ланцюжка і зупинка на фейлі кроку 1 без експорту. Повний Python 323, Vitest 58, Node 35, build OK.


## Прогін 2026-12-24 (версія 0.1.57 — калібрування logistic, Linux sandbox сесії розробки)

Stage 08 ML-001 продовження: _calibration() будує reliability-таблицю (10 бінів: count, mean_prob, empirical_rate) та ECE на out-of-sample ймовірностях; _with_probability_metrics додає calibration у split- і pooled walk-forward звіти logistic, пофолдно — ECE. Нота walk-forward UI показує ECE поруч із Brier. Тести: ідеальне калібрування ECE=0, найгірше 0.9, порожньо→None; split/WF інтеграція (counts==scored). Повний Python 325, Vitest 58, Node 35, build OK.


## Прогін 2026-12-24 (версія 0.1.58 — random forest, Linux sandbox сесії розробки)

Stage 08 ML-001 друга родина: backend/app/forest.py (детермінований RF, stdlib, сід фіксований) у тому самому оцінювачі — abstain при відсутніх ознаках, ймовірності для Brier/ECE. Тести: test_forest (навчання на сепарабельному сигналі, детермінізм, abstain, constant-деградації), інтеграція в baselines (sawtooth ≥90% де momentum 0%, pooled калібрування). Timing sandbox: WF на 10 000 синтетичних рядків ≈ 18 с. Повний Python 330, Vitest 58, Node 35, build OK.


## Прогін 2026-12-25 (версія 0.1.59 — шапка/позиції, Linux sandbox сесії розробки)

За скріншотами користувача (червоним обведено банер безпеки, чорним — цифри собівартості): банер прибрано з workspace, компактна .topbar-safety пігулка в топбарі (повний текст у title), KyivClock переміщено під brand-copy (.brand-clock), Clock3 видалено з імпорту; цифри рядка позицій компактніші (10.5px); додано ліву кнопку «Закрити» (.positions-close-btn → confirm + walletSell усієї кількості + нота + перезавантаження). Vitest: пігулка/годинник на місцях, банера немає, клік «Закрити» продає точну кількість. Windows-підтвердження зі скріншотів: датасет INCOMPLETE 10 051 рядків, автоматика завершила ланцюжок (momentum 45.1%, logistic WF 25.97%, forest 36.36% на ZILUSDT 1m), SL −6.70% і TP +0.88% спрацювали. Повний Python 330, Vitest 59, Node 35, build OK.


## Прогін 2026-12-25 (версія 0.1.60 — розділ системи, вузьке вікно, підвантаження, Linux sandbox сесії розробки)

За повідомленнями користувача: (1) панель системи винесено в окремий пункт меню «Стан системи» (секція СИСТЕМА, іконка Cpu) із пульсуючою .nav-alert-dot при systemAttention (selfcheck не ok / connection degraded|disconnected / last_error / universe.error), ховається на активній сторінці; (2) @media ≤1100px більше не ховає .system-widget — компактні бари лишаються (≤760px ховаються лише підписи); (3) огляд: effect залежить від activePage (свіжий sentinel після перемикання сторінок), resize-слухач і страховий інтервал 2 с proximity-перевірки, підказка в more-row. Тести: новий тест навігації/крапки; тести панелі переведено на сторінку системи; harness чистить localStorage. Повний Python 330, Vitest 60, Node 35, build OK.


## Прогін 2026-12-25 (версія 0.1.61 — топбар без накладань, сторінка системи на всю ширину, Linux sandbox сесії розробки)

За скріншотами користувача (0.1.60, вікно на пів екрана): плашка .topbar-safety перекривала HDD-відсоток і підпис BINANCE API; на сторінці системи .data-guide стискалася ліворуч, кнопки історії плавали праворуч. CSS-only фікс: .topbar/.top-left/.top-right отримали flex-wrap (перенос у другий ряд замість накладання), .sys-track 44px (≤1250) → 30px (≤1100) → display:none (≤980; підписи й цифри зберігаються, .sys-label повернуто на ≤760), префікс крихти ховається ≤680px; .system-panel .data-guide/.history-details/.history-block>small — flex-basis:100%. Тести без змін логіки: Python 330, Vitest 60, Node 35, build OK.


## Прогін 2026-12-25 (версія 0.1.62 — автоперезбірка датасету, налаштування/логи, чиста шапка, Linux sandbox сесії розробки)

За запитами користувача: (1) guideDatasetReady вимагає статус OK/DEGRADED і error_count=0 (INCOMPLETE з 522 помилковими серіями більше не «готовий»); крок 3 показує статус, «Зараз головне» → runAutoPipeline; тест: stale Parquet + INCOMPLETE → автоматика переекспортовує і перезбирає без backfill (історія є). (2) sidebar-bottom: «Налаштування» (settingsPanel, keep-awake перенесено з панелі системи) і «Логи» (ScrollText + side-alert-dot при systemAttention) → модалка з diagnosticsText (версія 0.1.62, connection, метрики, універс, історія, Parquet, датасет, самоперевірка) і копіюванням у буфер. (3) topbar: видалено кнопку «Допомога» (HelpCircle) і .avatar; текст плашки в .topbar-safety-text, ≤760px — лише іконка щита. Тести: Python 330, Vitest 63, Node 35, build OK.


## Прогін 2026-12-25 (версія 0.1.63 — статус-слово в меню, круг оновлення, плашка у верхньому ряду, Linux sandbox сесії розробки)

За скріншотом користувача 0.1.62 (шапка пів-екрана): (1) nav-alert-dot замінено на .nav-status-chip: dataReady=guideDatasetReady&&!systemAttention → «ГОТОВО» (.ok) або «НЕ ГОТОВО» (.warn, пульс navAlertPulse) на пункті «Стан системи»; (2) .topbar-safety-text ховається вже ≤1100px (було ≤760) — плашка-щит лишається у першому ряду, у другий не падає; (3) .page-heading («ВАША КРИПТОПАНЕЛЬ/Доброго дня») видалено, замість refresh-button — .page-tools>.refresh-circle (той самий loadPrices/tooltip/disabled/spin), бейдж .refresh-alert «!» миготить при connection!=='connected'||priceError||universe.error. Тести: Python 330, Vitest 66, Node 35, build OK.


## Прогін 2026-12-25 (версія 0.1.64 — кружок у шапці, автодокачка універсу, пульс-підказки, Linux sandbox сесії розробки)

За скріншотом користувача (0.1.63): датасет INCOMPLETE (522) після завершеної автоматики — причина: історія/Parquet лише для 7 серій, а датасет ALL очікує 529 (відсутній файл = ERROR). Фікс: runAutoPipeline при !guideDatasetReady сам викликає collectHistory('ALL') (докачка всієї історії універсу, дедуп first-wins на бекенді) і форсить переекспорт Parquet перед перезбіркою; наступні прогони пропускають кроки. Ті самі тести оновлено: порожній прогін тепер 5 featured + 1 ALL виклик backfill; INCOMPLETE-перебудова викликає ALL. Плюс: refresh-circle перенесено з .page-tools у кут .top-right шапки; при !dataReady пункт «Стан системи» має .needs-attention (navAttentionPulse), кнопки data-guide-auto/data-guide-now — .pulse-attention (attentionPulse). Тести: Python 330, Vitest 68, Node 35, build OK.


## Прогін 2026-12-25 (версія 0.1.65 — пейсинг backfill, збереження помилок у діагностиці, однорядкова шапка, Linux sandbox сесії розробки)

За скріншотом користувача (0.1.64): докачка універсу дала 50 файлів із 529 (479 ERROR серій), фінальна нота автоматики помилково звітувала повний успіх, список невдалих пар у діагностику не потрапляв, шапка на пів-екрана розпадалась на два ряди. Причини й фіксы: (1) main.py ALL-цикл без пауз → Binance 429 після ~50 пар; додано asyncio.sleep(0.3) між парами (тест continues-past-rate-limited незмінний). (2) collectHistory повертає {added,failed}, зберігає historyFailed у стані; auto-фінал попереджає про failedCount; diagnosticsText включає список невдалих пар і first_errors датасету (dataset.status() тепер віддає їх із маніфесту; тест у test_dataset.py). (3) CSS: ≤1500px смужки 44px + ховається напис плашки, ≤1100px смужки й префікс крихти ховаються. Тести: Python 330, Vitest 69, Node 35, build OK.


## Прогін 2026-12-25 (версія 0.1.66 — прогрес докачки в реальному часі, Linux sandbox сесії розробки)

За запитом користувача («як я буду знати, що прогін пройшов»): фронт більше не шле один довгий ALL-запит — collectHistory('ALL') іде по парах універсу окремими викликами backfill, оновлюючи historyProgress; у data-guide під кнопкою автоматики рендериться .auto-progress («Іде прогін, зачекайте: завантажено N з M пар…» + смужка width%). Бекенд _backfill_symbol додає asyncio.sleep(0.3) між сторінками пари (ALL-loop пауза 0.1.65 лишається). Тести: новий тест із відкладеними промісами перевіряє видимий прогрес і завершення (+60 свічок); авто-тести оновлено на позапірні виклики (5 featured + 6 universe = 11). Python 330, Vitest 70, Node 35, build OK.


## Прогін 2026-12-25 (версія 0.1.67 — стійкість збірки до зривів зв'язку, Linux sandbox сесії розробки)

За повідомленням користувача: під час завантаження на ~3 с пропав сигнал Binance (миготів «!»), смужка не догрузилась і прогін довелось натискати знову. Фікс у collectHistory: кожна пара — до 3 спроб (паузи 1 с/2 с); 8 невдалих пар поспіль → aborted, цикл зупиняється, нота пояснює продовження (бекенд за watermark докачує лише відсутні); runAutoPipeline при aborted зупиняється з тією ж підказкою. Тести: blip-retry (BTC падає двічі, третя спроба ок, нота +30 без failed) і circuit-breaker (25 пар, усі reject → рівно 24 виклики = 8 пар×3, нота «перервано»). Python 330, Vitest 72, Node 35, build OK.


## Прогін 2026-12-25 (версія 0.1.68 — прибрано дубль кнопки в підказці, Linux sandbox сесії розробки)

За скріншотом користувача: у data-guide пульсували дві кнопки з однією дією — велика «Автоматика працює…/Зробити все автоматично» та рядок «Зараз головне» (його dataset-крок із 0.1.62 запускав той самий runAutoPipeline). Видалено елемент .data-guide-now/«Зараз головне» і неіснуючу більше guideNextAction; тести переведено на крокові кнопки (.data-guide-btn «Експортувати») та асерти відсутності дублю. Python 330, Vitest 72, Node 35, build OK.


## Прогін 2026-12-25 (версія 0.1.69 — IPC-таймаути за маршрутами, людські помилки, Linux sandbox сесії розробки)

Діагностичний текст користувача (0.1.67) локалізував корінь: докачка історії завершилась (810 898 свічок), але авто-нота = Electron IPC timeout `wallet:post` («Час очікування локального backend вичерпано») — desktop/main.cjs мав єдиний BACKEND_API_REQUEST_TIMEOUT_MS=8000 для всіх маршрутів; parquet-export (518 файлів) і dataset-build (529 серій) довші за 8 с → auto падав на експорті, датасет не перезбирався. Фікс: маршрути backfill/parquet-export/dataset-build/baselines отримали 15 хв і 16 МБ ліміт відповіді (apiTimeoutForRoute/apiMaxResponseBytesForRoute), короткі — без змін 8 с/512KБ; security.test.mjs оновлено під нові асерти (бюджет свічок 6.5с<8с збережено). api.ts: friendlyIpcError перекладає таймаут у людську ноту без внутрішньостей Electron (+2 юніт-тести). Python 330, Vitest 74, Node 35, build OK.


## Прогін 2026-12-25 (версія 0.1.70 — реальні шляхи довгих маршрутів IPC, Linux sandbox сесії розробки)

Діагностика Windows на 0.1.69: докачка повна (817 642 свічок), але автоматика знову зупинилась таймаутом — у 0.1.69 список LONG_RUNNING_API_ROUTES містив вигадані `/api/history/parquet-export` і `/api/history/dataset-build`, тоді як api.ts викликає `/api/history/parquet` і `/api/history/dataset`; ці операції лишались з 8 с. Плюс побічний ефект: перерваний експорт лишив файл із невідповідною контрольною сумою (selfcheck [error]) — перепишеться наступним успішним експортом. Фікс: шляхи в Set виправлено на реальні, security.test.mjs перевіряє саме їх. Python 330, Vitest 74, Node 35, build OK.


## Прогін 2026-12-25 (версія 0.1.71 — фоновий потік для важких операцій, GitHub-ні «Логи», Linux sandbox сесії розробки)

Windows 0.1.70: нота «read ECONNRESET» + selfcheck [error] checksum mismatch Parquet. Причина: експорт/датасет/бейзлайни — синхронна робота в async-хендлерах; Electron watchdog (heartbeat 5 с, таймаут 1.5 с, поріг 3) перезапускав бекенд під час операції → обрив з'єднання і недописаний файл. Фікс: store.export_many/export, DatasetStore.build, evaluate_parquet обгорнуто в asyncio.to_thread (event loop вільний, heartbeat живий). За запитом користувача: у вікні «Логи» проблеми рендеряться червоним блоком .logs-problems, додано кнопку «Копіювати тільки помилки» (errorsText із problemLines: selfcheck warn/error, failed pairs, first_errors); повна діагностика збережена. Тести: Python 330, Vitest 75, Node 35, build OK.


## Прогін 2026-12-25 (версія 0.1.72 — ремонт прогалин, поріг stale, готовність без warn, пропуск свіжих пар, Linux sandbox сесії розробки)

За діагностикою користувача (0.1.71): датасет зібрано повністю (529 серій, 827 950 рядків, errors=0), лишались DEGRADED через 1 серію з прогалиною (75 missing) і вічний stale=1 Parquet (chart endpoint дописує свічки в історію на main.py:1447). Фікси: (1) HistoryStore.first_gap_ms() + _backfill_symbol стартує з першої прогалини — тест на 3 хвилі доводить ремонт до gaps_total=0 у повній серії; (2) selfcheck Parquet warn лише при stale>2 (тест порога); (3) frontend: dataReady ігнорує warn-рівень самоперевірки (ГОТОВО + червона крапка на «Логи» за problemLines>0); collectHistory('ALL') пропускає свіжі (<=3 інтервали) й gapless пари за historyStatus, ранній вихід «уже свіжа». Python 332, Vitest 77, Node 35, build OK.


## Прогін 2026-12-25 (версія 0.1.73 — умовний автоповтор самоперевірки, regime breakdown бейзлайнів, Linux sandbox сесії розробки)

Користувач підтвердив 0.1.72 на Windows («робить») і попросив автоповтор кнопки «Перевірити ще раз» кожні 30 с за жовтого/червоного стану. Реалізація: безумовний інтервал замінено на умовний (`!selfcheck || overall !== ok`), додано in-flight ref і підказку біля кнопки; fake-timer тести доводять повтор при warn, зупинку при ok і відсутність повтору при одразу ok. Наступний крок Stage 08: pooled regime breakdown у split/WF (`trend` за знаком ema_gap_12_26, `volatility` за atr_pct_14 ≥0.001), відсутні режими рахуються окремо; backend/API тести на облік рядків; нота Walk-forward показує logistic за трендовими режимами. Python 334, Vitest 80, Node 35, build OK.


## Прогін 2026-12-25 (версія 0.1.74 — порівняння горизонтів 1/5/15/30, Linux sandbox сесії розробки)

За вказівкою користувача після підтвердження автоповтору 0.1.73 рухаємось далі Stage 08: бекенд `evaluate_columns_horizons`/`evaluate_parquet_horizons` оцінює кожен горизонт незалежно (та сама walk-forward дисципліна з ембарго) і підсумовує ключові стратегії; горизонт без даних → власний error-рядок. API: strict `compare_horizons` bool на тому самому маршруті; Electron-валідатор тіла теж лише boolean (Node-тест). UI: кнопки «Горизонти»/«Порівняти горизонти», нота по чотирьох дистанціях включно з чесним «немає даних». Python 338, Vitest 81, Node 35, build OK.


## Прогін 2026-12-25 (версія 0.1.75 — лікування DEGRADED автоматикою, крапка на вузькому екрані, Linux sandbox сесії розробки)

За скріншотом користувача 0.1.74: порівняння горизонтів працює (ZILUSDT: 1→logistic 51.52%, 5→53.7%, 15→50.6%, 30→53.32%; forest на 30 баравах 63.79%), автоповтор самоперевірки працює, але датасет незмінно DEGRADED (75 missing). Корінь: `guideDatasetReady` трактував DEGRADED як готовий, тож автоматика пропускала докачку прогалинних пар і перезбірку. Фікс: окремий `guideDatasetComplete` (лише OK) керує рішеннями автоматики; DEGRADED → докачка → Parquet → перезбірка, не-OK після перезбірки → чесне попередження у фінальній ноті. Червона крапка «Логи»: правило ≤980px ховає всі span навігації; крапку позиціоновано в куток кнопки поверх цього правила. Регресійні тести: DEGRADED-pipeline до OK, dot у collapsed sidebar. Python 338, Vitest 83, Node 35, build OK.


## Прогін 2026-12-25 (версія 0.1.76 — живий відлік автоповтору, синхронні цифри, десяткові CPU/RAM, Linux sandbox сесії розробки)

За скріншотом користувача 0.1.75 крапка на пів екрана працює, автоматика йшла кроком 2/4; скарга — статичний напис «через 30 с» і цифри, що «стоять». Фікс: 1-секундний відлік із ref-лічильником (нуль → повторна самоперевірка), `loadSelfcheck` додатково підтягує history/parquet/dataset статуси, CPU/RAM у панелі системи з однією десятковою. Fake-timer тест доводить відлік 30→20, повтор на нулі та refresh-виклики. Python 338, Vitest 84, Node 35, build OK.


## Прогін 2026-12-25 (версія 0.1.77 — LABEL-001 triple-barrier core, Linux sandbox сесії розробки)

За підтвердженням користувача 0.1.76 рухаємось далі Stage 08. Новий модуль `labels.py`: triple barrier (TP 2×ATR14 / SL 1×ATR14 / вертикаль 30) із класами TP_FIRST/SL_FIRST/TIMEOUT/AMBIGUOUS; дотик обох меж однією свічкою — AMBIGUOUS без вгадування порядку; виключення (немає ATR, нульовий ATR, короткий хвіст, прогалина сітки в горизонті) рахуються окремо. Юніт-тести на сконструйованих серіях доводять кожен клас, прогалину та валідацію; API-тест — підсумок без погорового списку й strict bool; Electron-валідатор тіла теж лише boolean. UI: кнопки «Мітки»/«Мітки triple-barrier», нота з класами. Python 345, Vitest 85, Node 35, build OK.


## Прогін 2026-12-25 (версія 0.1.78 — LABEL-001 у маніфесті датасету, Linux sandbox сесії розробки)

За Windows-нотою користувача для 0.1.77 (ZILUSDT 1m: 1613 розмічених рядків) мітки інтегровано в збірку датасету: підсумок по серії у маніфесті без повторного обчислення ознак (переданий `feature_rows`), агрегати по датасету у звіті та статусі, версія/параметри в identity. Тести: надані ознаки в мітках (еквівалентність і відмова при невідповідній довжині), запис підсумків у маніфест на 80-баровій серії, нота датасету з класами міток. Python 347, Vitest 85, Node 35, build OK.


## Прогін 2026-12-25 (версія 0.1.79 — VRAM у МБ + старт без жовтого, Linux sandbox сесії розробки)

За текстом панелі користувача (датасет OK, 614 280 міток) додано `vram_used_mb`/`vram_total_mb` у системний статус і показ «VRAM X із Y МБ» у панелі; прибрано стартове жовте: холодний прогрів списку монет в самоперевірці — ok «ще завантажується» (після невдалої спроби warn лишається), до першого звіту фронт показує сіре «перевіряємо…». Тести: парсинг nvidia-smi з мегабайтами, холодний/fallback універс, pending-заголовок, рядок VRAM. Python 349, Vitest 87, Node 35, build OK.


## Прогін 2026-12-25 (версія 0.1.80 — іменований ZIP-реліз, знімок логів, стартова перевірка +3 с, Linux sandbox сесії розробки)

За трьома зауваженнями користувача: версійний ZIP публікується asset-ом GitHub Release (ім’я GitHub Code→Download ZIP незмінюване — пояснено в README_UA); модалка логів показує знімок проблем і перевірок на момент відкриття (тест: refresh у «ok» після відкриття не стирає warn у модалці та діагностиці); на старті автоповтор самоперевірки через 3 с при відсутньому/не-ok першому звіті з перезапуском відліку (тести: не раніше 3 с, при ok зайвого виклику немає). Python 349, Vitest 89, Node 35, build OK.


- 0.1.110: AI arena — AI3 k-NN (stdlib) recorded per-bar alongside AI1/AI2 on the same bars, per-bar dedupe fix, GET /api/predictions/arena (per-model accuracy/CI/Brier/log-loss/coins, best-first) + arena block with leader verdict on the «Прогнози» page — Python 459, Vitest 119, Node 35, build OK (sandbox).
- 0.1.111: BACKTEST-003 — optional stop/TP barriers (% of entry, validated (0, 50]) in the backtest simulator shared by rule and model paths: same-bar high/low checks only (no future info), both-boundaries bar resolves conservatively at the stop with an `ambiguous_exits` counter, gap-through fills at open; journal + API + Electron allowlist + training-page fields/notes — Python 466, Vitest 120, Node 35, build OK (sandbox).
- 0.2.11: STAT-003 completion (Bonferroni family-wise intervals over scored coins, expected-false-positive accounting, significance flags in coin stats + forecasts totals) and CAL-001 completion (Platt scaling in new calibration.py, honest split-half evaluation wired into walk-forward/per-bar reports, journal summaries, journal-level report and UI notes) — Python 479, Vitest 121, Node 35, build OK (sandbox). Version scheme: no hundreds digit (0.1.111 -> 0.2.11 per user request).
- 0.2.12: STAT-002 — experiment registry over the whole run journal (per-kind honest negative criteria, best/worst metrics, negative-run counts), GET /api/predictions/experiments + registry block on the Forecasts page — Python 482, Vitest 122, Node 35, build OK (sandbox).
- 0.2.13: COINSTATS-001 — per-coin log-loss (per_symbol_stats + coin_stats passthrough + scored-weighted totals), explicit-denominator derived rates (parquet coverage, resolved rate; None when no data), LOG-LOSS column + denominator tooltips + formulas footnote on the coin statistics page — Python 484, Vitest 122, Node 35, build OK (sandbox).
- 0.2.14: LATENCY-001 — local request-duration measurements in BinancePublicClient._get (monotonic clock, per-endpoint labels, last/avg/samples, failures measured too), surfaced in market status/snapshot with explicit not-RTT note and a system-panel line — Python 486, Vitest 122, Node 35, build OK (sandbox).
- 0.2.15: REC-001 — recovery gate: pure reconcile() core (wallet integrity error / orphan protective order block; damaged journal lines and unreadable protective store warn only, AUD-22), _run_reconciliation collects snapshot+positions+protective symbols+invalid-line counters, verdict cached bound to store identity, startup check in lifespan, _enforce_recovery_gate in _execute_buy before risk gate (409 [RECONCILIATION_REQUIRED]; sells never gated), GET /api/recovery/status + POST /api/recovery/reconcile (+Electron allowlist/body), selfcheck row, wallet UI section «Звірити зараз». Tests: Python 493 (7 new in test_recovery.py incl. API gate: orphan blocks buys not sells, clean passes), Vitest 122, Node 35, typecheck/build OK (sandbox).
- 0.2.16: RES-001 — resource profiles (eco/balanced/full: background gate 1/2/4 workers, RAM reserve 25/12/5% of total, hardware detection by cores×RAM, fail-closed store), _run_heavy wrapper on parquet/dataset/baselines-compute/backfill paths with 409 [RESOURCE_GUARD] before start, interactive paths never gated, GET /api/system/resources + strict POST settings (+Electron allowlist/body), selfcheck row, system-panel profile block. GPU stays monitor-only (honest). Tests: Python 503 (10 new in test_resources.py), Vitest 122, Node 35, typecheck/build OK (sandbox).
- 0.2.17: INSTRUMENT-001 — point-in-time instrument registry: exchangeInfo snapshot parsing (status/filters, unknown=None), snapshot diffs (listed/removed/halted/resumed/filter_changes), append-only JSONL store with latest_as_of/first_seen/history + invalid-line counting, client get_exchange_info (+security whitelist), /api/system/instruments/{sync,status,{symbol}} (+Electron allowlist/empty-body validator), selfcheck row, system-panel registry block with sync-diff summary and per-symbol lookup. Honest limits: knowledge only at sync moments; listing dates not published by Binance are never invented. Tests: Python 512 (9 new in test_instruments.py), Vitest 122, Node 35, typecheck/build OK (sandbox).
- 0.2.18: WALLET-002 — environment isolation: four separate ledger files (spot tradable; futures/experiment own SpotPaperWallet ledgers, initialize-only, FUTURES-001 stays DEFERRED; BNB reserve raw Ledger in asset BNB with single opening + audit), assert_isolated path-distinctness proof, GET /api/wallet/environments + strict POST initialize (spot→409 pointer, double-init→409, bad env/amount→422) + Electron allowlist/body, selfcheck row, wallet UI section; plus friendly full-USDT-pair hint for short-ticker instrument lookup (Windows 2026-12-26 bug). Tests: Python 519 (7 new in test_environments.py incl. cross-contamination proof), Vitest 122, Node 35, typecheck/build OK (sandbox).
- 0.2.19: EXEC-001 — formal order state machine (execution.py: RECEIVED/RISK_CHECKED/PARTIALLY_FILLED/FILLED/REJECTED/CANCELLED with terminal invariants + InvalidTransitionError; protective PLACED→TRIGGERED/CANCELLED/DROPPED), wired into _execute_buy/_execute_sell (RISK_CHECKED after risk gate, FILLED on execution, REJECTED with verbatim gate reason; idempotent replay adds no phantom transitions), protective place/cancel/drop/trigger bookkeeping (trigger leaves a formal SELL order), GET /api/wallet/orders (+Electron allowlist), wallet UI section. PARTIALLY_FILLED formalized, behavior lands in EXEC-002. Tests: Python 529 (10 new in test_execution.py), Vitest 122, Node 35, typecheck/build OK (sandbox).
- 0.1.109: CAL-001 (start) — reliability bins + log-loss over scored recorded forecasts in recent_predictions, calibration table on the «Прогнози» page — Python 452, Vitest 118, Node 35, build OK (sandbox).
- 0.1.108: STAT-003 (start) — Wilson 95% CI for accuracy (stats_math.wilson_ci95_pct) in per-symbol stats, forecasts-list totals and coin-statistics coins+totals; UI shows «95% ДІ» in summaries and cell tooltip — Python 451, Vitest 118, Node 35, build OK (sandbox).
- 0.1.107: BACKTEST-002 reproducibility — data_sha256/source_sha256 persisted in backtest journal records + statistics last-backtest summary, short fingerprint in backtest notes, deterministic rerun tests (rule + forest) — Python 450, Vitest 118, Node 35, build OK (sandbox).
- 0.1.106: dedicated «Прогнози» page — GET /api/predictions/list (1..500, resolution-merged rows newest-first, whole-log totals), Electron GET allowlist with numeric limit, result filters + show-more — Python 448, Vitest 118, Node 35, build OK (sandbox).
- 0.1.105: model-backtest horizon choice (1/5/15/30, journal horizon_bars) + per-coin last backtest summary column in STAT-001 (latest journal backtest_run per symbol) — Python 446, Vitest 116, Node 35, build OK (sandbox).
- 0.1.104: BACKTEST-001 strengthening — rule strategy choice (momentum/mean_reversion/rsi_rule) and model kind choice (logistic/forest walk-forward) wired backend → API → Electron allowlist → frontend selects; exposure_pct in report + journal — Python 444, Vitest 115, Node 35, build OK (sandbox).
- 0.1.103: RISK-004 correlation gate (threshold + max correlated open positions on 1m common-return history ≥50, CORRELATION_GATE / fail-closed CORRELATION_UNVERIFIED, 0 disables, legacy risk.json defaults, 7-key Electron body) — Python 436, Vitest 113, Node 35, build OK (sandbox).
- 0.1.102: active «Навчання ШІ» (AI training) page — reuses existing training actions for the chart coin/interval, dataset-ready gating, «Live з історії» available earlier from raw history; no new ML libraries — Python 424, Vitest 112, Node 35, build OK (sandbox).
- 0.1.101: single APP_VERSION constant for footer/sidebar/diagnostics (footer was stale 0.1.47); Windows coin-statistics confirmation recorded — Python 424, Vitest 109, Node 35, build OK (sandbox).
- 0.1.100: protective SL/TP levels cleared when the position coin changes (no BTC-scale levels under a new coin label) — Python 424, Vitest 109, Node 35, build OK (sandbox).
- 0.1.99: SL/TP −/+ steppers (buy + protective forms) hint instead of silent no-op without a price, base falls back Bid/Ask → last price, coin base auto-completed on blur — Python 424, Vitest 108, Node 35, build OK (sandbox).
- 0.1.98: wallet incomplete-symbol handling (auto-complete known USDT pair / local hint), SL/TP presets cleared on coin change, execution stale-price detail names cache status/age — Python 424, Vitest 105, Node 35, build OK (sandbox).
- 0.1.97: RISK-004 liquidity gate (`min_quote_volume_24h`, `LIQUIDITY_GATE`/`LIQUIDITY_UNVERIFIED` fail-closed, 0 disables) + wallet settings field — Python 423, Vitest 103, Node 35, build OK (sandbox).
- 0.1.96: ML-004 advantage verdict (accuracy>majority AND Brier<0.25) in split/WF/journal/notes + AI-001 latest-signal explanation (top-3 logit contributions) — Python 417, Vitest 102, Node 35, build OK (sandbox).
- 0.1.95: LABEL-001 forest comparison on same rows + paper-cycle stale-signal guard (exchange time) — Python 413, Vitest 102, Node 35, build OK (sandbox).
- 0.1.94: autonomous paper cycle core (opt-in, watched series → shared buy/sell path, BLOCKED dedupe by bar) — Python 412, Vitest 102, Node 35, build OK (sandbox).
- 0.1.93: coin statistics page (STAT-001 core: history/parquet/PRED-002/PRED-001 per-coin aggregates, FLAT unscored) — Python 404, Vitest 101, Node 35, build OK (sandbox).
- 0.1.92: Stage 09 scanner core (closed-candle 1h/7d/30d changes over universe, overview period buttons, scanner page) — Python 400, Vitest 100, Node 35, build OK (sandbox).
- 0.1.91: model backtest (logistic walk-forward in shared simulate core, fees vs buy&hold) — Python 396, Vitest 98, Node 35, build OK (sandbox).
- 0.1.90: both volumes in system status/panel (data drive + program drive) — Python 392, Vitest 97, Node 35, build OK (sandbox).
- 0.1.89: BACKTEST-001 core (commission-aware rule simulation vs buy&hold) + data-disk labels — Python 392, Vitest 96, Node 35, build OK (sandbox).
- 0.1.88: PRED-002 background live loop (per-minute resolve+predict for user-watched series) — Python 385, Vitest 95, Node 35, build OK (sandbox).
- 0.1.87: stale-Parquet warn threshold by rows behind (≥1000) in selfcheck/guide/panel — Python 382, Vitest 95, Node 35, build OK (sandbox).
- 0.1.86: live predictions from JSONL history (no Parquet export) — Python 382, Vitest 95, Node 35, build OK (sandbox).
- 0.1.85: triple-barrier label model (LABEL-001 integration) + step-4 plain-language hints — Python 380, Vitest 94, Node 35, build OK (sandbox).
- 0.1.84: PRED-002 live predictions (pending + resolution, schema v2) — Python 378, Vitest 93, Node 35, build OK (sandbox).
- 0.1.83: PRED-002 per-bar predictions (prediction_log + API + UI) і диск панелі на тому самому томі — Python 369, Vitest 92, Node 35, build OK (sandbox).
- 0.1.82: stale-Parquet поріг >2 у підказці/панелі — Python 354, Vitest 91, Node 35, build OK (sandbox).
## Прогін 2026-12-25 (версія 0.1.81 — PRED-001 core журнал, Linux sandbox сесії розробки)

Append-only журнал прогонів оцінки: seq + SHA-256 відбиток запису, версія програми, відбитки Parquet-даних у звітах; підроблений рядок виявляється і блокує дописування; API-тести доводять запис baseline- і triple-barrier-прогонів та статус; нота фронта показує номер запису, панель — кількість записів. Python 354, Vitest 90, Node 35, build OK.
