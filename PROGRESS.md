# Прогрес розробки





## 0.2.70 — старт програми надійніший (фікс за логом)

- Стартова звірка журналів більше не блокує підняття backend (інакше після великого тренування старт не вкладався у 10 секунд і програма не відкривалася зовсім).
- Стартовий бюджет оболонки: 60 с замість 10 с; heartbeat під тренуванням терплячіший (15 с замість 8 с) — живий backend під навантаженням більше не вбивається.
- Python **723**, Vitest **140**, Node **36**.

## 0.2.69 — «Топ сигналів» у меню

- Блок SIG-001 переїхав із «Стан системи» в окремий розділ **«Топ сигналів»** (пункт меню «ОГЛЯД» + кнопка праворуч угорі) — більше не треба шукати його під усіма блоками системної сторінки.
- Фікс за логом: `/api/signals/top` отримав довгий IPC-тайм-аут (15 хв) — скан сигналів більше не рветься за 8 секунд під навантаженням.
- Python **723**, Vitest **140**, Node **36**.

## 0.2.68 — «Битва AI» + стійкий полінг тренування

- Сторінка «Прогнози» → **«Битва AI»** (зі збереженням старого вибору сторінки користувача).
- Фікс «тренування стало на 140 монетах»: опитування фонового масового прогону тепер переживає тимчасові збої звʼязку (до 10 невдач поспіль) у всіх трьох місцях — ручна кнопка, автоматика, автозапуск при старті. Прогін у програмі не зупинявся; зупинялося лише його спостереження.
- Python **723**, Vitest **140** (+1), Node **36**.

## 0.2.67 — SNDKBUSDT поза універсом

- За проханням користувача пару SNDKBUSDT прибрано з універсу застосунку (`EXCLUDED_UNIVERSE_SYMBOLS`): немає історії/Parquet — більше не потрапляє в цілі збору, датасет, масове тренування, сигнали й попередження самоперевірки.
- Python **723**, Vitest **139**, Node **36** (лічильники без змін).

## 0.2.66 — SIG-001: сигнали зараз (топ монет)

- Одна цифра на монету: зважене (за доведеною точністю з арени) середнє шансів моделей на останній закритій свічці + міра згоди; спір моделей чесно називається «Суперечка», а не сигналом.
- Панель «Сигнали зараз» на «Стан системи»: топ монет за обсягом із локальною історією, відсоток угору, мітка сили, голоси кожної моделі, Krok-відсоток поруч; монети без історії пропускані з причиною.
- Python **723** (+9), Vitest **139** (+1), Node **36**.

## 0.2.65 — LAB-002: AI7 · Knyha

- Сьомий агент арени (`agent7.py`): логістика на 11 базових + 4 книжкові ознаки + `leader_vote` — сигнал режиму-переможця гонки, обраного лише за минулим тренуванням на кожному перетренуванні.
- Повна інтеграція як у Genri/Orest/Hrom: walk-forward і горизонти, per-bar арена AI7, бектест `book_agent`, 13-й режим лабораторії (COMBO не голосує, голос довідковий).
- Python **714** (+8), Vitest **138**, Node **36**.

## 0.2.64 — LAB-001: лабораторія змагань режимів

- Нове джерело знань — книжкові правила (`backend/app/book_rules.py`): рівні S/R і відскок, свічкові патерни, пробій на обсязі, потік великих гравців за обсягом свічок; усі правила причинні (префіксний тест).
- Лабораторія (`backend/app/lab.py`): 12 режимів на однаковому віртуальному бюджеті з комісією — COMBO голосує тренд+імпульс+RSI+4 книжкові+Genri/Orest/Hrom; ML перетреновуються на зростаючому вікні з ембарго. Звіт: чистий результат після комісії, угоди В/П, просадка, найкращі день/тиждень/місяць, лідери й голоси COMBO. Гаманець не задіяно.
- Панель у «Стан системи», ендпоїнт `POST /api/lab/race` + allowlist мосту.
- Python **706** (+10), Vitest **138** (+1), Node **36**.

## 0.2.63 — підказки моделей арени за наведенням

- Наведення на імʼя моделі в таблиці арени й утримання мишки 3 секунди показує короткий опис роботи моделі (наявний механізм `has-tooltip` уже має затримку 3 с). Описи: Genri (лінійна, 11 ознак), Orest (25 дерев), Kum (схожі свічки), Krok (відсоток ходу), Bliz (1m+5m), Hrom (60 раундів бустингу).
- Python **696**, Vitest **137**, Node **36** без змін лічильників.

## 0.2.62 — імена моделей арени

- За побажанням користувача («дай усім моделям імʼя, ти AI1 Genri»): AI1 — **Genri** (logistic), AI2 — **Orest** (forest), AI3 — **Kum** (k-NN), AI4 — **Krok** (відстань), AI5 — **Bliz** (1m+5m), AI6 — **Hrom** (boosting). Підписи в арені, вердиктах, нотах-поясненнях і селектах; коди стратегій у журналі/API без змін.
- Python **696**, Vitest **137**, Node **36** без змін лічильників.

## 0.2.61 — ML-001: boosting-модель (AI6) та ізотонічне калібрування

- Нова модель `boosting-stdlib-v1` (`backend/app/boosting.py`): градієнтний бустинг логістичної втрати деревами глибини 2 (Newton-листя, shrinkage 0.12, 60 раундів, детерміновані квантильні пороги, без RNG) — третя сімʼя поряд із logistic/forest/kNN; той самий чесний контракт (None на битих ознаках, константа на дегенеративних даних).
- Walk-forward/горизонти/режими рахують boosting на рівних (pooled Brier + калібрування); per-bar прогін записує AI6 у журнал по свічках (арена «хто краще вгадує» тепер із шістьма моделями); бектест моделі вміє вид `boosting`.
- Калібрування: до Platt додано ізотонічну регресію (PAVA); чесний split-half звіт порівнює raw/Platt/isotonic на другій половині і називає кращий метод; UI «Прогнози» показує обидві гілки.
- Python **696** (+10), Vitest **137**, Node **36**.

## 0.2.60 — тихий автозапуск тренування на свіжій базі

- За логом користувача: при старті на свіжій базі автозапуск тренування по кожному інтервалу (1m/3m/5m/15m/1h) отримував 422 «Немає монет із щонайменше 300 свічок», а `wallet:post` друкував повний стек-трейс у консоль.
- `desktop/main.cjs`: `wallet:post` тепер пробрасує чисті помилки без стеку, як `market:get` (0.2.46).
- `App.tsx`: автозапуск перед циклом перевіряє статус історії (правило backend: монета з ≥300 свічками на інтервалі); жодної — прогін пропускається з однією нотою «спершу зберіть історію в «Стан системи» та експортуйте в Parquet». Цикл ітерує лише готові інтервали; статус недоступний — повний цикл, як раніше.
- Vitest **137** (+1), Node **36**, Python 686 без змін.

## 0.2.59 — allowlist Electron-мосту наздогнав API (фікс за логом користувача)

- Живий лог користувача на zip 0.9.0: повторювані «Цей запит не дозволений» для `market:get` кожні ~5 с. Причина: allowlist у `desktop/security.cjs` відставав від API зі STOR-001 (0.4.0) — не було notifications (поллінг UI кожні ~5 с), storage + cleanup, limit-orders (+evaluate/cancel), fee-settings, topup, reset; через Electron IPC вони падали, хоча в браузері працювали.
- Додано GET/POST маршрути та валідатори тіл: topup `{amount_usdt,idempotency_key}`, reset `{confirm===true,idempotency_key}`, fee-settings `{mode: USDT|BNB}`, notifications/test `{}`; нові `isAllowedStoragePostBody` (підмножина `{apply,include_unpinned_parquet}`, лише булеві) та `isAllowedLimitOrderPostBody` (evaluate/cancel — порожнє тіло; створення — symbol/side/limit_price + amount_usdt xor quantity за стороною); гілки storage/limit-orders у диспетчеризації `wallet:post` (`desktop/main.cjs`).
- Аудит api.ts↔allowlist чистий (залишаються лише артефакти підстановки в аудит-скрипті); +1 Node-регресійний тест (Node **36**).

## 0.2.58 — DX: дружня помилка dev-запуску без встановлених залежностей

- За звітом користувача з Windows: `npm run dev` на свіжому розпакованому архіві падав стек-трейсом `Cannot find package '.../node_modules/vite/index.js'`, бо залежності ще не встановлено. `scripts/dev.mjs` тепер динамічно імпортує vite після перевірки `node_modules/vite/package.json` і замість трейсу каже запустити SETUP.bat (ставить і Python-.venv, і Node) або вручну `npm install`. Поведінка за наявних залежностей незмінна (ті самі ассерти безпеки в силе).

## 0.2.57 — WALLET-001: скидання (reset) віртуального гаманця з архівом журналу

- Гаманець: `reset(idempotency_key)` під тим самим локом, що й угоди, — резервний snapshot, закриття Ledger, перейменування файлу журналу (разом із WAL/SHM) в архів `paper-ledger.reset-<ts>-<id>.sqlite3` поруч і створення порожнього Ledger за тим самим шляхом; гаманець неініціалізований. Невдача архівації повертає файли назад і чесно каже, де архівна копія. Повтор на порожньому гаманці — no-op.
- API: POST /api/wallet/reset — явний confirm=true (інакше 422); блок 409 за активних захисних чи лімітних (PLACED) ордерів та увімкненого paper-циклу; RiskStore.reset_anchors() очищає якірний стан до заміни журналу (конфігурація й аварійні перемикачі зберігаються), невдача очищення зриває скидання без дотику до гаманця. Frontend: блок «Скидання» з галочкою підтвердження; нотка результату живе на верхньому рівні панелі й лишається видимою після розмонтування ініціалізованого вигляду.

## 0.2.56 — WALLET-001: поповнення (top-up) віртуального балансу, ідемпотентно за ключем

- Гаманець: новий вид журналу PAPER_TOPUP (CASH debit / EQUITY:TOPUP credit, дзеркально початковому капіталу); `top_up(amount, idempotency_key)` — повтор тим самим ключем і сумою повертає snapshot без другого зарахування, той самий ключ з іншою сумою — чесний конфлікт; до ініціалізації та на невалідні суми/ключі — відмова. Snapshot і payload статусу несуть `topups_total_usdt`; `_require_known_journal` знає PAPER_TOPUP як відомий вид.
- API: POST /api/wallet/topup (ті самі парсери суми/ключа, що в угод; 409 на конфлікт/неініціалізований рахунок, 422 на битий запит). Frontend: форма «Поповнення віртуального балансу» у панелі гаманця зі своїм ключем ідемпотентності та підсумком поповнень.

## 0.2.55 — BACKTEST-001: спільне event-driven ядро simulation-v1 для backtest і paper (перенумеровано з 0.9.0)

- Новий `backend/app/simulation.py`: причинний Decimal-цикл (сигнал на закритті -> виконання за наступним відкриттям), бар'єри SL/TP з консервативним неоднозначним розв'язанням, ліквідація наприкінці, звіт buy&hold/просадка/експозиція. Виконання — через протокол Venue: `InMemoryVenue` (бектест; дзеркальна економіка гаманця: квантування кількості 8dp, комісія `fee_engine` + спільний `_quantized_fee_amounts`) і `PaperWalletVenue` поверх живого `SpotPaperWallet` (журнальні угоди з ключами sim-&lt;run_id&gt;-buy/sell-&lt;n&gt;, replay-сумісні). Той самий ряд і сигнали дають ідентичні звіти обох venue.
- `backtest._simulate` став тонким адаптером float->Decimal поверх ядра; API/журнал без змін, крім чесного маркера `arithmetic: decimal` і примітки точності (float64 — лише джерело вхідних цін Parquet). Живий paper-цикл лишається price-event шляхом поверх того самого гаманця; барне ядро дає спільну точку розширення без зміни його поведінки.

