const { pathToFileURL } = require('node:url');
const path = require('node:path');
const { createHmac, timingSafeEqual } = require('node:crypto');

// Будь-яка USDT-пара у форматі BTCUSDT (Stage 07 universe): формат узгоджено
// з backend is_usdt_pair() — 2–20 символів A-Z0-9 перед USDT; USDTUSDT окремо
// відхиляється перевірками у wallet/history тілах та самим backend.
const USDT_SYMBOL_SOURCE = '[A-Z0-9]{2,20}USDT';

const ALLOWED_API_ROUTES = [
  /^\/api\/health$/,
  /^\/api\/system\/status$/,
  /^\/api\/system\/selfcheck$/,
  /^\/api\/system\/resources$/, // RES-001 (0.2.16): профіль ресурсів і стан гейта
  /^\/api\/system\/instruments\/status$/, // INSTRUMENT-001 (0.2.17): покриття реєстру
  new RegExp(`^/api/system/instruments/${USDT_SYMBOL_SOURCE}$`), // INSTRUMENT-001: точка в часі символу
  /^\/api\/market\/symbols$/,
  /^\/api\/market\/status$/,
  /^\/api\/market\/prices$/,
  new RegExp(`^/api/market/prices/${USDT_SYMBOL_SOURCE}$`),
  /^\/api\/market\/universe-tickers$/, // 0.1.47: всі USDT-пари, 24г (огляд/фільтри)
  /^\/api\/market\/scanner\?period=(1h|7d|30d)(&refresh=true)?$/, // Stage 09 (0.1.92): зміна за закритими свічками
  new RegExp(`^/api/market/candles/${USDT_SYMBOL_SOURCE}\\?interval=(1m|3m|5m|15m|30m|1h|2h|4h|1d)&limit=([1-9]\\d|[1-4]\\d{2}|500)$`),
  /^\/api\/market\/universe$/,
  /^\/api\/wallet\/status$/,
  /^\/api\/wallet\/environments$/, // WALLET-002 (0.2.18): ізоляція середовищ
  /^\/api\/wallet\/orders$/, // EXEC-001 (0.2.19): формальні стани ордерів
  /^\/api\/wallet\/snapshots$/,
  /^\/api\/wallet\/trades$/,
  /^\/api\/risk\/status$/,
  /^\/api\/protective\/status$/,
  /^\/api\/history\/status$/,
  /^\/api\/history\/parquet\/status$/,
  /^\/api\/history\/dataset\/status$/,
  /^\/api\/history\/per-bar-all\/status$/, // 0.2.35: фоновий масовий прогін
  /^\/api\/predictions\/status$/, // PRED-001 (0.1.81): статус журналу прогнозів
  /^\/api\/predictions\/list\?limit=[1-9]\d{0,2}$/, // PRED-002 (0.1.106): список прогнозів по свічках
  /^\/api\/predictions\/arena$/, // PRED-002 (0.1.110): арена моделей за записаними прогнозами
  /^\/api\/predictions\/joint$/, // DIAG-001n (0.2.84): матриця «модель+монета» (0.2.82); без маршруту Electron відхиляв кожен запит «Цей запит не дозволений» (живий лог 0.2.83)
  /^\/api\/predictions\/experiments$/, // STAT-002 (0.2.12): реєстр експериментів журналу прогонів
  /^\/api\/statistics\/coins$/, // STAT-001 (0.1.93): статистика монет
  /^\/api\/paper-cycle\/status$/, // PAPER-001 (0.1.94): стан автономного paper-циклу
  /^\/api\/recovery\/status$/, // REC-001 (0.2.15): вердикт звірки після відновлення
  // 0.2.59 (аудит за скаргою користувача): маршрути STOR/NOTIFY/FEE/limit-orders
  // додавалися до API без оновлення цього allowlist — через Electron вони
  // відхилялися «Цей запит не дозволений» (поллінг сповіщень сипав у консоль).
  /^\/api\/system\/storage$/, // STOR-001 (0.4.0): звіт диска
  /^\/api\/wallet\/limit-orders$/, // лімітні ордери (0.5.0)
  /^\/api\/wallet\/fee-settings$/, // FEE-001 (0.7.0): режим комісії
  /^\/api\/notifications(\?after_id=\d+(&limit=\d{1,3})?)?$/, // NOTIFY-001 (0.6.0): polling тостів; limit (0.2.89) для історії
  /^\/api\/signals$/, // MY SIGNALS (0.2.89): список сигналів та історія
  /^\/api\/signals\/settings$/, // налаштування сигналів і сповіщень
  /^\/api\/signals\/voting\?symbol=[A-Z0-9]{2,20}&interval=(?:1m|3m|5m)$/, // право голосу моделей
];

