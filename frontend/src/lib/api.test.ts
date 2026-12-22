import { describe, expect, it } from 'vitest';
import { candleSelectionMatches, fmt, formatApiError } from './api';
import { formatReceivedTime, freshnessLabel, freshnessTitle } from './presentation';

describe('format UI values safely', () => {
  it('formats numeric strings without mutating them', () => {
    expect(fmt('1234.567', 2)).toBe('1,234.57');
  });
  it('formats API validation errors without coercing FastAPI detail arrays to object strings', () => {
    expect(formatApiError(422, { detail: [{ msg: 'bad input' }] })).toBe('Параметри запиту не пройшли перевірку. Перевірте пару та період свічок.');
    expect(formatApiError(400, { detail: 'Зрозуміла помилка' })).toBe('Зрозуміла помилка');
    expect(formatApiError(503, { detail: ['hidden'] })).toBe('Помилка сервера (503)');
  });
  it('shows a dash for missing or non-finite values', () => {
    expect(fmt(null)).toBe('—');
    expect(fmt('not-a-price')).toBe('—');
  });
  it('does not show candles from a different symbol or timeframe', () => {
    expect(candleSelectionMatches('BTCUSDT','1m','BTCUSDT','1m')).toBe(true);
    expect(candleSelectionMatches('BTCUSDT','1m','ETHUSDT','1m')).toBe(false);
    expect(candleSelectionMatches('BTCUSDT','1m','BTCUSDT','5m')).toBe(false);
  });
  it('formats the local receive time for the chart legend', () => {
    const receivedAt = new Date('2026-12-21T10:16:59Z');
    expect(formatReceivedTime(receivedAt)).toBe(`Отримано ${receivedAt.toLocaleTimeString('uk-UA', {timeZone:'Europe/Kyiv', hour:'2-digit', minute:'2-digit', second:'2-digit'})}`);
    expect(formatReceivedTime(null)).toBeNull();
  });
  it('shows local receive time on each quote and explains that it is not exchange event time', () => {
    const quote = { symbol: 'BTCUSDT', status: 'TIME_UNVERIFIED' as const, local_receive_time: '2026-12-21T10:16:59+00:00' };
    expect(freshnessLabel(quote)).toBe(`Отримано ${new Date(quote.local_receive_time).toLocaleTimeString('uk-UA', {timeZone:'Europe/Kyiv', hour:'2-digit', minute:'2-digit', second:'2-digit'})}`);
    expect(freshnessTitle(quote)).toContain('локальний час отримання');
  });
});
