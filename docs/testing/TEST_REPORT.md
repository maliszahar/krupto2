# Звіт перевірки remediation-зрізу

**Дата:** 2026-12-21. Результати нижче отримані в Linux sandbox. Вони не є прийманням Windows, не доводять доступ до Binance live і не підтверджують відповідність повній Master Specification.

## Автоматичні перевірки — пройшли

- `npm run typecheck` — успішно.
- `npm test` — успішно: frontend Vitest **5/5**, Node security/orchestration **9/9**. Тепер runner явно розділяє ці два набори, щоб Vitest не збирав Node `node:test` suite.
- `.venv/bin/python -m pytest -q backend/tests` — **24 passed**. Покриття включає malformed Decimal/JSON, Binance payload/market invariants, freshness/stale/recovery/aggregate states, API security, routes, requirement matrix summary та CRLF для Windows `.bat`.
- `npm run build` — успішно; Vite production bundle зібраний.
- `npm audit` — **0 vulnerabilities** у цьому прогоні; це не гарантія майбутнього.
- `node --check` для Electron, dev/preview/test orchestration і Node security test файлів — успішно.
- `python3 scripts/check_requirements.py` — успішно: 99 унікальних ID; IMPLEMENTED 17, TESTED 17, IN_PROGRESS 1, NOT_STARTED 42, DEFERRED 20, BLOCKED 2, VERIFIED 0.
- `git diff --check` — успішно.

## Що ці тести підтверджують у коді

- Ticker/book event time не вигадується з 24h close time: `event_time_ms: null`, local receive time відокремлений, UI не називає невідомий event time підтвердженим live.
- Некоректні/нефінітні/поза межами Decimal значення відхиляються, а не конвертуються в нуль.
- Batch quote snapshot позначає частковий/неякісний результат як DEGRADED/DISCONNECTED; невдалий цикл не заважає наступному recovery.
- Electron security helpers мають тести на API allowlist, точний origin, bundled URL, обмежений restart backoff, preview без backend proxy та відсутність токена в Renderer bridge. Dev CSP дозволяє inline React Fast Refresh preamble лише для loopback Vite; production CSP лишається без `unsafe-inline` та `unsafe-eval`.
- Dev launcher запускає Electron JS CLI без `.cmd` через shell; regression test із кореневим шляхом, що містить пробіли, підтверджує формування аргументів без split. Vite fallback port протестовано в sandbox: при зайнятому 5173 сервер автоматично запустився на 5174, URL передається Electron, CSP формується для того самого loopback origin. Це не фактичний Windows runtime прогін.
- Статус матриці перевіряється автоматично; summary має 0 VERIFIED.
- Per-coin freshness label скорочений до «Час події невідомий»; повне застереження доступне через tooltip і пояснювальну примітку графіка, без обрізаного повтору тексту.

Це автоматичні локальні перевірки та огляд коду. Вони **не** доводять фактичне блокування через OS firewall/ACL, поведінку запущеного Electron, безпеку runtime у Windows чи live біржову свіжість.

## Не перевірено / заблоковано

- Binance live integration: sandbox probe заблокований TLS/SSL EOF. П'ять live котирувань, доступ із країни/мережі користувача та реальне reconnect не підтверджені.
- Electron executable/runtime: binary раніше не завантажився через TLS certificate verification. Чинний код перевірений тестами/синтаксисом, але GUI не запускався.
- Windows 11 GUI, DPI, `.bat` сценарії, процесний нагляд у реальному OS, userData ACL, installer та signed release.
- GPU/CUDA/VRAM/температура, довготривалі навантаження/performance.
- Будь-які ledger, фінансові обчислення, paper trading, risk controls, backtest, прогнозування чи статистична перевага — ці компоненти ще не реалізовані й не тестувалися.

## Висновок

Локальний кодовий зріз проходить build, типізацію та зазначені unit/security тести. Це **частковий технічний прогрес**, не повний аудит і не Master Specification PASS. До фактичного Electron/Windows та дозволеного Binance інтеграційного прогону статус VERIFIED не присвоювати.
