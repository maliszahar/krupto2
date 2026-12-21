import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { createRequire } from 'node:module';
import { buildDevCommands, buildViteServerOptions } from '../scripts/dev-config.mjs';

const require = createRequire(import.meta.url);
const { isAllowedApiRoute, isAllowedNavigation, restartDelayMs } = require('../desktop/security.cjs');

 test('only documented read-only market API routes pass the Electron allowlist', () => {
  assert.equal(isAllowedApiRoute('/api/market/prices'), true);
  assert.equal(isAllowedApiRoute('/api/market/prices/BTCUSDT'), true);
  assert.equal(isAllowedApiRoute('/api/market/candles/ETHUSDT?interval=1m&limit=90'), true);
  assert.equal(isAllowedApiRoute('/api/orders'), false);
  assert.equal(isAllowedApiRoute('/api/market/prices/SCAMUSDT'), false);
  assert.equal(isAllowedApiRoute('http://127.0.0.1:8765/api/system/status'), false);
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

test('backend restart backoff is capped at 1, 2, 4, 8, and 16 seconds', () => {
  assert.deepEqual([0,1,2,3,4,5].map(restartDelayMs), [1000,2000,4000,8000,16000,16000]);
  assert.throws(() => restartDelayMs(-1), RangeError);
});

test('local Vite mode is loopback-only and has no token-injecting proxy', () => {
  const local = buildViteServerOptions({});
  assert.equal(local.host, '127.0.0.1');
  assert.deepEqual(local.allowedHosts, ['localhost','127.0.0.1']);
  assert.equal('proxy' in local, false);
});

test('public preview binds for the sandbox but still has no backend proxy', () => {
  const preview = buildViteServerOptions({ VITE_PREVIEW_MODE: '1' });
  assert.equal(preview.host, '0.0.0.0');
  assert.equal(preview.allowedHosts, true);
  assert.equal('proxy' in preview, false);
});

test('dev orchestrator launches Vite and Electron via Node argv, safely handling spaces in Windows paths', () => {
  const rootWithSpaces = path.join(os.tmpdir(), 'Crypto AI Scalper Pro');
  const commands = buildDevCommands(rootWithSpaces, process.execPath);
  assert.equal(commands.vite.command, process.execPath);
  assert.equal(commands.vite.args[0], path.join(rootWithSpaces, 'node_modules', 'vite', 'bin', 'vite.js'));
  assert.equal(commands.electron.command, process.execPath);
  assert.equal(commands.electron.args[0], path.join(rootWithSpaces, 'node_modules', 'electron', 'cli.js'));
  const dev = fs.readFileSync(new URL('../scripts/dev.mjs', import.meta.url), 'utf8');
  const main = fs.readFileSync(new URL('../desktop/main.cjs', import.meta.url), 'utf8');
  assert.equal(dev.includes('uvicorn'), false);
  assert.equal(dev.includes('shell: false'), true);
  assert.match(dev, /VITE_DEV_SERVER_URL: 'http:\/\/127\.0\.0\.1:5173'/);
  assert.match(main, /connect-src 'self' ws:\/\/127\.0\.0\.1:5173 http:\/\/127\.0\.0\.1:5173/);
  assert.doesNotMatch(dev, /VITE_DEV_SERVER_URL: 'http:\/\/localhost:5173'/);
  assert.equal((main.match(/spawn\(pythonPath\(\)/g) || []).length, 1);
  assert.match(dev, /stopOnExit: true/);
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
