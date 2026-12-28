import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import http from 'node:http';
import { EventEmitter } from 'node:events';
import { PassThrough } from 'node:stream';
import { createRequire } from 'node:module';
import { createServer } from 'vite';
import { buildDevCommands, buildViteServerOptions, getLocalDevUrl } from '../scripts/dev-config.mjs';

const require = createRequire(import.meta.url);
const { isAllowedApiRoute, isAllowedPostApiRoute, isAllowedWalletPostBody, isAllowedRiskPostBody, isAllowedProtectivePostBody, isAllowedHistoryPostBody, isAllowedPaperCyclePostBody, isAllowedSignalSettingsPostBody, isAllowedStoragePostBody, isAllowedLimitOrderPostBody, isAllowedNavigation, restartDelayMs, buildDevelopmentCsp, parseUvicornBoundPort, readinessMatchesSpawnedProcess, readinessRequestSignature, readinessResponseProof, verifyBackendReadiness, formatLocalApiError } = require('../desktop/security.cjs');
const { requestLocalBackend } = require('../desktop/local-backend.cjs');
const { registerSingleInstance } = require('../desktop/single-instance.cjs');
const { waitForBoundPort } = require('../desktop/process-ready.cjs');
const { createFailureThresholdMonitor } = require('../desktop/backend-watchdog.cjs');

