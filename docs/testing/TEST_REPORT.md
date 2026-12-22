# Звіт перевірки поточного зрізу

**Дата:** 2026-12-21. Результати отримані в Linux sandbox. Вони не є прийманням Windows і не підтверджують відповідність повній Master Specification.

## Автоматичні перевірки — пройшли

- `npm run typecheck` — успішно.
- `npm test` — успішно: frontend Vitest **5/5**, Node security/orchestration **11/11**.
- `.venv/bin/python -m pytest -q backend/tests` — **47 passed**, включно з 20 ledger tests та security regression tests.
- `npm run build` — успішно; Vite production bundle зібраний.
- `npm audit` — останній попередній прогін показав 0 vulnerabilities; після ledger змін залежності не додавались. Повторити перед релізом.
- `node --check` для Electron, dev/preview/test orchestration і Node security test файлів — успішно у попередньому повному прогоні.
- `python3 scripts/check_requirements.py` — успішно: 99 унікальних ID; IMPLEMENTED 17, TESTED 20, IN_PROGRESS 1, NOT_STARTED 39, DEFERRED 20, BLOCKED 2, VERIFIED 0.
- `git diff --check` — успішно.

## Етап 03 — Ledger

`backend/app/ledger.py` — ізольований SQLite/Decimal double-entry foundation. `backend/tests/test_ledger.py` — 11 passing tests:

- Незалежні зафіксовані golden balances для opening entry та внутрішнього резервування з малою дробовою точністю.
- Перевірки точного Decimal без float, балансу дебет/кредит окремо для кожного активу, природного боку типізованих рахунків.
- Відхилення malformed, zero, negative, non-finite, float, duplicate account/asset і незбалансованих проводок без запису часткового journal.
- Idempotent повтор, конфлікт змісту при повторному ключі та конкурентна спроба з двома SQLite connections.
- Append-only journal/account triggers, відхилення пізнього SQL INSERT у вже закомічений запис, legacy-схема migration зі збереженням committed entries.
- Startup reconciliation відновлює розійдену похідну projection лише з fingerprint-перевіреного журналу; audit використовує консистентний SQLite snapshot і переводить SQLite помилки у структурований негативний результат.
- `balances()` має стабільний sparse-контракт (лише ненульові пари) до/після rebuild; бухгалтерський примітив документовано не як wallet/risk policy.
- Round-trip межових Decimal сум: 60 цілих цифр приймаються після повторного відкриття; `1e60` відхиляється до будь-якого запису.

Це доводить лише поведінку модуля в unit/SQLite тестах. Ledger не підключений до API/UI/userData, не є wallet і не створює ордерів. Backup/restore файлу, Windows ACL, реальне аварійне відновлення та незалежний повний аудит решти 13 карток ще не завершені. Реальні транзакції і реальні кошти відсутні.

## Інші підтверджені кодові перевірки

- Market feed не вигадує event time, malformed числа не перетворюються на нуль; partial snapshots мають окремий degraded стан.
- Electron route/origin helpers, preview без backend proxy, відсутність session token у Renderer та dev server fallback перевіряються тестами.
- Vite fallback port протестовано в sandbox: коли 5173 зайнятий, сервер обрав 5174 та передав той самий loopback origin Electron/CSP. Це не Windows Electron GUI прогін.
- Dev CSP дозволяє Vite React Fast Refresh inline preamble лише на loopback; production CSP не містить `unsafe-inline` чи `unsafe-eval`.
- Табличні `.bat` закінчення CRLF контролюються `.gitattributes` і regression test.

Це автоматичні перевірки коду. Вони **не** доводять фактичне блокування через OS ACL/firewall, поведінку Electron на Windows чи live біржову свіжість.

## Не перевірено / заблоковано

- Binance live: sandbox probe раніше заблокований TLS/SSL EOF. Доступ із ПК користувача та live reconnect не підтверджені.
- Фізична Windows 11: Electron GUI, DPI, `.bat`, процесний нагляд, userData ACL, installer і signed release.
- GPU/CUDA/VRAM/температура, soak/performance.
- Fee engine/BNB, wallet/orders, risk controls, paper execution, backtest, forecasting, ML і будь-яка статистична перевага — не реалізовані.

## Висновок

## Аудиторські регресії — проміжний статус

Незалежна перевірка прикріпленого звіту триває; детальний перелік і межі доказів — `docs/security/AUDIT_REVIEW.md`. У цьому проході виправлено `SEC-1` Host-header guard, `LED-1` append-only вставки у закомічений журнал та межовий дефект `LED-6`; також вимкнено публічний OpenAPI (`SEC-2`). Для `ELC-1` додано random loopback port і process-bound HMAC/PID readiness, але dynamic squatter→Electron IPC PoC лишається `BLOCKED` через уже активний процес на legacy-порту 8765. Решта 17 карток ще не перевірені. Starlette advisory з аудиторського звіту, Windows Electron та Binance live лишаються `UNVERIFIED`.

Stage 03 має **TESTED isolated ledger core**, але не інтегрований застосунок і не VERIFIED target environment. Це частковий технічний результат, не повний аудит і не Master Specification PASS.
