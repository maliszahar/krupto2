// @vitest-environment jsdom
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import App from './App';
import { api } from './lib/api';

vi.mock('./lib/api', async importOriginal => {
  const actual = await importOriginal<typeof import('./lib/api')>();
  return {
    ...actual,
    api: {
      prices: vi.fn(),
      marketUniverseTickers: vi.fn(),
      marketScanner: vi.fn(),
      coinStatistics: vi.fn(),
      predictionsList: vi.fn(),
      predictionsArena: vi.fn(),
      predictionsJoint: vi.fn(),
      predictionsExperiments: vi.fn(),
      paperCycleStatus: vi.fn(),
      paperCycleSettings: vi.fn(),
      paperCycleRunOnce: vi.fn(),
      candles: vi.fn(),
      system: vi.fn(),
      historyStatus: vi.fn(),
      historyBackfill: vi.fn(),
      historyParquetStatus: vi.fn(),
      historyParquetExport: vi.fn(),
      universe: vi.fn(),
      price: vi.fn(),
      systemSelfcheck: vi.fn(),
      systemStorage: vi.fn(),
      systemStorageCleanup: vi.fn(),
      historyDatasetStatus: vi.fn(),
      predictionJournalStatus: vi.fn(),
      historyDatasetBuild: vi.fn(),
      historyBaselines: vi.fn(),
      historyHorizonComparison: vi.fn(),
      historyTripleBarrier: vi.fn(),
      historyPerBarPredictions: vi.fn(),
      historyPerBarAll: vi.fn(),
      historyPerBarAllStatus: vi.fn(),
      historyPerBarAllCancel: vi.fn(),
      historyLivePredictions: vi.fn(),
      historyLiveFromHistory: vi.fn(),
      historyTripleBarrierModel: vi.fn(),
      historyBacktest: vi.fn(),
      historyBacktestModel: vi.fn(),
      labRace: vi.fn(),
      topSignals: vi.fn(),
      mySignals: vi.fn(),
      signalSettings: vi.fn(),
      saveSignalSettings: vi.fn(),
      signalVoting: vi.fn(),
      walletStatus: vi.fn(),
      walletSell: vi.fn(),
      walletLimitOrders: vi.fn(),
      walletLimitOrderCreate: vi.fn(),
      walletLimitOrderCancel: vi.fn(),
      walletLimitOrdersEvaluate: vi.fn(),
      notifications: vi.fn(),
      notificationsTest: vi.fn(),
      protectiveStatus: vi.fn(),
    },
  };
});

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
const mockedApi = vi.mocked(api);
const candle = (time: number) => ({
  time,
  event_time_ms: time * 1000,
  open: '2.34560',
  high: '2.34600',
  low: '2.34500',
  close: '2.34578',
  volume: '10',
  closed: true,
});
const candleSnapshot = (candles: ReturnType<typeof candle>[]) => ({
  candles,
  status: 'FRESH' as const,
  expected_count: candles.length,
  received_count: candles.length,
  latest_age_seconds: 0.1,
  stale_after_seconds: 60.25,
  server_time_ms: 1_797_848_221_000,
});
const snapshot = {
  quotes: [{
    symbol: 'XRPUSDT', status: 'TIME_UNVERIFIED' as const,
    price: '2.34567', bid: '2.34560', ask: '2.34578', spread: '0.00018',
    spread_bps: '0.767234', change_24h_pct: '0', quote_volume_24h: '1000',
    local_receive_time: '2026-12-21T10:16:59Z',
  }],
  status: 'CONNECTED' as const, symbols_total: 5, quotes_received: 1, quotes_cached: 0, quotes_stale: 0,
  last_cycle_success: true, event_time_verified: false,
};
function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
}

let container: HTMLDivElement;
let root: Root;
async function renderApp() {
  await act(async () => { root.render(<App />); });
}

beforeEach(() => {
  localStorage.clear();
  vi.useFakeTimers();
  vi.setSystemTime(new Date('2026-12-21T10:17:00Z'));
  container = document.createElement('div');
  document.body.append(container);
  root = createRoot(container);
  mockedApi.prices.mockResolvedValue(snapshot);
  mockedApi.marketUniverseTickers.mockResolvedValue({
    tickers: {
      BTCUSDT: {price: '100000', change_24h_pct: '1.0', quote_volume_24h: '1000', high_24h: '101000', low_24h: '99000'},
      ETHUSDT: {price: '3000', change_24h_pct: '3.0', quote_volume_24h: '900', high_24h: '', low_24h: ''},
      SOLUSDT: {price: '150', change_24h_pct: '-1.0', quote_volume_24h: '800', high_24h: '', low_24h: ''},
      BNBUSDT: {price: '600', change_24h_pct: '0.5', quote_volume_24h: '700', high_24h: '', low_24h: ''},
      XRPUSDT: {price: '2.35', change_24h_pct: '-4.0', quote_volume_24h: '600', high_24h: '', low_24h: ''},
      PEPEUSDT: {price: '0.00001', change_24h_pct: '-9.0', quote_volume_24h: '500000', high_24h: '', low_24h: ''},
    },
    count: 6, fetched_at: '2026-12-21T10:17:00.000Z',
  } as never);
  mockedApi.system.mockResolvedValue({
    cpu_percent: 1, ram_used_gb: 1, ram_total_gb: 16, disk_free_gb: 10, disk_total_gb: 125,
    gpu: 'NVIDIA RTX', gpu_percent: 42, vram_percent: 58, vram_used_mb: 9500, vram_total_mb: 16384,
    poll_interval_seconds: 5, stale_after_seconds: 30,
  });
  mockedApi.candles.mockResolvedValue(candleSnapshot([candle(1797848160)]));
  mockedApi.historyParquetStatus.mockResolvedValue({
    entries: [], total_rows: 0, total_bytes: 0, files: 0, stale_files: 0,
    all_checksums_ok: true, last_error: null,
  } as never);
  mockedApi.historyParquetExport.mockResolvedValue({
    interval: '1m', results: [], failed: [], skipped: [], source: 'test',
  } as never);
  mockedApi.historyDatasetStatus.mockResolvedValue({datasets: [], count: 0} as never);
  mockedApi.predictionJournalStatus.mockResolvedValue({count: 0, invalid_lines: 0, records: []} as never);
  mockedApi.historyBaselines.mockResolvedValue({
    mode: 'walk_forward', folds_count: 5, folds: [],
    symbol: 'BTCUSDT', interval: '1m', horizon_bars: 5, rows_total: 1500,
    labeled_rows: 1460, excluded_flat_rows: 4, train_rows: 1017, embargo_rows: 5,
    test_rows: 438, test_up_rows: 220, test_down_rows: 218, train_majority: 'UP',
    strategies: {
      always_up: { scored: 438, correct: 220, accuracy_pct: 50.23, balanced_accuracy_pct: 50, confusion: { tp: 220, tn: 0, fp: 218, fn: 0 } },
      momentum: { scored: 438, correct: 263, accuracy_pct: 60.05, balanced_accuracy_pct: 60.1, confusion: { tp: 150, tn: 113, fp: 105, fn: 70 } },
      logistic: { scored: 438, correct: 270, accuracy_pct: 61.64, balanced_accuracy_pct: 61.2, brier_score: 0.238, advantage_verdict: 'ADVANTAGE_NOT_CONFIRMED', advantage_margin_pct: 3.4, confusion: { tp: 155, tn: 115, fp: 103, fn: 65 } },
    },
  } as never);
  mockedApi.historyDatasetBuild.mockResolvedValue({
    dataset_id: 'abc123abc123abcd', format: 'stage07-data003-v1', interval: '1m',
    as_of_ms: null, built_at: '2026-12-24T10:00:00+00:00', status: 'DEGRADED',
    series_count: 5, ok_count: 3, degraded_count: 2, invalid_count: 0, error_count: 0,
    total_rows: 7542, total_missing_steps: 17, total_excluded_after_as_of: 0,
    total_feature_rows: 7400,
    label_version: 'triple-barrier-v1',
    label_params: {tp_mult: 2, sl_mult: 1, vertical_bars: 30},
    total_labeled_rows: 7357,
    label_counts: {TP_FIRST: 1800, SL_FIRST: 4200, TIMEOUT: 1340, AMBIGUOUS: 17},
    label_counts_pct: {TP_FIRST: 24.47, SL_FIRST: 57.09, TIMEOUT: 18.21, AMBIGUOUS: 0.23},
    label_excluded: {missing_atr: 65, zero_atr: 0, insufficient_future: 120, gap_in_lookahead: 0},
    first_degraded: [
      {symbol: 'BTCUSDT', interval: '1m', missing_steps: 12, rows: 4000},
      {symbol: 'ETHUSDT', interval: '1m', missing_steps: 5, rows: 3542},
    ],
    series: [],
  } as never);
  mockedApi.systemSelfcheck.mockResolvedValue({
    status: 'warn', checked_at: '2026-12-24T10:00:00+00:00',
    checks: [
      { id: 'binance', title: 'Зв’язок із Binance', status: 'ok', detail: 'Binance відповідає.', advice: '' },
      { id: 'universe', title: 'Список монет (універс)', status: 'warn', detail: 'Поки доступні лише 5 основних монет.', advice: 'Зачекайте близько хвилини — програма повторить запит сама.' },
    ],
  } as never);
  mockedApi.universe.mockResolvedValue({
    symbols: ['BTCUSDT', 'ETHUSDT', 'SOLUSDT', 'BNBUSDT', 'XRPUSDT', 'PEPEUSDT'],
    count: 6, featured: ['BTCUSDT', 'ETHUSDT', 'SOLUSDT', 'BNBUSDT', 'XRPUSDT'],
    source: 'BINANCE_EXCHANGEINFO', discovered_at: '2026-12-23T00:00:00+00:00', error: null,
  });
  mockedApi.price.mockResolvedValue({
    symbol: 'PEPEUSDT', price: '0.00001', bid: '0.000009', ask: '0.000011',
    change_24h_pct: '1.5', quote_volume_24h: '1234', status: 'TIME_UNVERIFIED',
  });
  mockedApi.walletLimitOrders.mockResolvedValue({ orders: [], mode: 'PAPER_ONLY' } as never);
  mockedApi.walletLimitOrdersEvaluate.mockResolvedValue({ executed: [], failed: [], rejected: [], mode: 'PAPER_ONLY' } as never);
  mockedApi.notifications.mockResolvedValue({ items: [], latest_id: 0 } as never);
  mockedApi.notificationsTest.mockResolvedValue({ id: 1, ts: '2026-12-24T10:00:00+00:00', level: 'info', category: 'system', title: 'Тестове сповіщення', detail: '' } as never);
  mockedApi.mySignals.mockResolvedValue({
    signals: [], history: [], active_count: 0, history_total: 0, updated_at_ms: null,
    gate_ready: true, min_accuracy_pct: 60, gate_min_scored: 100,
    assumptions: {sl_atr_mult: 1, tp1_atr_mult: 2, tp2_atr_mult: 3, expiry_bars: 15, fee_roundtrip_pct: 0.2, slippage_per_side_pct: 0.05},
  } as never);
  mockedApi.signalSettings.mockResolvedValue({
    min_accuracy_pct: 60, gate_min_scored: 100, intervals: ['1m', '3m', '5m'],
    notifications: {enabled: true, sound: true, types: {new: true, strong: true, strengthened: true, weakened: true, invalidated: true, tp: true, sl: true, completed: true}},
  } as never);
  mockedApi.saveSignalSettings.mockResolvedValue({
    min_accuracy_pct: 60, gate_min_scored: 100, intervals: ['1m', '3m', '5m'],
    notifications: {enabled: true, sound: true, types: {new: true, strong: true, strengthened: true, weakened: true, invalidated: true, tp: true, sl: true, completed: true}},
  } as never);
  mockedApi.signalVoting.mockResolvedValue({
    symbol: 'BTCUSDT', interval: '1m', rows: [], gate_ready: true, admitted_count: 0,
    min_accuracy_pct: 60, gate_min_scored: 100,
  } as never);
  mockedApi.systemStorage.mockResolvedValue({
    budget_bytes: 8589934592, used_bytes: 2097152, budget_used_pct: 0.0,
    free_bytes: 100000000000, min_free_bytes: 1073741824, reserve_ok: true,
    cleanup: {
      categories: [
        { id: 'temp_files', label: 'Тимчасові файли незавершених записів (старші 10 хвилин)', files: [{ path: 'history/manifest.json.tmp', bytes: 512 }], total_bytes: 512 },
        { id: 'orphan_parquet', label: 'Parquet без JSONL-джерела (осиротілі експорти)', files: [], total_bytes: 0 },
      ],
      total_reclaimable_bytes: 512, include_unpinned_parquet: false,
    },
    protected_note: 'Гаманець, журнали прогнозів, стан циклу, реєстр ордерів і JSONL-історія очисткою не видаляються ніколи — видаляються лише похідні дані, які програма перебудує сама.',
    checked_at: '2026-12-24T10:00:00+00:00',
  } as never);
  mockedApi.systemStorageCleanup.mockResolvedValue({
    budget_bytes: 8589934592, used_bytes: 1048576, budget_used_pct: 0.0,
    free_bytes: 100000000000, min_free_bytes: 1073741824, reserve_ok: true,
    cleanup: { categories: [], total_reclaimable_bytes: 0, include_unpinned_parquet: false },
    protected_note: 'Гаманець, журнали прогнозів, стан циклу, реєстр ордерів і JSONL-історія очисткою не видаляються ніколи — видаляються лише похідні дані, які програма перебудує сама.',
    checked_at: '2026-12-24T10:00:00+00:00',
    applied: true, deleted_files: 1, deleted_bytes: 512, errors: [],
  } as never);
  mockedApi.historyStatus.mockResolvedValue({
    entries: [{ symbol: 'BTCUSDT', interval: '1m', candles: 1500, first_open_time_ms: 1, last_open_time_ms: 2, gaps_total: 0, gaps: [], conflicts: 0, bytes: 2048, sha256: 'x', checksum_ok: true }],
    total_candles: 1500, total_bytes: 2048, disk_limit_bytes: 536870912,
    all_checksums_ok: true, supported_intervals: ['15m', '1h', '1m'], last_error: null,
  } as never);
  mockedApi.historyBackfill.mockResolvedValue({
    interval: '1m',
    results: [{ symbol: 'BTCUSDT', added: 10, duplicates: 0, conflicts: 0, skipped_forming: 0, reached_latest: true, last_open_time_ms: 3 }],
    failed: [], source: 'test',
  } as never);
});
afterEach(async () => {
  await act(async () => { root.unmount(); });
  container.remove();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe('market dashboard review regressions', () => {
  it('applies an in-flight BTC response when selection returns A→B→A', async () => {
    const btc = deferred<Awaited<ReturnType<typeof api.candles>>>();
    mockedApi.candles.mockImplementation(symbol => symbol === 'BTCUSDT' ? btc.promise : Promise.resolve(candleSnapshot([candle(1797848160)])));
    await renderApp();
    expect(mockedApi.candles).toHaveBeenCalledTimes(1);

    const cards = [...container.querySelectorAll<HTMLButtonElement>('.coin-card')];
    await act(async () => { cards.find(card => card.textContent?.includes('ETH/USDT'))!.click(); });
    await act(async () => { cards.find(card => card.textContent?.includes('BTC/USDT'))!.click(); });
    expect(mockedApi.candles).toHaveBeenCalledTimes(2);

    await act(async () => { btc.resolve(candleSnapshot([candle(1797848160)])); await btc.promise; });
    expect(container.querySelectorAll('.candlestick-svg rect')).toHaveLength(1);
    expect(container.querySelector('.chart-empty')).toBeNull();
  });

  it('keeps last good candles and marks a failed refresh; cold failure has no false receipt time', async () => {
    mockedApi.candles
      .mockResolvedValueOnce(candleSnapshot([candle(1797848160), candle(1797848220)]))
      .mockRejectedValueOnce(new Error('simulated candle outage'));
    await renderApp();
    expect(container.querySelectorAll('.candlestick-svg rect')).toHaveLength(2);

    await act(async () => { await vi.advanceTimersByTimeAsync(15000); });
    expect(container.querySelectorAll('.candlestick-svg rect')).toHaveLength(2);
    expect(container.querySelector('.chart-legend')?.textContent).toContain('Кількість 2/2 · вік останньої 0.1 с');
    expect(container.textContent).toContain('Не вдалося оновити свічки. Показано останні отримані дані.');
    expect(container.querySelector('.chart-legend')?.textContent).toContain('Отримано');

    await act(async () => { root.unmount(); });
    root = createRoot(container);
    mockedApi.candles.mockRejectedValue(new Error('simulated cold-start outage'));
    await renderApp();
    expect(container.querySelector('.chart-empty')).not.toBeNull();
    expect(container.textContent).toContain('Не вдалося завантажити свічки.');
    expect(container.querySelector('.chart-legend')?.textContent).not.toContain('Отримано');
  });

  it('labels USDT values accurately, preserves Bid/Ask precision, and treats zero change as neutral', async () => {
    mockedApi.prices.mockResolvedValue({ ...snapshot, quotes: [snapshot.quotes[0], {
      ...snapshot.quotes[0], symbol: 'BTCUSDT', status: 'TIME_UNVERIFIED',
      price: '95000.50', bid: '95000.500001', ask: '95000.500179', spread: '0.000178',
      change_24h_pct: '0',
    }] });
    await renderApp();
    const xrpCard = [...container.querySelectorAll<HTMLElement>('.coin-card')].find(card => card.textContent?.includes('XRP/USDT'))!;
    expect(xrpCard.textContent).toContain('2.35 USDT');
    expect(xrpCard.querySelector('.change')?.textContent).toBe('0.00%');
    expect(xrpCard.querySelector('.change')?.classList.contains('flat')).toBe(true);
    expect(xrpCard.querySelector('.change')?.classList.contains('up')).toBe(false);

    await act(async () => { xrpCard.click(); });
    expect(container.querySelector('.bid')?.textContent).toBe('2.345600 USDT');
    expect(container.querySelector('.ask')?.textContent).toBe('2.345780 USDT');
    expect(container.querySelector('.spread-box b')?.textContent).toBe('0.000180 USDT');
    const selectedChange = container.querySelector('.chart-current .flat');
    expect(selectedChange?.textContent).toBe('0.00%');
    expect(container.querySelector('.chart-current .up')).toBeNull();
    const xrpRow = [...container.querySelectorAll<HTMLTableRowElement>('tbody tr')].find(row => row.textContent?.includes('XRP'))!;
    expect(xrpRow.cells[2].textContent).toBe('0.00%');
    expect(xrpRow.cells[2].classList.contains('flat')).toBe(true);
    expect(container.textContent).not.toContain('$2.');
  });

  it('surfaces stale exchange ticker closeTime diagnostics in the market status banner', async () => {
    mockedApi.prices.mockResolvedValue({
      ...snapshot,
      status: 'DISCONNECTED',
      quotes: [{ symbol: 'BTCUSDT', status: 'UNAVAILABLE', error: 'Остання угода BTCUSDT застаріла: вік 86400.0 с.' }],
      quotes_received: 0,
      last_cycle_success: false,
    });
    await renderApp();
    expect(container.querySelector('.error-note')?.textContent).toContain('вік 86400.0 с');
  });

  it('labels a failed price refresh as cached until the server freshness threshold expires', async () => {
    mockedApi.prices.mockResolvedValueOnce(snapshot).mockRejectedValue(new Error('backend offline'));
    await renderApp();
    const xrpCard = [...container.querySelectorAll<HTMLElement>('.coin-card')].find(card => card.textContent?.includes('XRP/USDT'))!;
    expect(xrpCard.querySelector('.data-status')?.textContent).toContain('Отримано');

    await act(async () => { await vi.advanceTimersByTimeAsync(5000); });
    expect(xrpCard.querySelector('.data-status')?.textContent).toBe('Кеш · 6 с');
    expect(xrpCard.querySelector('.data-status')?.getAttribute('title')).toContain('локального кешу');

    await act(async () => { await vi.advanceTimersByTimeAsync(30000); });
    expect(xrpCard.querySelector('.data-status')?.textContent).toBe('Застарілі · 36 с');
  });

  it('renders chart event and receive times in Europe/Kyiv independent of host timezone', async () => {
    const previousTz = process.env.TZ;
    process.env.TZ = 'America/New_York';
    try {
      mockedApi.candles.mockResolvedValue(candleSnapshot([candle(1797848160)]));
      await renderApp();
      const expected = new Intl.DateTimeFormat('uk-UA', { timeZone: 'Europe/Kyiv', hour: '2-digit', minute: '2-digit' })
        .format(new Date(1797848160 * 1000));
      const expectedReceived = new Intl.DateTimeFormat('uk-UA', { timeZone: 'Europe/Kyiv', hour: '2-digit', minute: '2-digit', second: '2-digit' })
        .format(new Date('2026-12-21T10:17:00Z'));
      expect(container.querySelector('.candlestick-svg')?.textContent).toContain(expected);
      expect(container.querySelector('.candlestick-svg title')?.textContent).toContain(expected);
      expect(container.querySelector('.chart-legend')?.textContent).toContain(`Отримано ${expectedReceived}`);
    } finally {
      if (previousTz === undefined) delete process.env.TZ;
      else process.env.TZ = previousTz;
    }
  });

  it('menu items carry hover descriptions shown after a 3s hold (has-tooltip)', async () => {
    await renderApp();
    const navButtons = [...container.querySelectorAll<HTMLButtonElement>('nav .nav-item')];
    expect(navButtons.length).toBeGreaterThanOrEqual(6); // 0.1.46: дубль «Ринок зараз» прибрано з меню
    for (const button of navButtons) {
      expect(button.classList.contains('has-tooltip')).toBe(true);
      expect(button.dataset.tooltip && button.dataset.tooltip.length).toBeGreaterThan(10);
      expect(button.getAttribute('title')).toBeNull(); // no competing native tooltip
    }
    const walletButton = navButtons.find(button => button.textContent?.includes('Віртуальний гаманець'))!;
    expect(walletButton.dataset.tooltip).toContain('Віртуальні USDT');
    // CSS delay itself is visual: styles.css must hold the 3s hover delay.
    const { readFileSync } = await import('node:fs');
    const css = readFileSync(`${process.cwd()}/frontend/src/styles.css`, 'utf8');
    expect(css).toContain('.has-tooltip:hover::after');
    expect(css).toContain('ease 3s');
  });
});

describe('topbar system summary (0.1.23)', () => {
  it('shows rounded CPU/RAM/GPU/VRAM/HDD bars and the Binance glow dot in the top panel', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Стан системи',
    }));
    await renderApp();
    const widget = container.querySelector('.system-widget');
    expect(widget?.textContent).toContain('CPU');
    expect(widget?.textContent).toContain('1%');   // cpu_percent = 1
    expect(widget?.textContent).toContain('6%');   // RAM 1/16 ГБ
    expect(widget?.textContent).toContain('42%');  // gpu_percent
    expect(widget?.textContent).toContain('58%');  // vram_percent
    expect(widget?.textContent).toContain('92%');  // HDD (125-10)/125
    expect(widget?.textContent).toContain('BINANCE API');
    expect(container.querySelector('.glow-dot')).not.toBeNull();
    // Окрему текстову пігулку підключення праворуч прибрано за проханням користувача (0.1.25).
    expect(container.querySelector('.top-right .connection')).toBeNull();
    expect(container.querySelector('.system-compact-rows')?.textContent).toContain('Binance API');
    expect(container.querySelector('.system-compact-rows')?.textContent).toContain('VRAM 9,500 із 16,384 МБ');
  });
});

