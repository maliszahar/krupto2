// @vitest-environment jsdom
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { TradeHistoryPanel } from './TradeHistoryPanel';
import { api, type TradeRecord } from '../lib/api';

vi.mock('../lib/api', async importOriginal => {
  const actual = await importOriginal<typeof import('../lib/api')>();
  return {
    ...actual,
    api: {
      walletTrades: vi.fn(),
    },
  };
});

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
const mockedApi = vi.mocked(api);

function trade(overrides: Partial<TradeRecord>): TradeRecord {
  return {
    side: 'SELL', symbol: 'BTCUSDT', price: '110000', quantity: '0.00499',
    gross_notional_usdt: '548.9', fee_usdt: '0.5489', cash_change_usdt: '548.3511',
    cost_basis_released_usdt: '499', realized_gross_pnl_usdt: '49.9',
    realized_net_pnl_usdt: '48.8521', realized_pnl_pct: '9.7802', allocated_buy_fee_usdt: '0.499',
    created_at: '2026-12-23T10:00:00+00:00', idempotency_key: 'k1',
    ...overrides,
  };
}

const fixtureTrades: TradeRecord[] = [
  // Найновіший продаж — у мінус (для перевірки фільтрів і сортування за монетами).
  trade({
    side: 'SELL', symbol: 'ETHUSDT', price: '3000', quantity: '0.1',
    gross_notional_usdt: '300', fee_usdt: '0.3', cash_change_usdt: '299.7',
    cost_basis_released_usdt: '320', realized_gross_pnl_usdt: '-20',
    realized_net_pnl_usdt: '-20.3', realized_pnl_pct: '-6.34375',
    created_at: '2026-12-23T11:00:00+00:00', idempotency_key: 'k3',
  }),
  trade({ idempotency_key: 'k2' }), // продаж BTC у плюс
  trade({
    side: 'BUY', symbol: 'BTCUSDT', price: '100000', quantity: '0.00999',
    gross_notional_usdt: '999', fee_usdt: '0.999', cash_change_usdt: '-999.999',
    cost_basis_released_usdt: null, realized_gross_pnl_usdt: null,
    realized_net_pnl_usdt: null, realized_pnl_pct: null,
    created_at: '2026-12-23T09:00:00+00:00', idempotency_key: 'k0',
  }),
];

let container: HTMLDivElement;
let root: Root;

beforeEach(() => {
  container = document.createElement('div');
  document.body.append(container);
  root = createRoot(container);
  mockedApi.walletTrades.mockResolvedValue({ trades: fixtureTrades, count: 3, mode: 'PAPER_ONLY' } as never);
});

afterEach(async () => {
  await act(async () => { root.unmount(); });
  container.remove();
});

function buttonWith(text: string): HTMLButtonElement | undefined {
  return [...container.querySelectorAll<HTMLButtonElement>('button')]
    .find(item => item.textContent?.includes(text));
}