// Дозволені POST лише для віртуального paper-гаманця (Stage 05):
// створення рахунку та ручні paper Market купівля/продаж; та модуля
// ризиків (Stage 06): налаштування лімітів і аварійні перемикачі.
// Жодних інших змінних маршрутів через IPC не пропускаємо.
const ALLOWED_POST_API_ROUTES = [
  /^\/api\/wallet\/initialize$/,
  /^\/api\/wallet\/environments\/(futures|experiment|bnb)\/initialize$/, // WALLET-002 (0.2.18)
  /^\/api\/wallet\/trades\/buy$/,
  /^\/api\/wallet\/restore$/,
  /^\/api\/wallet\/trades\/sell$/,
  /^\/api\/risk\/settings$/,
  /^\/api\/risk\/emergency$/,
  /^\/api\/protective\/orders$/,
  /^\/api\/protective\/cancel$/,
  /^\/api\/protective\/evaluate$/,
  /^\/api\/history\/backfill$/,
  /^\/api\/history\/parquet$/,
  /^\/api\/history\/dataset$/,
  /^\/api\/history\/baselines$/,
  /^\/api\/history\/per-bar-all$/, // 0.2.35: старт фонового масового прогону
  /^\/api\/history\/per-bar-all\/cancel$/, // 0.2.35: зупинка масового прогону (порожнє тіло)
  /^\/api\/paper-cycle\/settings$/, // PAPER-001 (0.1.94)
  /^\/api\/paper-cycle\/run-once$/,
  /^\/api\/recovery\/reconcile$/, // REC-001 (0.2.15): повторна звірка (порожнє тіло)
  /^\/api\/system\/resources\/settings$/, // RES-001 (0.2.16): вибір ресурсного профілю
  /^\/api\/system\/instruments\/sync$/, // INSTRUMENT-001 (0.2.17): снапшот exchangeInfo (порожнє тіло)
  /^\/api\/system\/storage\/cleanup$/, // STOR-001 (0.4.0)
  /^\/api\/wallet\/topup$/, // WALLET-001 (0.2.56): поповнення
  /^\/api\/wallet\/reset$/, // WALLET-001 (0.2.57): скидання
  /^\/api\/wallet\/fee-settings$/, // FEE-001 (0.7.0)
  /^\/api\/wallet\/limit-orders$/, // лімітні ордери (0.5.0)
  /^\/api\/wallet\/limit-orders\/evaluate$/,
  /^\/api\/wallet\/limit-orders\/[0-9a-f]{32}\/cancel$/, // id = uuid4().hex
  /^\/api\/notifications\/test$/, // NOTIFY-001 (0.6.0): тестове сповіщення (порожнє тіло)
  /^\/api\/lab\/race$/, // LAB-001 (0.2.64): лабораторія змагань режимів
  /^\/api\/signals\/top$/, // SIG-001 (0.2.66): обʼєднані сигнали топ-монет
  /^\/api\/signals\/settings$/, // MY SIGNALS (0.2.89): поріг голосу та сповіщення сигналів
];

const RISK_EMERGENCY_ACTIONS = new Set([
  'STOP_ENTRIES', 'RESUME_ENTRIES', 'OBSERVATION_ON', 'OBSERVATION_OFF', 'CLOSE_ALL',
]);

