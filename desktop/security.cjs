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

function restartDelayMs(attemptIndex) {
  if (!Number.isInteger(attemptIndex) || attemptIndex < 0) throw new RangeError('attemptIndex must be a non-negative integer');
  return Math.min(16000, 1000 * (2 ** attemptIndex));
}

module.exports = { isAllowedApiRoute, isAllowedNavigation, restartDelayMs };
