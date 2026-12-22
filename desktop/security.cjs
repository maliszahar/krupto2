const { pathToFileURL } = require('node:url');
const path = require('node:path');

const ALLOWED_API_ROUTES = [
  /^\/api\/health$/,
  /^\/api\/system\/status$/,
  /^\/api\/market\/symbols$/,
  /^\/api\/market\/status$/,
  /^\/api\/market\/prices$/,
  /^\/api\/market\/prices\/(BTCUSDT|ETHUSDT|SOLUSDT|BNBUSDT|XRPUSDT)$/,
  /^\/api\/market\/candles\/(BTCUSDT|ETHUSDT|SOLUSDT|BNBUSDT|XRPUSDT)\?interval=(1m|3m|5m|15m|30m|1h|2h|4h|1d)&limit=(\d{1,3})$/,
];

function isAllowedApiRoute(route) {
  return typeof route === 'string' && ALLOWED_API_ROUTES.some(pattern => pattern.test(route));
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

function restartDelayMs(attemptIndex) {
  if (!Number.isInteger(attemptIndex) || attemptIndex < 0) throw new RangeError('attemptIndex must be a non-negative integer');
  return Math.min(16000, 1000 * (2 ** attemptIndex));
}

module.exports = { isAllowedApiRoute, isAllowedNavigation, restartDelayMs, buildDevelopmentCsp, parseUvicornBoundPort, readinessMatchesSpawnedProcess };