// Тіло POST модуля ризиків має містити точно очікувані поля.
function isAllowedRiskPostBody(route, body) {
  if (!body || typeof body !== 'object' || Array.isArray(body)) return false;
  const keys = Object.keys(body).sort().join(',');
  if (route === '/api/risk/settings') {
    return keys === 'correlation_threshold,daily_loss_limit_pct,max_correlated_positions,max_drawdown_pct,max_positions,min_quote_volume_24h,risk_per_trade_pct'
      && isWalletAmount(body.min_quote_volume_24h)
      && isWalletAmount(body.risk_per_trade_pct)
      && isWalletAmount(body.daily_loss_limit_pct)
      && isWalletAmount(body.max_drawdown_pct)
      && isWalletAmount(body.correlation_threshold)
      && Number.isInteger(body.max_positions)
      && body.max_positions >= 1 && body.max_positions <= 20
      && Number.isInteger(body.max_correlated_positions)
      && body.max_correlated_positions >= 0 && body.max_correlated_positions <= 20;
  }
  if (route === '/api/risk/emergency') {
    return keys === 'action' && RISK_EMERGENCY_ACTIONS.has(body.action);
  }
  return false;
}

// Тіло POST захисних ордерів SL/TP (Stage 06 крок 2): точні поля.
function isAllowedProtectivePostBody(route, body) {
  if (!body || typeof body !== 'object' || Array.isArray(body)) return false;
  const keys = Object.keys(body);
  if (route === '/api/protective/orders') {
    const allowedKeys = new Set(['symbol', 'stop_loss_price', 'take_profit_price']);
    if (!keys.includes('symbol') || !keys.every(key => allowedKeys.has(key))) return false;
    if (!('stop_loss_price' in body) && !('take_profit_price' in body)) return false;
    return isUsdtPairSymbol(body.symbol)
      && (body.stop_loss_price === undefined || isWalletAmount(body.stop_loss_price))
      && (body.take_profit_price === undefined || isWalletAmount(body.take_profit_price));
  }
  if (route === '/api/protective/cancel') {
    return keys.length === 1 && keys[0] === 'symbol' && isUsdtPairSymbol(body.symbol);
  }
  if (route === '/api/protective/evaluate') {
    return keys.length === 0;
  }
  return false;
}

const WALLET_SYMBOL_PATTERN = new RegExp(`^${USDT_SYMBOL_SOURCE}$`);

function isUsdtPairSymbol(value) {
  return typeof value === 'string' && value !== 'USDTUSDT' && WALLET_SYMBOL_PATTERN.test(value);
}
const WALLET_AMOUNT_PATTERN = /^\d+(\.\d+)?$/;
const WALLET_KEY_PATTERN = /^[A-Za-z0-9:_-]{1,128}$/;

function isWalletAmount(value) {
  return typeof value === 'string' && value.length <= 40 && WALLET_AMOUNT_PATTERN.test(value);
}

// Тіло POST має містити точно очікувані поля: зайві ключі відхиляються.
function isAllowedWalletPostBody(route, body) {
  if (!body || typeof body !== 'object' || Array.isArray(body)) return false;
  const keys = Object.keys(body).sort().join(',');
  if (route === '/api/wallet/initialize') {
    return keys === 'amount_usdt' && isWalletAmount(body.amount_usdt);
  }
  if (/^\/api\/wallet\/environments\/(futures|experiment|bnb)\/initialize$/.test(route)) {
    // WALLET-002 (0.2.18): лише {amount} сумою-рядком (USDT або BNB за середовищем).
    return keys === 'amount' && isWalletAmount(body.amount);
  }
  if (route === '/api/wallet/trades/buy') {
    // Stage 06 step 2: optional stop_loss_price / take_profit_price levels.
    const allowedKeys = new Set(['amount_usdt', 'idempotency_key', 'symbol', 'stop_loss_price', 'take_profit_price']);
    const presentKeys = Object.keys(body);
    if (!presentKeys.every(key => allowedKeys.has(key))) return false;
    if (!['amount_usdt', 'idempotency_key', 'symbol'].every(key => presentKeys.includes(key))) return false;
    return isUsdtPairSymbol(body.symbol)
      && isWalletAmount(body.amount_usdt)
      && WALLET_KEY_PATTERN.test(body.idempotency_key ?? '')
      && (body.stop_loss_price === undefined || isWalletAmount(body.stop_loss_price))
      && (body.take_profit_price === undefined || isWalletAmount(body.take_profit_price));
  }
  if (route === '/api/wallet/restore') {
    // AUD-10: лише точне імʼя снепшота формату spot-paper-<ts>-<hex>.sqlite3.
    return keys === 'snapshot'
      && typeof body.snapshot === 'string'
      && /^spot-paper-\d{8}T\d{6}\d{6}Z-[0-9a-f]{32}\.sqlite3$/.test(body.snapshot);
  }
  if (route === '/api/wallet/trades/sell') {
    return keys === 'idempotency_key,quantity,symbol'
      && isUsdtPairSymbol(body.symbol)
      && isWalletAmount(body.quantity)
      && WALLET_KEY_PATTERN.test(body.idempotency_key ?? '');
  }
  if (route === '/api/wallet/topup') {
    // WALLET-001 (0.2.56): сума + ідемпотентний ключ.
    return keys === 'amount_usdt,idempotency_key'
      && isWalletAmount(body.amount_usdt)
      && WALLET_KEY_PATTERN.test(body.idempotency_key ?? '');
  }
  if (route === '/api/wallet/reset') {
    // WALLET-001 (0.2.57): лише явне confirm=true + ключ.
    return keys === 'confirm,idempotency_key'
      && body.confirm === true
      && WALLET_KEY_PATTERN.test(body.idempotency_key ?? '');
  }
  if (route === '/api/wallet/fee-settings') {
    // FEE-001 (0.7.0): лише режим USDT|BNB.
    return keys === 'mode' && (body.mode === 'USDT' || body.mode === 'BNB');
  }
  if (route === '/api/notifications/test') {
    // NOTIFY-001 (0.6.0): лише порожнє тіло.
    return keys === '';
  }
  return false;
}

