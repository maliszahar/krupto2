import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import http from 'node:http';
import { createRequire } from 'node:module';
import { buildDevCommands, buildViteServerOptions, getLocalDevUrl } from '../scripts/dev-config.mjs';

const require = createRequire(import.meta.url);
const { isAllowedApiRoute, isAllowedNavigation, restartDelayMs, buildDevelopmentCsp, parseUvicornBoundPort, readinessMatchesSpawnedProcess } = require('../desktop/security.cjs');
const { requestLocalBackend } = require('../desktop/local-backend.cjs');

 test('local backend requests connect directly to loopback and parse bounded JSON responses', async () => {
  const server = http.createServer((request, response) => {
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
    await assert.rejects(requestLocalBackend(port, '//attacker.invalid/path'), TypeError);
    await assert.rejects(requestLocalBackend(port, '/api/system/readiness', { maxResponseBytes: 2 }));
  } finally {
    if (oldHttpProxy === undefined) delete process.env.HTTP_PROXY;
    else process.env.HTTP_PROXY = oldHttpProxy;
    if (oldNoProxy === undefined) delete process.env.NO_PROXY;
    else process.env.NO_PROXY = oldNoProxy;
    await new Promise(resolve => server.close(resolve));
  }
});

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

test('backend uses process-bound readiness proof, randomized port, and never routes IPC to a fixed port', () => {
  const main = fs.readFileSync(new URL('../desktop/main.cjs', import.meta.url), 'utf8');
  assert.match(main, /createHmac\('sha256', token\)/);
  assert.match(main, /x-readiness-signature/);
  assert.match(main, /readinessMatchesSpawnedProcess\(body\.pid, body\.parent_pids, child\.pid\)/);
  assert.match(main, /reserveLoopbackPort/);
  assert.match(main, /requestLocalBackend\(port, route/);
  const localBackend = fs.readFileSync(new URL('../desktop/local-backend.cjs', import.meta.url), 'utf8');
  assert.match(localBackend, /hostname: '127\.0\.0\.1'/);
  assert.match(localBackend, /agent: false/);
  assert.doesNotMatch(main, /fetch\(`http:\/\/127\.0\.0\.1/);
  assert.doesNotMatch(main, /127\.0\.0\.1:8765/);
  assert.match(main, /if \(!child \|\| child\.exitCode !== null \|\| !port \|\| !token\)/);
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