describe('TradeHistoryPanel (0.1.28)', () => {
  it('shows +/- results with percent from entry and a summary', async () => {
    await act(async () => { root.render(<TradeHistoryPanel />); });
    expect(container.textContent).toContain('Історія операцій');
    expect(container.textContent).toContain('+48.85 USDT');
    expect(container.textContent).toContain('+9.78%');
    expect(container.textContent).toContain('-20.30 USDT');
    expect(container.textContent).toContain('-6.34%');
    // Зведення: 2 продажі, 1 прибутковий (50%), чистий результат 29.05 USDT.
    expect(container.textContent).toContain('Прибуткових');
    expect(container.textContent).toContain('50.0%');
    expect(container.textContent).toContain('+28.55 USDT');
    // Підсумкова таблиця за монетами впорядковує BTC вище ETH.
    const symbolRows = [...container.querySelectorAll('.th-by-symbol tbody tr')];
    expect(symbolRows.length).toBe(2);
    expect(symbolRows[0].textContent).toContain('BTCUSDT');
    expect(symbolRows[1].textContent).toContain('ETHUSDT');
  });

  it('filters to profits only and losses only', async () => {
    await act(async () => { root.render(<TradeHistoryPanel />); });
    // Твердження — лише про головну таблицю угод (зведення за монетами
    // лишається повним при будь-якому фільтрі).
    const mainTableText = () => container.querySelector('.trade-history-panel table')?.textContent ?? '';

    await act(async () => { buttonWith('Тільки плюси')!.click(); });
    expect(mainTableText()).toContain('+48.85 USDT');
    expect(mainTableText()).not.toContain('-20.30 USDT');
    expect(mainTableText()).not.toContain('Купівля');

    await act(async () => { buttonWith('Тільки мінуси')!.click(); });
    expect(mainTableText()).toContain('-20.30 USDT');
    expect(mainTableText()).not.toContain('+48.85 USDT');

    await act(async () => { buttonWith('Усі угоди')!.click(); });
    expect(mainTableText()).toContain('+48.85 USDT');
    expect(mainTableText()).toContain('-20.30 USDT');
    expect(mainTableText()).toContain('Купівля');
  });

  it('shows an honest empty state when there are no trades', async () => {
    mockedApi.walletTrades.mockResolvedValue({ trades: [], count: 0, mode: 'PAPER_ONLY' } as never);
    await act(async () => { root.render(<TradeHistoryPanel />); });
    expect(container.textContent).toContain('Ще немає жодної угоди');
  });
});

describe('TradeHistoryPanel tiny prices (0.1.50)', () => {
  it('shows PEPE price adaptively instead of 0.00000', async () => {
    mockedApi.walletTrades.mockResolvedValue({
      trades: [trade({
        side: 'BUY', symbol: 'PEPEUSDT', price: '0.00000389', quantity: '25681259.61442156',
        gross_notional_usdt: '99.9001', fee_usdt: '0.0999', cash_change_usdt: '-100',
        cost_basis_released_usdt: null, realized_gross_pnl_usdt: null,
        realized_net_pnl_usdt: null, realized_pnl_pct: null, allocated_buy_fee_usdt: null,
        idempotency_key: 'pepe-buy',
      })],
      count: 1, mode: 'PAPER_ONLY',
    } as never);
    await act(async () => { root.render(<TradeHistoryPanel />); });
    expect(container.textContent).toContain('0.00000389 USDT');
    expect(container.textContent).not.toContain('0.00000 USDT');
  });
});

describe('TradeHistoryPanel fee asset (FEE-001, 0.7.0)', () => {
  it('shows the BNB amount for a BNB-paid fee instead of the USDT equivalent', async () => {
    mockedApi.walletTrades.mockResolvedValue({
      trades: [trade({
        idempotency_key: 'bnb-fee', fee_asset: 'BNB', fee_bnb: '0.00125', fee_usdt: '0.75',
      })],
      count: 1, mode: 'PAPER_ONLY',
    } as never);
    await act(async () => { root.render(<TradeHistoryPanel />); });
    expect(container.textContent).toContain('0.00125000 BNB');
  });
});

describe('TradeHistoryPanel pagination (DIAG-001r, 0.2.88)', () => {
  it('shows 20 rows first and reveals the rest on demand', async () => {
    const many = Array.from({length: 25}, (_unused, index) => trade({idempotency_key: `page-${index}`}));
    mockedApi.walletTrades.mockResolvedValue({trades: many, count: 25, mode: 'PAPER_ONLY'} as never);
    await act(async () => { root.render(<TradeHistoryPanel />); });
    expect(container.textContent).toContain('Показано 20 з 25');
    const more = buttonWith('Показати ще');
    expect(more).toBeTruthy();
    await act(async () => { more!.click(); });
    expect(container.textContent).toContain('Показано 25 з 25');
  });
});
