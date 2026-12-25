# План етапів і перевірок

| Етап | Результат | Критерій приймання | Перевірка | Статус |
|---|---|---|---|---|
| 00 | Аудит середовища, документація, матриця | середовище і межі позначені verified/user-provided/blocked | `cat HARDWARE_PROFILE.md` | IMPLEMENTED |
| 01 | Electron + React + TS + Vite + Python API, інтерфейс українською, локальна безпека | health працює; IPC обмежений; застосунок не використовує реальну торгівлю | `npm run typecheck`, backend tests, `npm run build` | IMPLEMENTED; частина тестів у перевірці |
| 02 | Binance Spot для 5 монет, ціна/Bid/Ask/spread/volume/candles, stale/error UX | live data з офіційного джерела або чесна помилка; немає вигаданих цін | API live check; ручне перемикання монет; network disconnect | IMPLEMENTED; live check BLOCKED/UNVERIFIED поки не перевірений |
| 03 | Double-entry ledger, Decimal, idempotency, recovery | rebuild balances і дублікати не змінюють баланс | 11 isolated ledger tests: fixed golden balances, atomic per-asset posting, idempotency, immutable journal, repair/reopen | TESTED (sandbox; не app integration/Windows VERIFIED) |
| 04 | BNB Fee Engine, Net PnL, break-even | golden cases 01–09 та граничні кейси пройдено | незалежні Decimal еталони | IN_PROGRESS (Golden Cases 01–09 проходять у sandbox за еталонами розділу 18 специфікації; немає Futures/funding, venue rounding і перевірених джерел тарифів, тому не прийнято) |
| 05 | Spot wallet і paper orders | цикл entry/exit, partial fill, журнал узгоджені | integration/replay tests | IN_PROGRESS (paper-гаманець API/UI+persistence 0.1.17+, ручні Market угоди, історія операцій 0.1.28, restore снепшотів 0.1.40; лишаються Limit/partial fills і BNB-комісії) |
| 06 | Risk manager, stop/TP, аварійні перемикачі | block new exposure, захисний вихід лишається дозволеним | boundary tests | IN_PROGRESS (risk-гейт, SL/TP + фоновий цикл оцінки 0.1.39; лишається RISK-004) |
| 07 | Data quality, history, Parquet, storage | point-in-time і контроль диска | test dataset / checksums | IN_PROGRESS (крок 1 JSONL-історія всього універсу USDT: 1m/3m/5m/15m/1h, лише закриті свічки, SHA-256, прогалини, ліміт диска; крок 2 Parquet-експорт із маніфестом і stale/checksum; крок 3 DATA-003 валідація/збірка версійного датасету з point-in-time зрізом as_of (0.1.37); крок 4 DATA-005 причинні ознаки online/offline parity (0.1.38); далі — бейзлайни Stage 08 на датасеті) |
| 08–14 | Backtest, baselines, prediction log/labels, ML, validation, coin stats, автономний paper цикл | відтворюваність; no leakage; незалежний аудит | walk-forward regression suite | IN_PROGRESS (ML-003 бейзлайни 0.1.41; ML-002 walk-forward + логістична регресія 0.1.42; калібрування 0.1.57, forest 0.1.58, regime breakdown 0.1.73, порівняння горизонтів 0.1.74; далі LABEL-001 (за окремим рішенням) або сильніші моделі) |
| 15–24 | Універсальний scanner, Futures, мікроструктура, Arena, advanced ML, research lab, остаточний UI, Windows release | окремі acceptance gates на кожен підетап | повний test plan і тривалі тести | DEFERRED |

Етапи не оголошуються VERIFIED лише через наявність коду. Наступний критичний фінансовий модуль не починається до незалежного тестування ledger та формул.