describe('history block on dashboard (Stage 07 step 1)', () => {
  beforeEach(() => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Стан системи',
    }));
  });
  it('shows stored 1m candle count and collects history on button click', async () => {
    await renderApp();
    expect(container.textContent).toContain('Історія свічок 1m:');
    expect(container.textContent).toContain('1,500 свічок');

    const button = [...container.querySelectorAll<HTMLButtonElement>('button')]
      .find(item => item.textContent?.includes('Історія основних 5 монет'));
    expect(button).toBeTruthy();
    await act(async () => { button!.click(); });
    // Основні 5 монет збираються по одній (ALL = увесь універс, окрема кнопка).
    expect(mockedApi.historyBackfill).toHaveBeenCalledWith('BTCUSDT', '1m');
    expect(mockedApi.historyBackfill).toHaveBeenCalledTimes(5);
    expect(container.textContent).toContain('Завантажено свічок 1m: +50');
  });

  it('shows the thin busy line and ЗАГРУЗКА badge while a background task runs (0.2.28)', async () => {
    mockedApi.historyBackfill.mockImplementation(() => new Promise(() => {}));
    await renderApp();
    expect(container.querySelector('.system-busy-line')).toBeNull();
    const button = [...container.querySelectorAll<HTMLButtonElement>('button')]
      .find(item => item.textContent?.includes('Історія основних 5 монет'))!;
    await act(async () => { button.click(); });
    expect(container.textContent).toContain('ЗАГРУЗКА');
    expect(container.querySelector('.system-busy-line')).not.toBeNull();
  });

  it('exports stored history to Parquet for the whole universe on button click (Stage 07 step 2)', async () => {
    await renderApp();
    expect(container.textContent).toContain('Parquet:');
    const button = [...container.querySelectorAll<HTMLButtonElement>('button')]
      .find(item => item.textContent?.includes('Експорт у Parquet'));
    expect(button).toBeTruthy();
    await act(async () => { button!.click(); });
    expect(mockedApi.historyParquetExport).toHaveBeenCalledWith('ALL', '1m');
    expect(container.textContent).toContain('Експортовано в Parquet (1m): 0 файлів, 0 рядків.');
  });

  it('shows per-series history details on toggle (0.1.30)', async () => {
    await renderApp();
    const toggle = [...container.querySelectorAll<HTMLButtonElement>('button')]
      .find(item => item.textContent?.includes('Деталі історії'));
    expect(toggle).toBeTruthy();
    await act(async () => { toggle!.click(); });
    const details = container.querySelector('.history-details');
    expect(details?.textContent).toContain('BTCUSDT');
    expect(details?.textContent).toContain('1,500');
    expect(details?.textContent).toContain('1m');
  });

  it('keep-awake toggle persists the preference (0.1.30)', async () => {
    await renderApp();
    const settingsButton = [...container.querySelectorAll<HTMLButtonElement>('button')]
      .find(button => button.textContent?.trim() === 'Налаштування')!;
    await act(async () => { settingsButton.click(); });
    const checkbox = container.querySelector<HTMLInputElement>('.keep-awake-row input[type="checkbox"]');
    expect(checkbox).toBeTruthy();
    expect(container.textContent).toContain('Не давати ПК засинати');
    await act(async () => { checkbox!.click(); });
    expect(localStorage.getItem('crypto-ai-scalper.keep-awake.v1')).toBe('1');
  });

  it('settings shows the data folder and migrates it to the program folder (0.2.30)', async () => {
    const migrate = vi.fn(async () => ({ ok: true, target: 'F:\\AI\\data', files: 42, bytes: 12345, restarted: true }));
    const apiWindow = window as unknown as { marketApi?: unknown };
    apiWindow.marketApi = {
      request: vi.fn(), post: vi.fn(), setKeepAwake: vi.fn(),
      getDataDir: vi.fn(async () => ({
        current: 'C:\\Users\\x\\AppData\\Local\\Crypto AI Scalper Pro 2 Z', source: 'default',
        defaultDir: 'C:\\Users\\x\\AppData\\Local\\Crypto AI Scalper Pro 2 Z',
        pointerPath: 'F:\\AI\\data-folder.txt', programDir: 'F:\\AI', programDataDir: 'F:\\AI\\data',
      })),
      migrateDataDir: migrate,
    };
    try {
      await renderApp();
      const settingsButton = [...container.querySelectorAll<HTMLButtonElement>('button')]
        .find(button => button.textContent?.trim() === 'Налаштування')!;
      await act(async () => { settingsButton.click(); });
      expect(container.textContent).toContain('Папка даних програми');
      expect(container.textContent).toContain('стандартна папка AppData');
      const move = [...container.querySelectorAll<HTMLButtonElement>('button')]
        .find(button => button.textContent?.includes('Дані — у папці програми'))!;
      expect(move).toBeTruthy();
      await act(async () => { move.click(); });
      expect(migrate).toHaveBeenCalledWith('program');
      expect(container.textContent).toContain('Готово: дані тепер у папці');
    } finally {
      delete apiWindow.marketApi;
    }
  });
});


describe('non-featured coin price diagnostics (0.1.35)', () => {
  it('shows the concrete price error instead of a silent no-data', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'PEPEUSDT', interval: '1m', sidebarOpen: true, page: 'Панель керування',
    }));
    mockedApi.price.mockRejectedValue(new Error('Binance тимчасово обмежив запити'));
    await renderApp();
    expect(container.textContent).toContain('Не вдалося отримати свіжу ціну PEPEUSDT');
    expect(container.textContent).toContain('Binance тимчасово обмежив запити');
    expect(container.textContent).toContain('кожні 5 секунд');
  });
});

describe('selfcheck block (0.1.36)', () => {
  it('shows plain-language problems with what-to-do advice', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Стан системи',
    }));
    await renderApp();
    expect(container.textContent).toContain('Самоперевірка:');
    expect(container.textContent).toContain('Список монет (універс)');
    expect(container.textContent).toContain('Що робити: Зачекайте близько хвилини');
    expect(container.textContent).toContain('є зауваження');
  });
});

describe('dataset build button (0.1.37, DATA-003)', () => {
  it('builds the dataset for the current interval and reports gaps honestly', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Стан системи',
    }));
    await renderApp();
    const buttons = Array.from(container.querySelectorAll('button'));
    const button = buttons.find(candidate => candidate.textContent?.includes('Зібрати датасет') && !candidate.closest('.data-guide'));
    expect(button).toBeTruthy();
    await act(async () => { button!.click(); });
    expect(mockedApi.historyDatasetBuild).toHaveBeenCalledWith('ALL', '1m');
    expect(container.textContent).toContain('Датасет abc123abc123abcd (1m): є прогалини в даних');
    expect(container.textContent).toContain('Пропущено свічок загалом: 17');
    expect(container.textContent).toContain('Серії з прогалинами: BTCUSDT (1m): пропущено свічок 12');
    expect(container.textContent).toContain('Повних рядків ознак: 7,400');
    expect(container.textContent).toContain('Міток triple-barrier: розмічено 7,357');
    expect(container.textContent).toContain('спочатку тейк 1,800 (24.47%)');
    expect(container.textContent).toContain('спочатку стоп 4,200 (57.09%)');
    expect(container.textContent).toContain('час вийшов 1,340 (18.21%)');
    expect(container.textContent).toContain('обидві межі в одній свічці 17 (0.23%)');
  });
});

describe('stale universe cache honesty (AUD-18)', () => {
  it('marks a cached universe as possibly stale instead of fresh', async () => {
    mockedApi.universe.mockResolvedValue({
      symbols: ['BTCUSDT', 'ETHUSDT', 'SOLUSDT', 'BNBUSDT', 'XRPUSDT', 'PEPEUSDT'],
      count: 6, featured: ['BTCUSDT', 'ETHUSDT', 'SOLUSDT', 'BNBUSDT', 'XRPUSDT'],
      source: 'BINANCE_EXCHANGEINFO_CACHE', discovered_at: '2026-12-23T00:00:00+00:00',
      error: 'ConnectionError: reset',
    } as never);
    await renderApp();
    expect(container.textContent).toContain('кеш — список може бути застарілим');
    const navButton = [...container.querySelectorAll<HTMLButtonElement>('button')]
      .find(button => button.textContent?.includes('Стан системи'))!;
    await act(async () => { navButton.click(); });
    expect(container.textContent).toContain('Список монет застарів (показано кеш)');
    expect(container.textContent).toContain('ConnectionError: reset');
  });
});

describe('baselines button (0.1.41, ML-003)', () => {
  it('reports momentum accuracy against the naive always-up bar', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Стан системи',
    }));
    await renderApp();
    const buttons = Array.from(container.querySelectorAll('button'));
    const button = buttons.find(candidate => candidate.textContent?.includes('Бейзлайн') && !candidate.closest('.data-guide'));
    expect(button).toBeTruthy();
    await act(async () => { button!.click(); });
    expect(mockedApi.historyBaselines).toHaveBeenCalledWith('BTCUSDT', '1m', 5);
    expect(container.textContent).toContain('Бейзлайн BTCUSDT (1m, горизонт 5 барів)');
    expect(container.textContent).toContain('momentum 60.05% точності');
    expect(container.textContent).toContain('«завжди вгору» 50.23%');
  });
});

describe('walk-forward button (0.1.42, ML-002)', () => {
  it('reports pooled logistic accuracy across folds', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Стан системи',
    }));
    await renderApp();
    const buttons = Array.from(container.querySelectorAll('button'));
    const button = buttons.find(candidate => candidate.textContent?.includes('Walk-forward') && !candidate.closest('.data-guide'));
    expect(button).toBeTruthy();
    await act(async () => { button!.click(); });
    expect(mockedApi.historyBaselines).toHaveBeenCalledWith('BTCUSDT', '1m', 5, 5);
    expect(container.textContent).toContain('Walk-forward BTCUSDT (1m, горизонт 5 барів, фолдів 5)');
    expect(container.textContent).toContain('logistic 61.64%');
    expect(container.textContent).toContain('Brier 0.238');
    expect(container.textContent).toContain('перевагу НЕ підтверджено');
  });
});

describe('price refresh never blanks last good values (0.1.43)', () => {
  it('keeps the previous price when the next snapshot quote is unavailable', async () => {
    await renderApp();

    mockedApi.prices.mockResolvedValue({
      ...snapshot,
      quotes: [{ symbol: 'XRPUSDT', status: 'UNAVAILABLE', error: 'немає даних цього разу' }],
    } as never);
    await act(async () => { await vi.advanceTimersByTimeAsync(5000); });

    const btcCardAfter = [...container.querySelectorAll<HTMLElement>('.coin-card')]
      .find(card => card.textContent?.includes('XRP/USDT'))!;
    expect(btcCardAfter.textContent).toContain('2.35 USDT');
    expect(btcCardAfter.querySelector('.coin-price')?.textContent).not.toBe('—');
  });
});

describe('navigation declutter (0.1.46)', () => {
  it('has no duplicate Ринок зараз nav item and shows market sections only on the dashboard', async () => {
    await renderApp();
    const navLabels = [...container.querySelectorAll('button')]
      .map(button => button.textContent ?? '');
    expect(navLabels.some(label => label.trim() === 'Ринок зараз')).toBe(false);
    expect(container.querySelector('.market-overview')).not.toBeNull();

    const walletButton = [...container.querySelectorAll('button')]
      .find(button => button.textContent?.includes('Віртуальний гаманець'))!;
    await act(async () => { walletButton.click(); });
    expect(container.querySelector('.market-overview')).toBeNull();
    expect(container.querySelector('.content-grid')).toBeNull();

    const historyButton = [...container.querySelectorAll('button')]
      .find(button => button.textContent?.includes('Історія операцій'))!;
    await act(async () => { historyButton.click(); });
    expect(container.querySelector('.market-overview')).toBeNull();
  });
});

describe('overview filters and pagination (0.1.47)', () => {
  it('sorts by 24h losers from universe tickers', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Панель керування',
    }));
    await renderApp();
    const filterButton = [...container.querySelectorAll('button')]
      .find(button => button.textContent?.includes('Падіння'))!;
    expect(filterButton).toBeTruthy();
    await act(async () => { filterButton.click(); });
    const rows = [...container.querySelectorAll('tbody tr')];
    expect(rows.length).toBeGreaterThan(0);
    expect(rows[0].textContent).toContain('PEPE');
    expect(container.textContent).toContain('Показано 6 з 6');
  });

  it('loads the next 20 rows when the sentinel scrolls into view (wheel infinity)', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Панель керування',
    }));
    let intersect: ((entries: {isIntersecting: boolean}[]) => void) | null = null;
    vi.stubGlobal('IntersectionObserver', class {
      constructor(cb: (entries: {isIntersecting: boolean}[]) => void) { intersect = cb; }
      observe() {}
      disconnect() {}
      unobserve() {}
    });
    try {
      mockedApi.universe.mockResolvedValue({
        symbols: Array.from({length: 25}, (_, i) => `COIN${i}USDT`),
        count: 25, featured: ['BTCUSDT', 'ETHUSDT', 'SOLUSDT', 'BNBUSDT', 'XRPUSDT'],
        source: 'BINANCE_EXCHANGEINFO', discovered_at: '2026-12-23T00:00:00+00:00', error: null,
      } as never);
      await renderApp();
      expect(container.querySelectorAll('tbody tr').length).toBe(20);
      expect(container.textContent).toContain('Показано 20 з 30');
      await act(async () => { intersect?.([{isIntersecting: true}]); });
      expect(container.querySelectorAll('tbody tr').length).toBe(30);
      expect(container.textContent).toContain('Показано 30 з 30');
    } finally {
      vi.unstubAllGlobals();
    }
  });
});

describe('wallet coin sync and price hint (0.1.47)', () => {
  it('keeps the dashboard coin in the wallet form and shows its price', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'PEPEUSDT', interval: '1m', sidebarOpen: true, page: 'Панель керування',
    }));
    mockedApi.walletStatus.mockResolvedValue({
      initialized: true, quote_asset: 'USDT', cash_usdt: '10000', reserved_usdt: '0',
      available_usdt: '10000', mode: 'PAPER_ONLY', positions: [],
      trading_fees_paid_usdt: '0', realized_gross_pnl_usdt: '0', net_trading_result_usdt: '0',
      net_result_closed_usdt: '0', buy_fees_open_usdt: '0',
      fee_assumptions: {maker_rate: '0.001', taker_rate: '0.001', bnb_discount: '0', source: 'test', as_of: '2026-12-23', note: 'test fixture'},
    } as never);
    mockedApi.protectiveStatus.mockResolvedValue({initialized: true, mode: 'PAPER_ONLY', orders: []} as never);
    await renderApp();
    const walletButton = [...container.querySelectorAll('button')]
      .find(button => button.textContent?.includes('Віртуальний гаманець'))!;
    await act(async () => { walletButton.click(); });
    const coinInput = container.querySelector<HTMLInputElement>('input[aria-label="Монета для угоди"]')!;
    expect(coinInput).toBeTruthy();
    expect(coinInput.value).toBe('PEPEUSDT');
    expect(mockedApi.price).toHaveBeenCalledWith('PEPEUSDT');
    expect(container.textContent).toContain('0.00001 USDT');

    await act(async () => {
      const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value')!.set!;
      setter.call(coinInput, 'ETHUSDT');
      coinInput.dispatchEvent(new Event('input', { bubbles: true }));
    });
    const saved = JSON.parse(localStorage.getItem('crypto-ai-scalper.workspace.v1') ?? '{}');
    expect(saved.symbol).toBe('ETHUSDT');
  });
});

describe('App open positions bar + click-to-chart (0.1.49)', () => {
  it('shows open positions at the top of the dashboard and opens the coin chart from the bar', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Панель керування',
    }));
    mockedApi.walletStatus.mockResolvedValue({
      initialized: true,
      positions: [{ symbol: 'PEPEUSDT', quantity: '1000000', cost_usdt: '3.89', average_cost_usdt: '0.00000389' }],
    } as never);
    mockedApi.protectiveStatus.mockResolvedValue({ initialized: true, mode: 'PAPER_ONLY', orders: [] } as never);
    mockedApi.price.mockResolvedValue({
      symbol: 'PEPEUSDT', status: 'TIME_UNVERIFIED', price: '0.00000389',
      bid: '0.00000388', ask: '0.00000389',
    } as never);
    await renderApp();

    const bar = container.querySelector('.positions-bar');
    expect(bar).not.toBeNull();
    expect(bar?.textContent).toContain('Відкриті позиції');
    expect(bar?.textContent).toContain('0.00000389 USDT');
    expect(bar?.querySelector('.position-current-price')?.textContent).toContain('USDT');

    const coinButton = [...container.querySelectorAll<HTMLButtonElement>('button.coin-link')]
      .find(button => button.textContent === 'PEPEUSDT')!;
    expect(coinButton).toBeTruthy();
    await act(async () => { coinButton.click(); });

    expect(container.querySelector('#coin-chart')?.textContent).toContain('PEPE/USDT');
    const saved = JSON.parse(localStorage.getItem('crypto-ai-scalper.workspace.v1') ?? '{}') as {symbol?: string};
    expect(saved.symbol).toBe('PEPEUSDT');
  });
});

describe('App overview wheel fallback pagination (0.1.53)', () => {
  it('loads the next 20 on mouse-wheel when the table bottom is near, without IntersectionObserver', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Панель керування',
    }));
    mockedApi.universe.mockResolvedValue({
      symbols: Array.from({length: 25}, (_, i) => `COIN${i}USDT`),
      count: 25, featured: ['BTCUSDT', 'ETHUSDT', 'SOLUSDT', 'BNBUSDT', 'XRPUSDT'],
      source: 'BINANCE_EXCHANGEINFO', discovered_at: '2026-12-23T00:00:00+00:00', error: null,
    } as never);
    await renderApp();
    expect(container.querySelectorAll('tbody tr').length).toBe(20);

    const sentinel = container.querySelector('.table-sentinel') as HTMLElement;
    expect(sentinel).not.toBeNull();
    sentinel.getBoundingClientRect = () => ({
      x: 0, y: 0, top: 0, bottom: 1, left: 0, right: 100, width: 100, height: 1,
      toJSON: () => ({}),
    }) as DOMRect;
    await act(async () => { window.dispatchEvent(new Event('wheel')); });
    expect(container.querySelectorAll('tbody tr').length).toBe(30);
    expect(container.textContent).toContain('Показано 30 з 30');
  });

  it('shows a manual "show more" button and does not auto-expand without scrolling (DIAG-001j)', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Панель керування',
    }));
    mockedApi.universe.mockResolvedValue({
      symbols: Array.from({length: 25}, (_, i) => `COIN${i}USDT`),
      count: 25, featured: ['BTCUSDT', 'ETHUSDT', 'SOLUSDT', 'BNBUSDT', 'XRPUSDT'],
      source: 'BINANCE_EXCHANGEINFO', discovered_at: '2026-12-23T00:00:00+00:00', error: null,
    } as never);
    await renderApp();
    // Без скролу/подій таблиця лишається на перших 20 — жодного авто-розгортання.
    expect(container.querySelectorAll('tbody tr').length).toBe(20);
    const button = [...container.querySelectorAll('button')]
      .find(candidate => candidate.textContent?.includes('Показати ще'));
    expect(button).toBeTruthy();
    await act(async () => { button!.click(); });
    expect(container.querySelectorAll('tbody tr').length).toBe(30);
    expect(container.textContent).toContain('Показано 30 з 30');
  });
});

