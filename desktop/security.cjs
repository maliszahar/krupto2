const { pathToFileURL } = require('node:url');
const path = require('node:path');
const { createHmac, timingSafeEqual } = require('node:crypto');

const ALLOWED_API_ROUTES = [
  /^\/api\/health$/,
  /^\/api\/system\/status$/,
  /^\/api\/market\/symbols$/,
  /^\/api\/market\/status$/,
  /^\/api\/market\/prices$/,
  /^\/api\/market\/prices\/(BTCUSDT|ETHUSDT|SOLUSDT|BNBUSDT|XRPUSDT)$/,
  /^\/api\/market\/candles\/(BTCUSDT|ETHUSDT|SOLUSDT|BNBUSDT|XRPUSDT)\?interval=(1m|3m|5m|15m|30m|1h|2h|4h|1d)&limit=([1-9]\d|[1-4]\d{2}|500)$/,
  /^\/api\/wallet\/status$/,
];

// Єдиний дозволений POST: створення віртуального paper-рахунку (Stage 05 крок 1).
// Жодних інших змінних маршрутів через IPC не пропускаємо.
const ALLOWED_POST_API_ROUTES = [
  /^\/api\/wallet\/initialize$/,
];

function isAllowedApiRoute(route, method = 'GET') {
  if (typeof route !== 'string') return false;
  if (method === 'GET') return ALLOWED_API_ROUTES.some(pattern => pattern.test(route));
  if (method === 'POST') return ALLOWED_POST_API_ROUTES.some(pattern => pattern.test(route));
  return false;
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

module.exports = { isAllowedApiRoute, isAllowedPostApiRoute, isAllowedNavigation, restartDelayMs, buildDevelopmentCsp, parseUvicornBoundPort, readinessMatchesSpawnedProcess, readinessRequestSignature, readinessResponseProof, verifyBackendReadiness, formatLocalApiError };
