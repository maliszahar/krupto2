import type { Price } from './api';

export function formatReceivedTime(value: Date | string | null | undefined): string | null {
  if (!value) return null;
  const receivedAt = value instanceof Date ? value : new Date(value);
  if (!Number.isFinite(receivedAt.getTime())) return null;
  return `Отримано ${receivedAt.toLocaleTimeString('uk-UA', {timeZone:'Europe/Kyiv', hour:'2-digit', minute:'2-digit', second:'2-digit'})}`;
}

export function freshnessLabel(price: Price | undefined): string {
  if (!price || price.status === 'UNAVAILABLE') return 'Немає даних';
  if (price.status === 'CACHED') return `Кеш · ${Math.round(price.local_receive_age_seconds ?? 0)} с`;
  if (price.status === 'STALE') return `Застарілі · ${Math.round(price.local_receive_age_seconds ?? 0)} с`;
  return formatReceivedTime(price.local_receive_time) ?? 'Відповідь отримано';
}

// Adaptive last-price formatting: a fixed 2-5 decimal places turns a
// sub-cent coin (PEPE ~0.0000042) into "0.00000", which reads as broken.
// At least 2 fraction digits, up to 8 for tiny prices (trailing zeros
// trimmed by maximumFractionDigits).
export function fmtPrice(value: string | number | null | undefined): string {
  if (value === null || value === undefined || value === '') return '—';
  const n = Number(value);
  if (!Number.isFinite(n) || n <= 0) return '—';
  const maxDigits = n >= 1 ? 2 : n >= 0.1 ? 4 : n >= 0.01 ? 6 : 8;
  return `${n.toLocaleString('en-US', {minimumFractionDigits: 2, maximumFractionDigits: maxDigits})} USDT`;
}

export function freshnessTitle(price: Price | undefined): string {
  if (!price || price.status === 'UNAVAILABLE') return price?.error ?? 'Дані зараз недоступні.';
  if (price.status === 'CACHED') return price.warning ?? 'Останній запит не оновив це котирування; показано відповідь із локального кешу.';
  if (price.status === 'STALE') return price.warning ?? 'Показано останню отриману відповідь; котирування може бути застарілим.';
  return 'Показано локальний час отримання відповіді. Binance REST у цьому запиті не повертає окремий час останньої угоди.';
}

// --- Збереження робочого простору (вибрана монета, період, меню, сторінка) ---
// Дані валідуються за списками дозволених значень: пошкоджений або застарілий
// запис ніколи не повинен зламати запуск програми.
export interface WorkspaceSettings {
  symbol: string;
  interval: string;
  sidebarOpen: boolean;
  page: string;
}

export const WORKSPACE_SETTINGS_KEY = 'crypto-ai-scalper.workspace.v1';

const DEFAULT_SYMBOLS = ['BTCUSDT', 'ETHUSDT', 'SOLUSDT', 'BNBUSDT', 'XRPUSDT'];

export function parseWorkspaceSettings(
  raw: string | null | undefined,
  validSymbols: readonly string[] = DEFAULT_SYMBOLS,
  validIntervals: readonly string[] = ['1m', '5m', '15m', '1h', '4h', '1d'],
  validPages: readonly string[] = [],
): WorkspaceSettings | null {
  if (!raw) return null;
  let parsed: unknown;
  try { parsed = JSON.parse(raw); } catch { return null; }
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return null;
  const value = parsed as Record<string, unknown>;
  const pick = (candidate: unknown, allowed: readonly string[], fallback: string) =>
    typeof candidate === 'string' && allowed.includes(candidate) ? candidate : fallback;
  const symbolCandidate = value.symbol;
  const symbol = typeof symbolCandidate === 'string'
    && /^[A-Z0-9]{2,20}USDT$/.test(symbolCandidate) && symbolCandidate !== 'USDTUSDT'
    ? symbolCandidate
    : (validSymbols[0] ?? 'BTCUSDT');
  return {
    symbol,
    interval: pick(value.interval, validIntervals, validIntervals[0] ?? '1m'),
    sidebarOpen: typeof value.sidebarOpen === 'boolean' ? value.sidebarOpen : true,
    page: pick(value.page, validPages.length ? validPages : ['Панель керування'], validPages[0] ?? 'Панель керування'),
  };
}

export function loadWorkspaceSettings(
  validSymbols?: readonly string[],
  validIntervals?: readonly string[],
  validPages?: readonly string[],
): WorkspaceSettings | null {
  try {
    if (typeof localStorage === 'undefined') return null;
    return parseWorkspaceSettings(localStorage.getItem(WORKSPACE_SETTINGS_KEY), validSymbols, validIntervals, validPages);
  } catch { return null; }
}

export function saveWorkspaceSettings(settings: WorkspaceSettings): void {
  try {
    if (typeof localStorage === 'undefined') return;
    localStorage.setItem(WORKSPACE_SETTINGS_KEY, JSON.stringify(settings));
  } catch { /* зберігання недоступне (наприклад, приватний режим) — програма працює без нього */ }
}

export function formatCandleAxisTime(timestampSeconds: number, interval: string): string {
  const timestamp = new Date(timestampSeconds * 1000);
  if (!Number.isFinite(timestamp.getTime())) return '—';
  const date = new Intl.DateTimeFormat('uk-UA', {
    timeZone: 'Europe/Kyiv', day: '2-digit', month: '2-digit',
  }).format(timestamp);
  const time = new Intl.DateTimeFormat('uk-UA', {
    timeZone: 'Europe/Kyiv', hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
  }).format(timestamp);
  if (interval === '1d') return date;
  if (interval === '1h' || interval === '2h' || interval === '4h') return `${date} ${time}`;
  return time;
}