// STOR-001 (0.4.0): очистка — лише булеві apply/include_unpinned_parquet.
const LAB_INTERVALS = new Set(['1m', '3m', '5m', '15m', '1h']);

// LAB-001 (0.2.64): лабораторія змагань — символ/інтервал обовʼязкові,
// бюджет — додатне скінченне число (JSON number) або десятковий рядок,
// горизонт — ціле 1..60; жодних інших полів.
// SIG-001 (0.2.66): топ сигналів — лише інтервал історії та цілий ліміт 1..25.
function isAllowedSignalsPostBody(route, body) {
  if (!body || typeof body !== 'object' || Array.isArray(body)) return false;
  if (route !== '/api/signals/top') return false;
  const keys = Object.keys(body);
  if (!keys.every(key => key === 'interval' || key === 'limit')) return false;
  if (!LAB_INTERVALS.has(body.interval)) return false;
  if ('limit' in body && (!Number.isInteger(body.limit) || body.limit < 1 || body.limit > 25)) return false;
  return true;
}

const SIGNAL_NOTIFY_TYPES = new Set(['new', 'strong', 'strengthened', 'weakened', 'invalidated', 'tp', 'sl', 'completed']);
// MY SIGNALS (0.2.89): тіло налаштувань — поріг 50..95 та лише очікувані прапорці/типи.
function isAllowedSignalSettingsPostBody(route, body) {
  if (!body || typeof body !== 'object' || Array.isArray(body)) return false;
  if (route !== '/api/signals/settings') return false;
  if (!Object.keys(body).every(key => key === 'min_accuracy_pct' || key === 'notifications')) return false;
  if ('min_accuracy_pct' in body
    && (!Number.isInteger(body.min_accuracy_pct) || body.min_accuracy_pct < 50 || body.min_accuracy_pct > 95)) return false;
  if ('notifications' in body) {
    const notifications = body.notifications;
    if (!notifications || typeof notifications !== 'object' || Array.isArray(notifications)) return false;
    if (!Object.keys(notifications).every(key => key === 'enabled' || key === 'sound' || key === 'types')) return false;
    if ('enabled' in notifications && typeof notifications.enabled !== 'boolean') return false;
    if ('sound' in notifications && typeof notifications.sound !== 'boolean') return false;
    if ('types' in notifications) {
      const types = notifications.types;
      if (!types || typeof types !== 'object' || Array.isArray(types)) return false;
      for (const [type, enabled] of Object.entries(types)) {
        if (!SIGNAL_NOTIFY_TYPES.has(type) || typeof enabled !== 'boolean') return false;
      }
    }
  }
  return true;
}

