# Наступна конкретна задача

1. Продовжити незалежне review карток `AUDIT_REPORT.md`: MKT-1/2/3/5/6 відтворено та виправлено локально; MKT-4 код реагує на змодельований статусний error, але Binance API контракт лишається UNVERIFIED. Далі перевірити ELC-2/3, SEC-4, UI-1/2/3/5 та завершити фінальне ledger acceptance. Не переходити до Stage 04 чи wallet integration до завершення запланованого review. Не послаблювати strict Decimal.
2. Не підключати ledger до user-facing wallet, доки не визначено verified userData database path, backup/restore policy та acceptance на Windows. Wallet/risk layer окремо має атомарно перевіряти доступні й зарезервовані кошти та allowlist бізнес-операцій: `Ledger.post()` сам по собі не забороняє від'ємні ASSET баланси чи довільний `kind` у дозволеному форматі.
3. Після ledger review перейти до Етапу 04: побудувати окремий fee engine з незалежними expected values із Master Specification cases 01–09, fill-level BNB conversion та комісіями maker/taker. Не використовувати фактичні біржові ставки без джерела/дати.
4. Windows 11 Electron/startup acceptance і Binance live integration лишаються окремими незакритими gates; не оголошувати їх VERIFIED.
5. Окремо отримати/зберегти повний Master Specification V3.0 (69 розділів) і деталізувати traceability; поточний `PROJECT_SPEC.md` є контрольованим скороченням, не повним дослівним архівом.
