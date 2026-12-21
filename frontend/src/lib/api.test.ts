import { describe, expect, it } from 'vitest';
import { candleSelectionMatches, fmt, isLatestRequest } from './api';
import { freshnessLabel, freshnessTitle } from './presentation';

describe('format UI values safely', () => {
  it('formats numeric strings without mutating them', () => {
    expect(fmt('1234.567', 2)).toBe('1,234.57');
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
  it('uses a short per-coin freshness label and keeps the full caveat available as a tooltip', () => {
    const quote = { symbol: 'BTCUSDT', status: 'TIME_UNVERIFIED' as const };
    expect(freshnessLabel(quote)).toBe('Час події невідомий');
    expect(freshnessTitle(quote)).toContain('не містить часу ринкової події');
  });
  it('ignores late responses from an older candle request', () => {
    expect(isLatestRequest(1,2)).toBe(false);
    expect(isLatestRequest(2,2)).toBe(true);
  });
});
