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
      walletTopup: vi.fn(),
      walletReset: vi.fn(),
      setFeeSettings: vi.fn(),
      walletInitialize: vi.fn(),
      walletBuy: vi.fn(),
      walletSell: vi.fn(),
      prices: vi.fn(),
      riskStatus: vi.fn(),
      riskSettings: vi.fn(),
      riskEmergency: vi.fn(),
      protectiveStatus: vi.fn(),
      protectivePlace: vi.fn(),
      protectiveCancel: vi.fn(),
      protectiveEvaluate: vi.fn(),
      walletLimitOrders: vi.fn(),
      walletLimitOrderCreate: vi.fn(),
      walletLimitOrderCancel: vi.fn(),
      walletLimitOrdersEvaluate: vi.fn(),
      price: vi.fn(),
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
  net_result_closed_usdt: '0', buy_fees_open_usdt: '0.0999',
  fee_payment_mode: 'USDT', bnb_fees_paid: '0',
  fee_assumptions: {
    maker_rate: '0.001', taker_rate: '0.001', bnb_discount: '0',
    source: 'test', as_of: '2026-12-23', note: 'test fixture',
  },
};

const riskFixture = {
  initialized: true, equity_usdt: '9999.9001', equity_basis: 'COST',
  config: {
    risk_per_trade_pct: '0.005', daily_loss_limit_pct: '0.02',
    max_drawdown_pct: '0.10', max_positions: 3, max_leverage: '1', min_quote_volume_24h: '250000',
    correlation_threshold: '0.80', max_correlated_positions: 1,
  },
  day_date: '2026-12-23', day_start_adjusted_equity_usdt: '10000',
  adjusted_high_water_mark_usdt: '10000', external_net_total_usdt: '0',
  daily_loss_fraction: '0.00000999', drawdown_fraction: '0.00000999',
  open_positions_count: 1, entries_stopped: false, observation_mode: false,
  new_entry_allowed_preview: true, per_trade_risk_basis: 'STOP_LOSS_NOT_SET_YET',
  mode: 'PAPER_ONLY',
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
  mockedApi.protectiveStatus.mockResolvedValue({
    initialized: true, mode: 'PAPER_ONLY',
    orders: [{
      symbol: 'BNBUSDT', stop_loss_price: '440', take_profit_price: '460',
      reference_price: '452.90', created_at: '2026-12-23T00:00:00+00:00',
      quantity: '0.22057871', average_cost_usdt: '452.90', fresh_bid: '453.10', state: 'MONITORING',
    }],
  } as never);
  mockedApi.protectiveEvaluate.mockResolvedValue({ executed: [], failed: [], cleaned: [], mode: 'PAPER_ONLY' } as never);
  mockedApi.walletLimitOrders.mockResolvedValue({ orders: [], mode: 'PAPER_ONLY' } as never);
  mockedApi.walletLimitOrdersEvaluate.mockResolvedValue({ executed: [], failed: [], rejected: [], mode: 'PAPER_ONLY' } as never);
  mockedApi.protectiveCancel.mockResolvedValue({ symbol: 'BNBUSDT', removed: true, mode: 'PAPER_ONLY' } as never);
  mockedApi.riskStatus.mockResolvedValue(riskFixture as never);
  mockedApi.riskEmergency.mockImplementation(async (action: string) =>
    (action === 'STOP_ENTRIES' ? { ...riskFixture, entries_stopped: true } : riskFixture) as never);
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

describe('WalletPanel risk section (Stage 06 step 1)', () => {
  it('shows risk limits and stop-entries button calls the emergency API', async () => {
    await act(async () => { root.render(<WalletPanel />); });
    expect(container.textContent).toContain('Керування ризиками');
    expect(container.textContent).toContain('Входи дозволено');

    const stopButton = [...container.querySelectorAll<HTMLButtonElement>('button')]
      .find(button => button.textContent === 'Зупинити входи');
    expect(stopButton).toBeTruthy();
    await act(async () => { stopButton!.click(); });

    expect(mockedApi.riskEmergency).toHaveBeenCalledWith('STOP_ENTRIES');
    expect(container.textContent).toContain('Нові входи зупинено');
    expect(container.textContent).toContain('Входи зупинено');
  });

  it('shows exactly one blocked pill with reasons when the preview denies entries (RA-18)', async () => {
    mockedApi.riskStatus.mockResolvedValue({
      ...riskFixture, entries_stopped: false, new_entry_allowed_preview: false,
      entry_preview_reasons: ['Денний ліміт збитку вичерпано.'],
      entry_preview_note: 'Попередній перегляд частковий: без ліквідності та кореляції.',
    } as never);
    await act(async () => { root.render(<WalletPanel />); });
    expect(container.textContent).not.toContain('Входи дозволено');
    expect(container.textContent).toContain('Зараз ліміти блокують нові купівлі');
    expect(container.textContent).toContain('Денний ліміт збитку вичерпано.');
    expect(container.textContent).toContain('Попередній перегляд частковий');
    expect(container.querySelectorAll('.wallet-risk-pill').length).toBe(1);
    expect(container.querySelector('.wallet-risk-pill.blocked')).toBeTruthy();
  });

  it('shows the minimum 24h volume field and sends it with saved limits (RISK-004)', async () => {
    mockedApi.riskSettings.mockResolvedValue(riskFixture as never);
    await act(async () => { root.render(<WalletPanel />); });
    const volumeInput = container.querySelector<HTMLInputElement>('input[aria-label="Мінімальний 24-годинний обсяг у котирувальній валюті для нового входу"]');
    expect(volumeInput?.value).toBe('250000');

    const saveButton = [...container.querySelectorAll<HTMLButtonElement>('button')]
      .find(button => button.textContent === 'Зберегти ліміти');
    expect(saveButton).toBeTruthy();
    await act(async () => { saveButton!.click(); });

    expect(mockedApi.riskSettings).toHaveBeenCalledWith('0.005', '0.02', '0.10', 3, '250000', '0.80', 1);
    expect(container.textContent).toContain('Ліміти ризиків збережено.');
  });

  it('shows correlation gate fields and sends them with saved limits (RISK-004, 0.1.103)', async () => {
    mockedApi.riskSettings.mockResolvedValue(riskFixture as never);
    await act(async () => { root.render(<WalletPanel />); });
    const thresholdInput = container.querySelector<HTMLInputElement>('input[aria-label="Поріг кореляції з відкритими позиціями для нового входу"]');
    const maxCorrInput = container.querySelector<HTMLInputElement>('input[aria-label="Максимум уже відкритих позицій, сильно корельованих із кандидатом"]');
    expect(thresholdInput?.value).toBe('0.80');
    expect(maxCorrInput?.value).toBe('1');

    const saveButton = [...container.querySelectorAll<HTMLButtonElement>('button')]
      .find(button => button.textContent === 'Зберегти ліміти');
    await act(async () => { saveButton!.click(); });
    expect(mockedApi.riskSettings).toHaveBeenCalledWith('0.005', '0.02', '0.10', 3, '250000', '0.80', 1);
  });
});

describe('WalletPanel trade errors (0.1.23)', () => {
  it('shows a blocked-trade reason inside the trade form, not as wallet-unavailable', async () => {
    mockedApi.walletBuy.mockRejectedValue(new Error(
      'Модуль ризиків блокує новий вхід: Ризик угоди становить 100 USDT і перевищує ліміт 0.50% від капіталу (50.000 USDT).',
    ));
    await act(async () => { root.render(<WalletPanel />); });
    const buyButton = [...container.querySelectorAll<HTMLButtonElement>('button')]
      .find(button => button.textContent === 'Купити віртуально');
    expect(buyButton).toBeTruthy();
    await act(async () => { buyButton!.click(); });

    expect(container.querySelector('.wallet-trade-error')?.textContent)
      .toContain('Ризик угоди становить 100 USDT');
    expect(container.textContent).not.toContain('Гаманець недоступний');
  });

  it('accepts a Ukrainian decimal comma in the amount field', async () => {
    mockedApi.walletBuy.mockResolvedValue({
      side: 'BUY', symbol: 'BTCUSDT', price: '100000', quantity: '0.00010499',
      gross_notional_usdt: '10.499', fee_usdt: '0.001', fee_rate: '0.001',
      cash_change_usdt: '-10.5', cost_basis_released_usdt: null,
      realized_gross_pnl_usdt: null, idempotency_key: 'k', replayed: false, mode: 'PAPER_ONLY',
    } as never);
    await act(async () => { root.render(<WalletPanel />); });

    const input = container.querySelector<HTMLInputElement>('input[aria-label="Сума купівлі в USDT"]');
    expect(input).not.toBeNull();
    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value')!.set!;
    await act(async () => {
      setter.call(input, '10,5');
      input!.dispatchEvent(new Event('input', { bubbles: true }));
    });

    const buyButton = [...container.querySelectorAll<HTMLButtonElement>('button')]
      .find(button => button.textContent === 'Купити віртуально');
    await act(async () => { buyButton!.click(); });

    expect(mockedApi.walletBuy).toHaveBeenCalledTimes(1);
    expect(mockedApi.walletBuy.mock.calls[0][1]).toBe('10.5'); // кома нормалізована в крапку
  });

  it('rejects an incomplete coin symbol locally and clears the other coin SL/TP presets (0.1.98)', async () => {
    await act(async () => { root.render(<WalletPanel />); });
    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value')!.set!;
    const typeInto = async (selector: string, value: string) => {
      const input = container.querySelector<HTMLInputElement>(selector);
      expect(input).not.toBeNull();
      await act(async () => {
        setter.call(input, value);
        input!.dispatchEvent(new Event('input', { bubbles: true }));
      });
      return input!;
    };

    const stopInput = await typeInto('input[aria-label="Стоп-лос для цієї купівлі"]', '0.26');
    expect(stopInput.value).toBe('0.26');
    await typeInto('input[aria-label="Монета для угоди"]', 'ZIP');
    expect(stopInput.value).toBe(''); // пресет попередньої монети не їде в чужу купівлю

    const buyButton = [...container.querySelectorAll<HTMLButtonElement>('button')]
      .find(button => button.textContent === 'Купити віртуально');
    await act(async () => { buyButton!.click(); });

    expect(mockedApi.walletBuy).not.toHaveBeenCalled();
    expect(container.querySelector('.wallet-trade-error')?.textContent)
      .toContain('повна USDT-пара');
  });

  it('completes a known base symbol with USDT before buying (0.1.98)', async () => {
    mockedApi.walletBuy.mockResolvedValue({
      side: 'BUY', symbol: 'BTCUSDT', price: '100000', quantity: '0.00010499',
      gross_notional_usdt: '10.499', fee_usdt: '0.001', fee_rate: '0.001',
      cash_change_usdt: '-10.5', cost_basis_released_usdt: null,
      realized_gross_pnl_usdt: null, idempotency_key: 'k', replayed: false, mode: 'PAPER_ONLY',
    } as never);
    await act(async () => { root.render(<WalletPanel />); });
    const coinInput = container.querySelector<HTMLInputElement>('input[aria-label="Монета для угоди"]');
    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value')!.set!;
    await act(async () => {
      setter.call(coinInput, 'BTC');
      coinInput!.dispatchEvent(new Event('input', { bubbles: true }));
    });

    const buyButton = [...container.querySelectorAll<HTMLButtonElement>('button')]
      .find(button => button.textContent === 'Купити віртуально');
    await act(async () => { buyButton!.click(); });

    expect(mockedApi.walletBuy).toHaveBeenCalledTimes(1);
    expect(mockedApi.walletBuy.mock.calls[0][0]).toBe('BTCUSDT');
  });

  it('shows a hint instead of silently ignoring the steppers without a price (0.1.99)', async () => {
    await act(async () => { root.render(<WalletPanel />); });
    const stepUp = [...container.querySelectorAll<HTMLButtonElement>('button')]
      .find(button => button.getAttribute('aria-label') === 'Збільшити стоп-лос на 0,5%');
    expect(stepUp).toBeTruthy();
    await act(async () => { stepUp!.click(); });
    expect(container.querySelector('.wallet-trade-error')?.textContent)
      .toContain('Немає ціни цієї монети');
  });

  it('completes a base symbol on blur so the price and steppers can load (0.1.99)', async () => {
    await act(async () => { root.render(<WalletPanel />); });
    const coinInput = container.querySelector<HTMLInputElement>('input[aria-label="Монета для угоди"]');
    expect(coinInput).not.toBeNull();
    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value')!.set!;
    await act(async () => {
      setter.call(coinInput, 'BTC');
      coinInput!.dispatchEvent(new Event('input', { bubbles: true }));
    });
    await act(async () => {
      coinInput!.focus();
      coinInput!.blur();
    });
    expect(coinInput!.value).toBe('BTCUSDT');
  });
});

describe('WalletPanel protective SL/TP (Stage 06 step 2)', () => {
  it('shows SL/TP on the position row and cancels the order from there', async () => {
    await act(async () => { root.render(<WalletPanel />); });
    expect(container.textContent).toContain('Захисний стоп / тейк (SL/TP)');
    expect(container.textContent).toContain('стоп 440.00 USDT · тейк 460.00 USDT');

    const cancelButton = [...container.querySelectorAll<HTMLButtonElement>('button')]
      .find(button => button.textContent === 'Скасувати SL/TP');
    expect(cancelButton).toBeTruthy();
    await act(async () => { cancelButton!.click(); });

    expect(mockedApi.protectiveCancel).toHaveBeenCalledWith('BNBUSDT');
    expect(container.textContent).toContain('Захисний ордер для BNBUSDT скасовано.');
  });

  it('steps the protective stop-loss by 0.5% with the minus/plus buttons (0.1.99)', async () => {
    await act(async () => { root.render(<WalletPanel />); });
    const stopInput = container.querySelector<HTMLInputElement>('input[aria-label="Ціна стоп-лосу"]');
    expect(stopInput).not.toBeNull();
    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value')!.set!;
    await act(async () => {
      setter.call(stopInput, '100');
      stopInput!.dispatchEvent(new Event('input', { bubbles: true }));
    });
    const stepButton = (label: string) => [...container.querySelectorAll<HTMLButtonElement>('button')]
      .find(button => button.getAttribute('aria-label') === label);
    await act(async () => { stepButton('Збільшити стоп-лос захисного ордера на 0,5%')!.click(); });
    expect(stopInput!.value).toBe('100.5');
    await act(async () => { stepButton('Зменшити стоп-лос захисного ордера на 0,5%')!.click(); });
    expect(stopInput!.value).toBe('99.9975');
  });

  it('clears protective SL/TP levels when the position coin changes (0.1.100)', async () => {
    mockedApi.walletStatus.mockResolvedValue({
      ...statusWithBnbPosition,
      positions: [
        ...statusWithBnbPosition.positions,
        { symbol: 'ETHUSDT', quantity: '1', cost_usdt: '3000', average_cost_usdt: '3000' },
      ],
    } as never);
    await act(async () => { root.render(<WalletPanel />); });
    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value')!.set!;
    const stopInput = container.querySelector<HTMLInputElement>('input[aria-label="Ціна стоп-лосу"]');
    await act(async () => {
      setter.call(stopInput, '440');
      stopInput!.dispatchEvent(new Event('input', { bubbles: true }));
    });
    expect(stopInput!.value).toBe('440');

    const select = container.querySelector<HTMLSelectElement>('select[aria-label="Монета для захисного ордера"]');
    expect(select).not.toBeNull();
    const selectSetter = Object.getOwnPropertyDescriptor(window.HTMLSelectElement.prototype, 'value')!.set!;
    await act(async () => {
      selectSetter.call(select, 'ETHUSDT');
      select!.dispatchEvent(new Event('change', { bubbles: true }));
    });
    expect(stopInput!.value).toBe(''); // рівні попередньої монети не лишаються під новим підписом
  });
});

describe('WalletPanel quick stop/take presets (0.1.48)', () => {
  it('fills stop from Bid percent, take from Ask percent, steppers move by 0.5%', async () => {
    mockedApi.price.mockResolvedValue({
      symbol: 'PEPEUSDT', status: 'TIME_UNVERIFIED', price: '0.00000389',
      bid: '0.00000388', ask: '0.00000389',
    } as never);
    await act(async () => { root.render(<WalletPanel activeSymbol="PEPEUSDT" />); });
    expect(container.textContent).toContain('0.00000389 USDT');

    const stopPreset = [...container.querySelectorAll<HTMLButtonElement>('button')]
      .find(button => button.textContent === '-2%')!;
    await act(async () => { stopPreset.click(); });
    const stopInput = container.querySelector<HTMLInputElement>('input[aria-label="Стоп-лос для цієї купівлі"]')!;
    expect(Number(stopInput.value)).toBeCloseTo(0.0000038024, 12);

    const takePreset = [...container.querySelectorAll<HTMLButtonElement>('button')]
      .find(button => button.textContent === '+5%')!;
    await act(async () => { takePreset.click(); });
    const takeInput = container.querySelector<HTMLInputElement>('input[aria-label="Тейк-профіт для цієї купівлі"]')!;
    expect(Number(takeInput.value)).toBeCloseTo(0.0000040845, 12);

    const plus = container.querySelector<HTMLButtonElement>('button[aria-label="Збільшити стоп-лос на 0,5%"]')!;
    await act(async () => { plus.click(); });
    expect(Number(stopInput.value)).toBeCloseTo(0.0000038024 * 1.005, 10);
  });
});

describe('WalletPanel open positions on top + tiny prices (0.1.49)', () => {
  it('renders positions before balance cards, formats PEPE prices adaptively, symbol opens the coin chart', async () => {
    const onOpenCoin = vi.fn();
    mockedApi.walletStatus.mockResolvedValue({
      ...statusWithBnbPosition,
      positions: [{ symbol: 'PEPEUSDT', quantity: '25681259.61442156', cost_usdt: '99.9001', average_cost_usdt: '0.00000389' }],
    } as never);
    mockedApi.protectiveStatus.mockResolvedValue({ initialized: true, mode: 'PAPER_ONLY', orders: [] } as never);
    mockedApi.prices.mockResolvedValue({
      quotes: [{
        symbol: 'PEPEUSDT', status: 'TIME_UNVERIFIED', price: '0.00000389',
        bid: '0.00000388', ask: '0.00000389', change_24h_pct: '1.0', quote_volume_24h: '1000',
      }],
      status: 'CONNECTED', symbols_total: 1, quotes_received: 1, quotes_cached: 0,
      quotes_stale: 0, last_cycle_success: true, event_time_verified: false,
    } as never);
    await act(async () => { root.render(<WalletPanel onOpenCoin={onOpenCoin} />); });

    const text = container.textContent ?? '';
    expect(text.indexOf('Відкриті позиції')).toBeGreaterThanOrEqual(0);
    expect(text.indexOf('Відкриті позиції')).toBeLessThan(text.indexOf('Доступно'));
    expect(text).toContain('середня ціна купівлі 0.00000389 USDT');
    expect(text).toContain('зараз ≈ 0.00000389 USDT');
    expect(container.querySelector('.position-current-price')?.textContent).toBe('0.00000389 USDT');
    expect(text).not.toContain('середня ціна купівлі 0.00 USDT');

    const symbolButton = [...container.querySelectorAll<HTMLButtonElement>('button.coin-link')]
      .find(button => button.textContent === 'PEPEUSDT')!;
    expect(symbolButton).toBeTruthy();
    await act(async () => { symbolButton.click(); });
    expect(onOpenCoin).toHaveBeenCalledWith('PEPEUSDT');
  });
});


describe('WalletPanel limit orders (0.5.0)', () => {
  const placedLimitOrder = {
    id: 'lim1', symbol: 'BTCUSDT', side: 'BUY', limit_price: '99000',
    amount_usdt: '100', quantity: null, status: 'PLACED',
    created_at: '2026-12-24T10:00:00+00:00', updated_at: '2026-12-24T10:00:00+00:00',
    fill_price: null, fill_quantity: null, fill_key: null, reason: '', mode: 'PAPER_ONLY',
  };
  const typeInto = async (selector: string, value: string) => {
    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value')!.set!;
    const input = container.querySelector<HTMLInputElement>(selector);
    expect(input).not.toBeNull();
    await act(async () => {
      setter.call(input, value);
      input!.dispatchEvent(new Event('input', { bubbles: true }));
    });
  };

  it('places a limit buy, renders the standing order and cancels it', async () => {
    mockedApi.walletLimitOrderCreate.mockResolvedValue(placedLimitOrder as never);
    mockedApi.walletLimitOrders.mockResolvedValue({ orders: [placedLimitOrder], mode: 'PAPER_ONLY' } as never);
    mockedApi.walletLimitOrderCancel.mockResolvedValue({ ...placedLimitOrder, status: 'CANCELLED', reason: 'Скасовано користувачем.' } as never);
    await act(async () => { root.render(<WalletPanel />); });

    const kindButton = [...container.querySelectorAll<HTMLButtonElement>('button')]
      .find(button => button.textContent === 'Лімітний')!;
    await act(async () => { kindButton.click(); });
    await typeInto('input[aria-label="Лімітна ціна ордера"]', '99000');

    const submit = [...container.querySelectorAll<HTMLButtonElement>('button')]
      .find(button => button.textContent === 'Поставити лімітний')!;
    await act(async () => { submit.click(); });

    expect(mockedApi.walletLimitOrderCreate).toHaveBeenCalledWith({
      symbol: 'BTCUSDT', side: 'BUY', limit_price: '99000', amount_usdt: '100',
    });
    expect(mockedApi.walletBuy).not.toHaveBeenCalled();
    expect(container.textContent).toContain('Лімітний ордер стоїть');
    expect(container.textContent).toContain('Лімітні ордери (віртуально)');
    expect(container.textContent).toContain('PLACED');

    const cancelButton = [...container.querySelectorAll<HTMLButtonElement>('button')]
      .find(button => button.textContent === 'Скасувати')!;
    await act(async () => { cancelButton.click(); });
    expect(mockedApi.walletLimitOrderCancel).toHaveBeenCalledWith('lim1');
    expect(container.textContent).toContain('Лімітний ордер скасовано.');
  });
});

describe('WalletPanel fee payment mode (FEE-001, 0.7.0)', () => {
  it('switches the fee payment mode to BNB through the settings API', async () => {
    mockedApi.setFeeSettings.mockResolvedValue({ mode: 'BNB', supported: ['USDT', 'BNB'], bnb_discount: '0.25' } as never);
    await act(async () => { root.render(<WalletPanel />); });
    expect(container.textContent).toContain('актив оплати');

    const bnbButton = [...container.querySelectorAll<HTMLButtonElement>('button')]
      .find(button => button.textContent === 'BNB' && button.getAttribute('aria-pressed') !== null);
    expect(bnbButton).toBeTruthy();
    await act(async () => { bnbButton!.click(); });

    expect(mockedApi.setFeeSettings).toHaveBeenCalledWith('BNB');
  });
});

describe('WalletPanel top-up (WALLET-001, 0.2.56)', () => {
  it('tops up the virtual balance with the entered amount and an idempotency key', async () => {
    mockedApi.walletTopup.mockResolvedValue({
      ...statusWithBnbPosition, cash_usdt: '10900', available_usdt: '10900',
      topups_total_usdt: '1000',
    } as never);
    await act(async () => { root.render(<WalletPanel />); });

    const topupButton = [...container.querySelectorAll<HTMLButtonElement>('button')]
      .find(button => button.textContent === 'Поповнити рахунок');
    expect(topupButton).toBeTruthy();
    await act(async () => { topupButton!.click(); });

    expect(mockedApi.walletTopup).toHaveBeenCalledTimes(1);
    const [amount, key] = mockedApi.walletTopup.mock.calls[0] as unknown as [string, string];
    expect(amount).toBe('1000');
    expect(typeof key).toBe('string');
    expect(key.length).toBeGreaterThan(0);
    expect(container.textContent).toContain('Поповнено на 1,000.00 USDT');
  });
});

describe('WalletPanel wallet reset (WALLET-001, 0.2.57)', () => {
  it('reset button stays disabled until the confirmation checkbox is ticked', async () => {
    mockedApi.walletReset.mockResolvedValue({
      ...statusWithBnbPosition, initialized: false, positions: [], cash_usdt: '0',
    } as never);
    await act(async () => { root.render(<WalletPanel />); });

    const resetButton = [...container.querySelectorAll<HTMLButtonElement>('button')]
      .find(button => button.textContent === 'Скинути віртуальний рахунок');
    expect(resetButton).toBeTruthy();
    expect(resetButton!.disabled).toBe(true);

    const checkbox = container.querySelector<HTMLInputElement>('.wallet-reset input[type="checkbox"]');
    expect(checkbox).toBeTruthy();
    await act(async () => { checkbox!.click(); });
    expect(resetButton!.disabled).toBe(false);

    await act(async () => { resetButton!.click(); });
    expect(mockedApi.walletReset).toHaveBeenCalledTimes(1);
    const [confirm, key] = mockedApi.walletReset.mock.calls[0] as unknown as [boolean, string];
    expect(confirm).toBe(true);
    expect(typeof key).toBe('string');
    expect(key.length).toBeGreaterThan(0);
    expect(container.textContent).toContain('Рахунок скинуто');
  });
});
