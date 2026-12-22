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

export function freshnessTitle(price: Price | undefined): string {
  if (!price || price.status === 'UNAVAILABLE') return price?.error ?? 'Дані зараз недоступні.';
  if (price.status === 'CACHED') return price.warning ?? 'Останній запит не оновив це котирування; показано відповідь із локального кешу.';
  if (price.status === 'STALE') return price.warning ?? 'Показано останню отриману відповідь; котирування може бути застарілим.';
  return 'Показано локальний час отримання відповіді. Binance REST у цьому запиті не повертає окремий час останньої угоди.';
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
