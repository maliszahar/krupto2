# Наступна конкретна задача

1. Провести окреме review ledger API/schema та незалежних golden vectors; підтвердити, що межі масштабу/precision достатні для майбутнього Spot wallet, не послаблюючи strict Decimal.
2. Не підключати ledger до user-facing wallet, доки не визначено verified userData database path, backup/restore policy та acceptance на Windows.
3. Після ledger review перейти до Етапу 04: побудувати окремий fee engine з незалежними expected values із Master Specification cases 01–09, fill-level BNB conversion та комісіями maker/taker. Не використовувати фактичні біржові ставки без джерела/дати.
4. Windows 11 Electron/startup acceptance і Binance live integration лишаються окремими незакритими gates; не оголошувати їх VERIFIED.
5. Окремо отримати/зберегти повний Master Specification V3.0 (69 розділів) і деталізувати traceability; поточний `PROJECT_SPEC.md` є контрольованим скороченням, не повним дослівним архівом.
