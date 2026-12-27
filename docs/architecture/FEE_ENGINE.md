# Етап 04 — Spot fee engine (початкова реалізація)

## Статус і безпекова межа

**IN_PROGRESS — не прийнятий за Master Specification і не є live-fee калькулятором.** `backend/app/fee_engine.py` — чистий модуль із явними вхідними припущеннями. Він не має HTTP-клієнта, не запитує Binance, не відкриває ордери і не містить вбудованих maker/taker ставок, BNB знижки або цін.

Повні числові еталони Master Specification V3.0, cases 01–09, у цьому checkout відсутні. Додані незалежні тести — лише умовні локальні сценарії (`conditional test fixture`), не заміна офіційних expected values. До отримання cases 01–09 етап не можна позначати `TESTED` або `VERIFIED`.

## Модель та формули

- `FeePolicy` вимагає Decimal ставки maker, taker і умовної BNB знижки, а також непорожні `assumption_source` і `as_of`.
- Кожний fill має додатні Decimal `quantity` та `price`, явний maker/taker статус і актив комісії `BASE`, `QUOTE` або `BNB`.
- Fee за fill обчислюється окремо. `QUOTE`: `quantity × price × rate`; `BASE`: `quantity × rate` у base asset із quote-equivalent оцінкою за ціною fill. Для BNB передаються явні ціна, джерело, дата та доступний BNB баланс. Якщо discounted BNB fee не покривається балансом, модель застосовує повну undiscounted ставку у base asset. BNB обсяг = quote-equivalent fee / BNB quote price.
- Long PnL приймає окремі entry/exit fills і звіряє фактично отриману base кількість після entry base-fees із кількістю, витраченою exit fill плюс exit base-fee; далі рахує exit quote − entry quote − entry fees − exit fees. Кожен fill fee враховується один раз.
- Break-even для long повертає ціну, округлену вгору за явно переданим `quote_tick`; жоден tick не вбудований у код.

## Межі та наступні acceptance gates

Ця версія моделює умовні fee в base/quote/BNB, BNB exhaustion fallback, повністю закритий long, exact Decimal arithmetic та явне округлення ціни виходу до caller-provided tick. Вона не моделює біржові правила округлення/precision/min-notional, tax/special fees, Futures/funding, реальні тарифи чи live BNB valuation. Для exit break-even caller має явно передати BNB баланс і ціну. Тести використовують лише conditional fixtures; вони не замінюють офіційні cases 01–09 та незалежні Decimal еталони. Не переносити test fixture ставки у production config.

## Пов’язаний Virtual Wallet / майбутній Real Wallet

Користувач визначив два ізольовані режими: **Virtual Wallet (Paper Trading)** — тестова віртуальна сума, симуляція без реальних коштів, збереження журналу між перезапусками; **Real Wallet** — окрема майбутня функція, зараз не підключена. Модулі в цьому етапі працюють тільки з paper ledger; у коді немає private API, ключів чи реального order submit.

`backend/app/wallet.py` наразі є першим обмеженим фундаментом: persistent SQLite Ledger має отримувати явний шлях, початковий баланс задається користувачем як Decimal, повтор відкриття ідемпотентний, top-up/reset/trading ще відсутні. `CASH` і `RESERVED` — окремі asset accounts; ledger-переказ уже зменшує `CASH`, тому `available = cash`, без повторного віднімання `reserved`. Самі reserve/order transitions ще не реалізовані: wallet блокує невідомі journal entries. Перед і після першої зміни створюються датовані SQLite snapshots через SQLite backup API; старі файли не видаляються і не перезаписуються. **Поки не завершено Electron API/UI wiring, Windows userData acceptance і wallet trade lifecycle.** Майбутні paper-trade записи мають застосовувати ту саму no-prune snapshot policy до кожної зміни.