function isAllowedLabPostBody(route, body) {
  if (!body || typeof body !== 'object' || Array.isArray(body)) return false;
  if (route !== '/api/lab/race') return false;
  const keys = Object.keys(body);
  if (!keys.every(key => key === 'symbol' || key === 'interval' || key === 'budget_usdt' || key === 'horizon')) return false;
  if (!isUsdtPairSymbol(body.symbol)) return false;
  if (!LAB_INTERVALS.has(body.interval)) return false;
  if ('budget_usdt' in body) {
    const budget = body.budget_usdt;
    const budgetOk = (typeof budget === 'number' && Number.isFinite(budget) && budget > 0 && budget <= 10000000)
      || isWalletAmount(budget);
    if (!budgetOk) return false;
  }
  if ('horizon' in body && (!Number.isInteger(body.horizon) || body.horizon < 1 || body.horizon > 60)) return false;
  return true;
}

function isAllowedStoragePostBody(route, body) {
  if (!body || typeof body !== 'object' || Array.isArray(body)) return false;
  if (route !== '/api/system/storage/cleanup') return false;
  const keys = Object.keys(body);
  if (!keys.every(key => key === 'apply' || key === 'include_unpinned_parquet')) return false;
  return keys.every(key => typeof body[key] === 'boolean');
}

// Лімітні ордери (0.5.0): створення — BUY із amount_usdt або SELL із quantity
// (рівно одне з двох), ціна й символ — тими самими патернами, що в гаманці;
// evaluate/cancel — лише порожнє тіло.
function isAllowedLimitOrderPostBody(route, body) {
  if (!body || typeof body !== 'object' || Array.isArray(body)) return false;
  if (route === '/api/wallet/limit-orders/evaluate'
      || /^\/api\/wallet\/limit-orders\/[0-9a-f]{32}\/cancel$/.test(route)) {
    return Object.keys(body).length === 0;
  }
  if (route !== '/api/wallet/limit-orders') return false;
  const keys = Object.keys(body);
  const allowed = new Set(['symbol', 'side', 'limit_price', 'amount_usdt', 'quantity']);
  if (!keys.every(key => allowed.has(key))) return false;
  if (!['symbol', 'side', 'limit_price'].every(key => keys.includes(key))) return false;
  if (!isUsdtPairSymbol(body.symbol)) return false;
  if (body.side !== 'BUY' && body.side !== 'SELL') return false;
  if (!isWalletAmount(body.limit_price)) return false;
  if (body.side === 'BUY') {
    return keys.includes('amount_usdt') && !keys.includes('quantity')
      && isWalletAmount(body.amount_usdt);
  }
  return keys.includes('quantity') && !keys.includes('amount_usdt')
    && isWalletAmount(body.quantity);
}