## 0.8.0 — FEE-002/FEE-003: округлення комісій за точністю активу, без подвійного списання

- Гаманець квантує всі комісії ROUND_DOWN до 8 знаків активу при списанні (`_quantized_fee_amounts`): движок лишається математично точним (Golden Cases незмінні), журнал списує біржові суми; USDT-еквівалент похідний від фактично списаної монети (BNB: fee_bnb_q × ціна BNB; BASE: fee_base_q × ціна), залишок <1e-8 лишається платнику в готівці/кількості. Це закриває venue-rounding для комісій; квантизація кількості за stepSize (RA-08) уже діяла раніше. Book-walk виконання лишається одним fill за середньою ціною з єдиною квантованою комісією (по-рівневий розрахунок движка `summarize_fees` доступний моделям/бектесту).
- FEE-003 доведено ledger-векторами: BNB-режим не списує USDT-комісію взагалі (купівля: готівка рівно ноціональ; продаж: рівно брутто), BASE-відкат — одна економічна комісія (подвійне валютне відображення в EXPENSE:FEES потрібне лише для балансу блоків кожної валюти; звітна USDT-сума зростає один раз), знижка застосовується один раз на fill. Funding лишається відсутнім разом із Futures (DEFERRED).

## 0.7.0 — FEE-001: оплата комісій у BNB (зі знижкою, з чесним відкатом)

- Новий стор `fee_settings.json` (захищений від STOR-очистки): режим оплати комісії USDT (дефолт) | BNB; GET/POST /api/wallet/fee-settings. Симуляційна політика: bnb_discount 0.25 (явне припущення, видно в fee_assumptions), ціна BNB — свіжий тікер BNBUSDT на момент виконання (ask для купівлі, bid для продажу) із записом джерела/часу в механіку движка; недоступна ціна або пошкоджений файл налаштувань — відкат до USDT-комісії зі сповіщенням (фактичний актив видно в payload угоди).
- Гаманець (`buy/sell_market(fee_asset=BNB, bnb_quote_price/source/as_of)`): за достатнього балансу BNB комісія списується монетою BNB за зниженою ставкою — у купівлі вся сума йде в ноціональ, у продажу готівка отримує повний брутто; за нестачі BNB движок відкочує комісію в базовий актив за повною ставкою (купівля: кількість зменшена на fee_base, базис — на USDT-еквівалент; продаж: settlement зменшується на кількість мінус fee_base). Ledger лишається збалансованим по кожній валюті (BNB-холдинг рахується в токені пари BNBusdt), snapshot-інваріант settlement == spot + базові/BNB-комісії береться з memo; trading_fees_paid_usdt включає USDT-еквівалент BNB-комісій, окремо bnb_fees_paid. Replay за ключем BNB вдруге не списує; старі memo без нових полів читаються як USDT.
- Виконання: ручні купівлі/продажі (явний fee_mode запиту або збережений режим), paper-цикл, захисні тригери й лімітні fill-и проходять той самий розв'язник аргументів комісії; сайзінг book-walk плану для BNB-режиму не закладає USDT-комісію.
- Frontend: перемикач «Комісія: актив оплати» USDT/BNB у метриках гаманця, у «Комісії сплачено» додано BNB-суму, повідомлення угод та історія показують фактичний актив комісії (BNB-сума + еквівалент, або монета активу за відкату).

## 0.6.0 — NOTIFY-001: сповіщення з пріоритетами, anti-spam і звуком

- Backend (новий `notifications.py`): обмежене RAM-кільце (200) подій із рівнями info/success/warn/error і серверним anti-spam (дедуп за ключем у вікні). Емісія: успішні виконання через центральний `_trade_payload` (replay мовчить; категорія trade/limit/protective/cycle за ключем), помилки ручних виконань (422 форми циклів мовчать), BLOCKED/ERROR рішення paper-циклу (дедуп символ+причина 10 хв), відхилення лімітних ордерів. API: GET /api/notifications?after_id= (polling), POST /api/notifications/test. Емісія ніколи не ламає торгові шляхи.
- Frontend: poll кожні 5 с (курсор рухається завжди — вимкнення не накопичує беклог), тости праворуч угорі (закриваються хрестиком або самі: 9 с, помилки 20 с), звук WebAudio за рівнем (success — дві ноти вгору, warn — одна, error — дві вниз). Налаштування в «Налаштування» (localStorage): увімкнення сповіщень, звук, рівень важливості (усі / тільки warn+error), кнопки перевірки звуку й тестового сповіщення.

## 0.5.0 — лімітні ордери: стояння за ціною, maker-виконання, чесні відмови

- Новий стор `limit_orders.json` (`limit_orders.py`, за зразком protective): лімітний BUY (сума USDT) / SELL (кількість) стоїть у статусі PLACED; перетин за свіжими котируваннями (BUY: Ask ≤ ліміту; SELL: Bid ≥ ліміту) виконує його саме за лімітною ціною з MAKER-комісією (`wallet.buy/sell_market(..., liquidity=MAKER)` — новий параметр гаманця, дефолт taker незмінний), під buy-lock, recovery- та ризик-гейтами для купівлі (продажі як завжди без гейта). Постановка перевіряє кошти (готівка/позиція), виконання перепроверяє: витрачена готівка або блок гейта → REJECTED із причиною на ордері; тимчасові збої (нема свіжої ціни, 5xx) лишають ордер PLACED на наступний прохід. Оцінка: одразу при постановці, фоном кожні 30 с за наявності активних ордерів, кнопкою в UI та POST /api/wallet/limit-orders/evaluate. Скасування — POST /{id}/cancel лише для PLACED (POST замість DELETE: Electron-міст має лише GET/POST).
- API: POST/GET /api/wallet/limit-orders, POST /{id}/cancel, POST /evaluate; виконання реєструється у спільному реєстрі ордерів (limit-maker). `limit_orders.json` додано до захищених файлів STOR-001 очистки.
- UI гаманця: перемикач Ринковий/Лімітний, поле лімітної ціни з поясненням, список ордерів зі статусами й скасуванням; SL/TP лишаються привʼязкою ринкової купівлі.

## 0.4.0 — STOR-001 контроль диска: вільний резерв + охоронювана очистка

- Резерв вільного місця (history.py): `DEFAULT_MIN_FREE_BYTES = 1 GiB`; append історії та експорт Parquet відмовляють, якщо після запису на тому самому томі лишиться менше резерву (пакет/експорт не пишуться взагалі, JSONL цілий). Статус історії звітує `free_bytes/reserve_ok/budget_used_pct`; самоперевірка диска міряє пороги від політики резерву (error < резерву, warn < 2× резерву) замість хардкоджених 0.5/2 ГБ.
- Охоронювана очистка (новий `storage.py`, STOR-001): звіт бюджету/резерву (`GET /api/system/storage`) і сухий/застосований план (`POST /api/system/storage/cleanup`) видаляють ЛИШЕ похідні дані — .tmp старші 10 хв, осиротілі Parquet без JSONL-джерела та (за явним прапором) Parquet, не закріплені SHA-256 жодного датасета; кожен шлях звіряється із захищеним списком перед видаленням. Гаманець, журнали прогнозів, стан циклу, реєстр ордерів, снепшоти та JSONL-історія поза скануванням і не видаляються ніколи. Видалення Parquet — під локом із синхронним прибиранням записів маніфесту.
- UI: блок «Контроль диска» у «Стан системи» (бюджет/вільне/резерв, категорії плану з розмірами, кнопки сухого звіту й двох рівнів очистки з підказками); `/api/system/status` додав `disk_min_free_gb/disk_reserve_ok` окремою деградуючою групою (RA-14).

## 0.3.0 — SCAN-002 Opportunity Score + FUNNEL-001 «чому не торгує»

- SCAN-002 (market): кожній монеті сканера додано `opportunity_score` 0–100 і прозорі `opportunity_components` (momentum — лінійна шкала зміни −10%…+10%; consistency — частка зростаючих закритих барів вікна; volume — персентиль quote_volume_24h по поточному скану; ваги 0.5/0.2/0.3, недоступні компоненти чесно None із перерозподілом ваги). У звіті — `opportunity_weights`/`opportunity_score_note`; UI сканера показує колонку «МОЖЛИВІСТЬ» із розкладом компонентів у підказці. Оцінка — лише ранг перегляду: не імовірність моделі, не сигнал, цикл нею не торгує.
- FUNNEL-001 (paper_cycle/main): кожен прохід циклу записує воронку фактичних кодів причин у стан (`funnel.counts/series/labels`) і summary/status: HOLD_NEUTRAL_ZONE / HOLD_ALREADY_LONG / HOLD_NO_POSITION, STALE_SIGNAL, ALREADY_DECIDED, RISK_BLOCKED (із деталлю гейту), INSUFFICIENT_CASH, EXECUTION_ERROR, EXECUTED_BUY/SELL та рівні проходу (CYCLE_DISABLED, STATE_UNAVAILABLE, WALLET_NOT_INITIALIZED, NO_SERVER_TIME, NO_SERIES). Панель гаманця показує «Чому цикл не торгував» людськими підписами; рішення отримали `reason_code`. HOLD і stale більше не мовчать.

## 0.2.51 — RA-11…RA-22: межі журналів, персистентні стани ордерів, чесні превʼю та live-тренування

- RA-11 (prediction_log): дедуп під `_lock` у `_append_bodies` за RA-10-ключем проти кешу та всередині батчу; резолюції поза дедупом (їхній гард — resolved_ids).
- RA-12 (main): protective stop відхиляє COST/MIXED базис капіталу — 403 EQUITY_UNVERIFIED, дзеркально до входів.
- RA-14 (main/tests): `system_status` деградує поштучно + `_safe_disk_usage` на батьківський том; parquet-auto фікстура на monotonic-відносному часі.
- RA-15 (matrix/checker): рівно 5 комірок на рядок валідатора; злито ML-004/CAL-001/AI-001/STAT-003; освіжено докази TEST-001/STOR-001/WALLET-001/BINANCE-001.
- RA-16 (prediction_journal/prediction_log): `prev_fingerprint` ланцюг у записах; сайдкар v4 (`chain_head` + `sidecar_sha256` від вмісту, хвіст журналу читається дешево); legacy записи без поля читаються.
- RA-17 (main/execution): `order_states.json` — знімок реєстру на кожній реєстрації/переході, відновлення при читанні; CLOSE_ALL через `_execute_sell`.
- RA-18 (main/frontend): `entry_preview_codes/reasons/note/partial` у risk status; COST/MIXED → превʼю False EQUITY_UNVERIFIED; UI — одна пігулка `riskBlockers(risk)` + нота частковості.
- RA-19 (baselines/backtest): `_load_parquet_columns_checked` + `validate_columns` (INVALID → BaselineError з причинами; DEGRADED → `data_quality` у звітах ML і бектесту; AI5-helper INVALID → `multi_helper_warning`).
- RA-20 (backtest/journal): `arithmetic: float64` + `precision_note` у звітах і записі журналу; тест float64 vs Decimal у допуску 1 цента.
- RA-21 (baselines/main): live train = усі розмічені мінус horizon-хвіст; `train_policy`/`model_trained_through_open_time_ms`; summary циклу + `skipped/deferred/failed`, `_live_cycle_last_summary` → `live_cycle` у predictions status.
- RA-22 (baselines/journal/frontend): `decisive_rows`/`decisive_share_pct`/`accuracy_scope_note` поруч із точністю моделі міток; UI-нота називає частку вирішальних барів.
- Тести: Python 619, Vitest 128, Node-security 35, typecheck/build OK, матриця валідна (101 ID).