test('candle HTTP operation budget is shorter than Electron IPC timeout', () => {
  const main = fs.readFileSync(new URL('../desktop/main.cjs', import.meta.url), 'utf8');
  const market = fs.readFileSync(new URL('../backend/app/market.py', import.meta.url), 'utf8');
  assert.match(main, /BACKEND_API_REQUEST_TIMEOUT_MS = 8000/);
  assert.match(main, /BACKEND_LONG_API_REQUEST_TIMEOUT_MS = 15 \* 60 \* 1000/);
  assert.match(main, /timeoutMs: apiTimeoutForRoute\(route\)|timeoutMs,\n/);
  // 0.2.37: інтерактивні маршрути — 30 с; heartbeat — 5 с (не рестартувати
  // живий backend під фоновим прогоном).
  assert.match(main, /BACKEND_INTERACTIVE_TIMEOUT_MS = 30 \* 1000/);
  assert.match(main, /BACKEND_HEARTBEAT_TIMEOUT_MS = 15000/);
  // 0.2.70: стартовий бюджет оболонки — 60 с і на bind, і на readiness
  // (10 с на машині користувача вбивав живий старт, лог 0.2.69).
  assert.match(main, /waitForBackend\(child, token, port, timeoutMs = 60000\)/);
  assert.match(fs.readFileSync(new URL('../desktop/process-ready.cjs', import.meta.url), 'utf8'), /waitForBoundPort\(child, timeoutMs = 60000\)/);
  assert.match(main, /waitForBackendAvailable/);
  assert.match(main, /Local backend timeout: route=\$\{route\}/);
  assert.match(main, /'\/api\/history\/dataset'/);
  assert.match(main, /'\/api\/history\/parquet'/);
  // 0.2.29: статуси сховищ і самоперевірка при сотнях серій можуть іти
  // довше за 8 с на холодному кеші контрольних сум — довгий тайм-аут.
  assert.match(main, /'\/api\/history\/status'/);
  assert.match(main, /'\/api\/history\/parquet\/status'/);
  assert.match(main, /'\/api\/history\/dataset\/status'/);
  assert.match(main, /'\/api\/system\/selfcheck'/);
  assert.match(main, /'\/api\/statistics\/coins'/);
  // DIAG-001n (0.2.84): joint/experiments — довгий бюджет і велика відповідь;
  // стандартні 30 с / 512 КБ рвалися на повному універсі (живий лог 0.2.83).
  assert.match(main, /'\/api\/predictions\/joint'/);
  assert.match(main, /'\/api\/predictions\/experiments'/);
  assert.match(main, /predictions\/joint.*64 \* 1024 \* 1024/s);
  assert.match(main, /Local backend response too large: route=\$\{route\}/);
  assert.match(main, /Local backend rejected route:/);
  assert.match(main, /'\/api\/predictions\/status'/);
  assert.match(main, /'\/api\/predictions\/arena'/);
  assert.match(main, /'\/api\/wallet\/trades'/);
  assert.match(main, /'\/api\/signals\/voting'/);
  assert.match(main, /isAllowedSignalSettingsPostBody/);
  // 0.2.69: SIG-001 скан топ-сигналів тренує моделі по монетах; 8 с IPC-тайм-ауту
  // рвав запит на машині користувача (лог 0.2.68) — маршрут довгий.
  assert.match(main, /'\/api\/signals\/top'/);
  // 0.2.71: поллінг сповіщень — інтерактивний бюджет 30 с (був спам 8-с тайм-аутів
  // під тренуванням); звіт сховища — довгий маршрут.
  assert.match(main, /'\/api\/notifications',/);
  assert.match(main, /'\/api\/system\/storage',/);
  assert.match(main, /'\/api\/system\/storage\/cleanup',/);
  // 0.2.72: старт масового тренування, лабораторія та ручний paper-прохід —
  // довгі маршрути (8-секундний бюджет рвав їх під навантаженням).
  assert.match(main, /'\/api\/history\/per-bar-all',/);
  assert.match(main, /'\/api\/lab\/race',/);
  assert.match(main, /'\/api\/paper-cycle\/run-once',/);
  // 0.2.30: папка даних біля програми — вказівник data-folder.txt + env у backend.
  assert.match(main, /data-folder\.txt/);
  assert.match(main, /CRYPTO_AI_SCALPER_DATA_DIR: dataDirInfo\(\)\.current/);
  assert.match(main, /ipcMain\.handle\('data-dir:migrate'/);
  // 0.2.60: wallet:post отримав чисті помилки без стек-трейсу, як market:get (0.2.46).
  assert.equal(main.split('clean.stack = message').length - 1, 2);
  const preload = fs.readFileSync(new URL('../desktop/preload.cjs', import.meta.url), 'utf8');
  assert.match(preload, /migrateDataDir/);
  // 0.2.31: саму папку програми перенаправляємо в підпапку data.
  assert.match(main, /sameFsPath\(target, info\.programDir\)/);
  // 0.2.44: бюджет свічок піднято 6.5 -> 10 с (стабільність під фоновим
  // тренуванням); свічки йдуть інтерактивним маршрутом 30 с, тож запас
  // для контрольної HTTP-помилки лишається втричі.
  assert.match(market, /CANDLE_OPERATION_BUDGET_SECONDS = 10\.0/);
  assert.ok(10000 < 30000, 'the backend deadline must leave time for its controlled HTTP error to reach Electron');
});

test('local backend requests connect directly to loopback and parse bounded JSON responses', async () => {
  const server = http.createServer((request, response) => {
    if (request.url === '/plain-text-error') {
      response.writeHead(500, { 'content-type': 'text/plain' });
      response.end('Internal Server Error');
      return;
    }
    if (request.url === '/large') {
      response.writeHead(200, { 'content-type': 'application/json' });
      response.end(JSON.stringify({ payload: 'x'.repeat(120_000) }));
      return;
    }
    if (request.url === '/api/system/readiness?nonce=abc') {
      assert.equal(request.headers['x-readiness-signature'], 'test-signature');
    } else {
      assert.equal(request.url, '/api/system/readiness');
    }
    response.writeHead(200, { 'content-type': 'application/json' });
    response.end(JSON.stringify({ pid: 1234, proof: 'test-proof' }));
  });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  const { port } = server.address();
  const oldHttpProxy = process.env.HTTP_PROXY;
  const oldNoProxy = process.env.NO_PROXY;
  process.env.HTTP_PROXY = 'http://127.0.0.1:1';
  process.env.NO_PROXY = '';
  try {
    const result = await requestLocalBackend(port, '/api/system/readiness?nonce=abc', {
      headers: { 'x-readiness-signature': 'test-signature' },
    });
    assert.deepEqual(result, { statusCode: 200, body: { pid: 1234, proof: 'test-proof' } });
    const large = await requestLocalBackend(port, '/large');
    assert.equal(large.body.payload.length, 120_000);
    await assert.rejects(requestLocalBackend(port, '//attacker.invalid/path'), TypeError);
    await assert.rejects(requestLocalBackend(port, '/api/system/readiness', { maxResponseBytes: 2 }));
    // 0.1.43: plain-text 500 must surface HTTP status + body snippet, not a bare parse error.
    await assert.rejects(requestLocalBackend(port, '/plain-text-error'), /HTTP 500.*Internal Server Error/);
  } finally {
    if (oldHttpProxy === undefined) delete process.env.HTTP_PROXY;
    else process.env.HTTP_PROXY = oldHttpProxy;
    if (oldNoProxy === undefined) delete process.env.NO_PROXY;
    else process.env.NO_PROXY = oldNoProxy;
    await new Promise(resolve => server.close(resolve));
  }
});

test('single-instance lock prevents a second Main process and focuses the owner on relaunch', () => {
  const secondaryEvents = [];
  let quitCalls = 0;
  const lockedApp = {
    requestSingleInstanceLock: () => false,
    quit: () => { quitCalls += 1; },
    on: (event, handler) => secondaryEvents.push([event, handler]),
  };
  assert.equal(registerSingleInstance(lockedApp, () => {}), false);
  assert.equal(quitCalls, 1);
  assert.equal(secondaryEvents.length, 0);

  let focused = 0;
  const ownerEvents = [];
  const ownerApp = {
    requestSingleInstanceLock: () => true,
    quit: () => { quitCalls += 1; },
    on: (event, handler) => ownerEvents.push([event, handler]),
  };
  assert.equal(registerSingleInstance(ownerApp, () => { focused += 1; }), true);
  assert.equal(ownerEvents[0][0], 'second-instance');
  ownerEvents[0][1]();
  assert.equal(focused, 1);

  const main = fs.readFileSync(new URL('../desktop/main.cjs', import.meta.url), 'utf8');
  assert.match(main, /registerSingleInstance\(app/);
  assert.match(main, /Secondary Main process rejected by single-instance lock; exiting/);
  assert.match(main, /if \(ownsSingleInstanceLock\)\s*\{\s*app\.whenReady\(\)/);
  assert.doesNotMatch(main, /tokenPath|session\.token|writeFileSync\(.*token/i);
});

test('startup readiness rejects spawn errors and early child exits without waiting for the port timeout', async () => {
  const child = new EventEmitter();
  child.stdout = new PassThrough();
  child.stderr = new PassThrough();
  child.exitCode = null;
  const spawnFailure = waitForBoundPort(child, 2000);
  const missingPython = Object.assign(new Error('spawn python ENOENT'), { code: 'ENOENT' });
  child.emit('error', missingPython);
  await assert.rejects(spawnFailure, error => error.code === 'ENOENT');
  assert.equal(child.listenerCount('error'), 0);

  const exited = new EventEmitter();
  exited.stdout = new PassThrough();
  exited.stderr = new PassThrough();
  exited.exitCode = null;
  const earlyExit = waitForBoundPort(exited, 2000);
  exited.emit('exit', 7, null);
  await assert.rejects(earlyExit, error => error.code === 'BACKEND_EXIT_BEFORE_BIND' && error.message.includes('code=7'));
  assert.equal(exited.listenerCount('exit'), 0);

  const ready = new EventEmitter();
  ready.stdout = new PassThrough();
  ready.stderr = new PassThrough();
  ready.exitCode = null;
  const bound = waitForBoundPort(ready, 2000);
  ready.stdout.write('INFO: Uvicorn running on http://127.0.0.1:43127');
  assert.equal(await bound, 43127);
});

test('only documented read-only market API routes pass the Electron allowlist', () => {
  assert.equal(isAllowedApiRoute('/api/market/prices'), true);
  assert.equal(isAllowedApiRoute('/api/market/prices/BTCUSDT'), true);
  assert.equal(isAllowedApiRoute('/api/market/candles/ETHUSDT?interval=1m&limit=90'), true);
  assert.equal(isAllowedApiRoute('/api/market/candles/ETHUSDT?interval=1m&limit=10'), true);
  assert.equal(isAllowedApiRoute('/api/market/candles/ETHUSDT?interval=1m&limit=500'), true);
  for (const limit of ['000', '5', '9', '501', '999', '010']) {
    assert.equal(isAllowedApiRoute(`/api/market/candles/ETHUSDT?interval=1m&limit=${limit}`), false, `limit=${limit}`);
  }
  assert.equal(isAllowedApiRoute('/api/orders'), false);
  // Stage 07 universe: будь-яка USDT-пара проходить форматний гейт IPC;
  // невалідний формат і не-USDT пари відхиляються.
  assert.equal(isAllowedApiRoute('/api/market/prices/SCAMUSDT'), true);
  assert.equal(isAllowedApiRoute('/api/market/prices/NEWCOINUSDT'), true);
  assert.equal(isAllowedApiRoute('/api/market/prices/BTCUSD'), false);
  assert.equal(isAllowedApiRoute('/api/market/prices/btcusdt'), false);
  assert.equal(isAllowedApiRoute('/api/market/universe'), true);
  assert.equal(isAllowedApiRoute('/api/market/candles/NEWCOINUSDT?interval=5m&limit=100'), true);
  assert.equal(isAllowedApiRoute('http://127.0.0.1:8765/api/system/status'), false);
  assert.equal(isAllowedApiRoute('/api/system/selfcheck'), true);
  assert.equal(isAllowedApiRoute('/api/predictions/status'), true);
  assert.equal(isAllowedApiRoute('/api/predictions/status', 'POST'), false);
  // PRED-002 (0.1.106): список прогнозів — GET із числовим limit.
  assert.equal(isAllowedApiRoute('/api/predictions/list?limit=100'), true);
  assert.equal(isAllowedApiRoute('/api/predictions/list?limit=500'), true);
  assert.equal(isAllowedApiRoute('/api/predictions/list'), false);
  assert.equal(isAllowedApiRoute('/api/predictions/list?limit=1000'), false);
  assert.equal(isAllowedApiRoute('/api/predictions/list?limit=100', 'POST'), false);
  // PRED-002 (0.1.110): арена моделей — GET без параметрів.
  assert.equal(isAllowedApiRoute('/api/predictions/arena'), true);
  assert.equal(isAllowedApiRoute('/api/predictions/arena', 'POST'), false);
  // DIAG-001n (0.2.84): joint-матриця (0.2.82) була відсутня в allowlist —
  // Electron відхиляв кожен запит «Цей запит не дозволений» (живий лог 0.2.83).
  assert.equal(isAllowedApiRoute('/api/predictions/joint'), true);
  assert.equal(isAllowedApiRoute('/api/predictions/joint', 'POST'), false);
  assert.equal(isAllowedApiRoute('/api/predictions/joint/extra'), false);
  // STAT-002 (0.2.12): реєстр експериментів — GET без параметрів, лише цей шлях.
  assert.equal(isAllowedApiRoute('/api/predictions/experiments'), true);
  assert.equal(isAllowedApiRoute('/api/predictions/experiments', 'POST'), false);
  assert.equal(isAllowedApiRoute('/api/predictions/experiments/extra'), false);
  assert.equal(isAllowedPostApiRoute('/api/system/selfcheck'), false);
  assert.equal(isAllowedApiRoute('/api/wallet/status'), true);
  // 0.2.59 (аудит за скаргою користувача): allowlist відставав від API —
  // storage/limit-orders/notifications/fee-settings через Electron
  // відхилялися «Цей запит не дозволений».
  assert.equal(isAllowedApiRoute('/api/notifications'), true);
  assert.equal(isAllowedApiRoute('/api/notifications?after_id=42'), true);
  assert.equal(isAllowedApiRoute('/api/notifications?after_id=x'), false);
  assert.equal(isAllowedApiRoute('/api/notifications', 'POST'), false);
  assert.equal(isAllowedApiRoute('/api/notifications?after_id=0&limit=200'), true);
  // MY SIGNALS (0.2.89): список сигналів, налаштування та право голосу.
  assert.equal(isAllowedApiRoute('/api/signals'), true);
  assert.equal(isAllowedApiRoute('/api/signals/settings'), true);
  assert.equal(isAllowedApiRoute('/api/signals/voting?symbol=BTCUSDT&interval=1m'), true);
  assert.equal(isAllowedApiRoute('/api/signals/voting?symbol=BTCUSDT&interval=15m'), false);
  assert.equal(isAllowedApiRoute('/api/signals/settings', 'POST'), true);
  assert.equal(isAllowedSignalSettingsPostBody('/api/signals/settings', {min_accuracy_pct: 70}), true);
  assert.equal(isAllowedSignalSettingsPostBody('/api/signals/settings', {min_accuracy_pct: 49}), false);
  assert.equal(isAllowedSignalSettingsPostBody('/api/signals/settings', {notifications: {enabled: false, types: {tp: false}}}), true);
  assert.equal(isAllowedSignalSettingsPostBody('/api/signals/settings', {notifications: {types: {bogus: true}}}), false);
  assert.equal(isAllowedSignalSettingsPostBody('/api/signals/settings', {evil: 1}), false);
  assert.equal(isAllowedApiRoute('/api/wallet/fee-settings'), true);
  assert.equal(isAllowedApiRoute('/api/system/storage'), true);
  assert.equal(isAllowedApiRoute('/api/wallet/limit-orders'), true);
  assert.equal(isAllowedPostApiRoute('/api/notifications/test'), true);
  assert.equal(isAllowedPostApiRoute('/api/wallet/fee-settings'), true);
  assert.equal(isAllowedPostApiRoute('/api/wallet/topup'), true);
  assert.equal(isAllowedPostApiRoute('/api/wallet/reset'), true);
  assert.equal(isAllowedPostApiRoute('/api/system/storage/cleanup'), true);
  assert.equal(isAllowedPostApiRoute('/api/wallet/limit-orders'), true);
  assert.equal(isAllowedPostApiRoute('/api/wallet/limit-orders/evaluate'), true);
  assert.equal(isAllowedPostApiRoute(`/api/wallet/limit-orders/${'a'.repeat(32)}/cancel`), true);
  assert.equal(isAllowedPostApiRoute('/api/wallet/limit-orders/BTCUSDT/cancel'), false);
  assert.equal(isAllowedPostApiRoute('/api/wallet/reset'), true);
  assert.equal(isAllowedApiRoute('/api/wallet/reset'), false); // скидання — лише POST
});

test('the only POSTs allowed through Electron IPC are virtual wallet routes', () => {
  assert.equal(isAllowedPostApiRoute('/api/wallet/initialize'), true);
  assert.equal(isAllowedPostApiRoute('/api/wallet/trades/buy'), true);
  assert.equal(isAllowedPostApiRoute('/api/wallet/trades/sell'), true);
  assert.equal(isAllowedApiRoute('/api/wallet/initialize', 'POST'), true);
  // Same paths with the wrong method, and every other POST, stay blocked.
  assert.equal(isAllowedApiRoute('/api/wallet/initialize'), false);
  assert.equal(isAllowedApiRoute('/api/wallet/trades/buy'), false);
  assert.equal(isAllowedPostApiRoute('/api/wallet/status'), false);
  // Історія угод (0.1.28): лише читання GET, POST заборонено.
  assert.equal(isAllowedApiRoute('/api/wallet/trades'), true);
  assert.equal(isAllowedPostApiRoute('/api/wallet/trades'), false);
  assert.equal(isAllowedPostApiRoute('/api/market/prices'), false);
  assert.equal(isAllowedPostApiRoute('/api/orders'), false);
  assert.equal(isAllowedApiRoute('/api/wallet/initialize?amount=1000', 'POST'), false);
  assert.equal(isAllowedApiRoute('/api/wallet/initialize', 'DELETE'), false);
});

test('wallet POST bodies must contain exactly the expected fields', () => {
  assert.equal(isAllowedWalletPostBody('/api/wallet/initialize', { amount_usdt: '1000' }), true);
  assert.equal(isAllowedWalletPostBody('/api/wallet/trades/buy', { symbol: 'BTCUSDT', amount_usdt: '100', idempotency_key: 'k-1' }), true);
  assert.equal(isAllowedWalletPostBody('/api/wallet/trades/sell', { symbol: 'ETHUSDT', quantity: '0.5', idempotency_key: 'k-2' }), true);
  assert.equal(isAllowedWalletPostBody('/api/wallet/trades/buy', { symbol: 'DOGEUSDT', amount_usdt: '100', idempotency_key: 'k-1' }), true); // Stage 07: будь-яка USDT-пара
  assert.equal(isAllowedWalletPostBody('/api/wallet/trades/buy', { symbol: 'DOGE', amount_usdt: '100', idempotency_key: 'k-1' }), false);
  assert.equal(isAllowedWalletPostBody('/api/wallet/trades/buy', { symbol: 'USDTUSDT', amount_usdt: '100', idempotency_key: 'k-1' }), false);
  assert.equal(isAllowedWalletPostBody('/api/wallet/trades/buy', { symbol: 'BTCUSDT', amount_usdt: '100', idempotency_key: 'k-1', admin: true }), false);
  // Stage 06 крок 2: купівля може нести необов'язкові рівні SL/TP.
  assert.equal(isAllowedWalletPostBody('/api/wallet/trades/buy', { symbol: 'BTCUSDT', amount_usdt: '100', idempotency_key: 'k-1', stop_loss_price: '99000' }), true);
  assert.equal(isAllowedWalletPostBody('/api/wallet/trades/buy', { symbol: 'BTCUSDT', amount_usdt: '100', idempotency_key: 'k-1', stop_loss_price: '99000', take_profit_price: '101000' }), true);
  assert.equal(isAllowedWalletPostBody('/api/wallet/trades/buy', { symbol: 'BTCUSDT', amount_usdt: '100', idempotency_key: 'k-1', stop_loss_price: '9.9e4' }), false);
  assert.equal(isAllowedWalletPostBody('/api/wallet/trades/buy', { symbol: 'BTCUSDT', amount_usdt: '100', idempotency_key: 'k-1', stop_loss_price: 99000 }), false);
  assert.equal(isAllowedWalletPostBody('/api/wallet/trades/sell', { symbol: 'BTCUSDT', quantity: '0.5', idempotency_key: 'k-1', stop_loss_price: '99000' }), false);
  assert.equal(isAllowedWalletPostBody('/api/wallet/trades/sell', { symbol: 'BTCUSDT', quantity: '1e3', idempotency_key: 'k-1' }), false);
  assert.equal(isAllowedWalletPostBody('/api/wallet/trades/sell', { symbol: 'BTCUSDT', quantity: '0.5', idempotency_key: 'bad key' }), false);
  assert.equal(isAllowedWalletPostBody('/api/wallet/initialize', { amount_usdt: 1000 }), false);
  assert.equal(isAllowedWalletPostBody('/api/orders', { amount_usdt: '1000' }), false);
  assert.equal(isAllowedWalletPostBody('/api/wallet/trades/buy', null), false);
  // WALLET-001 (0.2.56/0.2.57) + FEE-001 + NOTIFY-001 тіла (0.2.59):
  assert.equal(isAllowedWalletPostBody('/api/wallet/topup', { amount_usdt: '500', idempotency_key: 't-1' }), true);
  assert.equal(isAllowedWalletPostBody('/api/wallet/topup', { amount_usdt: '-5', idempotency_key: 't-1' }), false);
  assert.equal(isAllowedWalletPostBody('/api/wallet/topup', { amount_usdt: '500' }), false);
  assert.equal(isAllowedWalletPostBody('/api/wallet/reset', { confirm: true, idempotency_key: 'r-1' }), true);
  assert.equal(isAllowedWalletPostBody('/api/wallet/reset', { confirm: false, idempotency_key: 'r-1' }), false);
  assert.equal(isAllowedWalletPostBody('/api/wallet/fee-settings', { mode: 'BNB' }), true);
  assert.equal(isAllowedWalletPostBody('/api/wallet/fee-settings', { mode: 'EUR' }), false);
  assert.equal(isAllowedWalletPostBody('/api/notifications/test', {}), true);
  assert.equal(isAllowedWalletPostBody('/api/notifications/test', { x: 1 }), false);
});

test('storage cleanup and limit-order POST bodies are tightly shaped (0.2.59)', () => {
  assert.equal(isAllowedStoragePostBody('/api/system/storage/cleanup', {}), true);
  assert.equal(isAllowedStoragePostBody('/api/system/storage/cleanup', { apply: true }), true);
  assert.equal(isAllowedStoragePostBody('/api/system/storage/cleanup', { apply: true, include_unpinned_parquet: false }), true);
  assert.equal(isAllowedStoragePostBody('/api/system/storage/cleanup', { apply: 'yes' }), false);
  assert.equal(isAllowedStoragePostBody('/api/system/storage/cleanup', { apply: true, evil: 1 }), false);
  assert.equal(isAllowedStoragePostBody('/api/system/storage', {}), false);
  assert.equal(isAllowedLimitOrderPostBody('/api/wallet/limit-orders', { symbol: 'BTCUSDT', side: 'BUY', limit_price: '90000', amount_usdt: '100' }), true);
  assert.equal(isAllowedLimitOrderPostBody('/api/wallet/limit-orders', { symbol: 'BTCUSDT', side: 'SELL', limit_price: '90000', quantity: '0.5' }), true);
  assert.equal(isAllowedLimitOrderPostBody('/api/wallet/limit-orders', { symbol: 'BTCUSDT', side: 'BUY', limit_price: '90000', amount_usdt: '100', quantity: '1' }), false);
  assert.equal(isAllowedLimitOrderPostBody('/api/wallet/limit-orders', { symbol: 'BTCUSDT', side: 'HOLD', limit_price: '90000', amount_usdt: '100' }), false);
  assert.equal(isAllowedLimitOrderPostBody('/api/wallet/limit-orders', { symbol: 'BTC', side: 'BUY', limit_price: '90000', amount_usdt: '100' }), false);
  assert.equal(isAllowedLimitOrderPostBody('/api/wallet/limit-orders/evaluate', {}), true);
  assert.equal(isAllowedLimitOrderPostBody('/api/wallet/limit-orders/evaluate', { x: 1 }), false);
  assert.equal(isAllowedLimitOrderPostBody(`/api/wallet/limit-orders/${'a'.repeat(32)}/cancel`, {}), true);
  assert.equal(isAllowedLimitOrderPostBody(`/api/wallet/limit-orders/${'a'.repeat(32)}/cancel`, { force: true }), false);
});

test('risk routes (Stage 06) are the only additional POSTs through Electron IPC', () => {
  assert.equal(isAllowedApiRoute('/api/risk/status'), true);
  assert.equal(isAllowedPostApiRoute('/api/risk/settings'), true);
  assert.equal(isAllowedPostApiRoute('/api/risk/emergency'), true);
  assert.equal(isAllowedPostApiRoute('/api/risk/status'), false);
  assert.equal(isAllowedApiRoute('/api/risk/settings'), false);
  assert.equal(isAllowedPostApiRoute('/api/risk/orders'), false);
});

test('risk POST bodies must contain exactly the expected fields', () => {
  const settings = { risk_per_trade_pct: '0.005', daily_loss_limit_pct: '0.02', max_drawdown_pct: '0.10', max_positions: 3, min_quote_volume_24h: '1000000', correlation_threshold: '0.80', max_correlated_positions: 1 };
  assert.equal(isAllowedRiskPostBody('/api/risk/settings', settings), true);
  assert.equal(isAllowedRiskPostBody('/api/risk/settings', { ...settings, max_positions: 0 }), false);
  assert.equal(isAllowedRiskPostBody('/api/risk/settings', { ...settings, max_positions: 21 }), false);
  assert.equal(isAllowedRiskPostBody('/api/risk/settings', { ...settings, max_positions: 2.5 }), false);
  assert.equal(isAllowedRiskPostBody('/api/risk/settings', { ...settings, risk_per_trade_pct: '1e-2' }), false);
  assert.equal(isAllowedRiskPostBody('/api/risk/settings', { ...settings, min_quote_volume_24h: '0' }), true);
  assert.equal(isAllowedRiskPostBody('/api/risk/settings', { ...settings, min_quote_volume_24h: '-5' }), false);
  assert.equal(isAllowedRiskPostBody('/api/risk/settings', { ...settings, min_quote_volume_24h: '1.5e6' }), false);
  assert.equal(isAllowedRiskPostBody('/api/risk/settings', { ...settings, correlation_threshold: '0' }), true);
  assert.equal(isAllowedRiskPostBody('/api/risk/settings', { ...settings, correlation_threshold: '-0.5' }), false);
  assert.equal(isAllowedRiskPostBody('/api/risk/settings', { ...settings, correlation_threshold: '8e-1' }), false);
  assert.equal(isAllowedRiskPostBody('/api/risk/settings', { ...settings, max_correlated_positions: 0 }), true);
  assert.equal(isAllowedRiskPostBody('/api/risk/settings', { ...settings, max_correlated_positions: 21 }), false);
  assert.equal(isAllowedRiskPostBody('/api/risk/settings', { ...settings, max_correlated_positions: -1 }), false);
  assert.equal(isAllowedRiskPostBody('/api/risk/settings', { ...settings, max_correlated_positions: 1.5 }), false);
  assert.equal(isAllowedRiskPostBody('/api/risk/settings', { ...settings, admin: true }), false);
  assert.equal(isAllowedRiskPostBody('/api/risk/emergency', { action: 'STOP_ENTRIES' }), true);
  assert.equal(isAllowedRiskPostBody('/api/risk/emergency', { action: 'CLOSE_ALL' }), true);
  assert.equal(isAllowedRiskPostBody('/api/risk/emergency', { action: 'NUKE' }), false);
  assert.equal(isAllowedRiskPostBody('/api/risk/emergency', { action: 'stop_entries' }), false);
  assert.equal(isAllowedRiskPostBody('/api/risk/emergency', { action: 'STOP_ENTRIES', force: true }), false);
  assert.equal(isAllowedRiskPostBody('/api/risk/emergency', null), false);
});

test('protective SL/TP routes (Stage 06 step 2) follow the same IPC allowlist pattern', () => {
  assert.equal(isAllowedApiRoute('/api/protective/status'), true);
  assert.equal(isAllowedPostApiRoute('/api/protective/orders'), true);
  assert.equal(isAllowedPostApiRoute('/api/protective/cancel'), true);
  assert.equal(isAllowedPostApiRoute('/api/protective/evaluate'), true);
  assert.equal(isAllowedPostApiRoute('/api/protective/status'), false);
  assert.equal(isAllowedApiRoute('/api/protective/orders'), false);
  assert.equal(isAllowedPostApiRoute('/api/protective/orders/1'), false);
});

test('protective POST bodies must contain exactly the expected fields', () => {
  assert.equal(isAllowedProtectivePostBody('/api/protective/orders', { symbol: 'BTCUSDT', stop_loss_price: '99000' }), true);
  assert.equal(isAllowedProtectivePostBody('/api/protective/orders', { symbol: 'BTCUSDT', take_profit_price: '101000' }), true);
  assert.equal(isAllowedProtectivePostBody('/api/protective/orders', { symbol: 'BTCUSDT', stop_loss_price: '99000', take_profit_price: '101000' }), true);
  assert.equal(isAllowedProtectivePostBody('/api/protective/orders', { symbol: 'BTCUSDT' }), false);
  assert.equal(isAllowedProtectivePostBody('/api/protective/orders', { symbol: 'DOGEUSDT', stop_loss_price: '99000' }), true); // Stage 07: будь-яка USDT-пара
  assert.equal(isAllowedProtectivePostBody('/api/protective/orders', { symbol: 'DOGE', stop_loss_price: '99000' }), false);
  assert.equal(isAllowedProtectivePostBody('/api/protective/orders', { symbol: 'USDTUSDT', stop_loss_price: '99000' }), false);
  assert.equal(isAllowedProtectivePostBody('/api/protective/orders', { symbol: 'BTCUSDT', stop_loss_price: '9.9e4' }), false);
  assert.equal(isAllowedProtectivePostBody('/api/protective/orders', { symbol: 'BTCUSDT', stop_loss_price: '99000', force: true }), false);
  assert.equal(isAllowedProtectivePostBody('/api/protective/cancel', { symbol: 'ETHUSDT' }), true);
  assert.equal(isAllowedProtectivePostBody('/api/protective/cancel', { symbol: 'ETHUSDT', stop_loss_price: '1' }), false);
  assert.equal(isAllowedProtectivePostBody('/api/protective/evaluate', {}), true);
  assert.equal(isAllowedProtectivePostBody('/api/protective/evaluate', { symbol: 'BTCUSDT' }), false);
  assert.equal(isAllowedProtectivePostBody('/api/protective/evaluate', null), false);
});

test('history routes (Stage 07) follow the same IPC allowlist pattern', () => {
  assert.equal(isAllowedApiRoute('/api/history/status'), true);
  assert.equal(isAllowedPostApiRoute('/api/history/backfill'), true);
  assert.equal(isAllowedPostApiRoute('/api/history/status'), false);
  assert.equal(isAllowedApiRoute('/api/history/backfill'), false);
  assert.equal(isAllowedHistoryPostBody('/api/history/backfill', { symbol: 'ALL', interval: '1m' }), true);
  assert.equal(isAllowedHistoryPostBody('/api/history/backfill', { symbol: 'BTCUSDT', interval: '15m' }), true);
  assert.equal(isAllowedHistoryPostBody('/api/history/backfill', { symbol: 'BTCUSDT', interval: '1h' }), true);
  assert.equal(isAllowedHistoryPostBody('/api/history/backfill', { symbol: 'DOGEUSDT', interval: '1m' }), true); // Stage 07: будь-яка USDT-пара
  assert.equal(isAllowedHistoryPostBody('/api/history/backfill', { symbol: 'BTCUSDT', interval: '3m' }), true);
  assert.equal(isAllowedHistoryPostBody('/api/history/backfill', { symbol: 'BTCUSDT', interval: '5m' }), true);
  assert.equal(isAllowedHistoryPostBody('/api/history/backfill', { symbol: 'DOGE', interval: '1m' }), false);
  assert.equal(isAllowedHistoryPostBody('/api/history/backfill', { symbol: 'USDTUSDT', interval: '1m' }), false);
  assert.equal(isAllowedHistoryPostBody('/api/history/backfill', { symbol: 'BTCUSDT', interval: '30m' }), false);
  // Експорт Parquet (Stage 07 крок 2): той самий формат тіла, окремий маршрут.
  assert.equal(isAllowedApiRoute('/api/history/parquet/status'), true);
  assert.equal(isAllowedPostApiRoute('/api/history/parquet'), true);
  assert.equal(isAllowedApiRoute('/api/wallet/snapshots'), true);
  assert.equal(isAllowedPostApiRoute('/api/wallet/restore'), true);
  assert.equal(isAllowedWalletPostBody('/api/wallet/restore', { snapshot: 'spot-paper-20261224T120000000000Z-0123456789abcdef0123456789abcdef.sqlite3' }), true);
  assert.equal(isAllowedWalletPostBody('/api/wallet/restore', { snapshot: '../evil.sqlite3' }), false);
  assert.equal(isAllowedWalletPostBody('/api/wallet/restore', { snapshot: 'spot-paper-x.sqlite3', extra: 1 }), false);
  assert.equal(isAllowedApiRoute('/api/history/dataset/status'), true);
  assert.equal(isAllowedPostApiRoute('/api/history/dataset'), true);
  assert.equal(isAllowedPostApiRoute('/api/history/baselines'), true);
  assert.equal(isAllowedHistoryPostBody('/api/history/baselines', { symbol: 'BTCUSDT', interval: '1m', horizon: 5 }), true);
  assert.equal(isAllowedHistoryPostBody('/api/history/baselines', { symbol: 'ALL', interval: '1m', horizon: 5 }), false);
  assert.equal(isAllowedHistoryPostBody('/api/history/baselines', { symbol: 'BTCUSDT', interval: '1m', horizon: 0 }), false);
  assert.equal(isAllowedHistoryPostBody('/api/history/baselines', { symbol: 'BTCUSDT', interval: '1m', horizon: 5, folds: 5 }), true);
  assert.equal(isAllowedHistoryPostBody('/api/history/baselines', { symbol: 'BTCUSDT', interval: '1m', horizon: 5, folds: 13 }), false);
  assert.equal(isAllowedHistoryPostBody('/api/history/baselines', { symbol: 'BTCUSDT', interval: '1m', horizon: 5, folds: 2.5 }), false);
  assert.equal(isAllowedHistoryPostBody('/api/history/baselines', { symbol: 'BTCUSDT', interval: '1m', horizon: 5, folds: 5, compare_horizons: true }), true);
  assert.equal(isAllowedHistoryPostBody('/api/history/baselines', { symbol: 'BTCUSDT', interval: '1m', horizon: 5, compare_horizons: 'true' }), false);
  assert.equal(isAllowedHistoryPostBody('/api/history/baselines', { symbol: 'BTCUSDT', interval: '1m', horizon: 5, triple_barrier: true }), true);
  assert.equal(isAllowedHistoryPostBody('/api/history/baselines', { symbol: 'BTCUSDT', interval: '1m', horizon: 5, triple_barrier: 'yes' }), false);
  assert.equal(isAllowedHistoryPostBody('/api/history/baselines', { symbol: 'BTCUSDT', interval: '1m', horizon: 5, per_bar_predictions: true }), true);
  assert.equal(isAllowedHistoryPostBody('/api/history/baselines', { symbol: 'BTCUSDT', interval: '1m', horizon: 5, folds: 5, per_bar_predictions: true }), true);
  assert.equal(isAllowedHistoryPostBody('/api/history/baselines', { symbol: 'BTCUSDT', interval: '1m', horizon: 5, per_bar_predictions: 'yes' }), false);
  // 0.2.35: фоновий масовий прогін — старт (інтервал+горизонт), статус, скасування ({}).
  assert.equal(isAllowedApiRoute('/api/history/per-bar-all/status'), true);
  assert.equal(isAllowedPostApiRoute('/api/history/per-bar-all'), true);
  assert.equal(isAllowedPostApiRoute('/api/history/per-bar-all/cancel'), true);
  assert.equal(isAllowedHistoryPostBody('/api/history/per-bar-all', { interval: '1m', horizon: 5 }), true);
  assert.equal(isAllowedHistoryPostBody('/api/history/per-bar-all', { interval: '30m', horizon: 5 }), false);
  assert.equal(isAllowedHistoryPostBody('/api/history/per-bar-all', { interval: '1m', horizon: 0 }), false);
  assert.equal(isAllowedHistoryPostBody('/api/history/per-bar-all', { interval: '1m', horizon: 5, symbol: 'BTCUSDT' }), false);
  assert.equal(isAllowedHistoryPostBody('/api/history/per-bar-all/cancel', {}), true);
  assert.equal(isAllowedHistoryPostBody('/api/history/per-bar-all/cancel', { force: true }), false);
  assert.equal(isAllowedHistoryPostBody('/api/history/baselines', { symbol: 'BTCUSDT', interval: '1m', horizon: 5, live_predictions: true }), true);
  assert.equal(isAllowedHistoryPostBody('/api/history/baselines', { symbol: 'BTCUSDT', interval: '1m', horizon: 5, live_predictions: 'yes' }), false);
  assert.equal(isAllowedHistoryPostBody('/api/history/baselines', { symbol: 'BTCUSDT', interval: '1m', horizon: 5, triple_barrier_model: true }), true);
  assert.equal(isAllowedHistoryPostBody('/api/history/baselines', { symbol: 'BTCUSDT', interval: '1m', horizon: 5, triple_barrier_model: 'yes' }), false);
  assert.equal(isAllowedHistoryPostBody('/api/history/baselines', { symbol: 'BTCUSDT', interval: '1m', horizon: 5, live_history: true }), true);
  assert.equal(isAllowedHistoryPostBody('/api/history/baselines', { symbol: 'BTCUSDT', interval: '1m', horizon: 5, live_history: 'yes' }), false);
  assert.equal(isAllowedHistoryPostBody('/api/history/baselines', { symbol: 'BTCUSDT', interval: '1m', horizon: 5, backtest: true }), true);
  assert.equal(isAllowedHistoryPostBody('/api/history/baselines', { symbol: 'BTCUSDT', interval: '1m', horizon: 5, backtest: 'yes' }), false);
  assert.equal(isAllowedHistoryPostBody('/api/history/baselines', { symbol: 'BTCUSDT', interval: '1m', horizon: 5, backtest_model: true }), true);
  assert.equal(isAllowedHistoryPostBody('/api/history/baselines', { symbol: 'BTCUSDT', interval: '1m', horizon: 5, backtest_model: 'yes' }), false);
  // BACKTEST-001 (0.1.104): вибір стратегії / моделі — лише білі списки.
  assert.equal(isAllowedHistoryPostBody('/api/history/baselines', { symbol: 'BTCUSDT', interval: '1m', horizon: 5, backtest: true, backtest_strategy: 'rsi_rule' }), true);
  assert.equal(isAllowedHistoryPostBody('/api/history/baselines', { symbol: 'BTCUSDT', interval: '1m', horizon: 5, backtest: true, backtest_strategy: 'crystal_ball' }), false);
  assert.equal(isAllowedHistoryPostBody('/api/history/baselines', { symbol: 'BTCUSDT', interval: '1m', horizon: 5, backtest_model: true, backtest_model_kind: 'forest' }), true);
  assert.equal(isAllowedHistoryPostBody('/api/history/baselines', { symbol: 'BTCUSDT', interval: '1m', horizon: 5, backtest_model: true, backtest_model_kind: 'neural' }), false);
  // BACKTEST-003 (0.1.111): бар'єри стоп/тейк — число (0, 50], комбінації ключів.
  assert.equal(isAllowedHistoryPostBody('/api/history/baselines', { symbol: 'BTCUSDT', interval: '1m', horizon: 5, backtest: true, backtest_strategy: 'momentum', backtest_stop_loss_pct: 2 }), true);
  assert.equal(isAllowedHistoryPostBody('/api/history/baselines', { symbol: 'BTCUSDT', interval: '1m', horizon: 5, backtest: true, backtest_strategy: 'momentum', backtest_stop_loss_pct: 2, backtest_take_profit_pct: 4 }), true);
  assert.equal(isAllowedHistoryPostBody('/api/history/baselines', { symbol: 'BTCUSDT', interval: '1m', horizon: 5, backtest_model: true, backtest_model_kind: 'forest', backtest_take_profit_pct: 4 }), true);
  assert.equal(isAllowedHistoryPostBody('/api/history/baselines', { symbol: 'BTCUSDT', interval: '1m', horizon: 5, backtest: true, backtest_strategy: 'momentum', backtest_stop_loss_pct: 0 }), false);
  assert.equal(isAllowedHistoryPostBody('/api/history/baselines', { symbol: 'BTCUSDT', interval: '1m', horizon: 5, backtest: true, backtest_strategy: 'momentum', backtest_stop_loss_pct: 60 }), false);
  assert.equal(isAllowedHistoryPostBody('/api/history/baselines', { symbol: 'BTCUSDT', interval: '1m', horizon: 5, backtest: true, backtest_strategy: 'momentum', backtest_stop_loss_pct: '2' }), false);
  assert.equal(isAllowedApiRoute('/api/history/dataset'), false);
  assert.equal(isAllowedHistoryPostBody('/api/history/dataset', { symbol: 'ALL', interval: '1m', as_of: null }), true);
  assert.equal(isAllowedHistoryPostBody('/api/history/dataset', { symbol: 'PEPEUSDT', interval: '3m', as_of: '2026-12-24T10:00:00Z' }), true);
  assert.equal(isAllowedHistoryPostBody('/api/history/dataset', { symbol: 'PEPEUSDT', interval: '3m' }), false);
  assert.equal(isAllowedHistoryPostBody('/api/history/dataset', { symbol: 'PEPEUSDT', interval: '3m', as_of: 42 }), false);
  assert.equal(isAllowedApiRoute('/api/history/parquet'), false);
  assert.equal(isAllowedHistoryPostBody('/api/history/parquet', { symbol: 'ALL', interval: '15m' }), true);
  assert.equal(isAllowedHistoryPostBody('/api/history/parquet', { symbol: 'PEPEUSDT', interval: '3m' }), true);
  assert.equal(isAllowedHistoryPostBody('/api/history/parquet', { symbol: 'PEPE', interval: '3m' }), false);
  assert.equal(isAllowedHistoryPostBody('/api/history/parquet', { symbol: 'BTCUSDT', interval: '30m' }), false);
  assert.equal(isAllowedHistoryPostBody('/api/history/parquet', { symbol: 'BTCUSDT', interval: '1m', overwrite: true }), false);
  assert.equal(isAllowedHistoryPostBody('/api/history/backfill', { symbol: 'BTCUSDT', interval: '1m', full: true }), false);
  assert.equal(isAllowedHistoryPostBody('/api/history/backfill', null), false);
});

test('local API errors show actionable validation messages instead of generic server details', () => {
  assert.equal(formatLocalApiError(422, { detail: 'Request validation failed.' }), 'Request validation failed.');
  assert.equal(formatLocalApiError(422, {}), 'Параметри запиту не пройшли перевірку. Перевірте пару та період свічок.');
  assert.equal(formatLocalApiError(422, { detail: [{ msg: 'limit must be less than or equal to 500' }] }), 'Параметри запиту не пройшли перевірку: limit must be less than or equal to 500');
  assert.equal(formatLocalApiError(503, { detail: '  ' }), 'Локальний сервер повернув помилку (503).');
});

test('development navigation compares the exact origin, not a string prefix', () => {
  assert.equal(isAllowedNavigation('http://localhost:5173/', 'http://localhost:5173', '/tmp/index.html'), true);
  assert.equal(isAllowedNavigation('http://localhost:5173.evil.invalid/', 'http://localhost:5173', '/tmp/index.html'), false);
  assert.equal(isAllowedNavigation('https://localhost:5173/', 'http://localhost:5173', '/tmp/index.html'), false);
});

test('production navigation allows only the exact bundled index URL', () => {
  const index = path.join(os.tmpdir(), 'casp', 'dist', 'index.html');
  const allowed = new URL(`file://${index}`).href;
  assert.equal(isAllowedNavigation(allowed, null, index), true);
  assert.equal(isAllowedNavigation(new URL('other.html', allowed).href, null, index), false);
});

test('Vite production build uses relative asset URLs for Electron file loading', () => {
  const config = fs.readFileSync(new URL('../vite.config.ts', import.meta.url), 'utf8');
  assert.match(config, /base:\s*['"]\.\/['"]/);
});

test('Uvicorn bound-port parsing accepts only valid loopback startup lines', () => {
  assert.equal(parseUvicornBoundPort('INFO:     Uvicorn running on http://127.0.0.1:43127'), 43127);
  assert.equal(parseUvicornBoundPort('\u001b[32mINFO: Uvicorn running on http://127.0.0.1:8765\u001b[0m'), 8765);
  assert.equal(parseUvicornBoundPort('INFO: Uvicorn running on http://0.0.0.0:8765'), null);
  assert.equal(parseUvicornBoundPort('INFO: Uvicorn running on http://127.0.0.1:99999'), null);
  assert.equal(parseUvicornBoundPort('untrusted server returned HTTP 200'), null);
});

test('readiness accepts only the launched process or its authenticated descendant chain', () => {
  assert.equal(readinessMatchesSpawnedProcess(900, [], 900), true);
  assert.equal(readinessMatchesSpawnedProcess(900, [800, 700], 800), true);
  assert.equal(readinessMatchesSpawnedProcess(900, [800, 700], 600), false);
  assert.equal(readinessMatchesSpawnedProcess(900, ['800'], 800), false);
  assert.equal(readinessMatchesSpawnedProcess(900, Array(33).fill(800), 800), false);
});

test('readiness HMAC binds nonce, process ancestry, and rejects forged or changed responses', () => {
  const token = 'a'.repeat(64);
  const nonce = 'b'.repeat(64);
  const requestProof = readinessRequestSignature(token, nonce);
  assert.equal(requestProof, 'da09dedb6ab4b4cae530365138d6fdd2f560eb5af8e5e19c2366c38d797cf36d');
  assert.notEqual(requestProof, token);
  assert.throws(() => readinessRequestSignature(token, 'short'), TypeError);

  const body = {
    pid: 900,
    parent_pids: [800, 700],
    proof: readinessResponseProof(token, nonce, 900, [800, 700]),
  };
  assert.equal(body.proof, 'f3c5429e8de995823bb9cfb1187c4763cdd27d6e85e21c8564bf3c78b8159d27');
  assert.equal(verifyBackendReadiness(body, nonce, token, 800), true);
  assert.equal(verifyBackendReadiness(body, 'c'.repeat(64), token, 800), false);
  assert.equal(verifyBackendReadiness(body, nonce, 'd'.repeat(64), 800), false);
  assert.equal(verifyBackendReadiness(body, nonce, token, 600), false);
  assert.equal(verifyBackendReadiness({ ...body, parent_pids: ['800'] }, nonce, token, 800), false);
  assert.equal(verifyBackendReadiness({ ...body, proof: '0'.repeat(64) }, nonce, token, 800), false);
});

test('backend uses process-bound readiness proof, randomized port, and never routes IPC to a fixed port', () => {
  const main = fs.readFileSync(new URL('../desktop/main.cjs', import.meta.url), 'utf8');
  assert.match(main, /readinessRequestSignature\(token, nonce\)/);
  assert.match(main, /x-readiness-signature/);
  assert.match(main, /verifyBackendReadiness\(body, nonce, token, child\.pid\)/);
  assert.match(main, /BACKEND_HEARTBEAT_FAILURE_THRESHOLD = 4/);
  assert.match(main, /createFailureThresholdMonitor/);
  assert.match(main, /reserveLoopbackPort/);
  assert.match(main, /ELECTRON_MAIN_PID: String\(process\.pid\)/);
  assert.match(main, /requestLocalBackend\(port, route/);
  const localBackend = fs.readFileSync(new URL('../desktop/local-backend.cjs', import.meta.url), 'utf8');
  assert.match(localBackend, /hostname: '127\.0\.0\.1'/);
  assert.match(localBackend, /agent: false/);
  assert.doesNotMatch(main, /fetch\(`http:\/\/127\.0\.0\.1/);
  assert.doesNotMatch(main, /127\.0\.0\.1:8765/);
  assert.match(main, /if \(!available \|\| !token\)/); // 0.2.38: очікування готовності замість миттєвої відмови
  assert.match(main, /terminateOwnedChild\(child/);
  assert.match(main, /BACKEND_TERMINATION_GRACE_MS = 1500/);
  const ownedChild = fs.readFileSync(new URL('../desktop/owned-child.cjs', import.meta.url), 'utf8');
  assert.match(ownedChild, /child\.kill\('SIGTERM'\)/);
  assert.match(ownedChild, /child\.kill\('SIGKILL'\)/);
});

test('backend restart backoff is capped at 1, 2, 4, 8, and 16 seconds', () => {
  assert.deepEqual([0,1,2,3,4,5].map(restartDelayMs), [1000,2000,4000,8000,16000,16000]);
  assert.throws(() => restartDelayMs(-1), RangeError);
});

test('backend heartbeat kills monitoring after threshold and recovers its failure count on success', async () => {
  const ticks = [];
  let cleared = 0;
  let unhealthy = 0;
  let result = 'fail';
  let checks = 0;
  createFailureThresholdMonitor({
    intervalMs: 10,
    failureThreshold: 2,
    setIntervalFn: callback => { ticks.push(callback); return 1; },
    clearIntervalFn: () => { cleared += 1; },
    check: async () => {
      checks += 1;
      if (result === 'fail') throw new Error('timeout');
    },
    onUnhealthy: error => { assert.equal(error.message, 'timeout'); unhealthy += 1; },
  });
  await ticks[0]();
  result = 'ok';
  await ticks[0]();
  result = 'fail';
  await ticks[0]();
  assert.equal(unhealthy, 0);
  await ticks[0]();
  assert.equal(unhealthy, 1);
  assert.equal(cleared, 1);
  await ticks[0]();
  assert.equal(checks, 4);
});

test('local Vite mode is loopback-only and has no token-injecting proxy', () => {
  const local = buildViteServerOptions({});
  assert.equal(local.host, '127.0.0.1');
  assert.deepEqual(local.allowedHosts, ['localhost','127.0.0.1']);
  assert.equal('proxy' in local, false);
  assert.ok(local.fs.deny.includes('**/.local/**'));
});

test('public preview binds for the sandbox but still has no backend proxy', () => {
  const preview = buildViteServerOptions({ VITE_PREVIEW_MODE: '1' });
  assert.equal(preview.host, '0.0.0.0');
  assert.equal(preview.allowedHosts, true);
  assert.equal('proxy' in preview, false);
});

test('Vite refuses to serve session/log files from the local data directory', async () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'krupto-vite-deny-'));
  const localData = path.join(root, '.local');
  fs.mkdirSync(localData);
  fs.writeFileSync(path.join(localData, 'session.token'), 'do-not-serve');
  fs.writeFileSync(path.join(localData, 'backend-start.log'), 'private diagnostic log');
  const reservation = http.createServer();
  await new Promise(resolve => reservation.listen(0, '127.0.0.1', resolve));
  const testPort = reservation.address().port;
  await new Promise((resolve, reject) => reservation.close(error => error ? reject(error) : resolve()));
  const server = await createServer({
    configFile: false,
    root,
    logLevel: 'silent',
    server: { ...buildViteServerOptions({ VITE_PREVIEW_MODE: '1' }), host: '127.0.0.1', port: testPort, strictPort: true },
  });
  try {
    await server.listen();
    const address = server.httpServer.address();
    assert.ok(address && typeof address === 'object');
    for (const pathname of ['/.local/session.token', '/.local/backend-start.log']) {
      const response = await fetch(`http://127.0.0.1:${address.port}${pathname}`);
      assert.equal(response.status, 403, `${pathname} must not be served`);
      await response.arrayBuffer();
    }
  } finally {
    await server.close();
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test('dev orchestrator falls back to the next free loopback port and keeps Windows paths intact', () => {
  const rootWithSpaces = path.join(os.tmpdir(), 'Crypto AI Scalper Pro');
  const commands = buildDevCommands(rootWithSpaces, process.execPath);
  assert.equal(commands.electron.command, process.execPath);
  assert.equal(commands.electron.args[0], path.join(rootWithSpaces, 'node_modules', 'electron', 'cli.js'));
  const devUrl = getLocalDevUrl({ local: ['http://127.0.0.1:5174/'] });
  assert.equal(devUrl, 'http://127.0.0.1:5174');
  const csp = buildDevelopmentCsp(devUrl);
  assert.match(csp, /script-src 'self' 'unsafe-eval' 'unsafe-inline'/);
  assert.match(csp, /ws:\/\/127\.0\.0\.1:5174/);
  assert.match(csp, /http:\/\/127\.0\.0\.1:5174/);
  assert.throws(() => buildDevelopmentCsp('http://example.com:5174'), TypeError);
  const dev = fs.readFileSync(new URL('../scripts/dev.mjs', import.meta.url), 'utf8');
  const main = fs.readFileSync(new URL('../desktop/main.cjs', import.meta.url), 'utf8');
  assert.equal(dev.includes('uvicorn'), false);
  assert.equal(dev.includes('shell: false'), true);
  assert.match(dev, /port: 5173, strictPort: false/);
  assert.match(dev, /VITE_DEV_SERVER_URL: devUrl/);
  assert.match(main, /script-src 'self';/);
  assert.equal((main.match(/spawn\(pythonPath\(\)/g) || []).length, 1);
  assert.match(dev, /stopOnExit: true/);
  assert.match(dev, /DEPS_MISSING/); // дружня підказка замість ERR_MODULE_NOT_FOUND (0.2.58)
  assert.match(dev, /SETUP\.bat/);
});

test('preload exposes a request bridge but never exposes or returns a session token', () => {
  const preload = fs.readFileSync(new URL('../desktop/preload.cjs', import.meta.url), 'utf8');
  assert.match(preload, /request:/);
  assert.match(preload, /ipcRenderer\.invoke\('market:get'/);
  assert.doesNotMatch(preload, /SESSION_TOKEN|session\.token|tokenPath/i);
});

test('public preview never starts a Python backend or reads a token file', () => {
  const preview = fs.readFileSync(new URL('../scripts/preview.mjs', import.meta.url), 'utf8');
  assert.doesNotMatch(preview, /uvicorn|session\.token|SESSION_TOKEN/i);
});

test('market universe-tickers GET route is allowed, POST is not (0.1.47)', () => {
  assert.equal(isAllowedApiRoute('/api/market/universe-tickers', 'GET'), true);
  assert.equal(isAllowedApiRoute('/api/market/universe-tickers', 'POST'), false);
  // Stage 09 scanner (0.1.92): лише відомі періоди, refresh — лише true.
  assert.equal(isAllowedApiRoute('/api/market/scanner?period=7d', 'GET'), true);
  assert.equal(isAllowedApiRoute('/api/market/scanner?period=1h&refresh=true', 'GET'), true);
  assert.equal(isAllowedApiRoute('/api/market/scanner?period=30d', 'GET'), true);
  assert.equal(isAllowedApiRoute('/api/market/scanner?period=3d', 'GET'), false);
  assert.equal(isAllowedApiRoute('/api/market/scanner', 'GET'), false);
  assert.equal(isAllowedApiRoute('/api/market/scanner?period=7d', 'POST'), false);
  // STAT-001 (0.1.93): статистика монет — лише GET.
  assert.equal(isAllowedApiRoute('/api/statistics/coins', 'GET'), true);
  assert.equal(isAllowedApiRoute('/api/statistics/coins', 'POST'), false);
  // PAPER-001 (0.1.94): цикл лише через точні тіла; GET-статус окремо.
  assert.equal(isAllowedApiRoute('/api/paper-cycle/status', 'GET'), true);
  assert.equal(isAllowedApiRoute('/api/paper-cycle/settings', 'POST'), true);
  assert.equal(isAllowedPaperCyclePostBody('/api/paper-cycle/settings', { enabled: true, buy_probability: 0.65, sell_probability: 0.35, order_percent: 5 }), true);
  assert.equal(isAllowedPaperCyclePostBody('/api/paper-cycle/settings', { enabled: true, buy_probability: 0.65, sell_probability: 0.35 }), false);
  assert.equal(isAllowedPaperCyclePostBody('/api/paper-cycle/settings', { enabled: 'yes', buy_probability: 0.65, sell_probability: 0.35, order_percent: 5 }), false);
  assert.equal(isAllowedPaperCyclePostBody('/api/paper-cycle/settings', { enabled: true, buy_probability: 0.65, sell_probability: 0.35, order_percent: 5, extra: 1 }), false);
  assert.equal(isAllowedPaperCyclePostBody('/api/paper-cycle/run-once', {}), true);
  assert.equal(isAllowedPaperCyclePostBody('/api/paper-cycle/run-once', { force: true }), false);
});