// Тіло POST добору історії (Stage 07) та експорту Parquet (крок 2):
// символ (будь-яка USDT-пара) або ALL + інтервал 1m/3m/5m/15m/1h.
function isAllowedHistoryPostBody(route, body) {
  if (!body || typeof body !== 'object' || Array.isArray(body)) return false;
  if (route !== '/api/history/backfill' && route !== '/api/history/parquet' && route !== '/api/history/dataset' && route !== '/api/history/baselines' && route !== '/api/history/per-bar-all' && route !== '/api/history/per-bar-all/cancel') return false;
  const keys = Object.keys(body).sort().join(',');
  const pairOk = body.symbol === 'ALL' || isUsdtPairSymbol(body.symbol);
  const intervalOk = /^(1m|3m|5m|15m|1h)$/.test(body.interval ?? '');
  if (route === '/api/history/per-bar-all') {
    // 0.2.35: лише інтервал + горизонт 1..60; монет обирає backend із історії.
    return keys === 'horizon,interval' && intervalOk
      && Number.isInteger(body.horizon) && body.horizon >= 1 && body.horizon <= 60;
  }
  if (route === '/api/history/per-bar-all/cancel') {
    return keys === '';
  }
  if (route === '/api/history/baselines') {
    // ML-002/003 (0.1.41–0.1.42): одна монета + інтервал + горизонт 1..60;
    // folds необовʼязковий (0=спліт, 1..12=walk-forward).
    const foldsOk = body.folds === undefined
      || (Number.isInteger(body.folds) && body.folds >= 0 && body.folds <= 12);
    const compareOk = body.compare_horizons === undefined || typeof body.compare_horizons === 'boolean';
    const tripleOk = body.triple_barrier === undefined || typeof body.triple_barrier === 'boolean';
    const perBarOk = body.per_bar_predictions === undefined || typeof body.per_bar_predictions === 'boolean';
    const liveOk = body.live_predictions === undefined || typeof body.live_predictions === 'boolean';
    const tbModelOk = body.triple_barrier_model === undefined || typeof body.triple_barrier_model === 'boolean';
    const liveHistoryOk = body.live_history === undefined || typeof body.live_history === 'boolean';
    const backtestOk = body.backtest === undefined || typeof body.backtest === 'boolean';
    const backtestModelOk = body.backtest_model === undefined || typeof body.backtest_model === 'boolean';
    // BACKTEST-001 (0.1.104): вибір стратегії правила / виду моделі — білі списки.
    const backtestStrategyOk = body.backtest_strategy === undefined
      || body.backtest_strategy === 'momentum' || body.backtest_strategy === 'mean_reversion'
      || body.backtest_strategy === 'rsi_rule';
    const backtestModelKindOk = body.backtest_model_kind === undefined
      || body.backtest_model_kind === 'logistic' || body.backtest_model_kind === 'forest';
    // BACKTEST-003 (0.1.111): бар'єри стоп/тейк — число (0, 50] або відсутні.
    const barrierPctOk = (value) => value === undefined
      || (typeof value === 'number' && Number.isFinite(value) && value > 0 && value <= 50);
    const backtestSlOk = barrierPctOk(body.backtest_stop_loss_pct);
    const backtestTpOk = barrierPctOk(body.backtest_take_profit_pct);
    const keysOk = keys === 'horizon,interval,symbol'
      || keys === 'folds,horizon,interval,symbol'
      || keys === 'compare_horizons,horizon,interval,symbol'
      || keys === 'compare_horizons,folds,horizon,interval,symbol'
      || keys === 'horizon,interval,symbol,triple_barrier'
      || keys === 'folds,horizon,interval,symbol,triple_barrier'
      || keys === 'horizon,interval,per_bar_predictions,symbol'
      || keys === 'folds,horizon,interval,per_bar_predictions,symbol'
      || keys === 'horizon,interval,live_predictions,symbol'
      || keys === 'folds,horizon,interval,live_predictions,symbol'
      || keys === 'horizon,interval,symbol,triple_barrier_model'
      || keys === 'folds,horizon,interval,symbol,triple_barrier_model'
      || keys === 'horizon,interval,live_history,symbol'
      || keys === 'folds,horizon,interval,live_history,symbol'
      || keys === 'backtest,horizon,interval,symbol'
      || keys === 'backtest,folds,horizon,interval,symbol'
      || keys === 'backtest,backtest_strategy,horizon,interval,symbol'
      || keys === 'backtest,backtest_strategy,folds,horizon,interval,symbol'
      || keys === 'backtest_model,horizon,interval,symbol'
      || keys === 'backtest_model,folds,horizon,interval,symbol'
      || keys === 'backtest_model,backtest_model_kind,horizon,interval,symbol'
      || keys === 'backtest_model,backtest_model_kind,folds,horizon,interval,symbol'
      || keys === 'backtest,backtest_stop_loss_pct,backtest_strategy,horizon,interval,symbol'
      || keys === 'backtest,backtest_stop_loss_pct,backtest_strategy,folds,horizon,interval,symbol'
      || keys === 'backtest,backtest_strategy,backtest_take_profit_pct,horizon,interval,symbol'
      || keys === 'backtest,backtest_strategy,backtest_take_profit_pct,folds,horizon,interval,symbol'
      || keys === 'backtest,backtest_stop_loss_pct,backtest_strategy,backtest_take_profit_pct,horizon,interval,symbol'
      || keys === 'backtest,backtest_stop_loss_pct,backtest_strategy,backtest_take_profit_pct,folds,horizon,interval,symbol'
      || keys === 'backtest_model,backtest_model_kind,backtest_stop_loss_pct,horizon,interval,symbol'
      || keys === 'backtest_model,backtest_model_kind,backtest_stop_loss_pct,folds,horizon,interval,symbol'
      || keys === 'backtest_model,backtest_model_kind,backtest_take_profit_pct,horizon,interval,symbol'
      || keys === 'backtest_model,backtest_model_kind,backtest_take_profit_pct,folds,horizon,interval,symbol'
      || keys === 'backtest_model,backtest_model_kind,backtest_stop_loss_pct,backtest_take_profit_pct,horizon,interval,symbol'
      || keys === 'backtest_model,backtest_model_kind,backtest_stop_loss_pct,backtest_take_profit_pct,folds,horizon,interval,symbol';
    return keysOk && compareOk && tripleOk && perBarOk && liveOk && tbModelOk && liveHistoryOk && backtestOk && backtestModelOk && backtestStrategyOk && backtestModelKindOk && backtestSlOk && backtestTpOk
      && isUsdtPairSymbol(body.symbol) && intervalOk && foldsOk
      && Number.isInteger(body.horizon) && body.horizon >= 1 && body.horizon <= 60;
  }
  if (route === '/api/history/dataset') {
    // DATA-003 (0.1.37): точний набір полів; as_of — null або ISO-рядок ≤40 символів.
    return keys === 'as_of,interval,symbol' && pairOk && intervalOk
      && (body.as_of === null
        || (typeof body.as_of === 'string' && body.as_of.length >= 10 && body.as_of.length <= 40));
  }
  return keys === 'interval,symbol' && pairOk && intervalOk;
}

