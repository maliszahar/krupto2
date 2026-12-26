# Матриця вимог — початкова версія

**Статуси:** `IMPLEMENTED` = код є, але не обов'язково перевірений на цільовому Windows; `TESTED` = автоматична перевірка пройдена; `VERIFIED` — є фактичний доказ у цільових умовах. Жодна вимога нижче не має статусу VERIFIED без доказу.

| ID | Пріоритет / етап | Критерій приймання | Статус | Доказ / обмеження |
|---|---|---|---|---|
| SYS-001 | P0 / 00 | Описати доступ і обмеження середовища | IMPLEMENTED | HARDWARE_PROFILE.md; sandbox Linux |
| SYS-002 | P0 / 01 | Стартова архітектура Electron/React/Python (scope: 0.1.14 source-build startup/single-instance/cleanup) | VERIFIED | `docs/testing/evidence/WINDOWS_ACCEPTANCE_2026-12-22.md`: два Windows source-build 0.1.14 прогони пройшли startup/single-instance/cleanup. Не підтверджує installer/ACL чи інші Windows gates. |
| UI-001 | P0 / 01 | Українська dark UI з простими поясненнями | IMPLEMENTED | frontend/src/App.tsx, styles.css |
| UI-002 | P0 / 01 | Початкова допомога та безпечний банер | IMPLEMENTED | модалка й постійний disclaimer |
| SEC-001 | P0 / 01 | Electron context isolation, sandbox, nodeIntegration off | IMPLEMENTED | desktop/main.cjs |
| SEC-002 | P0 / 01 | API лише loopback + session token; зовнішній Vite proxy відсутній | TESTED | backend/tests/test_security.py; `test/security.test.mjs`; Electron runtime ще UNVERIFIED |
| SEC-003 | P0 / 01 | IPC read-only allowlist, без приватного Binance API | TESTED | `desktop/security.cjs`; `test/security.test.mjs`; runtime ще UNVERIFIED |
| BINANCE-001 | P0 / 02 | Публічні ціни для початкових п'яти Spot пар | IMPLEMENTED | backend/app/market.py; live мережа ще не підтверджена |
| BINANCE-002 | P0 / 02 | Bid/Ask/spread bps та 24h обсяг | IMPLEMENTED | Decimal у backend |
| BINANCE-003 | P0 / 02 | OHLCV свічки та таймфрейми | IMPLEMENTED | `/api/market/candles/{symbol}`; SVG японські свічки, server-time closure |
| DATA-001 | P0 / 02 | Показати received-with-unknown-event-time/stale/unavailable | TESTED | API/UI відокремлюють локальний receive time від невідомого event time; live integration UNVERIFIED |
| DATA-002 | P0 / 02 | UTC timestamps і Kyiv display | IMPLEMENTED | API ISO UTC; UI Kyiv clock |
| SYS-003 | P0 / 01 | Показувати системні ресурси без вигаданого GPU | IMPLEMENTED | psutil CPU/RAM/диск; `nvidia-smi` GPU + VRAM використано/усього (МБ і %) у панелі системи та шапці (0.1.79); без NVIDIA — чесне «Не перевірено» |
| TEST-001 | P0 / 01–03 | API, security, market і ledger tests | TESTED | Linux sandbox 2026-12-24 (0.1.47): backend/tests 320 passed (Golden 01–09 + wallet/risk/protective/history/dataset/features/baselines/logreg/market); Vitest 49 + Node 35 passed; typecheck/build passed; див. TEST_REPORT.md |
| WIN-001 | P0 / 01 | Подвійне натискання SETUP/START/DIAGNOSTICS на Windows | IMPLEMENTED | scripts/*.bat; фізично на Windows не перевірено |
| LEDGER-001 | P0 / 03 | Double-entry Decimal ledger з exact balances і rebuild | TESTED | Fraction-oracle regressions cover signed balances under precision 8/28; 27 ledger tests pass; Windows target UNVERIFIED |
| FEE-001 | P0 / 04 | Spot/Futures maker/taker і BNB | IN_PROGRESS | Fee Engine підключено до paper Market угод гаманця (0.1.17, комісія в USDT за умовними §17 параметрами); Golden Cases 01–09 проходять; оплата в BNB, Futures/funding і перевірені тарифи відсутні |
| WALLET-001 | P0 / 05 | Spot virtual wallet та журнал ордерів | IN_PROGRESS | 0.1.17: manual paper Market buy/sell за свіжою ціною Binance, позиції/fees/realized PnL проводками Ledger, ідемпотентність угод; Limit/partial fills, BNB fee payment, top-up/reset і Windows acceptance відсутні |
| RISK-001 | P0 / 06 | Незалежні gates і emergency stop | TESTED | `backend/app/risk.py` окремий модуль без доступу до Ledger; STOP_ENTRIES/RESUME/OBSERVATION перемикачі в risk.json; API+IPC allowlist з точною перевіркою тіл; Python API тести (0.1.21). Windows UNVERIFIED |
| DATA-003 | P0 / 07 | Historical point-in-time dataset validation | TESTED | `backend/app/dataset.py` (0.1.37): валідація Parquet-серій (схема/OHLC/сітка/прогалини/received_at≥close, вердикти OK/DEGRADED/INVALID/ERROR), версійні маніфести `datasets/dataset_<id>.json` із SHA-256 пінінгом, point-in-time зріз as_of; API + кнопка «Зібрати датасет» + рядок у самоперевірці; тести sandbox. Windows — USER PROVIDED попереду |
| BACKTEST-001 | P0 / 08 | Event-driven paper/backtest спільне ядро | IN_PROGRESS | `backend/app/backtest.py` (0.1.89): симуляція правила на історії — сигнал на закритті (ret_5), угода за відкриттям наступної свічки, комісія 0.1%/бік як у гаманці, ліквідація в кінці, звіт проти buy&hold (капітал/угоди/комісії/просадка); API прапорцем `backtest`, запис у журналі PRED-001; модельний шар (0.1.91): `backtest_model_columns` — logistic walk-forward (зростаюче вікно, перетренування кожні 100 рядків, ембарго-горизонт) у тому самому simulate-ядрі, прапорець `backtest_model`. Вибір стратегії/моделі (0.1.104): правило momentum/mean_reversion/rsi_rule і модель logistic/forest (`backtest_strategy`/`backtest_model_kind`, білі списки в Electron), метрика `exposure_pct` у звіті та журналі; горизонт моделі 1/5/15/30 (0.1.105). Спільне ядро з live paper-циклом — попереду |
| PRED-001 | P0 / 10 | Append-only прогнозний журнал та triple barrier | IN_PROGRESS | `backend/app/prediction_journal.py` (0.1.81): append-only JSONL журнал прогонів оцінки (baseline/walk-forward/горизонти/мітки) із seq, SHA-256 відбитком запису, версією програми та SHA-256 Parquet-даних; пошкоджені рядки виявляються і зупиняють дописування; статус `GET /api/predictions/status` + рядок у панелі та нотах. Погорові live-прогнози з результатом — PRED-002 |
| ML-001 | P0 / 11–12 | Walk-forward ML, calibration, no leakage | IN_PROGRESS | `backend/app/logreg.py` (0.1.42): детермінована логістична регресія stdlib, стандартизація лише тренуванням, Brier у walk-forward. Калібрувальні криві надійності, сильніші моделі та GPU-шлях попереду |
| STAT-001 | P0 / 12–13 | Вимірювання статистики монет з обмеженнями | IN_PROGRESS | 0.1.93: сторінка «Статистика монет» — агреговані по монетах свічки/Parquet (сховища історії), PRED-002 (прогнози/вирішено/точність/Brier по UP/DOWN, FLAT не оцінюється), PRED-001 (прогони) одним ендпоінтом `/api/statistics/coins`; останній бектест монети з журналу (0.1.105) |
| PAPER-001 | P0 / 14 | Автономний Spot paper cycle, real trading відсутній | IN_PROGRESS | 0.1.94: ядро — opt-in фоновий цикл (вимкнено за замовчуванням, `paper_cycle.json`, fail-closed), watched-серії PRED-002 → `_execute_buy/_execute_sell` (той самий шлях, що ручні угоди: свіжі ціни, ризик-гейт, ідемпотентність), пороги p(UP) купівлі/продажу, дедуп по свічці incl. BLOCKED; real trading відсутній |
| FUTURES-001 | P1 / 16 | Ізольований USDT-M futures simulator | DEFERRED | Після перевірки Spot ledger |
| MARKET-001 | P1 / 17–18 | Order flow, Coin DNA, regime, cross-asset | DEFERRED | — |
| ARENA-001 | P1 / 19–20 | Shadow/Arena/model registry/quarantine | DEFERRED | — |
| RESEARCH-001 | P2 / 22 | What-if, stress, replay, constrained research | DEFERRED | — |
| DOC-001 | P0 / 23 | Інструкція для користувача без технічних знань | IMPLEMENTED | README_UA.md, docs/user/USER_GUIDE_UA.md; уточнювати разом із реальним UX |
| PKG-001 | P0 / 24 | Windows EXE/installer з приватним Python runtime | BLOCKED | sandbox Linux; packaging backend ще не реалізований |

## Статуси вимог

Кількість ID і статусів рахує лише згенерований підсумок унизу (не тримати ручні числа тут); після правки статусів запускайте `python3 scripts/check_requirements.py --update`.

## Додаткове покриття повної специфікації

| ID | Пріоритет / етап | Критерій приймання | Статус | Доказ / обмеження |
|---|---|---|---|---|
| RES-001 | P0 / 01 | Профілі CPU/RAM/GPU з пріоритетами завдань | NOT_STARTED | До ресурсних worker-ів |
| STOR-001 | P0 / 07 | Бюджет диска, вільний резерв, захист фінансових даних | IN_PROGRESS | Бюджет 512 МБ (історія+Parquet) і ротація снепшотів журналу (0.1.40) є; політики вільного резерву диска та очищення ще немає — чесно IN_PROGRESS |
| TIME-001 | P0 / 07,10 | `event_time`, `available_at`, UTC та no-lookahead | IN_PROGRESS | received_at=available_at в історії/датасеті, причинні ознаки, серверний час у графіку й доборі (AUD-06, 0.1.40); локальний receive-час у JSONL лишається — повна серверна шкала попереду |
| INSTRUMENT-001 | P0 / 07 | Point-in-time реєстр лістингів/делістингів/фільтрів | NOT_STARTED | — |
| LATENCY-001 | P0 / 02,14 | Вимірювати локальну затримку без хибної оцінки RTT | NOT_STARTED | — |
| LEDGER-002 | P0 / 03 | Атомарні подвійні проводки, типізовані рахунки й баланс per asset | TESTED | SQLite BEGIN IMMEDIATE; asset-by-asset double-entry tests |
| LEDGER-003 | P0 / 03 | Idempotency, SQL-trigger-protected journal, audit/rebuild/reopen recovery | TESTED | Tests idempotent Decimal scales, `INSERT OR REPLACE` rejection, orphan detection/blocking, audit/rebuild. Not cryptographic tamper evidence if the SQLite file/schema is directly modified. |
| WALLET-002 | P0 / 04–05 | Spot/Futures/BNB/експерименти ізольовані між собою | NOT_STARTED | — |
| FEE-002 | P0 / 04 | Maker/Taker, fill-level fee, BNB conversion, rounding | IN_PROGRESS | Conditional per-fill Decimal calculations; Golden Cases 01–06, 09 пройдено; venue rounding/precision за конкретним інструментом ще не змодельовано |
| FEE-003 | P0 / 04 | Funding/BNB discount та подвійне списання не змішуються | IN_PROGRESS | BNB discount modeled on per-fill fee; funding and official no-double-charge vectors pending |
| EXEC-001 | P0 / 05,08 | Формальні стани ордера, неможливі переходи заблоковані | NOT_STARTED | — |
| EXEC-002 | P0 / 05,08 | Partial fills, queue/market impact та безпечне скасування | NOT_STARTED | — |
| RISK-002 | P0 / 06 | Нові входи зупиняються за лімітами; виходи доступні | TESTED | Купівля при порушенні → 403 із причинами; продаж і CLOSE_ALL не гейтяться; ідемпотентний replay не блокується; повідомлення блокування містить суми ризику/ліміту (0.1.23); тести `test_risk_api.py` + `test_risk.py` (0.1.21). Windows UNVERIFIED |
| RISK-003 | P0 / 06 | Daily loss, HWM drawdown, external flow adjustment | TESTED | Скоригований капітал (equity − external net) для денного якоря (Europe/Kyiv; з 0.1.39 якір = останнє значення попереднього дня, fallback без tzdata за DST-правилом) і HWM; межові тести рівно на лімітах 2%/10% та зовнішніх рухів; у гаманці зовнішніх рухів після відкриття ще немає (механіка готова і протестована). Windows UNVERIFIED |
| RISK-004 | P0 / 06 | Кореляція, відкриті ордери, ліквідність, stale/latency gates | TESTED | Захисні SL/TP ордери та stale-гейт виконання додані в 0.1.22; ліквідність (0.1.97): `min_quote_volume_24h` (дефолт 1 000 000 USDT, 0 = вимкнено) — тонка пара блокує новий вхід (`LIQUIDITY_GATE`), непідтверджений обсяг — fail-closed `LIQUIDITY_UNVERIFIED`; кореляція (0.1.103): поріг abs(corr) ≥ 0.80 за історією 1m (останні до 200 спільних доходностей, мінімум 50) і ліміт корельованих відкритих позицій (дефолт 1) — блок `CORRELATION_GATE` із парою та коефіцієнтом, без достатньої історії fail-closed `CORRELATION_UNVERIFIED`; 0 у будь-якому полі вимикає гейт |
| DATA-004 | P0 / 07 | Chunked history, контроль диска/checksum/пропусків | TESTED | Сторінковий добір (1000×20), JSONL+Parquet спільний бюджет диска, SHA-256 маніфести (кешовані хеші AUD-11), прогалини в статусі/деталях; тести sandbox 0.1.26–0.1.40. Політика очищення/резерву — STOR-001 окремо |
| DATA-005 | P0 / 07 | Online/offline однакові ознаки та доступність даних | TESTED | `backend/app/features.py` (0.1.38): одна причинна `compute_features` для офлайн-датасету й майбутнього онлайну; префіксна тотожність та анти-look-ahead у тестах; повнота ознак у маніфесті датасету. Живий онлайн-шлях — Stage 08+ |
| BACKTEST-002 | P0 / 08 | Event-clock, повторний прогін відтворюваний | TESTED | 0.1.107: event-clock — лише закриті свічки, сигнал на закритті → угода за відкриттям наступної (`bar_open_time_ms`); детермінований симулятор (фіксований seed forest) + відбиток даних `data_sha256`/`source_sha256` з маніфесту Parquet у звіті бектесту, записі журналу прогонів і підсумку статистики; rerun-тести тотожності звітів (правило rsi_rule, forest walk-forward) |
| BACKTEST-003 | P0 / 08 | Без свічкової майбутньої інформації, неоднозначний TP/SL | TESTED | 0.1.111: необов'язкові стоп/тейк бар'єри (% від входу, `(0, 50]`) у спільному симуляторі бектесту правила й моделі (`backend/app/backtest.py::_simulate`): перевірка лише за high/low тієї самої свічки; свічка з дотиком обох меж — консервативно стоп першим + `ambiguous_exits`; геп крізь межу — виконання за відкриттям; звіт/журнал прогонів зберігають бар'єри та лічильники (`barrier_exits`/`ambiguous_exits`); API-поля `backtest_stop_loss_pct`/`backtest_take_profit_pct`, Electron-allowlist, поля та сегмент ноти на сторінці «Навчання ШІ»; без бар'єрів поведінка незмінна (регресія в тестах) |
| LABEL-001 | P0 / 10 | Triple Barrier: TP_FIRST/SL_FIRST/TIMEOUT/AMBIGUOUS | IN_PROGRESS | `backend/app/labels.py` (0.1.77): причинний ATR14, бар'єри 2×ATR (TP) / 1×ATR (SL), вертикаль 30 барів (параметри версіоновані, у звіті); AMBIGUOUS при дотику обох меж в одній свічці; прогалини/хвіст/nульовий ATR рахуються як виключення, не вгадуються; API тим самим маршрутом бейзлайнів + кнопка «Мітки»; з 0.1.78 підсумки міток записуються в маніфест датасету (по серіях і по датасету, версія/параметри в identity та звіті), нота датасету показує класи. Журнал прогонів оцінки — PRED-001 core (0.1.81); інтеграція міток у моделі (0.1.85): `evaluate_columns_triple_barrier_model` — logistic на причинних ознаках передбачає TP_FIRST проти SL_FIRST (TIMEOUT/AMBIGUOUS поза навчанням, ембарго = вертикаль 30), API прапорцем `triple_barrier_model`, запис у журналі PRED-001, кнопки «Модель»/«Модель міток» ; forest-порівняння (0.1.95): детермінований forest на тих самих train/test рядках міток (accuracy/Brier у звіті, журналі PRED-001 і ноті кнопки) |
| PRED-002 | P0 / 10 | Append-only прогнози з версіями даних/моделі та результатом | IN_PROGRESS | `backend/app/prediction_log.py` (0.1.83): append-only журнал по свічках — модель/версія, імовірність, напрям прогнозу й фактичний результат на горизонті, відбитки даних, SHA-256 цілісність; оцінювач `evaluate_columns_per_bar` (той самий спліт з ембарго), API прапорцем `per_bar_predictions`, підсумок прогону — записом у журналі PRED-001; кнопки/ноти/панель у UI; live-шар (0.1.84): прогнози для останніх свічок із pending-статусом, закриття resolution-записами (UP/DOWN/FLAT), схема v2 зі зворотною сумісністю, дедуплікація, pending у статусі/панелі. live з JSONL-історії без Parquet (0.1.86, прапорець `live_history`, source у журналі); фоновий цикл (0.1.88): раз на хвилину backend сам закриває pending і пише прогнози для серій, увімкнених ручним Live (журнал прогонів — лише ручні запуски, ліміт 50k свічок/серію); сторінка «Прогнози» — список із резолюціями (0.1.106); AI-арена AI1/AI2/AI3 на одних погорових записах, `GET /api/predictions/arena` (0.1.110) |
| ML-002 | P0 / 11–12 | Chronological Walk-Forward, purging/embargo, no leakage | TESTED | `backend/app/baselines.py::evaluate_columns(folds>=1)` (0.1.42): expanding window, ембарго=horizon перед кожним фолдом, пул і пофолдні метрики, більшість/модель перераховуються без тестових даних. Triple-barrier мітки як розмітка — LABEL-001 (0.1.77 core, 0.1.78 у маніфесті датасету, 0.1.81 журнал прогонів PRED-001 core, IN_PROGRESS) |
| ML-003 | P0 / 11–12 | Baseline і прості моделі виміряні до складних ML | TESTED | `backend/app/baselines.py` (0.1.41): always_up/majority/momentum/mean_reversion/rsi_rule на причинних ознаках DATA-005, хронологічний спліт+ембарго, accuracy/balanced/confusion; API + кнопка «Бейзлайн». Event-backtester (BACKTEST-001) і walk-forward (ML-002) окремо попереду |
| ML-004 | P0 / 11–12 | Модель навчена і статус «перевагу не підтверджено» можливий | IN_PROGRESS | | 0.1.96: advantage_verdict у logistic/forest (split+walk-forward): CONFIRMED лише при accuracy строго > majority І Brier < 0.25; margin у п.п.; поля в журналі PRED-001 та нотах UI |
| CAL-001 | P0 / 12 | Brier/log-loss/reliability та калібрування тільки поза train | IN_PROGRESS | 0.1.109: reliability-біни (10 діапазонів імовірності: predicted vs actual UP%) і log-loss (кліп 1e-15) за вирішеними записаними прогнозами PRED-002, таблиця на сторінці «Прогнози»; Brier/ECE у walk-forward — раніше (ML-002); застосування калібрувального виправлення — попереду |
| STAT-002 | P0 / 12 | Експериментальний реєстр з негативними результатами | NOT_STARTED | — |
| STAT-003 | P0 / 12 | Вибірковість/multiple testing/CI/незалежний тест враховані | IN_PROGRESS | 0.1.108: Wilson 95% довірчий інтервал точності (`backend/app/stats_math.py`) у per-symbol статистиці PRED-002, підсумках списку «Прогнози» та STAT-001 (монети + загалом), показ в UI; облік вибірковості/multiple testing — попереду |
| SCAN-001 | P0 / 14–15 | Scanner не створює сигналів із випадкових/макетних цін | IN_PROGRESS | 0.1.92: ядро сканера — зміна ціни за ЗАКРИТИМИ свічками (1h/7d/30d) по всьому універсу Binance (`/api/market/scanner`), кнопки періодів в огляді та сторінка «Сканер монет»; сигналу сканер не створює |
| SCAN-002 | P1 / 15 | Opportunity Score окремий від ймовірності та hard gates | DEFERRED | — |
| AI-001 | P0 / 14 | Пояснення сигналу лише з реальних ознак/правил | IN_PROGRESS | | 0.1.96: latest_explanation у live-звітах — top-3 внески ознак у logit навченої logistic-моделі (weight×standardized); константна модель → null; сегмент у live-нотах UI |
| FUNNEL-001 | P1 / 15 | «Чому не торгує» має фактичні коди причин | DEFERRED | — |
| COINSTATS-001 | P0 / 13 | Метрики монет формульні, знаменники/невідоме позначені | NOT_STARTED | — |
| COINDNA-001 | P1 / 18 | Профіль поведінки із періодом та розміром вибірки | DEFERRED | — |
| CROSS-001 | P1 / 18 | Кореляція не називається причинністю, дані point-in-time | DEFERRED | — |
| FUTURES-002 | P1 / 16 | Funding, margin, liquidation із явними модельними межами | DEFERRED | — |
| FUTURES-003 | P1 / 16 | Futures wallet незалежний від Spot wallet | DEFERRED | — |
| ARENA-002 | P1 / 19 | Arena агенти мають окремі рахунки та спільні fair inputs | DEFERRED | — |
| MODEL-001 | P1 / 20 | Champion/challenger, shadow/quarantine/rollback | DEFERRED | — |
| MODEL-002 | P1 / 20 | Model health/drift не змінює код і Risk Management | DEFERRED | — |
| WHATIF-001 | P2 / 22 | What-if не змінює первісну угоду/статистику | DEFERRED | — |
| STRESS-001 | P2 / 22 | Комісії/затримки/ліквідність тестуються прозоро | DEFERRED | — |
| RESEARCH-002 | P2 / 22 | Лабораторія має жорсткі CPU/RAM/VRAM/disk/time caps | DEFERRED | — |
| REC-001 | P0 / 14,24 | Аварійне відновлення блокує новий вхід до звірки | NOT_STARTED | — |
| REC-002 | P0 / 24 | Узгоджені backup/restore, SQLite WAL врахований | TESTED | Снепшоти журналу перед/після кожної зміни з ротацією останніх 20 (AUD-09, 0.1.40); `restore_from_snapshot`: перевірка копії (audit+snapshot) → страхувальна копія → заміна → reopen; API GET/POST + allowlist + UI у гаманці; тести roundtrip/tamper. Windows — USER PROVIDED попереду |
| NOTIFY-001 | P1 / 23 | Сповіщення мають пріоритет/тихий режим/anti-spam | DEFERRED | — |
| EXPORT-001 | P3 / 23 | CSV/JSON/PDF реальні й симуляційні записи розділені | DEFERRED | — |
| FINACCT-001 | P3 / 23 | Ручний реальний облік не змішується з paper PnL | DEFERRED | — |
| DOC-002 | P0 / усі | Наступна сесія продовжує за state/next task, не з нуля | IMPLEMENTED | Наявні handoff файли |
| TRACE-001 | P0 / усі | Вимога пов’язана з кодом, тестом і доказом | IN_PROGRESS | Матриця початкова, потрібно деталізувати з кожним етапом |
| DEP-001 | P0 / 01 | Залежності локальні, lockfile і аудит без vulnerabilities | IN_PROGRESS | `npm audit` 0 vulnerabilities; Python dependency audit/complete lockfile не підтверджені, SEC-03 follow-up required |
| TEST-002 | P0 / 01 | Немає реального trading client/submit order API | TESTED | public client methods + read-only route tests |
| UI-003 | P0 / 02 | Графік є свічковим, incomplete candle відрізняється | IMPLEMENTED | `MarketChart.tsx`; Windows visual acceptance UNVERIFIED |
| UI-004 | P0 / 01 | UI не завантажує зовнішні шрифти чи сторонні сторінки | IMPLEMENTED | локальний системний font stack |
| SEC-004 | P0 / 01 | CSP та точна навігаційна allowlist | TESTED | CSP config та exact-origin helper tests; Electron runtime UNVERIFIED |
| PKG-002 | P0 / 24 | Python runtime у Windows package без глобальної установки | BLOCKED | Окрема deployment робота; installer не створюється |
| GPU-001 | P2 / 21 | GPU benchmark/checkpoint/fallback тільки за фактичною користю | DEFERRED | GPU фізичного ПК недоступний |
| DATA-006 | P0 / 02 | Ticker/book event time не підмінюється closeTime; receive time окремий | TESTED | `event_time_ms=null`, `local_receive_time`; regression tests |
| DATA-007 | P0 / 02 | Malformed numbers/OHLC не стають нулем; payload відхиляється | TESTED | Decimal finite/range/schema tests |
| SEC-005 | P0 / 01 | Local Vite loopback-only; public preview не має backend proxy | TESTED | `scripts/dev-config.mjs`, `test/security.test.mjs` |
| DATA-008 | P0 / 02 | Aggregate partial state = DEGRADED; CONNECTED лише коли 5 quotes успішні в поточному циклі | TESTED | MarketService перевіряє `TIME_UNVERIFIED` як поточний успіх; cache окремо `CACHED`/`STALE`, нуль успіхів = `DISCONNECTED`; regression MKT-6 |
| UI-005 | P0 / 02 | Per-coin age/status; без статичних декоративних mini charts | IMPLEMENTED | Quote status label per card; mock sparkline removed |
| UI-006 | P0 / 02 | Старі candle responses не підміняють вибрані symbol/interval | TESTED | selection/version guards + frontend tests |
| SYS-004 | P0 / 02 | poll interval відокремлений від stale threshold | TESTED | `/api/system/status` schema test |
| SYS-005 | P0 / 02 | Невдалий quote cycle не зупиняє наступне опитування | TESTED | failure-then-recovery snapshot test |
| SYS-006 | P0 / 01 | Electron supervises backend with capped exponential restart (scope: helper + crash→restart, 0.1.14) | VERIFIED | Helper tests cover 1–16 s/5 attempts; two Windows source-build 0.1.14 runs injected a crash into the revalidated app-owned Uvicorn child and confirmed replacement PID plus authenticated readiness; see `docs/testing/evidence/WINDOWS_ACCEPTANCE_2026-12-22.md`. Does not cover installer, repeated failure exhaustion, or soak. |
| SEC-006 | P0 / 01 | Відхиляти неперевірені origin, new windows deny-by-default | TESTED | exact-origin tests; Electron runtime UNVERIFIED |
| TIME-002 | P0 / 02 | Kline closure uses Binance server clock, not local wall clock | TESTED | fake exchange-time regression test |
| DOC-003 | P0 / усі | Вимоги унікальні, статуси допустимі, підсумок матриці generated | TESTED | `python3 scripts/check_requirements.py` |
| UI-007 | P0 / 01 | Збереження робочого простору (монета, інтервал, меню, сторінка) після перезапуску | TESTED | `frontend/src/lib/presentation.ts` validate-on-load; Vitest round-trip/fallback/storage-error tests (0.1.15); Windows/Electron runtime UNVERIFIED |
| UI-008 | P0 / 01 | Описи елементів меню після 3 с наведення мишки | IMPLEMENTED | `has-tooltip` CSS (transition-delay 3s на hover, миттєво на focus) + `data-tooltip` у пунктів меню/кнопок; Vitest перевіряє атрибути й наявність 3s-delay правила; візуально на Windows ще не підтверджено |

Підсумок нижче генерується та перевіряється `scripts/check_requirements.py`; не редагуйте його вручну.

<!-- generated-requirements-summary:start -->
**Згенеровано перевіркою:** 101 унікальних ID. IMPLEMENTED 16; TESTED 32; IN_PROGRESS 20; NOT_STARTED 9; DEFERRED 20; BLOCKED 2; VERIFIED 2.
<!-- generated-requirements-summary:end -->