describe('App data preparation guide (0.1.54)', () => {
  it('names the next button to press based on actual history/parquet state', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Стан системи',
    }));
    mockedApi.historyStatus.mockResolvedValue({
      entries: [{symbol: 'BTCUSDT', interval: '1m', candles: 1500, first_open_time_ms: 1, last_open_time_ms: 2, gaps_total: 0, gaps: [], conflicts: 0, updated_at: '2026-12-23T00:00:00+00:00'}],
      total_candles: 1500, total_bytes: 100000, disk_limit_bytes: 536870912,
      all_checksums_ok: true, supported_intervals: ['1m'], last_error: null,
    } as never);
    mockedApi.historyParquetStatus.mockResolvedValue({
      entries: [], total_rows: 0, total_bytes: 0, files: 0, stale_files: 0,
      all_checksums_ok: true, last_error: null,
    } as never);
    mockedApi.historyDatasetStatus.mockResolvedValue({datasets: [], count: 0} as never);
    await renderApp();

    const guide = container.querySelector('.data-guide');
    expect(guide).not.toBeNull();
    expect(guide?.textContent).toContain('зробить усе по черзі');
    expect(guide?.textContent).toContain('1,500 свічок для 1m');

    mockedApi.historyParquetExport.mockResolvedValue({
      interval: '1m', results: [{symbol: 'BTCUSDT', interval: '1m', rows: 1500}], failed: [], skipped: [], source: 'test',
    } as never);
    const exportButton = [...guide!.querySelectorAll<HTMLButtonElement>('.data-guide-btn')]
      .find(button => button.textContent === 'Експортувати')!;
    expect(exportButton).toBeTruthy();
    await act(async () => { exportButton.click(); });
    expect(mockedApi.historyParquetExport).toHaveBeenCalledWith('ALL', '1m');
  });
});

describe('App data preparation guide stale parquet (0.1.55)', () => {
  it('does not block on stale Parquet: next action is dataset, baseline stays disabled until dataset', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Стан системи',
    }));
    mockedApi.historyStatus.mockResolvedValue({
      entries: [{symbol: 'BTCUSDT', interval: '1m', candles: 1500, first_open_time_ms: 1, last_open_time_ms: 2, gaps_total: 0, gaps: [], conflicts: 0, updated_at: '2026-12-23T00:00:00+00:00'}],
      total_candles: 1500, total_bytes: 100000, disk_limit_bytes: 536870912,
      all_checksums_ok: true, supported_intervals: ['1m'], last_error: null,
    } as never);
    mockedApi.historyParquetStatus.mockResolvedValue({
      entries: [{symbol: 'BTCUSDT', interval: '1m', rows: 1500, bytes: 100, sha256: 'x', source_sha256: 'y', exported_at: null, checksum_ok: true, stale: true}],
      total_rows: 1500, total_bytes: 100, files: 1, stale_files: 1,
      all_checksums_ok: true, last_error: null,
    } as never);
    mockedApi.historyDatasetStatus.mockResolvedValue({datasets: [], count: 0} as never);
    await renderApp();

    const guide = container.querySelector('.data-guide')!;
    expect(guide.textContent).not.toContain('є застарілі'); // 0.1.82: 1 файл = хвіст графіка, не тривога
    expect(guide.textContent).toContain('✓ 2 · Експорт у Parquet'); // 0.1.82: 1 застарілий файл — не «!» (поріг як у самоперевірці, панель/підказка більше не тривожать)
    expect(guide.querySelector('.data-guide-now')).toBeNull();
    const baselineBtn = [...guide.querySelectorAll<HTMLButtonElement>('button')]
      .find(button => button.textContent?.includes('Бейзлайн'))!;
    expect(baselineBtn.disabled).toBe(true);
  });
});

describe('App automatic data pipeline (0.1.56)', () => {
  function seedEmptyState() {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Стан системи',
    }));
    mockedApi.historyStatus.mockResolvedValue({
      entries: [], total_candles: 0, total_bytes: 0, disk_limit_bytes: 536870912,
      all_checksums_ok: true, supported_intervals: ['1m'], last_error: null,
    } as never);
    mockedApi.historyParquetStatus.mockResolvedValue({
      entries: [], total_rows: 0, total_bytes: 0, files: 0, stale_files: 0,
      all_checksums_ok: true, last_error: null,
    } as never);
    mockedApi.historyDatasetStatus.mockResolvedValue({datasets: [], count: 0} as never);
  }

  it('runs history → parquet → dataset → baselines by itself', async () => {
    seedEmptyState();
    mockedApi.historyBackfill.mockResolvedValue({
      interval: '1m', results: [{symbol: 'BTCUSDT', added: 1500, duplicates: 0, conflicts: 0, skipped_forming: 0, reached_latest: true, last_open_time_ms: 3}], failed: [], source: 'test',
    } as never);
    mockedApi.historyParquetExport.mockResolvedValue({
      interval: '1m', results: [{rows: 1500}], failed: [], skipped: [], source: 'test',
    } as never);
    await renderApp();

    const autoButton = container.querySelector<HTMLButtonElement>('.data-guide-auto')!;
    expect(autoButton.textContent).toContain('Зробити все автоматично (усі інтервали)'); // 0.2.25
    await act(async () => { autoButton.click(); });

    expect(mockedApi.historyBackfill).toHaveBeenCalledWith('PEPEUSDT', '1m');
    // 0.2.25: автоматика готує всі інтервали історії, а не лише обраний на графіку
    for(const iv of ['1m','3m','5m','15m','1h']){
      expect(mockedApi.historyBackfill).toHaveBeenCalledWith('BTCUSDT', iv);
      expect(mockedApi.historyParquetExport).toHaveBeenCalledWith('ALL', iv);
      expect(mockedApi.historyDatasetBuild).toHaveBeenCalledWith('ALL', iv);
    }
    expect(mockedApi.historyBackfill.mock.calls.length).toBeGreaterThan(11);
    expect(mockedApi.historyBaselines).toHaveBeenCalledWith('BTCUSDT', '1m', 5);
    expect(mockedApi.historyBaselines).toHaveBeenCalledWith('BTCUSDT', '1m', 5, 5);
    expect(container.textContent).toContain('Автоматика завершила всі кроки');
    expect(container.textContent).toContain('momentum 60.05%');
    expect(container.textContent).toContain('logistic 61.64%');
  });

  it('auto pipeline also launches bulk per-bar training by itself (0.2.41)', async () => {
    seedEmptyState();
    const intervals=['1m','3m','5m','15m','1h'];
    mockedApi.historyStatus.mockResolvedValue({
      entries: intervals.map(iv=>({symbol:'BTCUSDT',interval:iv,candles:1500,gaps_total:0,last_open_time_ms:Date.now()-60000})),
      total_candles: 7500, total_bytes: 0, disk_limit_bytes: 536870912,
      all_checksums_ok: true, supported_intervals: intervals, last_error: null,
    } as never);
    mockedApi.historyDatasetStatus.mockResolvedValue({
      datasets: intervals.map(iv=>({interval:iv,status:'OK',total_rows:1500,error_count:0})),
      count: 5,
    } as never);
    mockedApi.historyParquetStatus.mockResolvedValue({
      entries: intervals.map(iv=>({interval:iv,rows:1500,rows_behind:0})),
      total_rows: 7500, total_bytes: 0, files: 5, stale_files: 0,
      all_checksums_ok: true, last_error: null,
    } as never);
    mockedApi.historyParquetExport.mockResolvedValue({
      interval: '1m', results: [{rows: 1500}], failed: [], skipped: [], source: 'test',
    } as never);
    mockedApi.historyDatasetBuild.mockResolvedValue({dataset_id: 'ds-test', status: 'OK'} as never);
    mockedApi.historyPerBarAll.mockResolvedValue({
      running: false, done: 2, total: 2, recorded: 10, skipped_done: 1,
      failed: [], current: '', error: null, cancelled: false,
    } as never);
    await renderApp();

    const autoButton = container.querySelector<HTMLButtonElement>('.data-guide-auto')!;
    expect(autoButton.textContent).toContain('тренування'); // 0.2.41: навчання — частина автоматики
    await act(async () => { autoButton.click(); });

    expect(mockedApi.historyPerBarAll).toHaveBeenCalledWith('1m', 5);
    expect(container.textContent).toContain('Тренування прогнозів завершено');
    expect(container.textContent).toContain('записано нових прогнозів 10');
  });

  it('stops with manual guidance when the first step fails', async () => {
    seedEmptyState();
    mockedApi.historyBackfill.mockRejectedValue(new Error('мережа недоступна'));
    await renderApp();

    const autoButton = container.querySelector<HTMLButtonElement>('.data-guide-auto')!;
    await act(async () => { autoButton.click(); });

    expect(container.textContent).toContain('Автоматика зупинилася');
    expect(container.textContent).toContain('мережа недоступна');
    expect(mockedApi.historyParquetExport).not.toHaveBeenCalled();
  });
});

describe('App safety pill, brand clock, positions close button (0.1.59)', () => {
  it('shows compact safety pill in topbar, clock under brand, and closes a position from the left button', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Панель керування',
    }));
    mockedApi.walletStatus.mockResolvedValue({
      initialized: true,
      positions: [{ symbol: 'PEPEUSDT', quantity: '1000000', cost_usdt: '3.89', average_cost_usdt: '0.00000389' }],
    } as never);
    mockedApi.protectiveStatus.mockResolvedValue({ initialized: true, mode: 'PAPER_ONLY', orders: [] } as never);
    mockedApi.walletSell.mockResolvedValue({
      side: 'SELL', symbol: 'PEPEUSDT', price: '0.00000388', quantity: '1000000', fee_usdt: '0.0039',
    } as never);
    window.confirm = vi.fn(() => true);
    try {
      await renderApp();

      expect(container.querySelector('.topbar-safety')?.textContent).toContain('БЕЗПЕЧНИЙ РЕЖИМ');
      expect(container.querySelector('.brand-clock')?.textContent).toContain('КИЇВ');
      expect(container.querySelector('.safety-banner')).toBeNull();

      const bar = container.querySelector('.positions-bar')!;
      const closeButton = bar.querySelector<HTMLButtonElement>('.positions-close-btn')!;
      expect(closeButton.textContent).toBe('Закрити');
      expect(bar.firstElementChild?.nextElementSibling?.querySelector('.positions-close-btn')).toBeTruthy();
      await act(async () => { closeButton.click(); });

      expect(mockedApi.walletSell).toHaveBeenCalledWith('PEPEUSDT', '1000000', expect.any(String));
      expect(container.textContent).toContain('Позицію PEPEUSDT закрито.');
    } finally {
      vi.restoreAllMocks();
    }
  });
});

describe('App system section navigation + alert badge (0.1.60)', () => {
  it('moves the system panel into its own sidebar section and dots it when selfcheck warns', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Панель керування',
    }));
    await renderApp();
    expect(container.querySelector('.system-panel')).toBeNull();
    expect(container.querySelector('.nav-status-chip.warn')?.textContent).toBe('НЕ ГОТОВО');

    const navButton = [...container.querySelectorAll<HTMLButtonElement>('button')]
      .find(button => button.textContent?.includes('Стан системи'))!;
    expect(navButton).toBeTruthy();
    await act(async () => { navButton.click(); });

    expect(container.querySelector('.system-panel')).not.toBeNull();
    expect(container.textContent).toContain('Самоперевірка:');
    expect(container.querySelector('.data-guide')).not.toBeNull();
  });
});

describe('0.1.62 topbar cleanup, sidebar settings/logs, auto dataset rebuild', () => {
  it('drops help button and avatar, wraps pill text, opens logs diagnostics and copies', async () => {
    await renderApp();
    expect(container.querySelector('.topbar-safety-text')?.textContent).toContain('БЕЗПЕЧНИЙ РЕЖИМ');
    expect(container.querySelector('.topbar .avatar')).toBeNull();
    expect([...container.querySelectorAll('button')].some(button => button.getAttribute('aria-label') === 'Допомога')).toBe(false);
    Object.defineProperty(navigator, 'clipboard', {value: {writeText: vi.fn(async () => undefined)}, configurable: true});
    const logsButton = [...container.querySelectorAll<HTMLButtonElement>('button')]
      .find(button => button.textContent?.includes('Логи'))!;
    expect(logsButton).toBeTruthy();
    await act(async () => { logsButton.click(); });
    const area = container.querySelector<HTMLTextAreaElement>('.logs-text')!;
    expect(area).toBeTruthy();
    expect(area.value).toContain('Версія: 0.2.92');
    expect(container.querySelector('footer.footer')?.textContent).toContain('0.2.92'); // футер без застарілої 0.1.47
    expect(area.value).toContain('Самоперевірка:');
    const copyButton = [...container.querySelectorAll<HTMLButtonElement>('button')]
      .find(button => button.textContent?.includes('Копіювати діагностику'))!;
    await act(async () => { copyButton.click(); });
    expect(container.textContent).toContain('Скопійовано');
  });

  it('settings button opens the settings page with the keep-awake toggle', async () => {
    await renderApp();
    const settingsButton = [...container.querySelectorAll<HTMLButtonElement>('button')]
      .find(button => button.textContent?.trim() === 'Налаштування')!;
    expect(settingsButton).toBeTruthy();
    await act(async () => { settingsButton.click(); });
    expect(container.querySelector('.settings-panel')).toBeTruthy();
    expect(container.textContent).toContain('Не давати ПК засинати');
  });

  it('auto pipeline re-exports stale parquet and rebuilds an INCOMPLETE dataset', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Стан системи',
    }));
    mockedApi.historyStatus.mockResolvedValue({
      entries: [{symbol: 'BTCUSDT', interval: '1m', candles: 1500, last_open_time_ms: 3, size_bytes: 100, gaps_total: 0, checksum_ok: true, received_count: 1500, expected_count: 1500}],
      total_candles: 1500, total_bytes: 100, disk_limit_bytes: 536870912,
      all_checksums_ok: true, supported_intervals: ['1m'], last_error: null,
    } as never);
    mockedApi.historyParquetStatus.mockResolvedValue({
      entries: [{symbol: 'BTCUSDT', interval: '1m', rows: 1500, bytes: 100, sha256: 'x', source_sha256: 'y', exported_at: null, checksum_ok: true, stale: true}],
      total_rows: 1500, total_bytes: 100, files: 1, stale_files: 1,
      all_checksums_ok: true, last_error: null,
    } as never);
    mockedApi.historyDatasetStatus.mockResolvedValue({
      datasets: [{dataset_id: 'abc', interval: '1m', as_of_ms: null, built_at: '2026-12-21T10:00:00Z', status: 'INCOMPLETE', series_count: 5, ok_count: 4, degraded_count: 0, invalid_count: 0, error_count: 522, total_rows: 10051, total_missing_steps: 0, total_feature_rows: 9801}],
      count: 1,
    } as never);
    mockedApi.historyParquetExport.mockResolvedValue({
      interval: '1m', results: [{rows: 1500}], failed: [], skipped: [], source: 'test',
    } as never);
    mockedApi.historyDatasetBuild.mockResolvedValue({dataset_id: 'def456', status: 'OK'} as never);
    await renderApp();

    const guide = container.querySelector('.data-guide')!;
    expect(guide.textContent).toContain('INCOMPLETE');
    expect(guide.querySelector('.data-guide-now')).toBeNull();
    const autoButton = container.querySelector<HTMLButtonElement>('.data-guide-auto')!;
    await act(async () => { autoButton.click(); });

    expect(mockedApi.historyBackfill).toHaveBeenCalledWith('PEPEUSDT', '1m');
    expect(mockedApi.historyParquetExport).toHaveBeenCalledWith('ALL', '1m');
    expect(mockedApi.historyDatasetBuild).toHaveBeenCalledWith('ALL', '1m');
    expect(container.textContent).toContain('Автоматика завершила всі кроки');
  });

  it('auto pipeline heals a DEGRADED dataset instead of skipping it (0.1.75)', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Стан системи',
    }));
    mockedApi.historyStatus.mockResolvedValue({
      entries: [{symbol: 'BTCUSDT', interval: '1m', candles: 1500, last_open_time_ms: 3, gaps_total: 75, checksum_ok: true}],
      total_candles: 1500, total_bytes: 100, disk_limit_bytes: 536870912,
      all_checksums_ok: true, supported_intervals: ['1m'], last_error: null,
    } as never);
    mockedApi.historyParquetStatus.mockResolvedValue({
      entries: [{symbol: 'BTCUSDT', interval: '1m', rows: 1500, bytes: 100, sha256: 'x', source_sha256: 'y', exported_at: null, checksum_ok: true, stale: false}],
      total_rows: 1500, total_bytes: 100, files: 1, stale_files: 0,
      all_checksums_ok: true, last_error: null,
    } as never);
    mockedApi.historyDatasetStatus.mockResolvedValue({
      datasets: [{dataset_id: 'abc', interval: '1m', as_of_ms: null, built_at: '2026-12-21T10:00:00Z', status: 'DEGRADED', series_count: 529, ok_count: 528, degraded_count: 1, invalid_count: 0, error_count: 0, total_rows: 827950, total_missing_steps: 75, total_feature_rows: 748895}],
      count: 1,
    } as never);
    mockedApi.historyParquetExport.mockResolvedValue({
      interval: '1m', results: [{rows: 1500}], failed: [], skipped: [], source: 'test',
    } as never);
    mockedApi.historyDatasetBuild.mockResolvedValue({dataset_id: 'def456', status: 'OK'} as never);
    await renderApp();

    const guide = container.querySelector('.data-guide')!;
    expect(guide.textContent).toContain('! 3 · Датасет (DEGRADED');
    const autoButton = container.querySelector<HTMLButtonElement>('.data-guide-auto')!;
    expect(autoButton.className).toContain('pulse-attention');
    await act(async () => { autoButton.click(); });

    expect(mockedApi.historyBackfill).toHaveBeenCalledWith('PEPEUSDT', '1m');
    expect(mockedApi.historyParquetExport).toHaveBeenCalledWith('ALL', '1m');
    expect(mockedApi.historyDatasetBuild).toHaveBeenCalledWith('ALL', '1m');
    expect(container.textContent).toContain('Автоматика завершила всі кроки');
    expect(container.textContent).not.toContain('датасет після перезбірки лишився');
  });
});

describe('0.1.63 refresh circle, heading removed, menu status word', () => {
  it('has no big greeting heading; refresh is a circle and clicking reloads prices', async () => {
    await renderApp();
    expect(container.querySelector('.page-heading')).toBeNull();
    expect(container.textContent).not.toContain('Доброго дня');
    const circle = container.querySelector<HTMLButtonElement>('.refresh-circle')!;
    expect(circle).toBeTruthy();
    expect(circle.getAttribute('aria-label')).toBe('Оновити дані');
    expect(container.querySelector('.refresh-alert')).toBeNull();
    const callsBefore = mockedApi.prices.mock.calls.length;
    await act(async () => { circle.click(); });
    expect(mockedApi.prices.mock.calls.length).toBeGreaterThan(callsBefore);
  });

  it('shows a blinking red exclamation on the circle when prices fail', async () => {
    mockedApi.prices.mockRejectedValue(new Error('мережа недоступна'));
    await renderApp();
    expect(container.querySelector('.refresh-circle')).toBeTruthy();
    expect(container.querySelector('.refresh-alert')?.textContent).toBe('!');
  });

  it('does not flash the refresh alert for a universe-cache fallback while prices are connected (0.2.90)', async () => {
    mockedApi.universe.mockResolvedValue({
      symbols: ['BTCUSDT'], count: 1, featured: ['BTCUSDT'],
      source: 'BINANCE_EXCHANGEINFO_CACHE', discovered_at: '2026-12-23T00:00:00+00:00', error: 'exchangeInfo unavailable',
    });
    await renderApp();
    expect(container.querySelector('.refresh-alert')).toBeNull();
  });

  it('shows ЗАГРУЗКА while startup data is still loading (0.2.90)', async () => {
    const pending = deferred<never>();
    mockedApi.systemSelfcheck.mockImplementation(() => pending.promise);
    await renderApp();
    expect(container.querySelector('.nav-status-chip')?.textContent).toBe('ЗАГРУЗКА');
  });

  it('shows ГОТОВО chip when dataset is OK and selfcheck is clean', async () => {
    mockedApi.systemSelfcheck.mockResolvedValue({
      checks: [{id: 'mock', title: 'Все працює', status: 'ok', detail: 'Зауважень немає', advice: null}],
      overall: 'ok',
    } as never);
    mockedApi.historyDatasetStatus.mockResolvedValue({
      datasets: [{dataset_id: 'abc', interval: '1m', as_of_ms: null, built_at: '2026-12-21T10:00:00Z', status: 'OK', series_count: 5, ok_count: 5, degraded_count: 0, invalid_count: 0, error_count: 0, total_rows: 10000, total_missing_steps: 0, total_feature_rows: 9900}],
      count: 1,
    } as never);
    await renderApp();
    expect(container.querySelector('.nav-status-chip.ok')?.textContent).toBe('ГОТОВО');
  });
});

