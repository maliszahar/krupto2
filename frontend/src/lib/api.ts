export type Price = {
  symbol: string; price: string; bid: string; ask: string; spread: string;
  spread_bps: string; change_24h_pct: string; volume_24h: string;
  quote_volume_24h: string; high_24h: string; low_24h: string;
  market_event_time: string; received_at: string; source: string;
  status: 'LIVE' | 'STALE'; age_seconds: number; warning?: string;
};
export type Candle = { time: number; open: string; high: string; low: string; close: string; volume: string; closed: boolean };
export type SystemStatus = { cpu_percent: number | null; ram_used_gb: number | null; ram_total_gb: number | null; disk_free_gb: number | null; gpu: string };
declare global { interface Window { marketApi?: { get: (path: string) => Promise<unknown> } } }

async function get<T>(path: string): Promise<T> {
  const result = window.marketApi ? await window.marketApi.get(path) : await fetch(path).then(async r => {
    if (!r.ok) { const body = await r.json().catch(() => ({})); throw new Error(body.detail || `Помилка сервера (${r.status})`); }
    return r.json();
  });
  return result as T;
}
export const api = {
  health: () => get<{status:string;version:string;trading_mode:string}>('/api/health'),
  system: () => get<SystemStatus>('/api/system/status'),
  symbols: () => get<{symbols:string[]}>('/api/market/symbols'),
  price: (symbol:string) => get<Price>(`/api/market/prices/${symbol}`),
  candles: (symbol:string, interval:string) => get<{candles:Candle[]}>(`/api/market/candles/${symbol}?interval=${interval}&limit=90`),
};
export function fmt(value: string | number | null | undefined, digits=2) {
  if (value === null || value === undefined || value === '') return '—';
  const n = Number(value);
  return Number.isFinite(n) ? n.toLocaleString('en-US', {maximumFractionDigits: digits, minimumFractionDigits: digits}) : '—';
}
