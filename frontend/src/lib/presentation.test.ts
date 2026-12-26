import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  WORKSPACE_SETTINGS_KEY,
  formatCandleAxisTime,
  fmtPrice,
  freshnessLabel,
  freshnessTitle,
  loadWorkspaceSettings,
  parseWorkspaceSettings,
  saveWorkspaceSettings,
} from './presentation';

describe('quote cache freshness labels', () => {
  it('distinguishes a recently cached quote from stale data', () => {
    const cached = { symbol: 'BTCUSDT', status: 'CACHED' as const, local_receive_age_seconds: 5 };
    const stale = { symbol: 'BTCUSDT', status: 'STALE' as const, local_receive_age_seconds: 16 };
    expect(freshnessLabel(cached)).toBe('Кеш · 5 с');
    expect(freshnessTitle(cached)).toContain('локального кешу');
    expect(freshnessLabel(stale)).toBe('Застарілі · 16 с');
  });
});

describe('workspace settings persistence (§68: збереження налаштувань)', () => {
  const symbols = ['BTCUSDT', 'ETHUSDT'];
  const intervals = ['1m', '15m', '1d'];
  const pages = ['Панель керування', 'Сканер монет'];

  it('restores a valid saved workspace', () => {
    const raw = JSON.stringify({ symbol: 'ETHUSDT', interval: '15m', sidebarOpen: false, page: 'Сканер монет' });
    expect(parseWorkspaceSettings(raw, symbols, intervals, pages)).toEqual({
      symbol: 'ETHUSDT', interval: '15m', sidebarOpen: false, page: 'Сканер монет',
    });
  });

  it('falls back per field instead of trusting saved values', () => {
    // Stage 07 universe: будь-яка валідна USDT-пара відновлюється (DOGEUSDT),
    // невалідний формат (DOGE без суфікса) падає на монету зі списку.
    const raw = JSON.stringify({ symbol: 'DOGE', interval: '7m', sidebarOpen: 'yes', page: 'Видалена сторінка' });
    expect(parseWorkspaceSettings(raw, symbols, intervals, pages)).toEqual({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Панель керування',
    });
    const restored = JSON.stringify({ symbol: 'DOGEUSDT', interval: '7m', sidebarOpen: 'yes', page: 'Видалена сторінка' });
    expect(parseWorkspaceSettings(restored, symbols, intervals, pages)?.symbol).toBe('DOGEUSDT');
  });

  it('rejects missing, broken, or non-object saved data', () => {
    expect(parseWorkspaceSettings(null, symbols, intervals, pages)).toBeNull();
    expect(parseWorkspaceSettings('not json{{', symbols, intervals, pages)).toBeNull();
    expect(parseWorkspaceSettings('42', symbols, intervals, pages)).toBeNull();
    expect(parseWorkspaceSettings('[1,2]', symbols, intervals, pages)).toBeNull();
  });

  afterEach(() => { vi.unstubAllGlobals(); });

  it('round-trips through localStorage and survives storage errors', () => {
    const store = new Map<string, string>();
    vi.stubGlobal('localStorage', {
      getItem: (k: string) => store.get(k) ?? null,
      setItem: (k: string, v: string) => { store.set(k, v); },
    });
    saveWorkspaceSettings({ symbol: 'ETHUSDT', interval: '1d', sidebarOpen: false, page: 'Сканер монет' });
    expect(store.has(WORKSPACE_SETTINGS_KEY)).toBe(true);
    expect(loadWorkspaceSettings(symbols, intervals, pages)).toEqual({
      symbol: 'ETHUSDT', interval: '1d', sidebarOpen: false, page: 'Сканер монет',
    });

    vi.stubGlobal('localStorage', {
      getItem: () => { throw new Error('blocked'); },
      setItem: () => { throw new Error('blocked'); },
    });
    expect(loadWorkspaceSettings(symbols, intervals, pages)).toBeNull();
    expect(() => saveWorkspaceSettings({ symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Панель керування' })).not.toThrow();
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

describe('fmtPrice adaptive precision (0.1.44)', () => {
  it('does not round sub-cent coins to zero', () => {
    expect(fmtPrice('0.0000042')).toBe('0.0000042 USDT');
    expect(fmtPrice('0.00004')).toBe('0.00004 USDT');
    expect(fmtPrice('0.123456')).toBe('0.1235 USDT');
  });
  it('keeps two decimals for normal prices', () => {
    expect(fmtPrice('2.3456')).toBe('2.35 USDT');
    expect(fmtPrice('95000.5')).toBe('95,000.50 USDT');
  });
  it('shows a dash for missing or non-positive values', () => {
    expect(fmtPrice(undefined)).toBe('—');
    expect(fmtPrice('0')).toBe('—');
    expect(fmtPrice('')).toBe('—');
  });
});