describe('0.1.64 topbar corner circle + attention pulses', () => {
  it('refresh circle lives in the topbar, page-tools row is gone', async () => {
    await renderApp();
    expect(container.querySelector('.page-tools')).toBeNull();
    expect(container.querySelector('.topbar .refresh-circle')).toBeTruthy();
  });

  it('auto button and system nav item pulse while the dataset is not ready', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Стан системи',
    }));
    await renderApp();
    expect(container.querySelector('.data-guide-auto')?.className).toContain('pulse-attention');
    expect(container.querySelector('.nav-item.needs-attention')).toBeTruthy();
  });
});

describe('0.1.65 failed pairs preserved in logs diagnostics', () => {
  it('lists pairs Binance rejected during universe collection', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Стан системи',
    }));
    mockedApi.historyBackfill.mockResolvedValue({
      interval: '1m', results: [], failed: [
        {symbol: 'XYZUSDT', detail: '429'}, {symbol: 'ABCUSDT', detail: '429'},
      ], source: 'test',
    } as never);
    await renderApp();
    const allButton = [...container.querySelectorAll<HTMLButtonElement>('button')]
      .find(button => button.textContent?.includes('Історія всього універсу'))!;
    expect(allButton).toBeTruthy();
    await act(async () => { allButton.click(); });
    const logsButton = [...container.querySelectorAll<HTMLButtonElement>('button')]
      .find(button => button.textContent?.includes('Логи'))!;
    await act(async () => { logsButton.click(); });
    const area = container.querySelector<HTMLTextAreaElement>('.logs-text')!;
    expect(area.value).toContain('XYZUSDT');
    expect(area.value).toContain('ABCUSDT');
  });
});

describe('0.1.66 universe collection progress', () => {
  it('shows a progress bar while pairs are being collected', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Стан системи',
    }));
    const resolvers: Array<(value: never) => void> = [];
    mockedApi.historyBackfill.mockImplementation((() => new Promise<never>((resolve) => {
      resolvers.push(resolve as (value: never) => void);
    })) as never);
    await renderApp();
    const allButton = [...container.querySelectorAll<HTMLButtonElement>('button')]
      .find(button => button.textContent?.includes('Історія всього універсу'))!;
    expect(allButton).toBeTruthy();
    await act(async () => { allButton.click(); });
    const progress = container.querySelector('.auto-progress');
    expect(progress?.textContent).toContain('Іде прогін, зачекайте');
    expect(progress?.textContent).toContain('інтервал 1m'); // 0.2.29: видно, який інтервал іде
    expect(progress?.textContent).toContain('з 6 пар');
    expect(container.querySelector('.auto-progress-fill')).toBeTruthy();
    while (resolvers.length) {
      const pending = resolvers.splice(0);
      await act(async () => {
        pending.forEach(resolve => resolve({results: [{added: 10}], failed: []} as never));
      });
    }
    expect(container.querySelector('.auto-progress')).toBeNull();
    expect(container.textContent).toContain('Завантажено свічок 1m: +60');
  });
});

describe('0.1.67 collection survives a brief network blip', () => {
  it('retries a pair after a brief network blip and keeps loading', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Стан системи',
    }));
    let btcAttempts = 0;
    mockedApi.historyBackfill.mockImplementation((async (symbol: string) => {
      if (symbol === 'BTCUSDT') {
        btcAttempts++;
        if (btcAttempts < 3) throw new Error('мережа недоступна');
      }
      return {results: [{symbol, added: 5}], failed: []};
    }) as never);
    await renderApp();
    const allButton = [...container.querySelectorAll<HTMLButtonElement>('button')]
      .find(button => button.textContent?.includes('Історія всього універсу'))!;
    expect(allButton).toBeTruthy();
    await act(async () => { allButton.click(); });
    await act(async () => { await vi.advanceTimersByTimeAsync(10000); });
    await act(async () => {});
    expect(btcAttempts).toBe(3);
    expect(container.textContent).toContain('Завантажено свічок 1m: +30');
    expect(container.textContent).not.toContain('Не вдалося (1)');
  });

  it('stops after 8 consecutive failed pairs instead of burning through the universe', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Стан системи',
    }));
    mockedApi.universe.mockResolvedValue({
      symbols: Array.from({length: 25}, (_, i) => `COIN${i}USDT`),
      count: 25, featured: ['BTCUSDT'], source: 'BINANCE_EXCHANGEINFO',
      discovered_at: '2026-12-21T10:00:00Z', error: null,
    } as never);
    mockedApi.historyBackfill.mockRejectedValue(new Error('мережа недоступна'));
    await renderApp();
    const allButton = [...container.querySelectorAll<HTMLButtonElement>('button')]
      .find(button => button.textContent?.includes('Історія всього універсу'))!;
    expect(allButton).toBeTruthy();
    await act(async () => { allButton.click(); });
    await act(async () => { await vi.advanceTimersByTimeAsync(60000); });
    await act(async () => {});
    expect(mockedApi.historyBackfill.mock.calls.length).toBe(24);
    expect(container.textContent).toContain('перервано');
    expect(container.textContent).toContain('докачаються лише відсутні');
  });
});

describe('0.1.71 logs errors-only copy + red problems', () => {
  it('lists problems in red and copies only errors, full diagnostics kept', async () => {
    Object.defineProperty(navigator, 'clipboard', {value: {writeText: vi.fn(async () => undefined)}, configurable: true});
    await renderApp();
    const logsButton = [...container.querySelectorAll<HTMLButtonElement>('button')]
      .find(button => button.textContent?.includes('Логи'))!;
    await act(async () => { logsButton.click(); });
    const problems = container.querySelector('.logs-problems')!;
    expect(problems).toBeTruthy();
    expect(problems.textContent).toContain('Що робити: Зачекайте близько хвилини');
    expect(container.querySelector('.logs-text')).toBeTruthy();
    const errButton = [...container.querySelectorAll<HTMLButtonElement>('button')]
      .find(button => button.textContent?.includes('Копіювати тільки помилки'))!;
    expect(errButton).toBeTruthy();
    await act(async () => { errButton.click(); });
    expect(container.textContent).toContain('Скопійовано ✓ — тільки помилки');
  });
});

describe('0.1.72 readiness ignores warn trivia; red dot; fresh pairs skipped', () => {
  it('dataset OK + warn-level selfcheck still shows ГОТОВО, red dot marks problems', async () => {
    mockedApi.historyDatasetStatus.mockResolvedValue({
      datasets: [{dataset_id: 'abc', interval: '1m', as_of_ms: null, built_at: '2026-12-21T10:00:00Z', status: 'OK', series_count: 5, ok_count: 5, degraded_count: 0, invalid_count: 0, error_count: 0, total_rows: 10000, total_missing_steps: 0, total_feature_rows: 9900}],
      count: 1,
    } as never);
    await renderApp();
    expect(container.querySelector('.nav-status-chip.ok')?.textContent).toBe('ГОТОВО');
    expect(container.querySelector('.side-alert-dot')).toBeTruthy();
  });

  it('skips universe pairs that are already fresh and gapless', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Стан системи',
    }));
    const lastOpen = Date.parse('2026-12-21T10:16:30.000Z');
    mockedApi.historyStatus.mockResolvedValue({
      entries: ['BTCUSDT', 'ETHUSDT', 'SOLUSDT', 'BNBUSDT', 'XRPUSDT', 'PEPEUSDT']
        .map(symbol => ({symbol, interval: '1m', candles: 1500, gaps_total: 0, last_open_time_ms: lastOpen})),
      total_candles: 9000, total_bytes: 1000, disk_limit_bytes: 536870912,
      all_checksums_ok: true, supported_intervals: ['1m'], last_error: null,
    } as never);
    await renderApp();
    const allButton = [...container.querySelectorAll<HTMLButtonElement>('button')]
      .find(button => button.textContent?.includes('Історія всього універсу'))!;
    expect(allButton).toBeTruthy();
    await act(async () => { allButton.click(); });
    expect(mockedApi.historyBackfill).not.toHaveBeenCalled();
    expect(container.textContent).toContain('уже свіжа');
  });
});

describe('0.1.73 selfcheck auto-repeats only while warn/error; WF regime note', () => {
  const okReport = {
    status: 'ok', checked_at: '2026-12-21T10:17:00Z',
    checks: [{ id: 'binance', title: 'Зв’язок із Binance', status: 'ok', detail: 'Binance відповідає.', advice: '' }],
  } as never;
  const warnReport = {
    status: 'warn', checked_at: '2026-12-21T10:17:00Z',
    checks: [{ id: 'binance', title: 'Зв’язок із Binance', status: 'warn', detail: 'Тимчасовий збій.', advice: 'Зачекайте.' }],
  } as never;

  it('presses recheck itself after 30s while yellow, then stops when ok', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Стан системи',
    }));
    mockedApi.systemSelfcheck.mockResolvedValueOnce(warnReport).mockResolvedValue(okReport);
    await renderApp();
    expect(mockedApi.systemSelfcheck).toHaveBeenCalledTimes(1);
    expect(container.querySelector('.selfcheck-auto-note')?.textContent).toContain('повториться через 30 с');
    await act(async () => { await vi.advanceTimersByTimeAsync(30000); });
    expect(mockedApi.systemSelfcheck).toHaveBeenCalledTimes(2);
    expect(container.querySelector('.selfcheck-auto-note')).toBeNull();
    expect(container.textContent).toContain('все працює');
  });

  it('does not auto-repeat while selfcheck is ok', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Стан системи',
    }));
    mockedApi.systemSelfcheck.mockResolvedValue(okReport);
    await renderApp();
    expect(mockedApi.systemSelfcheck).toHaveBeenCalledTimes(1);
    await act(async () => { await vi.advanceTimersByTimeAsync(30000); });
    expect(mockedApi.systemSelfcheck).toHaveBeenCalledTimes(1);
    expect(container.querySelector('.selfcheck-auto-note')).toBeNull();
  });

  it('walk-forward note includes logistic accuracy by trend regime', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Стан системи',
    }));
    const metric = (accuracy: number) => ({
      scored: 10, correct: Math.round(accuracy / 10), accuracy_pct: accuracy,
      balanced_accuracy_pct: accuracy, confusion: { tp: 1, tn: 1, fp: 1, fn: 1 },
    });
    mockedApi.historyBaselines.mockResolvedValue({
      mode: 'walk_forward', folds_count: 5, folds: [],
      symbol: 'BTCUSDT', interval: '1m', horizon_bars: 5, rows_total: 1500,
      labeled_rows: 1460, excluded_flat_rows: 4, train_rows: 1017, embargo_rows: 5,
      test_rows: 438, test_up_rows: 220, test_down_rows: 218, train_majority: 'UP',
      strategies: {
        always_up: metric(50.23), logistic: metric(61.64), forest: metric(55),
      },
      regime_breakdown: {
        definitions: { trend: 'знак ema_gap_12_26' },
        trend: {
          up: { logistic: metric(70) },
          down: { logistic: metric(40) },
          range: { logistic: metric(55) },
        },
        volatility: { low: { logistic: metric(60) }, high: { logistic: metric(52) } },
        excluded_missing_trend_rows: 0, excluded_missing_volatility_rows: 0,
      },
    } as never);
    await renderApp();
    const button = [...container.querySelectorAll<HTMLButtonElement>('button')]
      .find(candidate => candidate.textContent?.includes('Walk-forward') && !candidate.closest('.data-guide'))!;
    expect(button).toBeTruthy();
    await act(async () => { button.click(); });
    expect(container.textContent).toContain('Режими тренду (logistic): угору 70%');
    expect(container.textContent).toContain('униз 40%');
    expect(container.textContent).toContain('діапазон 55%');
  });
});

describe('0.1.74 horizon comparison', () => {
  it('compares 1/5/15/30-bar horizons and renders a readable note', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Стан системи',
    }));
    const metric = (accuracy: number) => ({
      scored: 100, correct: Math.round(accuracy), accuracy_pct: accuracy,
      balanced_accuracy_pct: accuracy,
    });
    mockedApi.historyHorizonComparison.mockResolvedValue({
      symbol: 'BTCUSDT', interval: '1m', mode: 'walk_forward', folds_count: 5,
      horizons: [1, 5, 15, 30],
      comparisons: [
        { horizon_bars: 1, strategies: { always_up: metric(51), logistic: metric(58), forest: metric(57), momentum: metric(55) } },
        { horizon_bars: 5, strategies: { always_up: metric(50), logistic: metric(61), forest: metric(59), momentum: metric(60) } },
        { horizon_bars: 15, strategies: { always_up: metric(49), logistic: metric(54), forest: metric(56), momentum: metric(52) } },
        { horizon_bars: 30, error: 'Замало розмічених рядків' },
      ],
    } as never);
    await renderApp();
    const button = [...container.querySelectorAll<HTMLButtonElement>('button')]
      .find(candidate => candidate.textContent?.includes('Порівняти горизонти') && !candidate.closest('.data-guide'))!;
    expect(button).toBeTruthy();
    await act(async () => { button.click(); });
    expect(mockedApi.historyHorizonComparison).toHaveBeenCalledWith('BTCUSDT', '1m', 5);
    expect(container.textContent).toContain('Порівняння горизонтів BTCUSDT (1m, walk-forward, фолдів 5)');
    expect(container.textContent).toContain('1: logistic 58%, forest 57%, завжди угору 51%');
    expect(container.textContent).toContain('5: logistic 61%');
    expect(container.textContent).toContain('15: logistic 54%');
    expect(container.textContent).toContain('30 барів: немає даних');
  });
});

describe('0.1.75 red Logs dot in collapsed sidebar', () => {
  it('renders the dot even when the sidebar is collapsed to icons', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: false, page: 'Панель керування',
    }));
    await renderApp();
    expect(container.querySelector('.sidebar.collapsed .side-alert-dot')).toBeTruthy();
  });
});

describe('0.1.76 selfcheck countdown and live guide numbers', () => {
  it('counts down 30→0, refreshes guide numbers on repeat, shows decimal CPU/RAM', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Стан системи',
    }));
    mockedApi.system.mockResolvedValue({
      cpu_percent: 4.26, ram_used_gb: 13.37, ram_total_gb: 31.8, disk_free_gb: 94.44, disk_total_gb: 125,
      gpu: 'NVIDIA RTX', gpu_percent: 42, vram_percent: 58, vram_used_mb: 9500, vram_total_mb: 16384,
      poll_interval_seconds: 5, stale_after_seconds: 30,
    });
    mockedApi.systemSelfcheck.mockResolvedValue({
      status: 'warn', checked_at: '2026-12-21T10:17:00Z',
      checks: [{ id: 'dataset', title: 'Датасет даних (DATA-003)', status: 'warn', detail: 'Датасет із прогалинами.', advice: 'Докачайте історію.' }],
    } as never);
    await renderApp();
    expect(container.textContent).toContain('Процесор 4.3%');
    expect(container.textContent).toContain('13.4 із 32 ГБ');
    expect(container.querySelector('.selfcheck-auto-note')?.textContent).toContain('через 30 с');
    mockedApi.historyStatus.mockClear();
    mockedApi.historyParquetStatus.mockClear();
    mockedApi.historyDatasetStatus.mockClear();

    await act(async () => { await vi.advanceTimersByTimeAsync(10000); });
    expect(container.querySelector('.selfcheck-auto-note')?.textContent).toMatch(/через 2[23] с/); // відлік перезапущено натисканням на +3 с
    expect(mockedApi.systemSelfcheck).toHaveBeenCalledTimes(2); // стартова на стадії 0 + автоповтор на +3 с (0.1.80)

    await act(async () => { await vi.advanceTimersByTimeAsync(23000); });
    expect(mockedApi.systemSelfcheck.mock.calls.length).toBeGreaterThanOrEqual(3);
    expect(mockedApi.historyStatus).toHaveBeenCalled();
    expect(mockedApi.historyParquetStatus).toHaveBeenCalled();
    expect(mockedApi.historyDatasetStatus).toHaveBeenCalled();
    expect(container.querySelector('.selfcheck-auto-note')?.textContent).toMatch(/через (29|30) с/);
  });
});

describe('0.1.77 triple-barrier labels (LABEL-001)', () => {
  it('renders TP/SL/TIMEOUT/AMBIGUOUS counts in the note', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Стан системи',
    }));
    mockedApi.historyTripleBarrier.mockResolvedValue({
      symbol: 'BTCUSDT', interval: '1m', version: 'triple-barrier-v1',
      tp_mult: 2, sl_mult: 1, vertical_bars: 30, rows_total: 1500, labeled_rows: 1457,
      excluded: { missing_atr: 13, zero_atr: 0, insufficient_future: 30, gap_in_lookahead: 0 },
      counts: { TP_FIRST: 300, SL_FIRST: 500, TIMEOUT: 640, AMBIGUOUS: 17 },
      counts_pct: { TP_FIRST: 20.59, SL_FIRST: 34.32, TIMEOUT: 43.93, AMBIGUOUS: 1.17 },
    } as never);
    await renderApp();
    const button = [...container.querySelectorAll<HTMLButtonElement>('button')]
      .find(candidate => candidate.textContent?.includes('Мітки triple-barrier') && !candidate.closest('.data-guide'))!;
    expect(button).toBeTruthy();
    await act(async () => { button.click(); });
    expect(mockedApi.historyTripleBarrier).toHaveBeenCalledWith('BTCUSDT', '1m');
    expect(container.textContent).toContain('Triple-barrier мітки BTCUSDT (1m, тейк 2×ATR / стоп 1×ATR / вертикаль 30 барів)');
    expect(container.textContent).toContain('спочатку тейк 300 (20.59%)');
    expect(container.textContent).toContain('спочатку стоп 500 (34.32%)');
    expect(container.textContent).toContain('час вийшов 640 (43.93%)');
    expect(container.textContent).toContain('обидві межі в одній свічці 17 (1.17%)');
    expect(container.textContent).toContain('розмічено 1457 з 1500');
  });
});

describe('0.1.79 startup selfcheck pending + VRAM', () => {
  it('shows neutral перевіряємо… before the first selfcheck report (no yellow at startup)', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Стан системи',
    }));
    const pending = deferred<never>();
    mockedApi.systemSelfcheck.mockReturnValue(pending.promise as never);
    await renderApp();
    expect(container.querySelector('.selfcheck-overall.pending')?.textContent).toContain('перевіряємо…');
    expect(container.querySelector('.selfcheck-overall.warn')).toBeNull();
    expect(container.querySelector('.selfcheck-overall.error')).toBeNull();
    expect(container.textContent).toContain('Завантажуємо результати самоперевірки…');
    pending.reject(new Error('never in test'));
  });

  it('shows VRAM used/total in the system panel GPU row', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Стан системи',
    }));
    await renderApp();
    const rows = container.querySelector('.system-compact-rows')?.textContent ?? '';
    expect(rows).toContain('NVIDIA RTX');
    expect(rows).toContain('VRAM 9,500 із 16,384 МБ');
  });
});

