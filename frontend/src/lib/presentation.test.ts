import { describe, expect, it } from 'vitest';
import { formatCandleAxisTime, freshnessLabel, freshnessTitle } from './presentation';

describe('quote cache freshness labels', () => {
  it('distinguishes a recently cached quote from stale data', () => {
    const cached = { symbol: 'BTCUSDT', status: 'CACHED' as const, local_receive_age_seconds: 5 };
    const stale = { symbol: 'BTCUSDT', status: 'STALE' as const, local_receive_age_seconds: 16 };
    expect(freshnessLabel(cached)).toBe('Кеш · 5 с');
    expect(freshnessTitle(cached)).toContain('локального кешу');
    expect(freshnessLabel(stale)).toBe('Застарілі · 16 с');
  });
});

describe('formatCandleAxisTime', () => {
  const timestamp = Date.parse('2026-12-21T22:00:00.000Z') / 1000;

  it('shows dates for daily candles in Kyiv time', () => {
    expect(formatCandleAxisTime(timestamp, '1d')).toBe('22.12');
  });

  it('shows date and time for multi-day hourly windows', () => {
    expect(formatCandleAxisTime(timestamp, '4h')).toBe('22.12 00:00');
  });

  it('keeps compact intraday labels for minute intervals', () => {
    expect(formatCandleAxisTime(timestamp, '5m')).toBe('00:00');
  });

  it('returns a placeholder for invalid timestamps', () => {
    expect(formatCandleAxisTime(Number.NaN, '1d')).toBe('—');
  });
});