## 0.2.50 — RA-05…RA-10: чесне виконання (плани, гейти, фільтри) і часова ідентичність прогнозів

- RA-05 (main): `_execute_buy` переплановує під `_buy_lock` після recovery-гейту (свіжі ціни + книга); свіжий стоп ≥ ціни виконання → 422; ідемпотентний replay гард стопа не блокує.
- RA-06 (main): `_planned_stop_risk` — ризик стопа від avg/qty після book-walk; топ-fallback без книги без змін.
- RA-07 (wallet/main): відбиток ідемпотентності — символ+сума купівлі (`request_amount` у мемо; API передає запитувану суму користувача) / символ+кількість продажу (мемо quantity); невідповідність → WalletError→409; ціна поза відбитком навмисно.
- RA-08 (wallet/main): `quantity_step/min_qty/min_notional` у buy/sell (квантизація ROUND_FLOOR до кроку, min-перевірки після replay); `_venue_filters` читає point-in-time реєстр; `_execution_payload.venue_filters_applied`.
- RA-09 (main): paper-цикл без серверного часу — пропуск проходу fail-closed, `error` у стані циклу.
- RA-10 (prediction_log/baselines/main): `prediction_dedup_key` за `bar_open_time_ms` (legacy `("idx", bar_index)`); `resolve_pending` матчить за часом, resolution несе `bar_open_time_ms`; `known_outcomes` ключований часом; per-bar skip-if-complete через той самий хелпер.
- Тести: Python 604 (нові регресійні на кожну знахідку), Vitest 127, Node-security 35, typecheck/build OK.

## 0.2.49 — RA-03/RA-04: ефективні бари в pooled-CI і значущість вердикту переваги