describe('0.1.80 startup recheck at +3s and logs problem snapshot', () => {
  const warnReport = {
    status: 'warn', checked_at: '2026-12-21T10:17:00Z',
    checks: [{ id: 'dataset', title: 'Датасет даних (DATA-003)', status: 'warn', detail: 'Датасет із прогалинами.', advice: 'Докачайте історію.' }],
  } as never;
  const okReport = {
    status: 'ok', checked_at: '2026-12-21T10:17:00Z',
    checks: [{ id: 'binance', title: 'Зв’язок із Binance', status: 'ok', detail: 'Binance відповідає.', advice: '' }],
  } as never;

  it('presses recheck itself at +3s on startup when the first report is not ok', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Стан системи',
    }));
    mockedApi.systemSelfcheck.mockResolvedValueOnce(warnReport).mockResolvedValue(okReport);
    await renderApp();
    expect(mockedApi.systemSelfcheck).toHaveBeenCalledTimes(1);
    await act(async () => { await vi.advanceTimersByTimeAsync(2999); });
    expect(mockedApi.systemSelfcheck).toHaveBeenCalledTimes(1);
    await act(async () => { await vi.advanceTimersByTimeAsync(1); });
    expect(mockedApi.systemSelfcheck).toHaveBeenCalledTimes(2);
    expect(container.querySelector('.selfcheck-auto-note')).toBeNull();
    expect(container.textContent).toContain('все працює');
  });

  it('keeps the red problems snapshot in Logs after the refresh that opened it turns ok', async () => {
    mockedApi.systemSelfcheck.mockResolvedValueOnce(warnReport).mockResolvedValue(okReport);
    await renderApp();
    const logsButton = [...container.querySelectorAll<HTMLButtonElement>('button')]
      .find(button => button.textContent?.includes('Логи'))!;
    await act(async () => { logsButton.click(); });
    const problems = container.querySelector('.logs-problems')!;
    expect(problems).toBeTruthy();
    expect(problems.textContent).toContain('стан на момент відкриття');
    expect(problems.textContent).toContain('Датасет із прогалинами.');
    const area = container.querySelector<HTMLTextAreaElement>('.logs-text')!;
    expect(area.value).toContain('[warn] Датасет даних (DATA-003): Датасет із прогалинами.');
  });
});

describe('0.1.81 prediction journal (PRED-001 core)', () => {
  it('shows journal count in the panel and the record number in the baseline note', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Стан системи',
    }));
    mockedApi.predictionJournalStatus.mockResolvedValue({
      count: 5, invalid_lines: 0,
      records: [{seq: 5, record_id: 'abc', kind: 'baseline_run', symbol: 'BTCUSDT', interval: '1m'}],
    } as never);
    mockedApi.historyBaselines.mockResolvedValue({
      symbol: 'BTCUSDT', interval: '1m', horizon_bars: 5, test_rows: 100,
      data_sha256: 'beef', source_sha256: 'cafe',
      journal: {seq: 5, record_id: 'abc'},
      strategies: {
        momentum: {scored: 100, correct: 60, accuracy_pct: 60.05, balanced_accuracy_pct: 60, confusion: {tp: 30, tn: 30, fp: 20, fn: 20}},
        always_up: {scored: 100, correct: 50, accuracy_pct: 50.23, balanced_accuracy_pct: 50, confusion: {tp: 50, tn: 0, fp: 50, fn: 0}},
      },
    } as never);
    await renderApp();
    expect(container.textContent).toContain('Журнал прогнозів: 5 записів');
    const button = [...container.querySelectorAll<HTMLButtonElement>('button')]
      .find(candidate => candidate.textContent?.includes('Бейзлайн') && !candidate.closest('.data-guide'))!;
    await act(async () => { button.click(); });
    expect(container.textContent).toContain('Запис у журнал прогнозів: №5');
    expect(mockedApi.predictionJournalStatus).toHaveBeenCalled();
  });
});

describe('0.1.87 stale Parquet threshold by rows behind flags the guide and panel', () => {
  it('shows ! and the stale note only when the export lags by at least 1000 rows', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Стан системи',
    }));
    const staleEntry = (symbol: string) => ({
      symbol, interval: '1m', rows: 1500, bytes: 100, sha256: 'x', source_sha256: 'y',
      exported_at: null, checksum_ok: true, stale: true, rows_behind: 400,
    });
    mockedApi.historyParquetStatus.mockResolvedValue({
      entries: [staleEntry('BTCUSDT'), staleEntry('ETHUSDT'), staleEntry('SOLUSDT')],
      total_rows: 4500, total_bytes: 300, files: 3, stale_files: 3, stale_rows_behind: 1200,
      all_checksums_ok: true, last_error: null,
    } as never);
    await renderApp();
    const guide = container.querySelector('.data-guide')!;
    expect(guide.textContent).toContain('! 2 · Експорт у Parquet');
    expect(guide.textContent).toContain('є застарілі — бажано оновити');
    expect(container.textContent).toContain('застарілих файлів: 3 (відставання ~1,200 рядків; оновиться автоматично у фоні)'); // 0.2.21: автооновлення, без ручної кнопки
  });
});


describe('0.1.83 per-bar predictions (PRED-002 core)', () => {
  it('shows per-bar log count in the panel and recorded count in the note', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Стан системи',
    }));
    mockedApi.predictionJournalStatus.mockResolvedValue({
      count: 2, invalid_lines: 0, records: [],
      prediction_log: {count: 463, invalid_lines: 0},
    } as never);
    mockedApi.historyPerBarPredictions.mockResolvedValue({
      symbol: 'BTCUSDT', interval: '1m', mode: 'per_bar_predictions', strategy: 'logistic',
      horizon_bars: 5, scored: 463, correct: 231, accuracy_pct: 49.89, brier_score: 0.251,
      predictions_recorded: 463, journal: {seq: 3, record_id: 'x'},
    } as never);
    await renderApp();
    expect(container.textContent).toContain('Прогнозів по свічках: 463');
    const button = [...container.querySelectorAll<HTMLButtonElement>('button')]
      .find(candidate => candidate.textContent?.includes('Прогнози по свічках') && !candidate.closest('.data-guide'))!;
    await act(async () => { button.click(); });
    expect(mockedApi.historyPerBarPredictions).toHaveBeenCalledWith('BTCUSDT', '1m', 5);
    expect(container.textContent).toContain('записано 463 прогнозів у журнал по свічках');
    expect(container.textContent).toContain('влучень AI1 231 з 463 (49.89%)');
    expect(container.textContent).toContain('Запис у журнал прогнозів: №3');
  });
});


describe('0.2.23 per-bar predictions for all coins (bulk)', () => {
  it('runs per-bar predictions for every coin with >=300 candles on the interval', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Навчання ШІ',
    }));
    mockedApi.historyDatasetStatus.mockResolvedValue({
      datasets: [{dataset_id: 'abc', interval: '1m', as_of_ms: null, built_at: '2026-12-21T10:00:00Z', status: 'OK', series_count: 5, ok_count: 5, degraded_count: 0, invalid_count: 0, error_count: 0, total_rows: 10000, total_missing_steps: 0, total_feature_rows: 9900}],
      count: 1,
    } as never);
    mockedApi.historyStatus.mockResolvedValue({
      entries: [
        {symbol: 'BTCUSDT', interval: '1m', candles: 1000},
        {symbol: 'ETHUSDT', interval: '1m', candles: 500},
        {symbol: 'SOLUSDT', interval: '1m', candles: 120},
        {symbol: 'XRPUSDT', interval: '5m', candles: 900},
      ],
      total_bytes: 0, last_error: null,
    } as never);
    // 0.2.35: прогін їде у backend однією фоновою задачею; фронт лише
    // стартує її та опитує статус. Монети обирає backend із історії.
    mockedApi.historyPerBarAll.mockResolvedValue({
      running: false, interval: '1m', horizon: 5, total: 2, done: 2,
      recorded: 42, skipped_done: 0, failed: [], current: null,
      started_at: '2026-12-26T10:00:00Z', finished_at: '2026-12-26T10:01:00Z',
      cancelled: false, cancel_requested: false, error: null,
    } as never);
    await renderApp();
    const button = [...container.querySelectorAll<HTMLButtonElement>('button')]
      .find(candidate => candidate.textContent?.includes('Прогнози по всіх монетах'))!;
    await act(async () => { button.click(); });
    expect(mockedApi.historyPerBarAll).toHaveBeenCalledTimes(1);
    expect(mockedApi.historyPerBarAll).toHaveBeenCalledWith('1m', 5);
    expect(mockedApi.historyPerBarPredictions).not.toHaveBeenCalled();
    expect(container.textContent).toContain('Масовий прогін завершено: 2 монет');
    expect(container.textContent).toContain('записано 42 нових прогнозів по свічках');
  });
  it('keeps watching the bulk run across a transient polling failure (0.2.68)', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Навчання ШІ',
    }));
    mockedApi.historyDatasetStatus.mockResolvedValue({
      datasets: [{dataset_id: 'abc', interval: '1m', as_of_ms: null, built_at: '2026-12-21T10:00:00Z', status: 'OK', series_count: 5, ok_count: 5, degraded_count: 0, invalid_count: 0, error_count: 0, total_rows: 10000, total_missing_steps: 0, total_feature_rows: 9900}],
      count: 1,
    } as never);
    mockedApi.historyStatus.mockResolvedValue({
      entries: [{symbol: 'BTCUSDT', interval: '1m', candles: 1000}],
      total_bytes: 0, last_error: null,
    } as never);
    const base = {interval: '1m', horizon: 5, total: 2, skipped_done: 0, failed: [] as string[],
      current: null, started_at: '2026-12-26T10:00:00Z', finished_at: null,
      cancelled: false, cancel_requested: false, error: null};
    mockedApi.historyPerBarAll.mockResolvedValue({...base, running: true, done: 0, recorded: 0} as never);
    let calls = 0;
    mockedApi.historyPerBarAllStatus.mockImplementation(async () => {
      calls += 1;
      if (calls === 3) throw new Error('IPC timeout'); // збій полінгу під навантаженням тренування
      if (calls >= 5) return {...base, running: false, done: 2, recorded: 21, finished_at: '2026-12-26T10:02:00Z'} as never;
      if (calls === 4) return {...base, running: true, done: 1, recorded: 7} as never;
      return {...base, running: true, done: 0, recorded: 0} as never;
    });
    vi.useFakeTimers();
    try {
      await renderApp();
      // 0.2.90: прогін уже йде у backend — sync статусу показує крапку, а
      // кнопка старту чесно вимкнена; завершення помічає той самий sync.
      expect(container.querySelector('.training-dot.running')).toBeTruthy();
      await act(async () => { await vi.advanceTimersByTimeAsync(20000); });
    } finally { vi.useRealTimers(); }
    expect(container.querySelector('.training-dot.running')).toBeNull();
    expect(container.textContent).toContain('Масовий прогін тренування завершено: 2/2 монет');
    expect(container.textContent).toContain('записано нових прогнозів: 21');
    expect(container.textContent).toContain('Битва AI'); // 0.2.68: перейменована сторінка арени
  });

  it('shows a glowing training dot instead of ЗАГРУЗКА while the bulk run is running (0.2.90)', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Навчання ШІ',
    }));
    mockedApi.historyPerBarAllStatus.mockResolvedValue({
      running: true, interval: '1m', horizon: 5, total: 529, done: 300,
      recorded: 0, skipped_done: 300, failed: [], failed_details: [], current: 'XRPUSDT',
      started_at: '2026-12-26T10:00:00Z', finished_at: null,
      cancelled: false, cancel_requested: false, error: null,
    } as never);
    await renderApp();
    expect(container.querySelector('.training-dot.running')).toBeTruthy();
    expect(container.querySelector('.nav-status-chip')?.textContent).not.toBe('ЗАГРУЗКА');
    expect(container.textContent).not.toContain('ЗАГРУЗКА');
  });

  it('shows a red training-error dot with the bulk failure detail (0.2.90)', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Навчання ШІ',
    }));
    mockedApi.historyPerBarAllStatus.mockResolvedValue({
      running: false, interval: '1m', horizon: 5, total: 2, done: 2,
      recorded: 0, skipped_done: 1, failed: ['XRPUSDT'],
      failed_details: [{symbol: 'XRPUSDT', error: 'ValueError: boom'}],
      current: null, started_at: '2026-12-26T10:00:00Z', finished_at: '2026-12-26T10:01:00Z',
      cancelled: false, cancel_requested: false, error: null,
    } as never);
    await renderApp();
    const dot = container.querySelector('.training-dot.error');
    expect(dot).toBeTruthy();
    expect(dot?.getAttribute('title')).toContain('XRPUSDT');
    expect(dot?.getAttribute('title')).toContain('ValueError: boom');
  });

  it('shows the arena launch panel with live progress, gladiator board and activity log (ARENA-UI 0.2.91)', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Навчання ШІ',
    }));
    mockedApi.historyPerBarAllStatus.mockResolvedValue({
      running: true, interval: '1m', horizon: 5, total: 529, done: 452,
      recorded: 2260, skipped_done: 452, failed: [], failed_details: [], current: 'THEUSDT',
      started_at: '2026-12-26T10:00:00Z', finished_at: null,
      cancelled: false, cancel_requested: false, error: null,
    } as never);
    mockedApi.predictionsArena.mockResolvedValue({
      models: [
        {strategy: 'logistic', accuracy_pct: 52.4},
        {strategy: 'forest', accuracy_pct: 53.1},
        {strategy: 'multi_1m5m', accuracy_pct: 58.2},
      ],
    } as never);
    await renderApp();
    expect(container.querySelector('.arena-launch-btn')?.textContent).toContain('ЙДЕ НАВЧАННЯ');
    expect((container.querySelector('.arena-stop-btn') as HTMLButtonElement).disabled).toBe(false);
    expect(container.textContent).toContain('ТРИВАЄ НАВЧАННЯ 7 МОДЕЛЕЙ');
    expect(container.textContent).toContain('НАВЧАННЯ ШІ: АРЕНА 7 МОДЕЛЕЙ');
    expect(container.textContent).toContain('В роботі: 529 монет');
    expect(container.textContent).toContain('85% (Оброблено: 452 з 529 монет)');
    expect(container.textContent).toContain('Зараз навчається на: THEUSDT');
    expect(container.textContent).toContain('Залишилось приблизно: ~');
    expect(container.textContent).toContain('AI5 · Bliz (1m+5m спільна)');
    expect(container.textContent).toContain('58.2%');
    expect(container.querySelector('.arena-crown')).toBeTruthy();
    expect(container.textContent).toContain('🟢 В бою');
    expect(container.querySelector('.arena-log')?.textContent).toContain('THEUSDT');
    expect(container.querySelectorAll('.arena-board tbody tr')[0]?.textContent).toContain('AI5');
    expect(container.textContent).toContain('ТАБЛО ГЛАДІАТОРІВ');
    // технічні інструменти за замовчуванням згорнуті, але лишаються в DOM
    expect(container.querySelector('.arena-tools-body.closed')).toBeTruthy();
    const toggle = [...container.querySelectorAll<HTMLButtonElement>('button')]
      .find(candidate => candidate.textContent?.includes('Розширені технічні налаштування та кнопки'))!;
    expect(toggle).toBeTruthy();
    await act(async () => { toggle.click(); });
    expect(container.querySelector('.arena-tools-body.closed')).toBeNull();
  });

  it('arena launch button starts the bulk run through the existing handler (ARENA-UI 0.2.91)', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Навчання ШІ',
    }));
      const arenaReadyDataset = {
    datasets: [{dataset_id: 'abc', interval: '1m', as_of_ms: null, built_at: '2026-12-21T10:00:00Z', status: 'OK', series_count: 5, ok_count: 5, degraded_count: 0, invalid_count: 0, error_count: 0, total_rows: 10000, total_missing_steps: 0, total_feature_rows: 9900}],
    count: 1,
  };
    mockedApi.historyDatasetStatus.mockResolvedValue(arenaReadyDataset as never);
    mockedApi.historyPerBarAllStatus.mockResolvedValue({
      running: false, interval: '1m', horizon: 5, total: 0, done: 0,
      recorded: 0, skipped_done: 0, failed: [], failed_details: [], current: null,
      started_at: null, finished_at: null, cancelled: false, cancel_requested: false, error: null,
    } as never);
    mockedApi.historyPerBarAll.mockResolvedValue({
      running: false, interval: '1m', horizon: 5, total: 2, done: 2,
      recorded: 3, skipped_done: 1, failed: [], failed_details: [], current: null,
      started_at: '2026-12-26T10:00:00Z', finished_at: '2026-12-26T10:01:00Z',
      cancelled: false, cancel_requested: false, error: null,
    } as never);
    await renderApp();
    const launch = container.querySelector<HTMLButtonElement>('.arena-launch-btn')!;
    expect(launch.textContent).toContain('▶ ЗАПУСТИТИ');
    expect(launch.disabled).toBe(false);
    await act(async () => { launch.click(); });
    expect(mockedApi.historyPerBarAll).toHaveBeenCalledWith('1m', 5);
  });

});

describe('0.2.42 launch auto-training', () => {
  it('starts bulk per-bar training for every interval by itself on launch', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Навчання ШІ',
    }));
    mockedApi.historyPerBarAllStatus.mockResolvedValue({
      running: false, interval: '1m', horizon: 5, total: 0, done: 0,
      recorded: 0, skipped_done: 0, failed: [], current: null,
      started_at: null, finished_at: null, cancelled: false, cancel_requested: false, error: null,
    } as never);
    // 0.2.60: статус історії недоступний (undefined) — автозапуск іде повним
    // циклом за інтервалами, як раніше; інакше попередній тест лишає свій мок.
    mockedApi.historyStatus.mockResolvedValue(undefined as never);
    mockedApi.historyPerBarAll.mockResolvedValue({
      running: false, interval: '1m', horizon: 5, total: 2, done: 2,
      recorded: 3, skipped_done: 1, failed: [], current: null,
      started_at: '2026-12-26T10:00:00Z', finished_at: '2026-12-26T10:01:00Z',
      cancelled: false, cancel_requested: false, error: null,
    } as never);
    vi.useFakeTimers();
    try{
      await renderApp();
      await act(async () => { await vi.advanceTimersByTimeAsync(60_000); });
    }finally{
      vi.useRealTimers();
    }
    for(const iv of ['1m','3m','5m','15m','1h']){
      expect(mockedApi.historyPerBarAll).toHaveBeenCalledWith(iv, 5);
    }
    expect(container.textContent).toContain('Автозапуск тренування завершено');
    expect(container.textContent).toContain('1m: 2/2 монет, +3 прогнозів');
  });

  it('skips auto-training when no coin has 300+ candles yet (fresh DB, 0.2.60)', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Навчання ШІ',
    }));
    mockedApi.historyPerBarAll.mockClear();
    mockedApi.historyPerBarAllStatus.mockResolvedValue({
      running: false, interval: '1m', horizon: 5, total: 0, done: 0,
      recorded: 0, skipped_done: 0, failed: [], current: null,
      started_at: null, finished_at: null, cancelled: false, cancel_requested: false, error: null,
    } as never);
    mockedApi.historyStatus.mockResolvedValue({
      entries: [{symbol: 'BTCUSDT', interval: '1m', candles: 120}],
      total_bytes: 0, last_error: null,
    } as never);
    vi.useFakeTimers();
    try{
      await renderApp();
      await act(async () => { await vi.advanceTimersByTimeAsync(60_000); });
    }finally{
      vi.useRealTimers();
    }
    expect(mockedApi.historyPerBarAll).not.toHaveBeenCalled();
    expect(container.textContent).toContain('Автозапуск тренування пропущено');
    mockedApi.historyStatus.mockResolvedValue(undefined as never);
  });
});


describe('0.1.84 live predictions (PRED-002 live layer)', () => {
  it('shows pending count in the panel and new/resolved counts in the note', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Стан системи',
    }));
    mockedApi.predictionJournalStatus.mockResolvedValue({
      count: 3, invalid_lines: 0, records: [],
      prediction_log: {count: 468, pending: 5, invalid_lines: 0},
    } as never);
    mockedApi.historyLivePredictions.mockResolvedValue({
      latest_explanation: {
        bar_index: 99, probability_up: 0.73, direction: 'UP', bias: 0.11,
        top: [
          { feature: 'ret_5', value: 0.012, standardized: 1.2, contribution: 0.42 },
          { feature: 'vol_z_20', value: -0.8, standardized: -0.9, contribution: -0.18 },
        ],
      },
      symbol: 'BTCUSDT', interval: '1m', mode: 'live_predictions', strategy: 'logistic',
      horizon_bars: 5, predicted_new: 5, resolved: 5, pending_total: 5,
      predictions_recorded: 5, journal: {seq: 4, record_id: 'y'},
    } as never);
    await renderApp();
    expect(container.textContent).toContain('Прогнозів по свічках: 468');
    expect(container.textContent).toContain('очікує результат: 5');
    const button = [...container.querySelectorAll<HTMLButtonElement>('button')]
      .find(candidate => candidate.textContent?.includes('Live-прогнози') && !candidate.closest('.data-guide'))!;
    await act(async () => { button.click(); });
    expect(mockedApi.historyLivePredictions).toHaveBeenCalledWith('BTCUSDT', '1m', 5);
    expect(container.textContent).toContain('нових прогнозів 5 (результат ще не настав)');
    expect(container.textContent).toContain('закрито старих 5');
    expect(container.textContent).toContain('Найновіший сигнал UP (p↑=0.73)');
    expect(container.textContent).toContain('ret_5 (+0.42)');
    expect(container.textContent).toContain('Запис у журнал прогнозів: №4');
  });
});


