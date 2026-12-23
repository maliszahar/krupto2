// @vitest-environment jsdom
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { WalletPanel } from './WalletPanel';
import { api } from '../lib/api';

vi.mock('../lib/api', async importOriginal => {
  const actual = await importOriginal<typeof import('../lib/api')>();
  return {
    ...actual,
    api: {
      walletStatus: vi.fn(),
      walletInitialize: vi.fn(),
      walletBuy: vi.fn(),
      walletSell: vi.fn(),
      prices: vi.fn(),
    },
  };
});

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
const mockedApi = vi.mocked(api);

const statusWithBnbPosition = {
  initialized: true, quote_asset: 'USDT', cash_usdt: '9900', reserved_usdt: '0',
  available_usdt: '9900', mode: 'PAPER_ONLY',
  positions: [{ symbol: 'BNBUSDT', quantity: '0.22057871', cost_usdt: '99.9001', average_cost_usdt: '452.90' }],
  trading_fees_paid_usdt: '0.0999', realized_gross_pnl_usdt: '0', net_trading_result_usdt: '-0.0999',
  fee_assumptions: {
    maker_rate: '0.001', taker_rate: '0.001', bnb_discount: '0',
    source: 'test', as_of: '2026-12-23', note: 'test fixture',
  },
};

let container: HTMLDivElement;
let root: Root;

beforeEach(() => {
  container = document.createElement('div');
  document.body.append(container);
  root = createRoot(container);
  mockedApi.walletStatus.mockResolvedValue(statusWithBnbPosition as never);
  mockedApi.prices.mockResolvedValue({
    quotes: [], status: 'DISCONNECTED', symbols_total: 5, quotes_received: 0,
    quotes_cached: 0, quotes_stale: 0, last_cycle_success: false, event_time_verified: false,
  } as never);
  mockedApi.walletSell.mockResolvedValue({
    side: 'SELL', symbol: 'BNBUSDT', price: '453.10', quantity: '0.22057871',
    gross_notional_usdt: '99.9442', fee_usdt: '0.0999', fee_rate: '0.001',
    cash_change_usdt: '99.8443', cost_basis_released_usdt: '99.9001',
    realized_gross_pnl_usdt: '0.0441', idempotency_key: 'test-key', replayed: false, mode: 'PAPER_ONLY',
  } as never);
});

afterEach(async () => {
  await act(async () => { root.unmount(); });
  container.remove();
  vi.restoreAllMocks();
});

describe('WalletPanel sell-all', () => {
  it('sells the whole position with one click using the exact stored quantity', async () => {
    await act(async () => { root.render(<WalletPanel />); });
    const sellAllButtons = [...container.querySelectorAll<HTMLButtonElement>('button')]
      .filter(button => button.textContent?.includes('Продати все'));
    expect(sellAllButtons.length).toBeGreaterThanOrEqual(1);

    await act(async () => { sellAllButtons[0].click(); });

    expect(mockedApi.walletSell).toHaveBeenCalledTimes(1);
    const [symbol, quantity, key] = mockedApi.walletSell.mock.calls[0] as unknown as [string, string, string];
    expect(symbol).toBe('BNBUSDT');
    expect(quantity).toBe('0.22057871'); // exact balance quantity, no manual retyping
    expect(typeof key).toBe('string');
    expect(key.length).toBeGreaterThan(0);
    expect(container.textContent).toContain('Продано 0.22057871 BNBUSDT');
  });
});