function isAllowedApiRoute(route, method = 'GET') {
  if (typeof route !== 'string') return false;
  if (method === 'GET') return ALLOWED_API_ROUTES.some(pattern => pattern.test(route));
  if (method === 'POST') return ALLOWED_POST_API_ROUTES.some(pattern => pattern.test(route));
  return false;
}

// Тіло paper-циклу (PAPER-001, 0.1.94): точні ключі; run-once — лише {}.
function isAllowedPaperCyclePostBody(route, body) {
  if (!body || typeof body !== 'object' || Array.isArray(body)) return false;
  const keys = Object.keys(body).sort().join(',');
  if (route === '/api/paper-cycle/run-once') return keys === '';
  if (route !== '/api/paper-cycle/settings') return false;
  if (keys !== 'buy_probability,enabled,order_percent,sell_probability') return false;
  const finiteNumber = (value) => typeof value === 'number' && Number.isFinite(value);
  return typeof body.enabled === 'boolean'
    && finiteNumber(body.buy_probability)
    && finiteNumber(body.sell_probability)
    && finiteNumber(body.order_percent);
}

// Тіло звірки (REC-001, 0.2.15): reconcile — лише порожній об'єкт {}.
function isAllowedRecoveryPostBody(route, body) {
  if (!body || typeof body !== 'object' || Array.isArray(body)) return false;
  if (route !== '/api/recovery/reconcile') return false;
  return Object.keys(body).length === 0;
}

// Тіло ресурсного профілю (RES-001, 0.2.16): лише {profile: eco|balanced|full}.
const RESOURCE_PROFILES = new Set(['eco', 'balanced', 'full']);
function isAllowedResourcesPostBody(route, body) {
  if (!body || typeof body !== 'object' || Array.isArray(body)) return false;
  if (route !== '/api/system/resources/settings') return false;
  const keys = Object.keys(body);
  return keys.length === 1 && keys[0] === 'profile' && RESOURCE_PROFILES.has(body.profile);
}

// Тіло синхронізації реєстру (INSTRUMENT-001, 0.2.17): лише порожній об'єкт {}.
function isAllowedInstrumentsPostBody(route, body) {
  if (!body || typeof body !== 'object' || Array.isArray(body)) return false;
  if (route !== '/api/system/instruments/sync') return false;
  return Object.keys(body).length === 0;
}

function isAllowedPostApiRoute(route) {
  return isAllowedApiRoute(route, 'POST');
}

function formatLocalApiError(statusCode, body) {
  if (typeof body?.detail === 'string' && body.detail.trim()) return body.detail;
  if (Array.isArray(body?.detail)) {
    const messages = body.detail
      .map(item => typeof item?.msg === 'string' ? item.msg.trim() : '')
      .filter(Boolean)
      .slice(0, 3);
    if (messages.length) return `Параметри запиту не пройшли перевірку: ${messages.join('; ')}`;
  }
  if (statusCode === 422) return 'Параметри запиту не пройшли перевірку. Перевірте пару та період свічок.';
  return `Локальний сервер повернув помилку (${statusCode}).`;
}

function isAllowedNavigation(url, devOrigin, productionIndexPath) {
  if (typeof url !== 'string') return false;
  if (devOrigin) {
    try { return new URL(url).origin === devOrigin; } catch { return false; }
  }
  return url === pathToFileURL(path.resolve(productionIndexPath)).href;
}