describe('0.1.85 triple-barrier model + guide button hints (LABEL-001 model)', () => {
  it('explains step-4 buttons in plain words and records the model note', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Стан системи',
    }));
    mockedApi.historyTripleBarrierModel.mockResolvedValue({
      symbol: 'BTCUSDT', interval: '1m', mode: 'triple_barrier_model', strategy: 'logistic',
      tp_mult: 2.0, sl_mult: 1.0, vertical_bars: 30,
      correct: 40, scored: 80, accuracy_pct: 50.0, majority_accuracy_pct: 55.0,
      brier_score: 0.26, train_rows: 120, embargo_rows: 30,
      forest_correct: 44, forest_scored: 80, forest_accuracy_pct: 55.0, forest_brier_score: 0.24,
      excluded_timeout_rows: 3, excluded_ambiguous_rows: 2,
      journal: {seq: 7, record_id: 'z'},
    } as never);
    await renderApp();
    const guide = container.querySelector('.data-guide')!;
    expect(guide.textContent).toContain('Що робити кнопками кроку 4');
    expect(guide.textContent).toContain('Live — прогноз для найновіших свічок');
    expect(guide.textContent).toContain('Модель — вчиться вгадувати самі мітки');
    const button = [...container.querySelectorAll<HTMLButtonElement>('button')]
      .find(candidate => candidate.textContent?.includes('Модель міток') && !candidate.closest('.data-guide'))!;
    await act(async () => { button.click(); });
    expect(mockedApi.historyTripleBarrierModel).toHaveBeenCalledWith('BTCUSDT', '1m');
    expect(container.textContent).toContain('Модель міток BTCUSDT');
    expect(container.textContent).toContain('влучень 40 з 80 (50%)');
    expect(container.textContent).toContain('forest (дерева) на тих самих рядках: 44 з 80 (55%, Brier 0.24)');
    expect(container.textContent).toContain('таймаут/неоднозначні (5 рядків) у навчання не ввійшли');
    expect(container.textContent).toContain('Запис у журнал прогнозів: №7');
  });
});


describe('0.1.86 live predictions from history (PRED-002, no Parquet export)', () => {
  it('records live predictions straight from JSONL history', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Стан системи',
    }));
    mockedApi.historyLiveFromHistory.mockResolvedValue({
      symbol: 'BTCUSDT', interval: '1m', mode: 'live_predictions', strategy: 'logistic',
      horizon_bars: 5, source: 'history', predicted_new: 5, resolved: 5, pending_total: 5,
      predictions_recorded: 5, journal: {seq: 8, record_id: 'w'},
    } as never);
    await renderApp();
    const button = [...container.querySelectorAll<HTMLButtonElement>('button')]
      .find(candidate => candidate.textContent?.includes('Live з історії') && !candidate.closest('.data-guide'))!;
    await act(async () => { button.click(); });
    expect(mockedApi.historyLiveFromHistory).toHaveBeenCalledWith('BTCUSDT', '1m', 5);
    expect(container.textContent).toContain('Live-прогнози з історії BTCUSDT');
    expect(container.textContent).toContain('нових прогнозів 5 (результат ще не настав)');
    expect(container.textContent).toContain('Запис у журнал прогнозів: №8');
  });
});


describe('0.1.89 backtest + honest disk labels (BACKTEST-001 core)', () => {
  it('labels the data disk with its drive letter and shows the backtest note', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Стан системи',
    }));
    mockedApi.system.mockResolvedValue({
      cpu_percent: 1, ram_used_gb: 1, ram_total_gb: 16, disk_free_gb: 28, disk_total_gb: 125,
      disk_drive: 'C:', gpu: 'NVIDIA RTX', gpu_percent: 42, vram_percent: 58,
      vram_used_mb: 9500, vram_total_mb: 16384, poll_interval_seconds: 5, stale_after_seconds: 30,
    } as never);
    mockedApi.historyBacktest.mockResolvedValue({
      symbol: 'BTCUSDT', interval: '1m', mode: 'backtest', strategy: 'momentum',
      fee_rate_each_side: 0.001, final_equity: 12345.6, total_return_pct: 23.46,
      buy_hold_return_pct: 40.1, trades: 3, wins: 2, fees_paid: 61.5, max_drawdown_pct: 5.2,
      data_sha256: 'abcdef1234567890',
      journal: {seq: 9, record_id: 'v'},
    } as never);
    await renderApp();
    expect(container.textContent).toContain('Диск вільно (дані C:)');
    const button = [...container.querySelectorAll<HTMLButtonElement>('button')]
      .find(candidate => candidate.textContent?.includes('Бектест') && !candidate.closest('.data-guide'))!;
    await act(async () => { button.click(); });
    expect(mockedApi.historyBacktest).toHaveBeenCalledWith('BTCUSDT', '1m', 'momentum', {stopLossPct: undefined, takeProfitPct: undefined}); // BACKTEST-003 (0.1.111): 4-й аргумент — бар'єри
    expect(container.textContent).toContain('Бектест BTCUSDT (1m, momentum, комісія 0.10% за бік)');
    expect(container.textContent).toContain('фінальний капітал 12,345.6 USDT (23.46%)');
    expect(container.textContent).toContain('buy&hold 40.1%');
    // BACKTEST-002 (0.1.107): відбиток даних видно в ноті бектесту.
    expect(container.textContent).toContain('Відбиток даних #abcdef12');
    expect(container.textContent).toContain('Запис у журнал прогнозів: №9');
  });
});


describe('0.1.90 both disks in the panel (data + program volumes)', () => {
  it('shows free space on the data drive and on the program drive', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Стан системи',
    }));
    mockedApi.system.mockResolvedValue({
      cpu_percent: 1, ram_used_gb: 1, ram_total_gb: 16, disk_free_gb: 28, disk_total_gb: 125,
      disk_drive: 'C:', program_disk_free_gb: 94.4, program_disk_total_gb: 500,
      program_disk_drive: 'F:', gpu: 'NVIDIA RTX', gpu_percent: 42, vram_percent: 58,
      vram_used_mb: 9500, vram_total_mb: 16384, poll_interval_seconds: 5, stale_after_seconds: 30,
    } as never);
    await renderApp();
    expect(container.textContent).toContain('Диск вільно (дані C:) 28.0 ГБ');
    expect(container.textContent).toContain('Диск програми F:');
    expect(container.textContent).toContain('94.4 ГБ');
  });
});


describe('0.1.91 model backtest (BACKTEST-001 logistic walk-forward)', () => {
  it('shows the model backtest note with retrains and journal seq', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Стан системи',
    }));
    mockedApi.historyBacktestModel.mockResolvedValue({
      symbol: 'BTCUSDT', interval: '1m', mode: 'backtest', strategy: 'logistic_walkforward',
      fee_rate_each_side: 0.001, final_equity: 9876.5, total_return_pct: -1.24,
      buy_hold_return_pct: 2.5, trades: 14, wins: 6, fees_paid: 123.4, max_drawdown_pct: 4.8,
      retrains: 2, horizon_bars: 5, journal: {seq: 10, record_id: 'u'},
    } as never);
    await renderApp();
    const button = [...container.querySelectorAll<HTMLButtonElement>('button')]
      .find(candidate => candidate.textContent?.includes('Бектест моделі') && !candidate.closest('.data-guide'))!;
    await act(async () => { button.click(); });
    expect(mockedApi.historyBacktestModel).toHaveBeenCalledWith('BTCUSDT', '1m', 'logistic', 5, {stopLossPct: undefined, takeProfitPct: undefined}); // BACKTEST-003 (0.1.111): 5-й аргумент — бар'єри
    expect(container.textContent).toContain('Бектест моделі BTCUSDT (1m, горизонт 5, logistic_walkforward, комісія 0.10% за бік)');
    expect(container.textContent).toContain('перетренувань 2 на зростаючому вікні');
    expect(container.textContent).toContain('Запис у журнал прогнозів: №10');
  });
});


describe('0.1.104 backtest choices (strategy + model kind selects)', () => {
  const readyDataset = {
    datasets: [{dataset_id: 'abc', interval: '1m', as_of_ms: null, built_at: '2026-12-21T10:00:00Z', status: 'OK', series_count: 5, ok_count: 5, degraded_count: 0, invalid_count: 0, error_count: 0, total_rows: 10000, total_missing_steps: 0, total_feature_rows: 9900}],
    count: 1,
  };

  it('passes the chosen rsi_rule strategy and shows exposure', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Навчання ШІ',
    }));
    mockedApi.historyDatasetStatus.mockResolvedValue(readyDataset as never);
    mockedApi.historyBacktest.mockResolvedValue({
      symbol: 'BTCUSDT', interval: '1m', mode: 'backtest', strategy: 'rsi_rule',
      fee_rate_each_side: 0.001, final_equity: 9000, total_return_pct: -10.0,
      buy_hold_return_pct: 5.0, trades: 7, wins: 2, fees_paid: 70.0, max_drawdown_pct: 12.0,
      exposure_pct: 42.5, journal: {seq: 11, record_id: 'w'},
    } as never);
    await renderApp();
    const select = container.querySelector<HTMLSelectElement>('select[aria-label="Стратегія бектесту"]')!;
    expect(select).not.toBeNull();
    const setter = Object.getOwnPropertyDescriptor(
      window.HTMLSelectElement.prototype, 'value')?.set!;
    setter.call(select, 'rsi_rule');
    select.dispatchEvent(new Event('change', {bubbles: true}));
    const button = [...container.querySelectorAll<HTMLButtonElement>('button')]
      .find(candidate => candidate.textContent?.includes('Бектест BTCUSDT'))!;
    await act(async () => { button.click(); });
    expect(mockedApi.historyBacktest).toHaveBeenCalledWith('BTCUSDT', '1m', 'rsi_rule', {stopLossPct: undefined, takeProfitPct: undefined}); // BACKTEST-003 (0.1.111): 4-й аргумент — бар'єри
    expect(container.textContent).toContain('Бектест BTCUSDT (1m, rsi_rule, комісія 0.10% за бік)');
    expect(container.textContent).toContain('у ринку 42.5% часу');
  });

  it('passes the chosen forest model kind', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Навчання ШІ',
    }));
    mockedApi.historyDatasetStatus.mockResolvedValue(readyDataset as never);
    mockedApi.historyBacktestModel.mockResolvedValue({
      symbol: 'BTCUSDT', interval: '1m', mode: 'backtest', strategy: 'forest_walkforward',
      fee_rate_each_side: 0.001, final_equity: 11000, total_return_pct: 10.0,
      buy_hold_return_pct: 5.0, trades: 9, wins: 5, fees_paid: 90.0, max_drawdown_pct: 3.0,
      exposure_pct: 60.0, retrains: 3, horizon_bars: 5, journal: {seq: 12, record_id: 'x'},
    } as never);
    await renderApp();
    const select = container.querySelector<HTMLSelectElement>('select[aria-label="Модель бектесту"]')!;
    expect(select).not.toBeNull();
    const setter = Object.getOwnPropertyDescriptor(
      window.HTMLSelectElement.prototype, 'value')?.set!;
    setter.call(select, 'forest');
    select.dispatchEvent(new Event('change', {bubbles: true}));
    const button = [...container.querySelectorAll<HTMLButtonElement>('button')]
      .find(candidate => candidate.textContent?.includes('Бектест моделі'))!;
    await act(async () => { button.click(); });
    expect(mockedApi.historyBacktestModel).toHaveBeenCalledWith('BTCUSDT', '1m', 'forest', 5, {stopLossPct: undefined, takeProfitPct: undefined});
    expect(container.textContent).toContain('Бектест моделі BTCUSDT (1m, горизонт 5, forest_walkforward, комісія 0.10% за бік)');
    expect(container.textContent).toContain('у ринку 60% часу');
  });
});


describe('0.1.92 Stage 09 scanner (periods 1h/7d/30d over closed candles)', () => {
  const scannerReport = {
    period: '7d', interval: '1d', bars_back: 7,
    coins: [
      { symbol: 'ZILUSDT', price: '0.05', change_pct: 12.5, quote_volume_24h: '1234567' },
      { symbol: 'BTCUSDT', price: '100000', change_pct: -2.5, quote_volume_24h: '999999999' },
    ],
    count: 2, symbols_total: 2, failed: 0, insufficient: 0,
    universe_source: 'BINANCE_EXCHANGEINFO',
    fetched_at: new Date().toISOString(), cached: false,
  };

  it('enables the 7d overview button and switches the table to scanner data', async () => {
    mockedApi.marketScanner.mockResolvedValue(scannerReport as never);
    await renderApp();
    const button = [...container.querySelectorAll<HTMLButtonElement>('button')]
      .find(candidate => candidate.textContent?.trim() === '7д')!;
    expect(button.disabled).toBe(false);
    await act(async () => { button.click(); });
    expect(mockedApi.marketScanner).toHaveBeenCalledWith('7d', false);
    expect(container.textContent).toContain('ЗМІНА ЗА 7 ДНІВ');
    expect(container.textContent).toContain('Сканер за закритими свічками');
  });

  it('renders the scanner page rows from closed-candle data', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Сканер монет',
    }));
    mockedApi.marketScanner.mockResolvedValue(scannerReport as never);
    await renderApp();
    const button = [...container.querySelectorAll<HTMLButtonElement>('button')]
      .find(candidate => candidate.textContent?.trim() === '7д')!;
    await act(async () => { button.click(); });
    expect(container.textContent).toContain('Джерело: закриті свічки Binance (1d)');
    expect(container.textContent).toContain('пар в універсі: 2');
    expect(container.textContent).toContain('12.50');
  });
});


describe('0.1.93 coin statistics page (STAT-001)', () => {
  it('renders per-coin accuracy and brier from the statistics endpoint', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Статистика монет',
    }));
    mockedApi.coinStatistics.mockResolvedValue({
      coins: [{
        symbol: 'ZILUSDT', candles: 884431, parquet_rows: 883821,
        predictions: 463, resolved: 458, scored: 458, correct: 243,
        accuracy_pct: 53.06, accuracy_ci95: [48.5, 57.6], brier: 0.2515,
        log_loss: 0.6935, parquet_coverage_pct: 99.9, resolved_rate_pct: 98.9,
        pending: 5, journal_runs: 6,
        last_backtest: {seq: 12, strategy: 'rsi_rule', total_return_pct: 3.5,
          buy_hold_return_pct: 5.0, fees_paid: 70.0, max_drawdown_pct: 12.0,
          exposure_pct: 40.0},
      }],
      totals: {
        coins_with_data: 1, candles: 884431, parquet_rows: 883821,
        predictions: 463, resolved: 458, scored: 458, correct: 243,
        accuracy_pct: 53.06, accuracy_ci95: [48.5, 57.6], pending: 5, journal_runs: 6,
      },
      invalid_lines: { predictions: 0, journal: 0 },
      generated_at: new Date().toISOString(),
    } as never);
    await renderApp();
    expect(mockedApi.coinStatistics).toHaveBeenCalled();
    expect(container.textContent).toContain('Монет із даними: 1');
    // STAT-003 (0.1.108): загальний підсумок показує 95% ДІ точності.
    expect(container.textContent).toContain('95% ДІ 48.5–57.6%');
    expect(container.textContent).toContain('53.06%');
    expect(container.textContent).toContain('0.2515');
    // COINSTATS-001 (0.2.13): колонка log-loss, явні знаменники, формули в підписі.
    expect(container.textContent).toContain('LOG-LOSS ↓');
    expect(container.textContent).toContain('0.6935');
    expect(container.textContent).toContain('Формули й знаменники (COINSTATS-001)');
    // 0.1.105: останній бектест монети з журналу видно в тій самій таблиці.
    expect(container.textContent).toContain('rsi_rule 3.5% · у ринку 40%');
  });

  it('badges confidence by scored count and filters insufficient coins (DIAG-001k)', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Статистика монет',
    }));
    mockedApi.coinStatistics.mockResolvedValue({
      coins: [
        {symbol: 'BTCUSDT', candles: 1000, parquet_rows: 0, predictions: 90, resolved: 60,
         scored: 50, correct: 46, wrong: 4, accuracy_pct: 92.0, accuracy_ci95: [79.0, 98.0],
         brier: 0.1, log_loss: 0.4, pending: 30, journal_runs: 0, last_backtest: null,
         flat_actual: 10, pred_up: 60, pred_down: 30, mean_confidence: 0.8,
         confidence_level: {key: 'insufficient', label: 'Недостатньо даних', rank: 0, scored: 50},
         best_model: null, best_interval: {interval: '1m', scored: 50, correct: 46, accuracy_pct: 92.0}},
        {symbol: 'ETHUSDT', candles: 5000, parquet_rows: 0, predictions: 3000, resolved: 2500,
         scored: 2000, correct: 1100, wrong: 900, accuracy_pct: 55.0, accuracy_ci95: [52.8, 57.2],
         brier: 0.24, log_loss: 0.68, pending: 500, journal_runs: 3, last_backtest: null,
         flat_actual: 500, pred_up: 1800, pred_down: 1200, mean_confidence: 0.61,
         return_net_pct: 0.05,
         confidence_level: {key: 'high', label: 'Висока довіра', rank: 3, scored: 2000},
         best_model: {strategy: 'forest', scored: 800, correct: 470, accuracy_pct: 58.75},
         best_interval: {interval: '5m', scored: 900, correct: 520, accuracy_pct: 57.78}},
      ],
      totals: {coins_with_data: 2, candles: 6000, parquet_rows: 0, predictions: 3090,
        resolved: 2560, scored: 2050, correct: 1146, accuracy_pct: 55.9, pending: 530,
        journal_runs: 3, flat_actual: 510},
      invalid_lines: {predictions: 0, journal: 0},
      generated_at: new Date().toISOString(),
    } as never);
    await renderApp();
    // 92% на 50 прогнозах — досі «недостатньо даних»: рівень залежить від n, не від %.
    expect(container.textContent).toContain('Недостатньо даних');
    expect(container.textContent).toContain('Висока довіра');
    expect(container.textContent).toContain('AI2 · Orest');
    const filterButton = [...container.querySelectorAll('button')]
      .find(el => el.textContent?.trim() === 'Недостатньо даних');
    await act(async () => { filterButton!.click(); });
    expect(container.textContent).toContain('92.00%');
    expect(container.textContent).not.toContain('55.00%');
    expect(container.textContent).toContain('Показано 1 монет');
  });

  it('auto-refreshes direction counts once the legacy aggregate rebuild finishes (DIAG-001m)', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Статистика монет',
    }));
    const coin = (ready: boolean) => ({
      symbol: 'BTCUSDT', candles: 1000, parquet_rows: 0, predictions: 100, resolved: 90,
      scored: 80, correct: 48, wrong: 32, accuracy_pct: 60.0, brier: 0.22, log_loss: 0.6,
      pending: 10, journal_runs: 0, last_backtest: null, flat_actual: ready ? 10 : 0,
      pred_up: ready ? 60 : null, pred_down: ready ? 30 : null,
      mean_confidence: ready ? 0.75 : null,
      confidence_level: {key: 'preliminary', label: 'Попередній результат', rank: 1, scored: 80},
      best_model: null, best_interval: null,
    });
    const report = (ready: boolean) => ({
      coins: [coin(ready)],
      totals: {coins_with_data: 1, candles: 1000, parquet_rows: 0, predictions: 100,
        resolved: 90, scored: 80, correct: 48, accuracy_pct: 60.0, pending: 10,
        journal_runs: 0, flat_actual: ready ? 10 : 0},
      invalid_lines: {predictions: 0, journal: 0},
      prediction_fields_ready: ready,
      generated_at: new Date().toISOString(),
    });
    mockedApi.coinStatistics
      .mockResolvedValueOnce(report(false) as never)
      .mockResolvedValue(report(true) as never);
    await renderApp();
    // Legacy-снапшот: напрями ще «—», але сторінка чесно каже, що працює фон.
    expect(container.textContent).toContain('ще перебудовуються у фоні');
    expect(container.textContent).not.toContain('60 / 30 / 10');
    await act(async () => { await vi.advanceTimersByTimeAsync(5000); });
    expect(mockedApi.coinStatistics.mock.calls.length).toBeGreaterThanOrEqual(2);
    expect(container.textContent).toContain('60 / 30 / 10');
    expect(container.textContent).not.toContain('ще перебудовуються у фоні');
  });
});


describe('0.1.105 model backtest horizon choice', () => {
  it('passes the chosen horizon (15 bars) to the model backtest', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Навчання ШІ',
    }));
    mockedApi.historyDatasetStatus.mockResolvedValue({
      datasets: [{dataset_id: 'abc', interval: '1m', as_of_ms: null, built_at: '2026-12-21T10:00:00Z', status: 'OK', series_count: 5, ok_count: 5, degraded_count: 0, invalid_count: 0, error_count: 0, total_rows: 10000, total_missing_steps: 0, total_feature_rows: 9900}],
      count: 1,
    } as never);
    mockedApi.historyBacktestModel.mockResolvedValue({
      symbol: 'BTCUSDT', interval: '1m', mode: 'backtest', strategy: 'logistic_walkforward',
      fee_rate_each_side: 0.001, final_equity: 10000, total_return_pct: 0.0,
      buy_hold_return_pct: 1.0, trades: 4, wins: 2, fees_paid: 40.0, max_drawdown_pct: 2.0,
      exposure_pct: 55.0, retrains: 2, horizon_bars: 15, journal: {seq: 13, record_id: 'y'},
    } as never);
    await renderApp();
    const select = container.querySelector<HTMLSelectElement>('select[aria-label="Горизонт бектесту моделі"]')!;
    expect(select).not.toBeNull();
    const setter = Object.getOwnPropertyDescriptor(
      window.HTMLSelectElement.prototype, 'value')?.set!;
    setter.call(select, '15');
    select.dispatchEvent(new Event('change', {bubbles: true}));
    const button = [...container.querySelectorAll<HTMLButtonElement>('button')]
      .find(candidate => candidate.textContent?.includes('Бектест моделі'))!;
    await act(async () => { button.click(); });
    expect(mockedApi.historyBacktestModel).toHaveBeenCalledWith('BTCUSDT', '1m', 'logistic', 15, {stopLossPct: undefined, takeProfitPct: undefined});
    expect(container.textContent).toContain('горизонт 15, logistic_walkforward');
  });
});