- stats_math: винесено `_wilson_interval(p, n, z)`; додано `effective_ci95_pct`/`effective_adjusted_ci95_pct` — інтервал зберігає спостережувану частку, але цінить невизначеність за ефективним n.
- prediction_log: `_bar_key` (символ|інтервал|горизонт|час відкриття бара; legacy без ідентичності бара — власний record_id); per-symbol агрегат накопичує `scored_bars`, сайдкар → формат v3 (v2 чесно перебудовується); `_finalize_per_symbol` і from-records шлях віддають `effective_bars` + CI за свічками; totals `recent_predictions` — так само (per-model рядки без змін).
- coin_stats: per-coin і totals інтервали — за `effective_bars` (legacy-статистика без поля лишається на старому знаменнику); у рядку монети й totals публікується `effective_bars`.
- baselines (RA-04): `_add_advantage_verdicts` вимагає для `ADVANTAGE_CONFIRMED` також `advantage_significant` — Bonferroni-adjusted ДІ Вілсона (сім'я = протестовані імовірнісні моделі) вище за тестову точність majority; додано поля `advantage_significant`, `accuracy_ci95_adjusted`.
- frontend: типи `effective_bars` (монети/totals/список), `advantage_significant`/`accuracy_ci95_adjusted`; ноти walk-forward називають критерій значущості; сторінка статистики монет показує, на скількох унікальних свічках оцінено прогнози.
- Тести: Python 594 (4 нові регресійні RA-03/RA-04; повний прогін — 1 флакійний `test_market`, ізольовано зелений), Vitest 127, Node-security 35, typecheck/build OK.

## 0.2.48 — RA-02: горизонт міток рахується часом, не позиціями масиву

- baselines: `_bad_step_flags`/`_span_has_gap` (патерн `bad_step` із `labels.py`); `_build_labeled` повертає `excluded_gap_rows` і не мітить бари, чиє вікно містить прогалину; `_build_rows` — ті самі виключення для labeled і `known_outcomes` (live не закриває pending через діру); `_actual_return_pct` → `None` через прогалину.
- Звіти: `excluded_gap_rows` додано в split, walk-forward, per-bar (основна й `skipped_complete` гілки), live і бектест моделі (`backtest.py`); frontend-тип звіту доповнено опційним полем.
- Тести: Python 590 passed (2 нові регресійні), Vitest 127 passed, Node-security 35 passed, typecheck/build OK.

## 0.2.47 — RA-01: сигнал paper-циклу лише від закріпленої стратегії

- paper_cycle: `SIGNAL_STRATEGIES=(logistic, forest, knn, multi_1m5m)` (regression виключено — імовірності вгору не має), `DEFAULT_SETTINGS.signal_strategy=logistic`; `validate_settings`: відсутнє поле → default (сумісність старих файлів), невідоме значення → помилка → fail-closed вимкнення в `_load`.
- prediction_log: `latest_by_strategy` в інкрементному агрегаті, сайдкар формат v2 (v1 чесно перебудовується з журналу, а не доганяється); `latest_predictions(strategy=None)` — None лишає legacy-семантику «останній запис на серію», зі стратегією фільтрує; payload останнього містить `strategy`.
- main: `PaperCycleSettingsRequest.signal_strategy` (default logistic для старих клієнтів); цикл читає latest лише закріпленої стратегії; `series_key` дедупу та рішення містять стратегію; ідемпотентні ключі леджера без змін.
- frontend: селектор «Стратегія сигналу» в секції paper-циклу гаманця; `PaperCycleSettings.signal_strategy`, `PaperCycleDecision.strategy?`.
- Тести: Python 588 passed (3 нові), Vitest 127 passed, Node-security 35 passed, typecheck/build OK.

## 0.2.46 — фонове навантаження більше не глушить ціни, свічки й логи

- market: кеш серверного часу 1 с → 30 с (екстраполяція збережена); `snapshot()` коалесусує паралельні виклики в один політ до Binance (послідовні — без змін, TTL-кешу снапшота немає).
- main: live-цикл PRED-002 — бюджет проходу 20 с/20 серій + ротація курсора між проходами (раніше перетреновував logistic по кожній серії щойно без межі — CPU був зайнятий постійно); масове тренування `_run_per_bar_bulk` — «черги» 5 с роботи / 1 с паузи; `/api/wallet/status` і `/api/wallet/trades` читають журнал у потоці; `/api/health` версія з `app.version` (RA-13).
- desktop: статусні маршрути (`wallet/status`, `wallet/trades`, `system/status`, `protective/status`) отримали інтерактивні 30 с; `market:get` пробрасує лише текст помилки (Electron не друкує стек у консоль на кожне опитування); каталог backend-логу створюється один раз.
- frontend: guard від накладання опитувань гаманця (15 с) і ціни вибраної монети в панелі гаманця (5 с).
- Тести: Python 585 passed (3 нові), Vitest 127 passed, Node-security 35 passed (із `.venv`), typecheck/build OK. Windows-реверифікація — за користувачем (див. NEXT_TASK №144).

## 0.2.45 — лічильник стабільних відмов backfill до unavailable

- history: failures у unavailable.json (поріг 6, TTL-протухання) note_backfill_failure/clear_backfill_failures; main: BinanceAPIError та HTTP 4xx (без 429) рахуються, успіх скидає; мережа/5xx — ні.
- selfcheck _prices_check: помилка цін доповнена кеш-лічильниками (quotes_cached/quotes_stale) і приміткою про стартовий сплеск.

## 0.2.44 — автозапуск тренування без голодіння графіка

- App launch-training: старт після 20 с (із повторною status-перевіркою), паузи 5 с між інтервалами.
- market: CANDLE_OPERATION_BUDGET_SECONDS 6.5 → 10.0; тест бюджету перераховано (2→200, 6→503, 11→503); security-тест: 10000 < 30000.

## 0.2.43 — DATA-003 не лякає SNDKBUSDT у старому маніфесті

- selfcheck._dataset_check(dataset_store, history_store): unavailable-пари з реєстру історії відокремлюються від звичайних SKIPPED — примітка «це нормально, дій не треба»; лічильник «виключено без Parquet» ховається, коли виключені лише unavailable-пари.

## 0.2.42 — автозапуск тренування при старті програми

- App: mount-ефект launchTrainingRef — почерговий масовий прогін по HISTORY_INTERVALS (1m перша — AI5 бере закриту 5m з історії), прогрес у historyNote, скасування через статус job; мовчазний пропуск, якщо job уже біжить/backend недоступний.

## 0.2.41 — автоматика вчить сама; unavailable-пари пропускаються

- App.runAutoPipeline: крок 5/5 — масовий прогін прогнозів (обраний інтервал) після бейзлайну; нумерація кроків 1/5…5/5; collectHistory рахує skipped_unavailable і показує їх окремою інформаційною нотою.
- history.py: реєстр unavailable.json (TTL 7 днів, протухання) unavailable_pairs/mark_unavailable.
- main: класифікація стабільних відмов Binance (_history_unavailable_reason: 400/−1121, 451) + порожня перша сторінка (no_history) → пропуск без failed; одиночний запит пари без історії повертає skipped, а не 503; dataset-build ALL фільтрує unavailable-пари.

## 0.2.40 — predictions/protective тайм-аути після рестарту

- prediction_log: персистентні агрегати predictions.agg.json (інкрементно, у _append_bodies, під тим самим локом; stat-звірка; троттлінг запису 2 с); status/per_model/per_symbol/latest рахуються з лічильників без перечитування журналу.
- main: _protective_status_payload читає сховища через asyncio.to_thread.

## 0.2.39 — автоматика не перекачує завантажену історію

- main._backfill_symbol: fresh early-exit без мережі (повна серія, без прогалин, watermark у межах max(10 кроків, 2 год)).
- App: collectHistory fresh-вікно max(10 кроків, 2 год); runAutoPipeline — needsHistory = !dEntry || datasetHasErrors || свічок немає || є прогалини.

## 0.2.38 — backend unavailable: wait-for-ready + мʼякий watchdog

- desktop/main.cjs: waitForBackendAvailable (20 с) у callLocalBackend; heartbeat timeout 8 с, threshold 4, логування кожного провалу.
- prediction_log: _RECORDS_CACHE_MAX=400k (скидання кешу записів понад стелю, агрегати лишаються).

## 0.2.37 — фікс повторних market:get тайм-аутів

- prediction_log: _records_cache (stat-ключ, інкрементне подовження в _append_bodies) + _agg_cache для status/per_model/per_symbol/recent/latest.
- desktop: interactive-таймаут 30 с для market/predictions GET-ів, heartbeat 5 с, маршрут у тексті тайм-ауту + запис у backend-журнал.
- bulk: time.sleep(0.05) між монетами.

## 0.2.36 — AI5 «1m+5m» спільна модель

- baselines: _multi_feature_map (остання закрита 5m свічка на бар 1m, bisect за close_time), AI5 logistic+ridge на 22 ознаках, один запис multi_1m5m із імовірністю та predicted_return_pct.
- logreg/ridge: необов'язковий feature_names (AI1/AI4 — стандартні 11, поведінка незмінна).
- evaluate_parquet_per_bar: multi_helper_interval; main (одиночний і фоновий прогін) передає "5m" лише для бази 1m.

## 0.2.35 — масовий прогін по всіх монетах: швидкий AI3, кеш журналу, фонова задача

- knn: math.dist (C-цикл) замість ручного квадратичного циклу; порядок сусідів і прогнози незмінні.
- PredictionLogStore: кеш валідності/ключів за stat файлу + інкрементне оновлення в _append_bodies; пошкоджені рядки досі блокують допис.
- POST /api/history/per-bar-all (+status/cancel): фоновий прогін по монетах ≥300 свічок інтервалу, skip_if_complete у per-bar оцінці, живий прогрес, чесні failed[] та error.


## 0.2.34 — AI4 «Відстань» (очікуваний рух у %)

- Новий модуль ridge-регресії; per-bar арена: AI1–AI3 (шанс угору) + AI4 (підписаний % ходу) на тих самих барах.
- Журнал: записи AI4 без імовірності, із predicted/actual_return_pct; статистика арени з MAE % ходу.


## 0.2.33 — авто-виключення серій без Parquet (SKIPPED)

- Датасет ALL: відсутній Parquet = SKIPPED («чорний список» на інтервал), не ERROR; датасет OK/DEGRADED, лічильник і перші імена виключених у маніфесті та діагностиці.
- Пошкоджені серії лишаються ERROR/INCOMPLETE і лікують переекспортом.


## 0.2.32 — помилкові серії датасету переекспортовуються автоматикою

- Автоматика: датасет інтервалу з помилками => примусовий експорт Parquet цього інтервалу.
- Самоперевірка: у попередженні про неповний датасет — інтервал і перша монета помилки.


## 0.2.31 — вибір папки програми = підпапка data

- Перенесення даних: обрана папка програми автоматично трактується як <програма>\\data; невдала копія прибирається цілком; чисті тексти помилок у UI.


## 0.2.30 — папку даних можна тримати біля програми

- Налаштування: поточний шлях папки даних + перенесення в папку програми (F:) або іншу папку; оболонка копіює з перевіркою файлів і перезапускає backend, стара папка — резервна копія.


## 0.2.29 — без тайм-аутів ринку під час автоматики

- Статуси сховищ більше не блокують event loop: кеш SHA-256 історії, лічильники з маніфесту, важкі перевірки — у потоках; довгий тайм-аут оболонки для статусних маршрутів.
- Прогрес добору показує поточний інтервал.


## 0.2.28 — бейдж «ЗАГРУЗКА»

- Текст бейджа активної фонової задачі перейменовано з «ПРАЦЮЄ» на «ЗАГРУЗКА» за запитом користувача.


## 0.2.27 — ліміт історії 8 ГБ

- DEFAULT_DISK_LIMIT_BYTES: 512 МБ → 8 ГБ (усі інтервали універсу — це одразу ~0,5 ГБ); текст warn у самоперевірці пояснює, що це внутрішній ліміт програми, не диск.
- Перемикач графіка: прибрано 4h/1d, лишилося 1m, 3m, 5m, 15m, 1h.


## 0.2.26 — підпис 3m на графіку

- Кнопці 3m бракувало підпису в intervalLabels — через це її «не було» видно. Додано «3хв».


## 0.2.25 — усі інтервали в автоматиці + 3m

- Автоматика готує історію/Parquet/датасет для 1m, 3m, 5m, 15m, 1h по черзі (свіже пропускається); перемикання графіка більше не жовтіє через порожній інтервал.
- Перемикач графіка: додано 3m.


## 0.2.24 — видимий процес у «Стан системи»

- Тонка анімована лінія нагорі панелі системи + бейдж «ПРАЦЮЄ», поки йде будь-яка фонова задача (запит користувача: «писало готово, хоч щось грузило»).


## 0.2.23 — усі моделі по всіх монетах

- Кнопка «Прогнози по всіх монетах» («Навчання ШІ»): масовий прогін AI1+AI2+AI3 по монетах із ≥300 свічок, прогрес/зупинка/чесні пропуски, дедуплікація вбудована, арена оновлюється сама.


## 0.2.22 — косметика балансу ізоляції

- Баланс середовищ: 2 знаки після коми замість довгого хвоста журналу.
- Windows: продаж за книгою FILLED, SL/TP після закриття DROPPED; валовий +0.15 проти чистого −0.05 пояснено (комісії вхідна+продаж = 0.20).


## 0.2.21 — Parquet автооновлюється у фоні; Windows підтвердив EXEC-002

- Фоновий цикл (щохвилини): застарілі серії Parquet переекспортуються автоматично при відставанні ≥1000 рядків, під ресурсним гейтом; червоний напис сам зникає. Ручні кнопки лишаються.
- «Стани ордерів»: сума виконання — 2 знаки; підказка в полі продажу про кількість монети vs USDT.
- Windows 2026-12-26: купівля BNBUSDT 100 за книгою FILLED + продаж спрацював (відхилення було через введені «50 BNB» замість кількості — коректна поведінка).


## 0.2.20 — EXEC-002 виконано; NOT_STARTED більше немає

- Планування виконання за видимою книгою (`plan_book_walk`): рівні від найкращої ціни, середня ціна деградує = ринковий вплив у bps від топ-ціни.
- Часткові наповнення: купівля платить лише за заповнене (+тейкер), залишок `PARTIALLY_FILLED → CANCELLED` («залишок скасовано безпечно»); продаж реалізує лише заповнене, позиція зберігається.
- Немає книги → чесний `top-price-fallback` за топ-ціною, impact 0.
- UI «Стани ордерів»: виконано кількість/суму, impact bps, режим виконання. Матриця: TESTED 43, NOT_STARTED 0.


## Реалізовано

- Українська темна панель і покрокове пояснення для початківця.
- Read-only Binance Spot API для п'яти пар; сувора перевірка чисел, символу, bid/ask та OHLC, без malformed-to-zero підміни.
- Нестверджений event time для 24hr ticker/bookTicker: `event_time_ms: null`, окремий `local_receive_time`, UI чесно показує невизначеність.
- Batch snapshot із агрегованим `CONNECTED` / `DEGRADED` / `DISCONNECTED`; цикл успішний лише коли всі п'ять котирувань пройшли schema/data-quality перевірки.
- Окремі `poll_interval_seconds` та `stale_after_seconds`; свічки використовують Binance server clock.
- Per-symbol stale/відсутній стан, без статичних декоративних графіків; захист від переплутування пізніх candle-відповідей.
- Electron security: token залишається в Main; preload надає лише `request()`, точний origin allowlist, заблоковані нові вікна.
- Один backend-власник: Electron Main; Vite loopback-only у локальному dev без token-injecting proxy. Public preview роздає лише UI.
- Dev orchestration запускає Electron CLI через Node argv без Windows `.cmd` shell shim; шляхи проєкту з пробілами не розбиваються на частини. Vite автоматично обирає наступний вільний loopback порт, а Electron і CSP отримують саме фактичний `127.0.0.1` origin.
- Authenticated readiness, backend log та bounded supervised restart із backoff 1, 2, 4, 8, 16 секунд (максимум п'ять повторних спроб).
- Етап 03: SQLite double-entry journal на Decimal (атомарні per-asset проводки, idempotency, audit/rebuild). З 0.1.17 журнал підключено як paper-гаманець (Stage 05: API/UI, ручні Market купівля/продаж, історія операцій, відновлення зі снепшотів з 0.1.40).
- Регресійні backend/frontend/security тести й оновлені документи/матриця.
- Golden Financial Cases 01–09 із розділу 18 Master Specification V3.0 як незалежні тести (`backend/tests/test_golden_fee_cases.py`): усі проходять; тарифи в них — умовні параметри специфікації, не тарифи Binance.
- Збереження робочого простору фронтенду (монета, інтервал, меню, сторінка) із валідацією при відновленні.

## Перевірено в sandbox (не Windows, не live Binance)

- Python: 320 tests, Vitest 49, Node 35 (останній прогін 0.1.47 — `docs/testing/TEST_REPORT.md`).
- `npm run typecheck`, `npm run build`, syntax checks; живий backend у sandbox: health 200, без токена 401, ціни без доступу до Binance — чесний DISCONNECTED/UNAVAILABLE.
- Binance live, Electron binary/runtime, Windows GUI та installer не перевірені.

## 0.2.19 — EXEC-001: формальні стани ордерів

- Нове ядро `execution.py`: `OrderState` (RECEIVED/RISK_CHECKED/PARTIALLY_FILLED/FILLED/REJECTED/CANCELLED) + карта `ALLOWED_TRANSITIONS` (термінальні FILLED/REJECTED/CANCELLED без виходів; PARTIALLY_FILLED лише після RISK_CHECKED), `Order` із записом історії переходів (мітка часу + причина, reject_reason) та `InvalidTransitionError` на заборонених стрибках; окрема машина `ProtectiveState` (PLACED → TRIGGERED/CANCELLED/DROPPED).
- `main.py`: реєстр ордерів (кеш на ключ ідемпотентності, replay не плодить фантомних переходів); `_execute_buy`/`_execute_sell` обгорнуто в реєстрацію ордера — RISK_CHECKED після ризик-гейту, FILLED після виконання, REJECTED із причиною при будь-якій відмові гейтів/цін (буккіпінг ніколи не ламає угоду). Захисні вузли: upsert → PLACED (нова інкарнація), cancel → CANCELLED, drop-on-close/POSITION_GONE → DROPPED, тригер evaluate — формальний SELL-ордер RECEIVED→FILLED/REJECTED + TRIGGERED. Ендпоінт `GET /api/wallet/orders` (+Electron allowlist).
- UI: секція «Стани ордерів» у гаманці (ордери з історіями переходів і причинами відмов + стани захисних).
- EXEC-001 → TESTED. Тести: Python 529, Vitest 122, Node 35, build OK (sandbox).

## 0.2.18 — WALLET-002: ізоляція середовищ гаманця

- Нове ядро `environments.py`: `ENVIRONMENT_SPECS` (spot/futures/experiment — драйвери SpotPaperWallet на окремих файлах `paper-ledger.sqlite3`/`futures-ledger.sqlite3`/`experiment-ledger.sqlite3`; bnb — сирий Ledger, актив BNB, журнал `bnb-ledger.sqlite3`), `environment_paths` + `assert_isolated` (унікальність розв'язаних шляхів), строгі `validate_environment_name`/`validate_amount`, `BnbReserve` (одне відкриття, аудит балансу; комісії Spot лишаються USDT — конверсії немає).
- `main.py`: ліниві кеші env-гаманців/BNB-резерву; `GET /api/wallet/environments` (рядок на середовище: баланс/ініціалізовано/позицій/помилка без падіння списку; прапор `isolated`); `POST /api/wallet/environments/{env}/initialize` (строге тіло `{amount}`; spot → 409 із вказівкою на наявний шлях; подвійна ініціалізація → 409). Electron: GET-шлях, POST-regex (futures|experiment|bnb), тіло `{amount}` через wallet-валідатор.
- Selfcheck: рядок «Ізоляція середовищ» (error, якби журналі колись злилися). UI: секція «Ізоляція середовищ» у гаманці з полями сум і кнопками ініціалізації неторгових контурів; фікс дружньої помилки короткого тікера в пошуку реєстру інструментів.
- WALLET-002 → TESTED. Тести: Python 519, Vitest 122, Node 35, build OK (sandbox).

## 0.2.17 — INSTRUMENT-001: point-in-time реєстр інструментів

- Нове ядро `instruments.py`: `parse_exchange_info()` (статус/quoteAsset/PRICE_FILTER/LOT_SIZE/MIN_NOTIONAL → tick/step/min_qty/min_notional, невідоме = None), `diff_snapshots()` (listed/removed/halted/resumed/filter_changes із counts; delisting = «був у попередньому снапшоті, зник у новому» — єдина чесна інференція), `InstrumentRegistryStore` (append-only `instruments.jsonl`, `latest_as_of`/`first_seen`/`history`/`latest_snapshot`/`status`, пошкоджені рядки рахуються й пропускаються).
- `market.py`: публічний `get_exchange_info()` клієнта (SPOT payload) + tolerant `MarketService.exchange_info()`; whitelist security-тесту розширено явно. `main.py`: `POST /api/system/instruments/sync` (порожній пейлоад → чесний 503, снапшот не пишеться), `GET .../status`, `GET .../{symbol}` (404 якщо ще не бачили, 422 на не-USDT). Electron: GET-шляхи + symbol-regex, POST sync із валідатором порожнього тіла.
- Selfcheck: рядок «Реєстр інструментів» (warn порожній/пошкоджені рядки, ok із лічильниками). UI: блок реєстру в «Стан системи» — статус, кнопка синхронізації з підсумком різниці, пошук монети point-in-time полями.
- INSTRUMENT-001 → TESTED. Тести: Python 512, Vitest 122, Node 35, build OK (sandbox).

## 0.2.16 — RES-001: ресурсні профілі з пріоритетами завдань

- Нове ядро `resources.py`: `PROFILES` (eco 1 воркер/резерв 25%, balanced 2/12%, full 4/5%), `detect_profile(cores, ram_gb)`, відсотковий RAM-guard (`ram_guard_allows`/`ram_reserve_gb`), `BackgroundGate` (threading BoundedSemaphore + лічильник активних), `ResourceStore` (`resources.json`; зіпсуті дані fail-closed в eco). GPU чесно `monitor-only`.
- `main.py`: `_run_heavy()` (слот гейта → RAM-check 409 `[RESOURCE_GUARD]` → задача) обгорнув усі важкі CPU-шляхи: parquet export/export_many, dataset build, 10 compute-сайтів baselines-хендлера (triple-barrier/backtest/per-bar/live/horizons/evaluate); backfill — async-обгортка навколо циклу (acquire через to_thread + guard + finally release). Інтерактивні ендпоінти гейта не беруть. `GET /api/system/resources` + `POST /api/system/resources/settings` (строге тіло рівно `{profile}`, 422 інакше) + Electron allowlist/body-validator.
- Selfcheck: рядок «Ресурсний профіль» (warn коли guard зараз блокував би задачі). UI: блок профілю в «Стан системи» — поточний режим із цифрами, три кнопки вибору, нота про пріоритети та [RESOURCE_GUARD], червона підказка коли guard активний.
- RES-001 → TESTED. Тести: Python 503, Vitest 122, Node 35, build OK (sandbox).

## 0.2.15 — REC-001: гейт звірки після відновлення

- Нове ядро `recovery.py::reconcile()` (чисте рішення: wallet_error/сироти → BLOCKED; пошкоджені рядки журналів і недоступне сховище захисних ордерів → warnings). `main.py`: `_run_reconciliation()` збирає факти (снапшот гаманця, символи позицій, `ProtectiveStore.list_orders()`, лічильники invalid_lines), вердикт кешується з прив'язкою-ідентичністю до об'єктів сховищ; звірка при старті (lifespan), `_enforce_recovery_gate()` у `_execute_buy` під `_buy_lock` ПЕРЕД ризик-гейтом (409 `[RECONCILIATION_REQUIRED]`); продажі ніколи не гейтяться. Ендпоінти `GET /api/recovery/status`, `POST /api/recovery/reconcile` (+ Electron allowlist і body-check: лише `{}`).
- Selfcheck: рядок «Звірка після відновлення» (error при BLOCKED, warn при попередженнях, ok інакше). UI: секція «Звірка після відновлення» у гаманці (✓ узгоджено / ⛔ заблоковано з причинами / ⚠ попередження, кнопка «Звірити зараз»).
- REC-001 → TESTED. Тести: Python 493, Vitest 122, Node 35, build OK (sandbox).

## 0.2.14 — LATENCY-001: локальні виміри тривалості запитів без хибного RTT

- `BinancePublicClient._get`: `time.monotonic` навколо HTTP-виклику (finally — міряє і невдалі), мітки за шляхом (ticker/klines/universe/ticker24h/server_time), `fetch_timings()` = {last_ms, avg_ms, samples}; тест-білий список публічних методів розширено явно (+fetch_timings, security-тест).
- `MarketService.fetch_timings()` (tolerant до фейкових клієнтів) у `status()` (+`fetch_timings_note` «НЕ RTT») і в prices-снапшоті; фронт: тип PriceSnapshot.fetch_timings, стан із снапшота, рядок у панелі «Стан системи» з роз'ясненням складу виміру.
- LATENCY-001 → TESTED. Тести: Python 486, Vitest 122, Node 35, build OK (sandbox).

## 0.2.13 — COINSTATS-001: формули метрик монет, явні знаменники, чесні невідомі

- `per_symbol_stats` журналу прогнозів: додано per-coin `log_loss` (той самий кліп 1e-15, що в totals/per-model).
- `coin_stats`: per-coin `log_loss` (passthrough), `parquet_coverage_pct` = parquet_rows/candles, `resolved_rate_pct` = resolved/predictions; без даних → None (UI «—»); totals: scored-weighted `log_loss` + загальне покриття Parquet.
- UI «Статистика монет»: колонка LOG-LOSS ↓ (+підказка з монетковим орієнтиром 0.6931), підказки з відсотками та обома числами знаменника (Parquet; точність: «оцінено N з M вирішених (вирішено P% від усіх)»), підпис формул під таблицею.
- COINSTATS-001 → TESTED. Тести: Python 484, Vitest 122, Node 35, build OK (sandbox).

## 0.2.12 — STAT-002: реєстр експериментів із негативними результатами

- `PredictionJournalStore.experiment_registry()`: агрегує ВЕСЬ журнал прогонів (не лише останні 50) за ключем (вид прогону × монета × стратегія × варіант); per-kind чесні критерії негативності (ML-004 verdict / <50% / ≤ majority / return<0); best/worst метрики, лічильники прогонів і негативних, first/last seq. Ендпоінт `GET /api/predictions/experiments` + Electron allowlist.
- UI: блок «Реєстр експериментів» унизу сторінки «Прогнози» (підсумок + таблиця; метки точності/дохідності; ✗N негативних).
- STAT-002 → TESTED. Тести: Python 482, Vitest 122, Node 35, build OK (sandbox).

## 0.2.11 — STAT-003 + CAL-001 завершено (нова схема версій без «сотні»)

- **STAT-003 → TESTED:** multiple-testing облік — сімейство = монети зі scored-прогнозами; `stats_math.bonferroni_z`/`adjusted_ci95_pct` (stdlib `NormalDist`); `coin_stats` додає per-coin `accuracy_ci95_adjusted` + прапорці `significant`/`significant_adjusted` та totals `coins_scored`/`expected_false_positives`/`significant_coins`/`significant_adjusted_coins`; `prediction_log.recent_predictions` totals — `accuracy_ci95_adjusted` + `symbols_scored`. UI: сегмент поправки у підсумках сторінок «Статистика монет» і «Прогнози», скоригований ДІ в підказці комірки монети. Контрольні: z(529)≈3.896; LAZIO 213/258 проходить поправку, ZIL 243/458 — ні.
- **CAL-001 → TESTED:** новий `backend/app/calibration.py` — Platt scaling (детерм. GD з тотожності, L2 до a=1), `calibration_correction` split-half (fit перша половина → оцінка другої: log-loss/Brier/ECE raw→calibrated; `suggested_*` за всіма парами окремо); приймає actual ±1 і 0/1, вироджені входи → None. Підключено: walk-forward pooled (logistic+forest), per-bar звіт (AI1), flat-поля в journal summaries + per-bar запис, `recent_predictions` (журнальний), UI-рядок на «Прогнози» та сегмент у ноті Walk-forward. Записи арени лишаються сирими.
- Версія: 0.1.111 → **0.2.11** за новою схемою користувача (без «сотні»: після 0.2.99 → 0.3.0).
- Тести: Python 479, Vitest 121, Node 35, build OK (sandbox).

## 0.1.111 — BACKTEST-003: необов'язкові стоп/тейк бар'єри в бектесті (консервативна неоднозначність)

- `_simulate` приймає опційні `stop_loss_pct`/`take_profit_pct` (% від ціни входу, валідація `(0, 50]`, нечисло → чесна помилка): усередині кожної відкритої позиції перевіряються high/low **тієї самої** свічки (жодної майбутньої інформації); дотик лише однієї межі — вихід за нею (геп крізь межу виконується гірше, за відкриттям); дотик **обох** меж в одній свічці — неоднозначно (з OHLC порядок невідомий), тож консервативно стоп першим + лічильник `ambiguous_exits`; усі виходи за бар'єрами — `barrier_exits`. Без бар'єрів результат байт-у-байт як раніше (регресія доводить).
- API: необов'язкові поля `backtest_stop_loss_pct`/`backtest_take_profit_pct` для бектесту правила й моделі; звіт і запис журналу прогонів зберігають самі бар'єри та лічильники; Electron-allowlist пропускає лише комбінації з числами `(0, 50]`.
- UI: поля «Stop-loss бектесту, %» і «Take-profit бектесту, %» на сторінці «Навчання ШІ» (порожньо = без бар'єра); нота бектесту додає сегмент «Бар'єри: стоп …, тейк …; виходів за бар'єрами N (із них неоднозначних M — стоп першим)».
- BACKTEST-003 → TESTED. Тести: Python 466, Vitest 120, Node 35, build OK (sandbox; фінальні числа — після повного прогону).

## 0.1.110 — AI-арена (AI1/AI2/AI3) на записаних прогнозах

- AI3 `knn.py`: k=15 найближчих сусідів у стандартизованому просторі (train-only mean/std), імовірність = частка UP; constant-контракт як у logistic/forest; страйд-cap 4000. Погорові записи (`evaluate_columns_per_bar`) тепер генерують AI1+AI2+AI3 на одних test-барах зі своїми strategy/model_version; підсумок звіту лишається за AI1 (`scored` = logistic). Дедуплікація погорового шляху в main.py — за `(bar_index, horizon, strategy)` через `prediction_keys`.
- `GET /api/predictions/arena` (`per_model_stats`): агресія за стратегією по всьому журналу (accuracy/CI/Brier/log-loss/coins), сортування за точністю; блок арени на сторінці «Прогнози» з лідером ★ і вердиктом проти 50%.

## 0.1.109 — CAL-001: калібрування ймовірностей записаних прогнозів

- `recent_predictions()` рахує reliability-біни (10 десяткових діапазонів `predicted_probability_up`: count / predicted_pct / actual_pct лише за scored UP/DOWN) і log-loss із кліпом 1e-15 по всьому журналу; сторінка «Прогнози» показує таблицю калібрування (непорожні біни) і log-loss у підсумку. Walk-forward calibration (ECE) уже була в нотах з 0.1.4x — тепер є й пряме вимірювання на записаних live/reтро-прогнозах.

## 0.1.108 — STAT-003: довірчий інтервал точності (Wilson 95%)

- `backend/app/stats_math.py::wilson_ci95_pct(correct, scored)` — інтервал у відсотках (1 десяткова), None без оцінених прогнозів. Підключено в `prediction_log.per_symbol_stats` / `recent_predictions` totals і в `coin_stats` (по монетах + загальний підсумок); інтерфейс показує «95% ДІ x–y%» у підсумках «Прогнозів» і «Статистики монет» та в підказці комірки точності монети.

## 0.1.107 — BACKTEST-002: відтворювані бектести

- Журнал прогонів бектестів зберігає `data_sha256`/`source_sha256` (маніфест Parquet); ноти бектестів показують короткий відбиток даних (# + 8 символів); підсумок «Останній бектест» у статистиці монет містить відбиток у підказці. Event-clock не змінився (сигнал на закритті → угода за відкриттям наступної; свічки лише закриті). Детермінізм зафіксовано rerun-тестами (правило + forest).

## 0.1.106 — Сторінка «Прогнози» (PRED-002 список)

- Меню «Дослідження» → «Прогнози»: найновіші записи журналу по свічках із резолюціями (напрям, імовірність, факт, влучив/промах/очікує/FLAT), підсумкова точність і Brier, фільтри за результатом і монетою, дозагрузка до 500. Джерело: `GET /api/predictions/list?limit=` + `PredictionLogStore.recent_predictions()` (той самий облік, що в per-symbol статистиці; FLAT не оцінюється).

## 0.1.105 — Горизонт бектесту моделі та останній бектест у статистиці монет

- «Горизонт моделі» (1/5/15/30) на сторінці «Навчання ШІ» перед «Бектест моделі»; горизонт іде в тіло запиту, нота і журнал прогонів (`horizon_bars`) його показують/зберігають.
- Колонка «Останній бектест» у «Статистиці монет»: `PredictionJournalStore.latest_backtests_by_symbol()` віддає найновіший зібраний підсумок `backtest_run` по кожній монеті; ендпоінт статистики приєднує як `last_backtest` (null без бектестів).

## 0.1.104 — BACKTEST-001: вибір стратегії правила й моделі бектесту

- На сторінці «Навчання ШІ»: «Стратегія бектесту» (momentum / mean_reversion / нова rsi_rule) і «Модель бектесту» (logistic / forest) перед відповідними кнопками бектесту; вибір іде в тіло запиту (`backtest_strategy` / `backtest_model_kind`, білі списки в Electron і чесна 422 у backend для невідомих значень).
- Симулятор рахує `exposure_pct` (частка барів у ринку) для правил і моделей; журнал прогонів зберігає експозицію та вид моделі. Causal-виконання не змінилося.

## 0.1.103 — RISK-004 кореляційний гейт

- Вхід блокується (`CORRELATION_GATE`), коли кандидат корелює з відкритими позиціями понад поріг (дефолт |r| ≥ 0.80 за історією 1m: останні до 200 спільних доходностей, мінімум 50) і таких уже ≥ ліміту (дефолт 1); без достатньої історії — fail-closed `CORRELATION_UNVERIFIED`. Обидва поля в налаштуваннях ризиків (0 = вимкнено), продажі не блокуються. RISK-004 → TESTED (разом із ліквідністю 0.1.97).

## 0.1.102 — Активна сторінка «Навчання ШІ»

- Меню «Навчання ШІ» веде на робочу сторінку навчання: бейзлайн, walk-forward, горизонти, мітки/модель міток, прогнози по свічках, live/live-з-історії та обидва бектести для монети графіка. Датасетні кнопки — за гейтом готового датасету; «Live з історії» доступний від самої історії. Ті самі stdlib-моделі й журнали, без нових ML-бібліотек.

## 0.1.101 — Єдина APP_VERSION усюди (футер був 0.1.47)

- Футер, сайдбар і діагностика беруть константу `APP_VERSION`; статистику монет підтверджено на Windows (529 монет, ZIL 51.28% / Brier 0.2531).

## 0.1.100 — Захисні рівні очищаються при зміні монети позиції

- Фікс за скріншотом 0.1.99: BTC-масштабні рівні під підписом LAZIOUSDT більше не лишаються після автосинхронізації монети позиції.

## 0.1.99 — Кнопки −/+ стопу й тейку працюють або чесно кажуть, чому ні

- Степпери купівлі та захисного SL/TP: база Bid/Ask → остання ціна → підказка замість мовчання; неповна монета автодоповнюється при виході з поля.

## 0.1.98 — Фікс за скріншотами: неповний символ монети, пресети SL/TP, причина відмови за ціною

- Гаманець: неповний символ (ZIP) автодоповнюється до відомої USDT-пари або чесно відхиляється локально; SL/TP-пресети очищаються при зміні монети; backend називає статус/вік кешу у відмові за свіжістю ціни.

## 0.1.97 — RISK-004 ядро: мінімальна ліквідність пари

- Гейт ліквідності (`min_quote_volume_24h`, дефолт 1 млн USDT): тонкі пари блокуються для нових входів (`LIQUIDITY_GATE`), непідтверджений обсяг — `LIQUIDITY_UNVERIFIED`, 0 вимикає гейт; поле в налаштуваннях ризиків гаманця. Кореляція лишилася попереду в RISK-004.

## 0.1.96 — ML-004 вердикт + AI-001 пояснення

- Logistic/forest отримують advantage_verdict (accuracy > majority І Brier < 0.25) у split/WF-звітах, журналі та нотах; live-звіт пояснює найновіший сигнал топ-3 внесками ознак у logit.

## 0.1.95 — LABEL-001: forest-порівняння + свіжість сигналу циклу

- Модель міток рахує forest на тих самих рядках (accuracy/Brier у звіті, журналі та ноті). Paper-цикл відхиляє застарілі прогнози за біржовим часом (`skipped_stale`).

## 0.1.94 — Автономний paper-цикл (PAPER-001 ядро)

- Opt-in фоновий цикл (вимкнено за замовчуванням): watched-серії PRED-002 → купівля/повний продаж паперового гаманця за порогами p(UP) тим самим шляхом виконання, що й ручні угоди; BLOCKED-рішення ризик-гейту дедупляться по свічці.

## 0.1.93 — Статистика монет (STAT-001 ядро)

- `/api/statistics/coins` агрегує історію, Parquet, PRED-002 і PRED-001 по монетах; сторінка показує точність/Brier лише за вирішеними UP/DOWN-прогнозами (FLAT окремо).

## 0.1.92 — Сканер Stage 09 (ядро)

- `/api/market/scanner` (1h/7d/30d) міряє зміну ціни за закритими свічками по всьому універсу Binance; кнопки періодів в огляді монет працюють, сторінка «Сканер монет» показує топ рухів. SCAN-001 → IN_PROGRESS.

## 0.1.91 — Бектест моделі (logistic walk-forward)

- Спільне simulate-ядро для правила й моделі; модель перетреновується кожні 100 рядків на зростаючому вікні з ембарго-горизонтом, торгує out-of-sample з комісією 0.1%/бік проти buy&hold того самого періоду.

## 0.1.90 — Обидва диски в панелі

- Статус системи віддає вільне місце тома даних і тома програми окремо (із літерами); панель і діагностика показують обидва. Фоновий live на Windows підтверджено: 468 → 488 прогнози без натискань.

## 0.1.89 — BACKTEST-001 core + підписи диска даних

- Симуляція momentum-правила на історії: сигнал на закритті, угода за наступним відкриттям, комісія 0.1%/бік, порівняння з buy&hold; запис у журналі прогонів. Панель/самоперевірка називають том даних і його літеру («Диск вільно (дані C:)»).

## 0.1.88 — Фоновий live-цикл PRED-002

- Раз на хвилину backend сам закриває pending-прогнози й пише нові для серій, увімкнених кнопкою Live; журнал прогонів — лише ручні запуски. Потрібен один ручний Live на серію, далі — автоматично.

## 0.1.87 — Поріг застарілого Parquet за рядками відставання (≥1000)

- Статус рахує rows_behind по серіях; самоперевірка/підказка/панель тривожать лише при ≥1000 рядків від експорту. Хвіст графіка в кілька свічок — зелена примітка, не warn.

## 0.1.86 — Live-прогнози з історії без Parquet

- Live бере колонки напряму з JSONL-історії (графік дописує постійно): нові прогнози й закриття pending без ручного експорту; відбиток — SHA-256 файлу історії, поле source у журналі прогонів.

## 0.1.85 — Модель міток: logistic передбачає TP-first проти SL-first

- Оцінювач на причинних ознаках, спліт з ембарго-вертикаллю (30), TIMEOUT/AMBIGUOUS поза навчанням; кнопка «Модель»/«Модель міток» + запис у журнал прогонів. У підказці кроку 4 — пояснення кожної кнопки простими словами.

## 0.1.84 — PRED-002 live-шар: pending-прогнози і resolution-записи

- Модель прогнозує останні закриті свічки з ще невідомим результатом; після доростання даних наступний запуск закриває їх resolution-записами (UP/DOWN/FLAT). Статус логу показує pending, повторні запуски ідемпотентні.

## 0.1.83 — PRED-002 core: погорові прогнози з результатом

-Append-only журнал по свічках (predictions.jsonl): кожен прогноз logistic на тестовій свічці з імовірністю, напрямом і фактичним результатом; підсумок прогону — також у журналі PRED-001. Панель і діагностика показують кількість записів. Диск панелі міряється на томі даних (як самоперевірка).

## 0.1.82 — Поріг застарілих Parquet-файлів усюди >2

- Підказка кроку 2 й панель системи більше не тривожаться через 1–2 застарілі файли (хвіст графіка після експорту) — той самий поріг, що в самоперевірці.

## 0.1.48 — Швидкі стоп/тейк, нескінченна прокрутка, фільтр період

- Гаманець: пресети стопу від Bid (−0,5/−1/−2/−5%) і тейку від Ask (+1/+2/+5/+10%) одним кліком заповнюють поля готовою абсолютною ціною за живим Bid/Ask; біля полів кнопки −/+ з кроком 0,5%.
- Огляд монет: кнопка «Показати ще 20» замінена IntersectionObserver-автопідвантаженням при прокрутці коліщатком донизу.
- Фільтри: напрям (▲ Зростання / ▼ Падіння / За обсягом) окремо, період (24г · 7д · 30д · 1г) окремо; активний лише 24г — решта періодів із сканером (етап 09).

## 0.1.49 — Позиції угорі, клік по монеті → графік, fmtPrice у позиціях

- App опитує walletStatus+protectiveStatus кожні 15 с і показує компактний блок відкритих позицій угорі головної панелі/історії/заглушок; у гаманці детальний список переміщено перед картками балансу (єдине місце з кнопками продажу/SL-TP).
- `openCoin(symbol)`: setActiveSymbol + сторінка «Панель керування» + scrollIntoView до `#coin-chart`; підключено до карток, рядків огляду, позицій гаманця та історії (пропс onOpenCoin).
- WalletPanel: середня/поточна ціни, стоп/тейк і ноти угод — через fmtPrice; PEPE 0.00 → 0.00000389 USDT.

## 0.1.50 — fmtPrice у історії операцій

- TradeHistoryPanel: прибрано локальний shortPrice (5 знаків для <1), колонка «Ціна» — fmtPrice. Скріншот користувача 0.1.49 підтвердив блок позицій в історії та адаптивні ціни ZIL у ньому.

## 0.1.51 — tzdata-корінь датасету (Windows) усунуто

- pylist_columns(table) у parquet_store.py: timestamp-колонки через cast(int64) → aware UTC datetime без tz-бази; dataset.py і baselines.py переведено. risk.py мав власний DST-fallback (AUD-16) — він не був причиною.
- tzdata==2026.6 у requirements.txt + requirements-lock.txt + requirements-dev-lock.txt (хеші PyPI wheel+sdist, перевірено pip install --require-hashes у sandbox).

## 0.1.52 — Зелена поточна ціна; інтервальні підказки датасету

- .position-current-price (зелений жирний) у positions-bar (App) і детальних позиціях WalletPanel.
- parquet_store.load(): відсутній інтервал → перелік наявних інтервалів символу з маніфесту; dataset.build(): усі серії missing → «наявні експорти: …» + точні кроки (історія → експорт → датасет) або зміна інтервалу на графіку.

## 0.1.53 — Wheel/scroll fallback автопідвантаження огляду; компактний банер

- App overview pagination: IntersectionObserver + window wheel/scroll (capture, passive) із rect-перевіркою «низ таблиці ≤ viewport+240px»; loadMore клампиться до tableCoins.length; sentinel отримав висоту 1px і клас .table-sentinel.
- CSS: .safety-banner compact override (padding 8px 14px, min-height 0, margin-bottom 12px).

## 0.1.54 — Data-prep guide у System panel

- .data-guide у history-block: готовність кроків із history/parquet/dataset станів для historyInterval; guideNext називає наступну кнопку (історія → експорт → re-export якщо stale → датасет → бейзлайн). Vitest із замоканними станами перевіряє крок «Експорт у Parquet (1m)».

## 0.1.55 — Guide actions are real buttons; stale parquet non-blocking

- .data-guide-btn на кожному кроці + .data-guide-now (велика зелена кнопка guideNextAction); stale прибрано з пріоритету next-action (після Parquet одразу датасет); бейзлайн-кнопки підказки disabled до готовності датасету.
- Vitest: клік Now запускає експорт; stale-сценарій → Now=датасет, бейзлайн disabled; старі тести кнопок уточнено (шукають головні кнопки панелі, не підказки).

## 0.1.56 — Automatic data pipeline (one button)

- runAutoPipeline у App.tsx: кроки за поодинокими snapshot-станами підказки (guideCandles/guideParquetEntries/guideDatasetReady), ноти прогресу в historyNote «крок N/4»; помилка кроку → «Автоматика зупинилася: …» із ручною підказкою. Кнопка .data-guide-auto, disabled при busy.
- Vitest: повний ланцюжок замокан (backfill×5 → export → build → baselines×2, фінальна нота з momentum/logistic); фейл кроку 1 → зупинка без експорту.

## 0.1.57 — Calibration for ML-001 logistic

- _calibration(prob_pairs, 10 bins): count/mean_prob/empirical_rate + ECE; _fold_pairs повертає prob_pairs; _with_probability_metrics (split + pooled WF) і пофолдний ECE. Нота walk-forward: «Brier …, ECE …».
- Тести: ідеальне/найгірше калібрування, split+WF інтеграція (сума counts == scored, ECE у [0,1]).

## 0.1.58 — Random forest (ML-001 second family)

- backend/app/forest.py: CART дерева (Gini, крокові кандидати ≤24 на ознаку за квантилями меж), bootstrap, 3 ознаки/спліт, сід 12345; контракт як у logreg (_usable abstain, constant-деградація).
- baselines: STRATEGIES +forest; _fold_pairs повертає prob_data для logistic+forest; pooled/пофолдні Brier+ECE узагальнено. Sandbox timing WF/10k ≈ 18 с.

## 0.1.59 — Topbar safety pill, brand clock, positions close button

- App: safety-banner видалено; .topbar-safety пігулка (повний текст у title); KyivClock → .brand-clock під brand-copy; Clock3 прибрано з імпорту.
- Positions bar: .positions-close-btn першим у рядку → closePosition (confirm → walletSell усієї кількості → positionsNote → reload 15s-циклом одразу через loadWalletPositions).
- Windows evidence: автоматика завершила ланцюжок на реальних даних (датасет INCOMPLETE 10 051 рядків); SL спрацював −6.70% і TP +0.88% на ZIL (історія операцій).

## 0.1.60 — System section in sidebar; narrow-window percents; pagination backstop

- systemPanel винесено з bottom-grid у const перед return; гілка сторінки «Стан системи»; меню: секція СИСТЕМА + Cpu; .nav-alert-dot за systemAttention (selfcheck warn/error, connection degraded/disconnected, last_error історії/Parquet, universe.error), ховається на активній сторінці.
- CSS: .bottom-grid 1fr; @media ≤1100 .system-widget flex-компакт (бара 34px), ≤760 ховає лише .sys-label.
- Overview effect: deps +activePage, resize-слухач, setInterval 2000ms proximity-check; підказка в more-row. Тести оновлено під сторінку системи (localStorage.clear у harness).

## 0.1.61 — Topbar wrap/no-overlap; bars yield to numbers; system page full width

- За скріншотами Windows 0.1.60: .topbar-safety перекривала HDD-відсоток і «BINANCE API» при пів-екрані; .data-guide стискалась під контент у flex-рядку історії (кнопки плавали праворуч).
- CSS append: .topbar/.top-left/.top-right flex-wrap + height auto/min-height; .sys-track 44px ≤1250, 30px ≤1100, display:none ≤980 (підписи+цифри лишаються), .sys-label повернуто ≤760, префікс крихти ховається ≤680.
- .system-panel .data-guide/.history-details/.history-block>small — flex-basis 100%.

## 0.1.62 — Auto-rebuild INCOMPLETE dataset; Settings/Logs sidebar-bottom; topbar cleanup

- guideDatasetEntry + guideDatasetReady=(OK|DEGRADED)&&error_count===0; крок 3 показує статус/помилки (!); guideNextAction для датасету → runAutoPipeline («Зробити все автоматично»); runAutoPipeline без змін скіп-логіки, але тепер INCOMPLETE тригерить re-export(stale)+rebuild.
- sidebar-bottom: Settings→сторінка Налаштування (keep-awake перенесено з systemPanel), ScrollText «Логи» (side-alert-dot при systemAttention) → модалка logs з diagnosticsText (state) + clipboard copy + loadSelfcheck при відкритті.
- topbar: прибрано icon-btn Допомога та .avatar; pill текст у .topbar-safety-text, ≤760px ховається (лишається ShieldCheck).

## 0.1.63 — Menu status word; refresh circle + alert; pill stays top row

- nav-status-chip замість nav-alert-dot на пункті «Стан системи»: dataReady=guideDatasetReady&&!systemAttention → «ГОТОВО» ok, інакше «НЕ ГОТОВО» warn+пульс.
- .page-heading видалено; .page-tools>.refresh-circle (loadPrices, той самий tooltip/disabled/spin) + .refresh-alert «!» при connection!=='connected'||priceError||universe.error.
- Пилка: .topbar-safety-text ховається ≤1100px (було ≤760) → щит лишається у першому ряду.

## 0.1.64 — Topbar corner circle; auto downloads universe history; attention pulses

- Скріншот Windows 0.1.63: автоматика завершилась, але датасет INCOMPLETE (522 ERROR) — історія є для 7 Parquet-файлів, датасет ALL чекає 529 серій (відсутній файл = ERROR серії).
- runAutoPipeline: якщо !guideDatasetReady → await collectHistory('ALL') (бекенд /history/backfill ALL, перший-виграє дедуп у сторі) + universeCollected форсить re-export перед rebuild. Подальші прогони: датасет готовий → усі кроки пропускаються.
- refresh-circle перенесено з .page-tools у .top-right шапки; .needs-attention на nav-item «Стан системи» при !dataReady; .pulse-attention (attentionPulse) на data-guide-auto/data-guide-now при !guideDatasetReady; keyframes navAttentionPulse.

## 0.1.65 — One-row topbar; paced ALL backfill (no 429 cliff); failures preserved in diagnostics

- Windows 0.1.64: докачка дала лише 50/529 файлів — main.py ALL-цикл без пейсингу, Binance 429 → усі наступні пари failed (note затиралась фінальним auto-текстом).
- Backend: asyncio.sleep(0.3) між парами в ALL (першу пару без паузи); семантика continues-past-429 збережена (тест незмінний, +1.2с на 5 символах).
- dataset.status() віддає first_errors з маніфесту; api.ts тип доповнено.
- Frontend: collectHistory повертає {added,failed} і пише historyFailed; auto фінальна нота попереджає про failedCount; diagnosticsText додає список failed + first_errors датасету.
- CSS: ≤1500px tracks 44 + pill-text none + padding 20; ≤1100 tracks none + crumb prefix none; .system-widget flex-wrap.

## 0.1.66 — Live progress for universe collection (per-pair loop + progress bar)

- collectHistory('ALL') переписано: targets = universe.symbols (дозавантаження api.universe() якщо стан порожній), цикл по парах із setHistoryProgress({done,total}); FEATURED — ті самі 5, прогрес теж показується. Повертає {added,failed} як раніше.
- UI: .auto-progress (label «Іде прогін, зачекайте…» + track/fill width%) у data-guide після кнопки автоматики; null у finally.
- Backend _backfill_symbol: asyncio.sleep(0.3) перед сторінками після першої (фронт по парах; ALL-loop пауза 0.1.65 лишається для сумісності API).

## 0.1.67 — Collection loop survives brief blips (per-pair retries + circuit breaker)

- collectHistory loop: спроба пари до 3 разів (backoff 1с/2с через setTimeout); успіх скидає consecutiveFailed; >=8 поспіль → aborted=true, break; нота «Збірку перервано… докачаються лише відсутні»; повертає {added,failed,aborted}.
- runAutoPipeline: aborted → throw із вказівкою перезібрати натисканням (успадковується наявна catch-нота «Автоматика зупинилася»). Resume працює через watermark бекенду: готові пари = лише хвіст, відсутні = повне вікно.

## 0.1.68 — Removed duplicated pulsing guide button

- Користувач помітив дві пульсуючі кнопки з однією дією (data-guide-auto + data-guide-now «Зараз головне», чий dataset-крок із 0.1.62 вів у runAutoPipeline). Видалено small-рядок «Зараз головне» та всю guideNextAction-конструкцію; data-guide-now більше не рендериться (тести асертять null).

## 0.1.69 — Electron IPC timeout per route (8s default, 15min long history ops)

- Діагностика Windows (0.1.67): історія 810 898 свічок/195 МБ повна, Parquet 518 файлів, але auto-нота «Error invoking remote method 'wallet:post': Час очікування локального backend вичерпано» — desktop/main.cjs BACKEND_API_REQUEST_TIMEOUT_MS=8000 на всіх маршрутах; export 518ф/dataset 529 серій довші → auto падав до rebuild, маніфест лишався INCOMPLETE, пульс не гаснув.
- main.cjs: LONG_RUNNING_API_ROUTES (backfill, parquet-export, dataset-build, baselines) → 15*60*1000 мс + 16 МБ; решта 8000/512KБ як було. security.test асерти оновлено (константа 8000 збережена для коротких).
- api.ts: friendlyIpcError() — таймаут → людський текст, зріз префікса remote-method; get/post IPC-гілки обгорнуто; юніт-тести в api.test.ts.

## 0.1.70 — Fixed long-route paths (real: /api/history/parquet, /api/history/dataset)

- 0.1.69 список містив `/api/history/parquet-export` і `/api/history/dataset-build`, але api.ts ходить у `/api/history/parquet` і `/api/history/dataset` — ці дві операції лишались на 8 с, діагностика Windows 0.1.69 показала той самий таймаут після повної докачки.
- LONG_RUNNING_API_ROUTES виправлено на реальні шляхи; security.test.mjs асертить їх точно.

## 0.1.71 — Heavy backend ops in to_thread (watchdog no longer kills server mid-export); logs red problems + errors-only copy

- Діагностика Windows 0.1.70: нота «read ECONNRESET», selfcheck [error] checksum Parquet. Причина: store.export_many/build + evaluate_parquet — синхронний CPU/IO у async-хендлерах; heartbeat 5с/1.5с×3 у main.cjs → terminateBackend під час операції.
- main.py: export_many/export, dataset build (ALL+single), evaluate_parquet — через asyncio.to_thread; event loop/heartbeat живі, довгі IPC-таймаути 0.1.70 працюють за призначенням.
- Logs modal: problemLines (selfcheck warn/error + historyFailed + first_errors) → .logs-problems червоним; errorsText + copyErrors («Копіювати тільки помилки»), повна діагностика збережена.

## 0.1.72 — Gap repair, stale threshold, readiness without warn trivia, fresh-pair skip

- Діагностика 0.1.71: датасет 529 серій/0 помилок DEGRADED (1 серія, 75 missing), Parquet stale=1. Графік дописує append_candles (main.py candles endpoint) → 1 вічний stale; стара докачка при count>=1500 стартувала лише з watermark → внутрішні прогалини неремонтовані.
- HistoryStore.first_gap_ms() з маніфесту; _backfill_symbol start=min(start, first_gap). Тест: 3 хвилі (1500 → +100 із діркою 100 → ремонт до gaps_total=0).
- selfcheck: stale>2 warn, 1-2 → ok із приміткою; тест порога на реальних сторах.
- Frontend: dataReady без warn-рівня (connection+dataset+last_errors+selfcheck error-level); side-alert-dot червона за problemLines на «Логи»; collectHistory ALL фільтрує свіжі+gapless пари за historyStatus (<=3 інтервали давнини), ранній вихід «уже свіжа».

## 0.1.73 — Conditional selfcheck auto-recheck; regime breakdown for baselines

- Користувач підтвердив 0.1.72 на Windows («робить») і попросив: коли світиться жовте/червоне, «Перевірити ще раз» сама натискається кожні 30 с. Раніше інтервал був безумовним; тепер: початкова перевірка 1 раз, далі `setInterval(30s)` лише поки `!selfcheck || selfcheckOverall !== 'ok'`, із ref-захистом від паралельних викликів і видимою підказкою `.selfcheck-auto-note`. Тести на fake timers: warn→ok повторюється й зупиняється; ok не повторюється.
- Stage 08: `_fold_pairs` додатково повертає `regime_pairs` + пропущені режими; `_regime_report` додає в split/WF звіт `regime_breakdown` (trend за знаком ema_gap_12_26, volatility за atr_pct_14 поріг 0.001), відсутні ознаки рахуються окремо. Нота Walk-forward доповнена точністю logistic за трендом угору/униз/діапазон.
- Тести: Python 334, Vitest 80, Node 35, build OK.

## 0.1.74 — Horizon comparison 1/5/15/30 (Stage 08)

- Користувач підтвердив 0.1.73 («сама повториться») і сказав рухатись далі; зауваження про статичні цифри за його вказівкою зараз не розслідуємо.
- `evaluate_columns_horizons` проганяє незалежну хронологічну оцінку для горизонтів 1/5/15/30 (walk-forward за замовчуванням у порівнянні) і підсумовує always_up/momentum/logistic/forest: accuracy + balanced accuracy, Brier/ECE, best-by-balanced і delta logistic vs naive. Помилка одного горизонту → окремий `error` рядок у звіті.
- API: `compare_horizons: bool` (strict) у `HistoryBaselinesRequest`; Electron-валідатор тіла дозволяє лише boolean. UI: кнопка «Горизонти» у кроці 4 підказки та «Порівняти горизонти» нижче, нота з цифрами по дистанціях.
- Тести: Python 338, Vitest 81, Node 35, build OK.

## 0.1.75 — Auto pipeline heals DEGRADED; red dot survives half-screen sidebar

- Скріншот користувача (0.1.74): горизонти працюють, автоповтор самоперевірки повторюється, але датасет вічно DEGRADED (75 missing). Корінь: `guideDatasetReady` (OK|DEGRADED) використовувався рішеннями автоматики — докачка універсу й перезбірка датасету пропускалися. Введено `guideDatasetComplete` (лише OK): автоматика при DEGRADED докачує прогалинні пари (бекенд-ремонт з 0.1.72), експортує Parquet і перезбирає; фінальна нота попереджає, якщо статус лишився не-OK. Крок 3: «!» для DEGRADED; пульс автоматики — до OK.
- CSS: `@media(max-width:980px)` ховає `.nav-item span`, включно з `.side-alert-dot` — крапка позиціонована абсолютно в кутку кнопки з вищою специфічністю, видима в згорнутому меню.
- Тести: Python 338, Vitest 83 (регресія DEGRADED-pipeline + dot у collapsed), Node 35, build OK.

## 0.1.76 — Live countdown + guide numbers refresh on selfcheck

- Скріншот користувача (0.1.75): крапка на пів екрана видима, автоматика працює (2/4 експорт Parquet), але статичний напис «через 30 с» і неспівпадаючі цифри (гід показує завантажені на старті значення, самоперевірка читає живі стори) виглядають як зависання.
- Автоповтор переведено на 1-секундний відлік із ref-лічильником (на нулі — `loadSelfcheck`, скидання в 30); напис показує поточні секунди. `loadSelfcheck` після успішного звіту також викликає `loadHistory/loadParquet/loadDataset`. CPU/RAM у панелі системи — з 1 десятковою (API вже округлює RAM до 0.01 ГБ).
- Тести: Python 338, Vitest 84 (fake-timer відлік 30→20→повтор + refresh викликів), Node 35, build OK.

## 0.1.77 — Triple-barrier labeling core (LABEL-001 IN_PROGRESS)

- Користувач підтвердив 0.1.76 і сказав рухатись далі. Новий `backend/app/labels.py`: для кожного рядка гіпотеза входу за закриттям; TP 2×ATR14, SL 1×ATR14, вертикаль 30 барів (версія `triple-barrier-v1`, параметри у звіті). Одна свічка, що чіпає обидві межі, → AMBIGUOUS. Виключення рахуються: missing_atr / zero_atr / insufficient_future / gap_in_lookahead (сітка `step_ms`). Touch index, bars held і realized return на дотику — у погорових мітках модуля; API повертає підсумок без списку.
- API/UI: `triple_barrier: bool` (strict) на `/api/history/baselines`, Electron body-validator дозволяє лише boolean; кнопки «Мітки» (крок 4) і «Мітки triple-barrier», нота з класами та %. Інтеграція міток у датасет/моделі та прогнозний журнал — наступні окремі кроки (PRED-001/002 лишаються NOT_STARTED).
- Тести: Python 345, Vitest 85, Node 35, build OK.

## 0.1.78 — LABEL-001: мітки в маніфесті датасету

- За Windows-нотою користувача (ZILUSDT 1m, 1613 розмічених рядків) інтеграція міток у датасет: `label_columns` приймає вже порахований `feature_rows` (валідація довжини) і попередньо рахує `bad_step` сітки, тож збірка датасету не платить подвійний прохід ознак.
- `DatasetStore.build`: для OK/DEGRADED серій у маніфест іде `labels` (підсумок без погорового списку); INVALID/ERROR серіям — `empty_label_summary`. Звіт доповнено `label_version`, `label_params`, `total_labeled_rows`, `label_counts(_pct)`, `label_excluded`; версія/параметри міток увійшли в identity, отже dataset_id їх враховує. Успадковані маніфести без міток читаються як null у статусі.
- UI: нота «Зібрати датасет» показує розмічені рядки та чотири класи у відсотках; рядок датасету панелі системи показує «міток: N» для нових датасетів. Тести: Python 347, Vitest 85, Node 35, build OK.

## 0.1.79 — VRAM (МБ) + старт без жовтого

- За текстом панелі користувача (датасет OK, 614 280 міток): `_gpu_metrics` додає `vram_used_mb`/`vram_total_mb` (порожній/помилковий шляхи — None); фронт показує їх у рядку GPU панелі системи («VRAM X із Y МБ») та в діагностиці; шапка й далі відсотки.
- Стартове жовте: `_universe_check` при порожньому кеші без помилки й без `_universe_fallback_at` повертає ok «ще завантажується» (перший запит ще триває); fallback після невдачі — warn як раніше. Фронт до першого звіту малює заголовок самоперевірки сірим `pending` з текстом «перевіряємо…», локальні рядки, що ще вантажаться, загальний колір не фарбують.
- Тести: Python 349, Vitest 87, Node 35, build OK.

## 0.1.80 — Іменований ZIP-реліз; знімок проблем у логах; стартова перевірка на +3 с

- ZIP: GitHub-архів гілки називає сам (repo+ref), тож версійний файл публікується як asset релізу `v0.1.80`, зібраний `scripts/package_zip.py` (ім’я з `package.json`, корінь усередині — назва програми, без `.venv`/`node_modules`/`dist`/даних користувача). Пряме завантаження asset із sandbox недоступне (uploads.github.com), тому asset викладає воркфлоу `.github/workflows/release-zip.yml` при пуші тега `v*`. У `README_UA.md` розділ ZIP переписано: Releases або `PACKAGE.bat`, а не Code → Download ZIP.
- Логи: `openLogs` знімає `logsProblemSnapshot`/`logsChecksSnapshot` до свіжого selfcheck; модалка, діагностика й «Копіювати тільки помилки» показують знімок із підписом «стан на момент відкриття»; червона крапка лишається живою.
- Старт: mount-ефект після першого `loadSelfcheck` ставить таймер 3 с; якщо звіт відсутній/не ok (ref останнього звіту), програма сама повторює перевірку й перезапускає 30-с відлік. При «ок» зайвого виклику немає.
- Тести: Python 349, Vitest 89, Node 35, build OK.

## 0.1.81 — PRED-001 core: append-only журнал прогонів оцінки

- `PredictionJournalStore` (`<data_dir>/prediction_journal/journal.jsonl`): запис = тіло + `seq` + `recorded_at` (UTC) + `record_id` (SHA-256 канонічного тіла); append під локом із fsync; читання валідує відбиток і послідовність seq, рахує пошкоджені рядки; за наявності битих рядків append відмовляє. Методи оновлення/видалення немає свідомо.
- Маршрут бейзлайнів: звіти `evaluate_parquet*` тепер містять `data_sha256`/`source_sha256` (manifest_entry перевіреної серії); маршрутизатор будує запис (`build_baseline_record`/`build_horizon_record`/`build_labels_record` — лише підсумки, без погорових списків) і дописує після успішної оцінки; відповідь доповнено `journal {seq, record_id}` або `journal_error` без втрати метрик. Новий `GET /api/predictions/status` (+ allowlist у security.cjs).
- UI: стан журналу вантажиться на старті та після кожного selfcheck; рядок у панелі системи й діагностиці; ноти чотирьох кнопок оцінки/міток показують номер запису або чесну помилку запису.
- Тести: Python 354, Vitest 90, Node 35, build OK.

## Важливі обмеження

- Тільки відкриті Spot REST endpoints; event time для ціни/Bid/Ask не підтверджений.
- Немає WebSocket, ML/backtest/Futures (Stage 08+, NOT_STARTED у матриці). Paper wallet, risk-гейт, захисні SL/TP (фоновий цикл), історія/Parquet/датасет/ознаки реалізовані (Stage 05–07, sandbox TESTED; Windows — USER PROVIDED за чеклистом).
- Публічне preview — лише frontend, не запускає backend і не проксить токен.