function parseUvicornBoundPort(output) {
  if (typeof output !== 'string') return null;
  const clean = output.replace(/\u001b\[[0-9;]*m/g, '');
  const match = clean.match(/Uvicorn running on http:\/\/127\.0\.0\.1:(\d{1,5})\b/);
  if (!match) return null;
  const port = Number(match[1]);
  return Number.isInteger(port) && port >= 1 && port <= 65535 ? port : null;
}

function buildDevelopmentCsp(devOrigin) {
  const url = new URL(devOrigin);
  if (url.protocol !== 'http:' || url.hostname !== '127.0.0.1') {
    throw new TypeError('Development CSP requires an HTTP 127.0.0.1 origin.');
  }
  // Vite's React Fast Refresh injects an inline preamble in dev only; production CSP stays strict.
  return `default-src 'self'; script-src 'self' 'unsafe-eval' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self' data:; connect-src 'self' ws://${url.host} ${url.origin}`;
}

function readinessMatchesSpawnedProcess(serverPid, parentPids, spawnedPid) {
  const validPid = value => Number.isSafeInteger(value) && value > 0;
  if (!validPid(serverPid) || !validPid(spawnedPid) || !Array.isArray(parentPids) || parentPids.length > 32
    || !parentPids.every(validPid)) return false;
  return serverPid === spawnedPid || parentPids.includes(spawnedPid);
}

function readinessRequestSignature(token, nonce) {
  if (typeof token !== 'string' || token.length < 32 || !/^[0-9a-f]{64}$/.test(nonce)) {
    throw new TypeError('Readiness token and nonce must be valid.');
  }
  return createHmac('sha256', token).update(`request:${nonce}`).digest('hex');
}

function readinessResponseProof(token, nonce, serverPid, parentPids) {
  if (typeof token !== 'string' || token.length < 32 || !/^[0-9a-f]{64}$/.test(nonce)
    || !Number.isSafeInteger(serverPid) || serverPid <= 0
    || !Array.isArray(parentPids) || parentPids.length > 32
    || !parentPids.every(pid => Number.isSafeInteger(pid) && pid > 0)) {
    throw new TypeError('Readiness response fields are invalid.');
  }
  const parentPidsText = parentPids.join(',');
  return createHmac('sha256', token)
    .update(`response:${nonce}:${serverPid}:${parentPidsText}`)
    .digest('hex');
}

function verifyBackendReadiness(body, nonce, token, spawnedPid) {
  if (!body || typeof body !== 'object' || !/^[0-9a-f]{64}$/.test(nonce)) return false;
  const parentPids = body.parent_pids;
  if (!readinessMatchesSpawnedProcess(body.pid, parentPids, spawnedPid)) return false;
  const supplied = typeof body.proof === 'string' && /^[0-9a-f]{64}$/.test(body.proof)
    ? Buffer.from(body.proof, 'hex') : Buffer.alloc(0);
  let expected;
  try {
    expected = Buffer.from(readinessResponseProof(token, nonce, body.pid, parentPids), 'hex');
  } catch {
    return false;
  }
  return supplied.length === expected.length && timingSafeEqual(supplied, expected);
}

function restartDelayMs(attemptIndex) {
  if (!Number.isInteger(attemptIndex) || attemptIndex < 0) throw new RangeError('attemptIndex must be a non-negative integer');
  return Math.min(16000, 1000 * (2 ** attemptIndex));
}

module.exports = { isAllowedApiRoute, isAllowedPostApiRoute, isAllowedWalletPostBody, isAllowedRiskPostBody, isAllowedProtectivePostBody, isAllowedHistoryPostBody, isAllowedPaperCyclePostBody, isAllowedRecoveryPostBody, isAllowedResourcesPostBody, isAllowedInstrumentsPostBody, isAllowedStoragePostBody, isAllowedLimitOrderPostBody, isAllowedLabPostBody, isAllowedSignalsPostBody, isAllowedSignalSettingsPostBody, isAllowedNavigation, restartDelayMs, buildDevelopmentCsp, parseUvicornBoundPort, readinessMatchesSpawnedProcess, readinessRequestSignature, readinessResponseProof, verifyBackendReadiness, formatLocalApiError };