describe('0.1.111 backtest barriers (BACKTEST-003 stop/TP %)', () => {
  it('passes filled stop/take fields as barriers and shows the barrier note segment', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Навчання ШІ',
    }));
    mockedApi.historyDatasetStatus.mockResolvedValue({
      datasets: [{dataset_id: 'abc', interval: '1m', as_of_ms: null, built_at: '2026-12-21T10:00:00Z', status: 'OK', series_count: 5, ok_count: 5, degraded_count: 0, invalid_count: 0, error_count: 0, total_rows: 10000, total_missing_steps: 0, total_feature_rows: 9900}],
      count: 1,
    } as never);
    mockedApi.historyBacktestModel.mockResolvedValue({
      symbol: 'BTCUSDT', interval: '1m', mode: 'backtest', strategy: 'logistic_walkforward',
      fee_rate_each_side: 0.001, final_equity: 10000, total_return_pct: 0.0,
      buy_hold_return_pct: 1.0, trades: 4, wins: 2, fees_paid: 40.0, max_drawdown_pct: 2.0,
      exposure_pct: 55.0, stop_loss_pct: 0.5, take_profit_pct: 2.0,
      barrier_exits: 3, ambiguous_exits: 1, retrains: 2, horizon_bars: 5,
      journal: {seq: 14, record_id: 'z'},
    } as never);
    await renderApp();
    const setInput = (label: string, value: string) => {
      const input = container.querySelector<HTMLInputElement>(`input[aria-label="${label}"]`)!;
      expect(input).not.toBeNull();
      const setter = Object.getOwnPropertyDescriptor(
        window.HTMLInputElement.prototype, 'value')?.set!;
      setter.call(input, value);
      input.dispatchEvent(new Event('input', {bubbles: true}));
    };
    setInput('Stop-loss бектесту, %', '0.5');
    setInput('Take-profit бектесту, %', '2');
    const button = [...container.querySelectorAll<HTMLButtonElement>('button')]
      .find(candidate => candidate.textContent?.includes('Бектест моделі'))!;
    await act(async () => { button.click(); });
    expect(mockedApi.historyBacktestModel).toHaveBeenCalledWith(
      'BTCUSDT', '1m', 'logistic', 5, {stopLossPct: 0.5, takeProfitPct: 2});
    expect(container.textContent).toContain("Бар'єри: стоп 0.5%, тейк 2% від входу");
    expect(container.textContent).toContain('виходів за бар\'єрами 3 (із них неоднозначних свічок 1');
  });
});


describe('0.2.64 competition lab (LAB-001 virtual-money race)', () => {
  it('runs the race with budget/horizon and renders standings, leaders and COMBO votes', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Стан системи',
    }));
    mockedApi.historyDatasetStatus.mockResolvedValue({
      datasets: [{dataset_id: 'abc', interval: '1m', as_of_ms: null, built_at: '2026-12-21T10:00:00Z', status: 'OK', series_count: 5, ok_count: 5, degraded_count: 0, invalid_count: 0, error_count: 0, total_rows: 10000, total_missing_steps: 0, total_feature_rows: 9900}],
      count: 1,
    } as never);
    const modeRow = (name: string, final: number, net: number) => ({
      name, final_equity: final, net_pct: net, fees_paid: 12.5, trades: 3, wins: 2,
      losses: 1, win_rate_pct: 66.67, max_drawdown_pct: 0.5, exposure_pct: 30.0,
      best_day_usdt: 50.0, best_week_usdt: 80.0, best_month_usdt: final - 10000,
    });
    mockedApi.labRace.mockResolvedValue({
      symbol: 'BTCUSDT', interval: '1m', mode: 'lab_race', lab_version: 'lab-stdlib-v1',
      budget_usdt: 10000, horizon_bars: 5, fee_rate_each_side: 0.001, bars: 900,
      labeled_rows: 895, excluded_flat: 0, excluded_gap_rows: 0, start_bar: 447,
      modes: [modeRow('combo', 10102.77, 1.03), modeRow('sr_bounce', 8868.57, -11.31)],
      leaders: {total: 'combo', day: 'combo', week: 'combo', month: 'combo'},
      combo_votes: {trend: -1, momentum: -1, rsi_rule: 1, sr_bounce: 0, candle_pattern: 0,
        volume_breakout: 0, whale_flow: 0, logistic: -1, forest: -1, boosting: -1,
        combo: -1, bar_index: 894, open_time_ms: 1700053640000},
    } as never);
    await renderApp();
    const setInput = (label: string, value: string) => {
      const input = container.querySelector<HTMLInputElement>(`input[aria-label="${label}"]`)!;
      expect(input).not.toBeNull();
      const setter = Object.getOwnPropertyDescriptor(
        window.HTMLInputElement.prototype, 'value')?.set!;
      setter.call(input, value);
      input.dispatchEvent(new Event('input', {bubbles: true}));
    };
    setInput('Бюджет лабораторії, USDT', '5000');
    setInput('Горизонт лабораторії, свічок', '10');
    const button = [...container.querySelectorAll<HTMLButtonElement>('button')]
      .find(candidate => candidate.textContent?.includes('Запустити лабораторію'))!;
    expect(button).toBeTruthy();
    await act(async () => { button.click(); });
    expect(mockedApi.labRace).toHaveBeenCalledWith('BTCUSDT', '1m', 5000, 10);
    expect(container.textContent).toContain('COMBO (голосування)');
    expect(container.textContent).toContain('лідер загалом');
    expect(container.textContent).toContain('Відскок від рівнів S/R');
    expect(container.textContent).toContain('Лідери: загалом — COMBO (голосування)');
    expect(container.textContent).toContain('підсумок — вниз');
    expect(container.textContent).toContain('справжній гаманець не задіяно');
  });
});

describe('0.2.69 combined top signals menu page (SIG-001)', () => {
  it('fetches the top list and renders combined chance, label and per-model votes', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Панель керування',
    }));
    mockedApi.historyDatasetStatus.mockResolvedValue({
      datasets: [{dataset_id: 'abc', interval: '1m', as_of_ms: null, built_at: '2026-12-21T10:00:00Z', status: 'OK', series_count: 5, ok_count: 5, degraded_count: 0, invalid_count: 0, error_count: 0, total_rows: 10000, total_missing_steps: 0, total_feature_rows: 9900}],
      count: 1,
    } as never);
    const coin = (symbol: string, prob: number, label: string, direction: string, agree: number) => ({
      symbol, combined_prob_up: prob, agreement_up_pct: agree, signal_label: label,
      direction, score: prob - 0.5, bar_index: 999, bar_open_time_ms: 1700053640000,
      horizon_bars: 5, train_rows: 900, bars: 1200,
      models: [
        {strategy: 'logistic', prob_up: 0.8, weight: 8.0, direction: 'UP'},
        {strategy: 'forest', prob_up: 0.4, weight: 2.0, direction: 'DOWN'},
        {strategy: 'book_agent', prob_up: 0.71, weight: 11.0, direction: 'UP'},
      ],
      regression: {predicted_return_pct: 0.25, direction: 'UP', weight: 3.0},
    });
    mockedApi.topSignals.mockResolvedValue({
      mode: 'top_signals', signals_version: 'signals-stdlib-v1', interval: '1m',
      horizon_bars: 5, weights_basis: 'arena_accuracy',
      weights: {logistic: 8.0, forest: 2.0, knn: 0, boosting: 0, book_agent: 11.0, multi_1m5m: 0, regression: 3.0},
      coins: [coin('BTCUSDT', 0.72, 'Сильний угору', 'up', 90),
              coin('ETHUSDT', 0.51, 'Суперечка моделей', 'flat', 50)],
      skipped: [{symbol: 'SOLUSDT', reason: 'мало історії: 40 свічок (треба ≥ 300)'}],
      considered: 3, candidates_total: 24,
      note: 'Це довідка за минулими свічами, не фінансова порада.',
    } as never);
    await renderApp();
    // 0.2.69: топ сигналів — окремий пункт меню (і кнопка праворуч угорі), а не блок
    // десь унизу «Стан системи»; клік по пункту меню відкриває його сторінку.
    expect(container.querySelector('.top-signals-btn')?.textContent).toContain('Топ сигналів');
    const navButton = [...container.querySelectorAll<HTMLButtonElement>('nav .nav-item')]
      .find(candidate => candidate.textContent?.includes('Топ сигналів'))!;
    expect(navButton).toBeTruthy();
    await act(async () => { navButton.click(); });
    expect(container.querySelector('.signals-panel h2')?.textContent).toBe('Топ сигналів');
    const select = container.querySelector<HTMLSelectElement>('select[aria-label="Кількість монет у топі сигналів"]')!;
    expect(select).not.toBeNull();
    const setter = Object.getOwnPropertyDescriptor(
      window.HTMLSelectElement.prototype, 'value')?.set!;
    setter.call(select, '5');
    select.dispatchEvent(new Event('change', {bubbles: true}));
    const button = [...container.querySelectorAll<HTMLButtonElement>('button')]
      .find(candidate => candidate.textContent?.includes('Топ монет'))!;
    expect(button).toBeTruthy();
    await act(async () => { button.click(); });
    expect(mockedApi.topSignals).toHaveBeenCalledWith('1m', 5);
    expect(container.textContent).toContain('BTCUSDT');
    expect(container.textContent).toContain('72%');
    expect(container.textContent).toContain('Сильний угору');
    expect(container.textContent).toContain('Суперечка моделей');
    expect(container.textContent).toContain('Genri 80%');
    expect(container.textContent).toContain('Krok');
    expect(container.textContent).toContain('SOLUSDT');
  });
});

describe('0.1.106 forecasts page (PRED-002 list)', () => {
  const listReport = {
    predictions: [
      {record_id: 'a', symbol: 'LAZIOUSDT', interval: '1m', horizon_bars: 5, bar_index: 12,
       bar_open_time_ms: 1735030800000, predicted_direction: 'UP', predicted_probability_up: 0.6628,
       actual_direction: null, correct: null, resolved: false},
      {record_id: 'b', symbol: 'LAZIOUSDT', interval: '1m', horizon_bars: 5, bar_index: 11,
       bar_open_time_ms: 1735030740000, predicted_direction: 'UP', predicted_probability_up: 0.719486,
       actual_direction: 'UP', correct: true, resolved: true},
      {record_id: 'c', symbol: 'ZILUSDT', interval: '1m', horizon_bars: 5, bar_index: 10,
       bar_open_time_ms: 1735030680000, predicted_direction: 'DOWN', predicted_probability_up: 0.31,
       actual_direction: 'UP', correct: false, resolved: true},
    ],
    totals: {count: 811, pending: 10, resolved: 801, scored: 796, correct: 640,
      accuracy_pct: 80.4, accuracy_ci95: [77.5, 83.0], brier: 0.144, log_loss: 0.5123},
    reliability: [
      {bin: 6, low_pct: 60, high_pct: 70, count: 320, predicted_pct: 64.2, actual_pct: 58.0},
      {bin: 7, low_pct: 70, high_pct: 80, count: 210, predicted_pct: 74.9, actual_pct: 78.4},
    ],
    invalid_lines: 0,
  };

  it('renders forecasts with outcomes and filters by result', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Битва AI',
    }));
    mockedApi.predictionsList.mockResolvedValue(listReport as never);
    await renderApp();
    expect(mockedApi.predictionsList).toHaveBeenCalledWith(100);
    expect(container.textContent).toContain('Прогнозів у журналі: 811');
    // STAT-003 (0.1.108): підсумок показує 95% довірчий інтервал точності.
    expect(container.textContent).toContain('95% ДІ 77.5–83.0%');
    // CAL-001 (0.1.109): log-loss у підсумку та таблиця калібрування.
    expect(container.textContent).toContain('log-loss 0.5123');
    expect(container.textContent).toContain('Калібрування ймовірностей');
    expect(container.textContent).toContain('70–80%');
    expect(container.textContent).toContain('78.4%');
    expect(container.textContent).toContain('○ очікує');
    expect(container.textContent).toContain('✓ влучив');
    expect(container.textContent).toContain('✗ промах');
    expect(container.textContent).toContain('71.9%');
    const pendingButton = [...container.querySelectorAll<HTMLButtonElement>('button')]
      .find(candidate => candidate.textContent === 'Очікують')!;
    await act(async () => { pendingButton.click(); });
    expect(container.textContent).toContain('○ очікує');
    expect(container.textContent).not.toContain('✓ влучив');
    expect(container.textContent).not.toContain('✗ промах');
  });

  it('shows the Platt correction line and Bonferroni-adjusted interval (0.2.11)', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Битва AI',
    }));
    mockedApi.predictionsList.mockResolvedValue({
      ...listReport,
      totals: {...listReport.totals, accuracy_ci95_adjusted: [74.1, 85.2], symbols_scored: 2},
      calibration_correction: {
        method: 'platt_split_half', fit_rows: 398, eval_rows: 398,
        eval_log_loss_raw: 0.5123, eval_log_loss_calibrated: 0.4981,
        eval_brier_raw: 0.144, eval_brier_calibrated: 0.1401,
        eval_ece_raw: 0.09, eval_ece_calibrated: 0.05,
        platt_a: 0.72, platt_b: -0.11, suggested_a: 0.7, suggested_b: -0.1,
        eval_log_loss_isotonic: 0.4912, eval_brier_isotonic: 0.1395,
        eval_ece_isotonic: 0.04, best_method: 'isotonic',
      },
    } as never);
    await renderApp();
    // STAT-003 completion: family-adjusted interval in the summary line.
    expect(container.textContent).toContain('з поправкою за 2 монет(у): 74.1–85.2%');
    // CAL-001 completion: honest split-half correction line under the bins.
    expect(container.textContent).toContain('Калібрувальне виправлення (Platt');
    expect(container.textContent).toContain('log-loss 0.5123 → 0.4981');
    expect(container.textContent).toContain('a=0.7, b=-0.1');
    expect(container.textContent).toContain('Ізотонічне калібрування (PAVA');
    expect(container.textContent).toContain('log-loss 0.5123 → 0.4912');
  });

  it('shows the experiment registry with negative runs kept (0.2.12)', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Битва AI',
    }));
    mockedApi.predictionsList.mockResolvedValue(listReport as never);
    mockedApi.predictionsExperiments.mockResolvedValue({
      experiments: [
        {kind: 'baseline_run', symbol: 'ZILUSDT', interval: '1m', strategy: 'logistic',
         variant: 'walk_forward · горизонт 5', runs: 3, negative_runs: 2,
         metric_label: 'точність, %', best_pct: 53.7, worst_pct: 49.1,
         first_seq: 13, last_seq: 21},
        {kind: 'backtest_run', symbol: 'ZILUSDT', interval: '1m', strategy: 'logistic_walkforward',
         variant: 'logistic · горизонт 5', runs: 1, negative_runs: 1,
         metric_label: 'дохідність, %', best_pct: -9.6, worst_pct: -9.6,
         first_seq: 16, last_seq: 16},
      ],
      totals: {experiments: 2, journal_records: 24, experiment_runs: 4,
               negative_runs: 3, experiments_with_negatives: 2, invalid_lines: 0},
      invalid_lines: 0,
    } as never);
    await renderApp();
    expect(mockedApi.predictionsExperiments).toHaveBeenCalled();
    expect(container.textContent).toContain('Реєстр експериментів');
    expect(container.textContent).toContain('негативних прогонів: 3 у 2 експеримент(ах)');
    expect(container.textContent).toContain('Оцінка моделі · ZILUSDT');
    expect(container.textContent).toContain('точність, % 53.7');
    expect(container.textContent).toContain('дохідність, % -9.6');
    expect(container.textContent).toContain('✗ 2');
  });

  it('renders the experiment registry in blocks of 20 on scroll (DIAG-001p)', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Битва AI',
    }));
    mockedApi.predictionsList.mockResolvedValue(listReport as never);
    mockedApi.predictionsExperiments.mockResolvedValue({
      experiments: Array.from({length: 25}, (_, i) => ({
        kind: 'baseline_run', symbol: `EXP${i}USDT`, interval: '1m', strategy: 'logistic',
        variant: 'walk_forward · горизонт 5', runs: 1, negative_runs: 0,
        metric_label: 'точність, %', best_pct: 50, worst_pct: 50,
        first_seq: i, last_seq: i})),
      totals: {experiments: 25, journal_records: 25, experiment_runs: 25,
               negative_runs: 0, experiments_with_negatives: 0, invalid_lines: 0},
      invalid_lines: 0,
    } as never);
    let intersect: ((entries: {isIntersecting: boolean}[]) => void) | null = null;
    vi.stubGlobal('IntersectionObserver', class {
      constructor(cb: (entries: {isIntersecting: boolean}[]) => void) { intersect = cb; }
      observe() {}
      disconnect() {}
      unobserve() {}
    });
    try {
      await renderApp();
      expect(container.textContent).toContain('EXP0USDT');
      expect(container.textContent).toContain('EXP19USDT');
      expect(container.textContent).not.toContain('EXP24USDT');
      expect(container.textContent).toContain('Показано 20 з 25');
      await act(async () => { intersect?.([{isIntersecting: true}]); });
      expect(container.textContent).toContain('EXP24USDT');
      expect(container.textContent).toContain('Показано 25 з 25');
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it('shows the model arena with leader verdict (0.1.110)', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Битва AI',
    }));
    mockedApi.predictionsList.mockResolvedValue(listReport as never);
    mockedApi.predictionsArena.mockResolvedValue({
      models: [
        {strategy: 'forest', model_version: 'forest-stdlib-v1', predictions: 258,
         resolved: 258, scored: 258, correct: 220, pending: 0, coins: 1,
         accuracy_pct: 85.27, accuracy_ci95: [80.4, 89.2], brier: 0.12, log_loss: 0.35},
        {strategy: 'logistic', model_version: 'logistic-stdlib-v1', predictions: 811,
         resolved: 801, scored: 796, correct: 640, pending: 10, coins: 2,
         accuracy_pct: 80.4, accuracy_ci95: [77.5, 83.0], brier: 0.144, log_loss: 0.5123},
        {strategy: 'knn', model_version: 'knn-stdlib-v1', predictions: 258,
         resolved: 258, scored: 258, correct: 140, pending: 0, coins: 1,
         accuracy_pct: 54.26, accuracy_ci95: [48.1, 60.2], brier: 0.26, log_loss: 0.71},
        {strategy: 'regression', model_version: 'ridge-return-stdlib-v1', predictions: 258,
         resolved: 258, scored: 258, correct: 150, pending: 0, coins: 1,
         accuracy_pct: 58.14, accuracy_ci95: [52.0, 64.0], brier: null, log_loss: null,
         mae_return_pct: 0.42, return_scored: 258},
        {strategy: 'multi_1m5m', model_version: 'multi-1m5m-stdlib-v1', predictions: 200,
         resolved: 200, scored: 200, correct: 130, pending: 0, coins: 1,
         accuracy_pct: 65.0, accuracy_ci95: [58.0, 71.3], brier: 0.21, log_loss: 0.6,
         mae_return_pct: 0.31, return_scored: 200},
        {strategy: 'boosting', model_version: 'boosting-stdlib-v1', predictions: 258,
         resolved: 258, scored: 258, correct: 213, pending: 0, coins: 1,
         accuracy_pct: 82.5, accuracy_ci95: [77.3, 86.7], brier: 0.135, log_loss: 0.44},
        {strategy: 'book_agent', model_version: 'book-agent-stdlib-v1', predictions: 258,
         resolved: 258, scored: 258, correct: 200, pending: 0, coins: 1,
         accuracy_pct: 77.5, accuracy_ci95: [72.0, 82.5], brier: 0.16, log_loss: 0.48},
      ],
    } as never);
    await renderApp();
    expect(mockedApi.predictionsArena).toHaveBeenCalled();
    expect(container.textContent).toContain('Арена моделей — хто краще вгадує');
    expect(container.textContent).toContain('AI1 · Genri (logistic)');
    expect(container.textContent).toContain('AI2 · Orest (forest)');
    expect(container.textContent).toContain('AI3 · Kum (k-NN)');
    expect(container.textContent).toContain('AI4 · Krok (відстань %)');
    expect(container.textContent).toContain('AI5 · Bliz (1m+5m спільна)');
    expect(container.textContent).toContain('AI6 · Hrom (boosting)');
    expect(container.textContent).toContain('AI7 · Knyha (книга+лідер)');
    // 0.2.63: імʼя моделі тримаєш мишкою 3 с — зʼявляється короткий опис (has-tooltip).
    const genriTip = [...container.querySelectorAll('[data-tooltip]')].find(el => (el.getAttribute('data-tooltip') ?? '').includes('Genri (AI1)'));
    expect(genriTip?.getAttribute('data-tooltip') ?? '').toContain('лінійна модель');
    const hromTip = [...container.querySelectorAll('[data-tooltip]')].find(el => (el.getAttribute('data-tooltip') ?? '').includes('Hrom (AI6)'));
    expect(hromTip?.getAttribute('data-tooltip') ?? '').toContain('60 раундів');
    // 0.2.65: AI7 Knyha — книжкові ознаки + лідер гонки.
    const knyhaTip = [...container.querySelectorAll('[data-tooltip]')].find(el => (el.getAttribute('data-tooltip') ?? '').includes('Knyha (AI7)'));
    expect(knyhaTip?.getAttribute('data-tooltip') ?? '').toContain('книжкових сигналах');
    expect(container.textContent).toContain('0.31%');
    expect(container.textContent).toContain('ПОМИЛКА ВІДСТАНІ');
    expect(container.textContent).toContain('0.42%');
    expect(container.textContent).toContain('★ найточніша');
    expect(container.textContent).toContain('Попереду AI2 · Orest (forest)');
    expect(container.textContent).toContain('85.27% (80.4–89.2%)');
  });

  it('switches arena to global leaderboard and lists first-place coins (DIAG-001q)', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Битва AI',
    }));
    mockedApi.predictionsList.mockResolvedValue(listReport as never);
    // Orest найточніший pooled, Genri — глобальний лідер за монетами.
    const base = {predictions: 300, resolved: 300, scored: 300, correct: 180,
      pending: 0, coins: 120, brier: 0.2, log_loss: 0.6};
    mockedApi.predictionsArena.mockResolvedValue({
      models: [
        {...base, strategy: 'forest', model_version: 'forest-stdlib-v1', correct: 255,
         accuracy_pct: 85.0, accuracy_ci95: [80.0, 89.0],
         global_score: 40.0, global_rank: 3, global_first_places: 5, global_top3: 30,
         global_top5: 45, global_top10: 80, global_coins: 120, global_avg_rank: 3.4,
         global_mean_accuracy_pct: 55.1, global_stability: 0.8, global_stability_cv: 0.25,
         champion_score: 62.0, champion_rank: 2, first_place_coins: []},
        {...base, strategy: 'logistic', model_version: 'logistic-stdlib-v1', correct: 180,
         accuracy_pct: 60.0, accuracy_ci95: [56.0, 64.0],
         global_score: 92.5, global_rank: 1, global_first_places: 48, global_top3: 88,
         global_top5: 105, global_top10: 118, global_coins: 120, global_avg_rank: 1.6,
         global_mean_accuracy_pct: 58.4, global_stability: 0.93, global_stability_cv: 0.075,
         champion_score: 71.3, champion_rank: 1,
         first_place_coins: [{symbol: 'BTCUSDT', interval: '1m', horizon_bars: 5,
                              accuracy_pct: 61.2, lower95: 55.1}]},
      ],
      leaders: ['forest'],
      global_summary: {ready: true, common_coins: 120,
                       insufficient_coins: ['THINUSDT'], min_scored: 100,
                       leaders: ['logistic'], champion_leaders: ['logistic']},
    } as never);
    await renderApp();
    expect(container.textContent).toContain('ГЛОБАЛЬНИЙ БАЛ');
    expect(container.textContent).toContain('Перші місця за монетами');
    expect(container.textContent).toContain('BTCUSDT (1m ×5, 61.2%)');
    expect(container.textContent).toContain('Монети з недостатніми даними (1)');
    expect(container.textContent).toContain('★ глобальний лідер');
    const arenaRows = () => [...container.querySelectorAll('tbody tr')]
      .filter(row => /AI[1-7] ·/.test(row.textContent ?? ''));
    expect(arenaRows()[0].textContent).toContain('Orest'); // режим точності: pooled
    const globalButton = [...container.querySelectorAll('button')]
      .find(button => button.textContent === 'Глобальне лідерство');
    expect(globalButton).toBeTruthy();
    await act(async () => { globalButton?.click(); });
    expect(arenaRows()[0].textContent).toContain('Genri'); // глобальне лідерство
    const championButton = [...container.querySelectorAll('button')]
      .find(button => button.textContent === 'Загальний чемпіон');
    await act(async () => { championButton?.click(); });
    expect(arenaRows()[0].textContent).toContain('Genri');
  });

  it('shows the model+coin matrix with best model by Wilson lower bound (DIAG-001k)', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Битва AI',
    }));
    mockedApi.predictionsList.mockResolvedValue(listReport as never);
    mockedApi.predictionsArena.mockResolvedValue({models: []} as never);
    mockedApi.predictionsJoint.mockResolvedValue({
      ready: true,
      cells: [
        {symbol: 'BTCUSDT', strategy: 'logistic', interval: '1m', horizon_bars: 5,
         predictions: 600, resolved: 550, scored: 500, correct: 300, wrong: 200, pending: 50,
         accuracy_pct: 60.0, brier: 0.22, log_loss: 0.6},
        {symbol: 'BTCUSDT', strategy: 'forest', interval: '1m', horizon_bars: 5,
         predictions: 250, resolved: 220, scored: 200, correct: 130, wrong: 70, pending: 30,
         accuracy_pct: 65.0, brier: 0.2, log_loss: 0.58},
        {symbol: 'ETHUSDT', strategy: 'knn', interval: '1m', horizon_bars: 5,
         predictions: 60, resolved: 55, scored: 50, correct: 45, wrong: 5, pending: 5,
         accuracy_pct: 90.0, brier: 0.12, log_loss: 0.4},
      ],
    } as never);
    await renderApp();
    expect(container.textContent).toContain('Найкраще поєднання: модель + монета');
    // forest (65%, n=200) має вищу нижню межу Wilson, ніж logistic (60%, n=500).
    expect(container.textContent).toContain('AI2 · Orest (forest)');
    // ETH: лише 50 оцінених — пара занадто тонка, лідера не призначаємо.
    expect(container.textContent).not.toContain('ETHUSDT');
  });

  it('shows an honest rebuilding note while the matrix is not ready (DIAG-001k)', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Битва AI',
    }));
    mockedApi.predictionsList.mockResolvedValue(listReport as never);
    mockedApi.predictionsArena.mockResolvedValue({models: []} as never);
    mockedApi.predictionsJoint.mockResolvedValue({ready: false, cells: []} as never);
    await renderApp();
    expect(container.textContent).toContain('ще перебудовується у фоні');
  });

  it('does not stack arena polls while a slow arena request is pending (DIAG-001n)', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Битва AI',
    }));
    const arenaGate = deferred<never>();
    mockedApi.predictionsList.mockResolvedValue(listReport as never);
    mockedApi.predictionsArena.mockReturnValue(arenaGate.promise);
    mockedApi.predictionsJoint.mockResolvedValue({ready: false, cells: []} as never);
    await renderApp();
    expect(mockedApi.predictionsArena).toHaveBeenCalledTimes(1);
    expect(container.textContent).toContain('ще перебудовується у фоні');
    // Поллінг кожні 5 с не повинен плодити паралельні запити арени.
    await act(async () => { await vi.advanceTimersByTimeAsync(5000); });
    expect(mockedApi.predictionsArena).toHaveBeenCalledTimes(1);
    await act(async () => { arenaGate.resolve({models: [], joint_ready: false} as never); });
    await act(async () => { await vi.advanceTimersByTimeAsync(5000); });
    expect(mockedApi.predictionsArena).toHaveBeenCalledTimes(2);
  });

  it('shows an honest empty state pointing at the training page', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Битва AI',
    }));
    mockedApi.predictionsList.mockResolvedValue({
      predictions: [],
      totals: {count: 0, pending: 0, resolved: 0, scored: 0, correct: 0, accuracy_pct: null, brier: null},
      invalid_lines: 0,
    } as never);
    await renderApp();
    expect(container.textContent).toContain('Прогнозів ще немає');
  });
});


describe('0.1.94 autonomous paper cycle section (PAPER-001)', () => {
  it('shows the disabled-by-default cycle controls on the wallet page', async () => {
    mockedApi.walletStatus.mockResolvedValue({
      initialized: true, quote_asset: 'USDT', cash_usdt: '10000', reserved_usdt: '0',
      available_usdt: '10000', mode: 'PAPER_ONLY', positions: [],
      trading_fees_paid_usdt: '0', realized_gross_pnl_usdt: '0', net_trading_result_usdt: '0',
      net_result_closed_usdt: '0', buy_fees_open_usdt: '0',
      fee_assumptions: { maker_rate: '0.001', taker_rate: '0.001', bnb_discount: '0', source: 'test', as_of: '2026-12-23', note: 'test fixture' },
    } as never);
    mockedApi.protectiveStatus.mockResolvedValue({ initialized: true, mode: 'PAPER_ONLY', orders: [] } as never);
    mockedApi.paperCycleStatus.mockResolvedValue({
      settings: { enabled: false, signal_strategy: 'logistic', buy_probability: 0.65, sell_probability: 0.35, order_percent: 5 },
      state: {
        cycles: 0, buys: 0, sells: 0, blocked: 0, last_cycle_at: null,
        last_error: null, decisions: [], last_by_series: {},
      },
      mode: 'PAPER_ONLY',
    } as never);
    await renderApp();
    const walletButton = [...container.querySelectorAll('button')]
      .find(button => button.textContent?.includes('Віртуальний гаманець'))!;
    await act(async () => { walletButton.click(); });
    expect(mockedApi.paperCycleStatus).toHaveBeenCalled();
    expect(container.textContent).toContain('Автономний paper-цикл');
    expect(container.textContent).toContain('Вимкнено');
    expect(container.textContent).toContain('Увімкнути цикл');
  });
});

describe('AI training page is active (0.1.102)', () => {
  it('opens a working training page instead of the coming-soon notice', async () => {
    await renderApp();
    const menuButton = [...container.querySelectorAll<HTMLButtonElement>('button')]
      .find(button => button.textContent?.includes('Навчання ШІ'))!;
    expect(menuButton).toBeTruthy();
    await act(async () => { menuButton.click(); });

    expect(container.querySelector('.training-panel')).toBeTruthy();
    expect(container.querySelector('.coming-notice')).toBeNull();
    expect(container.textContent).toContain('Навчання ШІ');
    const panel = container.querySelector('.training-panel')!;
    const labels = [...panel.querySelectorAll('button')].map(button => button.textContent ?? '');
    expect(labels.some(label => label.includes('Walk-forward'))).toBe(true);
    expect(labels.some(label => label.includes('Модель міток'))).toBe(true);
    expect(labels.some(label => label.includes('Бектест моделі'))).toBe(true);
    expect(container.textContent).not.toContain('Цей розділ ще готується');
  });

  it('keeps dataset-dependent training buttons disabled until the dataset is ready', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Навчання ШІ',
    }));
    await renderApp();
    const panel = container.querySelector('.training-panel')!;
    expect(panel).toBeTruthy();
    const walkForward = [...panel.querySelectorAll<HTMLButtonElement>('button')]
      .find(button => button.textContent?.includes('Walk-forward'))!;
    expect(walkForward.disabled).toBe(true);
    expect(panel.textContent).toContain('Датасет ще не готовий');
  });

  it('enables training and runs walk-forward when the dataset is ready', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Навчання ШІ',
    }));
    mockedApi.historyDatasetStatus.mockResolvedValue({
      datasets: [{dataset_id: 'abc', interval: '1m', as_of_ms: null, built_at: '2026-12-21T10:00:00Z', status: 'OK', series_count: 5, ok_count: 5, degraded_count: 0, invalid_count: 0, error_count: 0, total_rows: 10000, total_missing_steps: 0, total_feature_rows: 9900}],
      count: 1,
    } as never);
    await renderApp();
    const panel = container.querySelector('.training-panel')!;
    expect(panel.textContent).toContain('Датасет готовий');
    const walkForward = [...panel.querySelectorAll<HTMLButtonElement>('button')]
      .find(button => button.textContent?.includes('Walk-forward'))!;
    expect(walkForward.disabled).toBe(false);
    await act(async () => { walkForward.click(); });
    expect(mockedApi.historyBaselines).toHaveBeenCalledWith('BTCUSDT', '1m', 5, 5);
    expect(container.textContent).toContain('Walk-forward BTCUSDT (1m, горизонт 5 барів, фолдів 5)');
    expect(container.textContent).toContain('logistic 61.64%');
  });
});


describe('STOR-001 storage control (disk budget, reserve, guarded cleanup)', () => {
  it('shows budget/reserve and runs the safe cleanup with an honest note', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Стан системи',
    }));
    await renderApp();
    expect(container.textContent).toContain('Контроль диска (STOR-001)');
    expect(container.textContent).toContain('бюджет історії+Parquet 2.0 МБ із 8.0 ГБ (0%)');
    expect(container.textContent).toContain('резерв у нормі');
    expect(container.textContent).toContain('Тимчасові файли незавершених записів (старші 10 хвилин): 1 файл(и) · 512 Б');
    expect(container.textContent).toContain('очисткою не видаляються ніколи');
    const button = [...container.querySelectorAll<HTMLButtonElement>('button')]
      .find(candidate => candidate.textContent?.includes('Прибрати тимчасові й осиротілі'))!;
    await act(async () => { button.click(); });
    expect(mockedApi.systemStorageCleanup).toHaveBeenCalledWith({apply: true, include_unpinned_parquet: false});
    expect(container.textContent).toContain('Прибрано файлів: 1 · звільнено 512 Б');
  });
});


describe('NOTIFY-001 settings + toasts (sound notifications)', () => {
  const notifyItem = {
    id: 7, ts: '2026-12-24T10:00:00+00:00', level: 'success', category: 'trade',
    title: 'Куплено BTCUSDT', detail: '0.01 за 100000 USDT · комісія 0.1 USDT',
  };

  it('shows a toast from the immediate poll and dismisses it', async () => {
    mockedApi.notifications.mockResolvedValue({ items: [notifyItem], latest_id: 7 } as never);
    await renderApp();
    expect(container.textContent).toContain('Куплено BTCUSDT');
    expect(container.textContent).toContain('комісія 0.1 USDT');
    const close = [...container.querySelectorAll<HTMLButtonElement>('button')]
      .find(button => button.getAttribute('aria-label') === 'Закрити сповіщення');
    expect(close).toBeTruthy();
    await act(async () => { close!.click(); });
    expect(container.textContent).not.toContain('Куплено BTCUSDT');
  });

  it('persists enable/sound toggles in settings (localStorage)', async () => {
    localStorage.setItem('crypto-ai-scalper.notifications.v1', JSON.stringify({enabled: true, sound: true, minLevel: 'all'}));
    await renderApp();
    const navButton = [...container.querySelectorAll<HTMLButtonElement>('button')]
      .find(button => button.className.includes('nav-item') && button.textContent?.includes('Налаштування'))!;
    await act(async () => { navButton.click(); });
    expect(container.textContent).toContain('Показувати сповіщення про угоди та події');
    const labelWith = (text: string) => [...container.querySelectorAll('label')]
      .find(label => label.textContent?.includes(text))!;
    const soundInput = labelWith('Звук сповіщень').querySelector<HTMLInputElement>('input[type="checkbox"]')!;
    expect(soundInput.checked).toBe(true);
    await act(async () => { soundInput.click(); });
    const savedAfterSound = JSON.parse(localStorage.getItem('crypto-ai-scalper.notifications.v1') ?? '{}');
    expect(savedAfterSound.sound).toBe(false);
    expect(savedAfterSound.enabled).toBe(true);

    const enabledInput = labelWith('Показувати сповіщення').querySelector<HTMLInputElement>('input[type="checkbox"]')!;
    await act(async () => { enabledInput.click(); });
    const savedAfterDisable = JSON.parse(localStorage.getItem('crypto-ai-scalper.notifications.v1') ?? '{}');
    expect(savedAfterDisable.enabled).toBe(false);
    expect(soundInput.disabled).toBe(true);
  });
});

describe('My Signals page (MY SIGNALS, 0.2.89)', () => {
  const fixtureSignal = {
    id: 'sig-1', symbol: 'BTCUSDT', interval: '1m', direction: 'LONG', status: 'ACTIVE',
    created_at_ms: 1735000000000, entry_price: 100000, sl_price: 99500, tp1_price: 101000, tp2_price: 101500,
    atr: 500, risk_reward_tp1: 2, risk_reward_tp2: 3, tp1_hit: false, one_model: false, strong: false,
    admitted_count: 3, votes_for: 2, votes_against: 1,
    votes: {
      logistic: {direction: 'UP', probability_up: 0.72, bar_open_time_ms: 1735000000000, horizon_bars: 5, accuracy_pct: 70, scored: 200},
      forest: {direction: 'UP', probability_up: 0.61, bar_open_time_ms: 1735000000000, horizon_bars: 5, accuracy_pct: 64, scored: 180},
      knn: {direction: 'DOWN', probability_up: 0.44, bar_open_time_ms: 1735000000000, horizon_bars: 5, accuracy_pct: 62, scored: 150},
    },
    current_price: 100250, result_gross_pct: 0.25, result_net_pct: -0.05,
    events: [{at_ms: 1735000000000, status: 'NEW'}, {at_ms: 1735000060000, status: 'ACTIVE'}],
  };

  it('renders voting gate, tabs, a signal row and expandable detail', async () => {
    localStorage.setItem('crypto-ai-scalper.workspace.v1', JSON.stringify({
      symbol: 'BTCUSDT', interval: '1m', sidebarOpen: true, page: 'Панель керування',
    }));
    mockedApi.mySignals.mockResolvedValue({
      signals: [fixtureSignal], history: [], active_count: 1, history_total: 0,
      updated_at_ms: 1735000060000, gate_ready: true, min_accuracy_pct: 60, gate_min_scored: 100,
      assumptions: {sl_atr_mult: 1, tp1_atr_mult: 2, tp2_atr_mult: 3, expiry_bars: 15, fee_roundtrip_pct: 0.2, slippage_per_side_pct: 0.05},
    } as never);
    mockedApi.signalVoting.mockResolvedValue({
      symbol: 'BTCUSDT', interval: '1m', gate_ready: true, admitted_count: 1, min_accuracy_pct: 60, gate_min_scored: 100,
      rows: [
        {strategy: 'logistic', accuracy_pct: 70, scored: 200, correct: 140, admitted: true, reason: 'ok',
         vote: {direction: 'UP', probability_up: 0.72, bar_open_time_ms: 1735000000000, horizon_bars: 5, fresh: true, counts: true}},
        {strategy: 'forest', accuracy_pct: 41, scored: 80, correct: 33, admitted: false, reason: 'insufficient_data', vote: null},
        {strategy: 'knn', accuracy_pct: 50, scored: 300, correct: 150, admitted: false, reason: 'below_threshold', vote: null},
      ],
    } as never);
    await renderApp();
    // Дзвіночок сповіщень із лічильником — у шапці.
    expect([...container.querySelectorAll('button')].some(b => b.textContent?.includes('Сповіщення'))).toBe(true);
    const navButton = [...container.querySelectorAll('button')].find(b => b.textContent?.includes('Мої сигнали'));
    expect(navButton).toBeTruthy();
    await act(async () => { navButton!.click(); });
    expect(container.textContent).toContain('Право голосу AI-моделей');
    expect(container.textContent).toContain('Мінімальна точність AI-моделі для права голосу');
    expect(container.textContent).toContain('недостатньо перевірених прогнозів (<100)');
    expect(container.textContent).toContain('Активні (1)');
    expect(container.textContent).toContain('LONG ↑');
    expect(container.textContent).toContain('STOP LOSS');
    expect(container.textContent).toContain('TAKE PROFIT 2');
    expect(container.textContent).toContain('2/3');
    // Повзунок порогу на місці зі значенням 60.
    const slider = container.querySelector<HTMLInputElement>('input[type="range"][aria-label="Мінімальна точність AI-моделі для права голосу"]');
    expect(slider).toBeTruthy();
    expect(slider!.value).toBe('60');
    // Розгортання деталей сигналу (голоси моделей).
    const row = [...container.querySelectorAll('tr')].find(tr => tr.textContent?.includes('LONG ↑'));
    expect(row).toBeTruthy();
    await act(async () => { row!.dispatchEvent(new MouseEvent('click', {bubbles: true})); });
    expect(container.textContent).toContain('ІМОВІРНІСТЬ УГОРУ');
    expect(container.textContent).toContain('72%');
    expect(container.textContent).toContain('Події:');
  });
});
