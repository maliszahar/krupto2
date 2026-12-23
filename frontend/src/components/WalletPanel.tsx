import { useCallback, useEffect, useRef, useState } from 'react';
import { AlertCircle, CheckCircle2, RefreshCw, ShieldCheck, Wallet } from 'lucide-react';
import { api, fmt, type Price, type WalletStatus } from '../lib/api';

const AMOUNT_PATTERN = /^\d+(\.\d+)?$/;
const PRESETS = ['100', '500', '1000'];
const TRADE_SYMBOLS = ['BTCUSDT', 'ETHUSDT', 'SOLUSDT', 'BNBUSDT', 'XRPUSDT'];

function errorText(cause: unknown, fallback: string): string {
  return cause instanceof Error && cause.message.trim() ? cause.message : fallback;
}

export function WalletPanel() {
  const [status, setStatus] = useState<WalletStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [amount, setAmount] = useState('1000');
  const [side, setSide] = useState<'BUY' | 'SELL'>('BUY');
  const [tradeSymbol, setTradeSymbol] = useState('BTCUSDT');
  const [tradeAmount, setTradeAmount] = useState('100');
  const [prices, setPrices] = useState<Record<string, Price>>({});
  const [tradeBusy, setTradeBusy] = useState(false);
  const [tradeResult, setTradeResult] = useState<string | null>(null);
  // Ключ ідемпотентності живе до успішної угоди: повторний клік після
  // втрати відповіді не створить другу угоду. Після успіху ключ міняється.
  const tradeKeyRef = useRef<string>(crypto.randomUUID());

  const load = useCallback(async () => {
    setLoading(true);
    try {
      setStatus(await api.walletStatus());
      setError(null);
    } catch (cause) {
      setError(errorText(cause, 'Не вдалося прочитати віртуальний гаманець. Запустіть програму через START.bat.'));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const loadPrices = useCallback(async () => {
    try {
      const snapshot = await api.prices();
      setPrices(Object.fromEntries(snapshot.quotes.map(quote => [quote.symbol, quote])));
    } catch { /* ціни для підказки необов'язкові; виконання перевіряє backend */ }
  }, []);

  useEffect(() => { void loadPrices(); }, [loadPrices]);

  const executeTrade = async () => {
    const value = tradeAmount.trim();
    if (!AMOUNT_PATTERN.test(value) || !(Number(value) > 0)) {
      setError(side === 'BUY'
        ? 'Сума купівлі має бути додатним числом у USDT, наприклад 100.'
        : 'Кількість для продажу має бути додатним числом, наприклад 0.05.');
      return;
    }
    if (side === 'SELL') {
      await executeSellAll(tradeSymbol, value);
      return;
    }
    setTradeBusy(true);
    setError(null);
    setTradeResult(null);
    try {
      const result = await api.walletBuy(tradeSymbol, value, tradeKeyRef.current);
      tradeKeyRef.current = crypto.randomUUID();
      setTradeResult(
        `${result.side === 'BUY' ? 'Куплено' : 'Продано'} ${fmt(result.quantity, 8)} ${result.symbol} ` +
        `за ${fmt(result.price, 2)} USDT · комісія ${fmt(result.fee_usdt, 4)} USDT` +
        (result.replayed ? ' (повторна відповідь, угоду не дубльовано)' : '') + '.',
      );
      setStatus(await api.walletStatus());
      void loadPrices();
    } catch (cause) {
      setError(errorText(cause, 'Не вдалося виконати віртуальну угоду.'));
    } finally {
      setTradeBusy(false);
    }
  };

  // Продаж усієї позиції одним натисканням: кількість береться з балансу,
  // переписувати вручну довгі цифри (наприклад 0.22057871) не треба.
  const executeSellAll = async (symbol: string, quantityRaw: string) => {
    setTradeBusy(true);
    setError(null);
    setTradeResult(null);
    try {
      const result = await api.walletSell(symbol, quantityRaw, tradeKeyRef.current);
      tradeKeyRef.current = crypto.randomUUID();
      setTradeResult(
        `Продано ${fmt(result.quantity, 8)} ${result.symbol} за ${fmt(result.price, 2)} USDT ` +
        `· комісія ${fmt(result.fee_usdt, 4)} USDT` +
        (result.replayed ? ' (повторна відповідь, угоду не дубльовано)' : '') + '.',
      );
      setStatus(await api.walletStatus());
      void loadPrices();
    } catch (cause) {
      setError(errorText(cause, 'Не вдалося продати позицію.'));
    } finally {
      setTradeBusy(false);
    }
  };

  const createAccount = async () => {
    const value = amount.trim();
    if (!AMOUNT_PATTERN.test(value) || !(Number(value) > 0)) {
      setError('Сума має бути додатним числом у USDT, наприклад 1000 або 500.50.');
      return;
    }
    setBusy(true);
    setError(null);
    try {
      setStatus(await api.walletInitialize(value));
    } catch (cause) {
      setError(errorText(cause, 'Не вдалося створити віртуальний рахунок.'));
    } finally {
      setBusy(false);
    }
  };

  const selectedPosition = status?.positions.find(position => position.symbol === tradeSymbol);

  return (
    <section className="panel wallet-panel" aria-label="Віртуальний гаманець">
      <div className="panel-head compact">
        <div>
          <h2><Wallet size={14} /> Віртуальний гаманець (Spot, paper)</h2>
          <p>Тільки віртуальні кошти. Справжній Binance-акаунт не підключається, реальні гроші не використовуються.</p>
        </div>
        <span className="info-pill"><ShieldCheck size={13} /> PAPER ONLY</span>
      </div>

      {error && (
        <div className="error-note">
          <AlertCircle size={17} />
          <div><b>Гаманець недоступний</b><span>{error}</span></div>
          <button type="button" onClick={() => void load()}>Спробувати знову</button>
        </div>
      )}

      {loading && !status && <p className="wallet-loading">Завантажуємо віртуальний гаманець…</p>}

      {status && !status.initialized && (
        <div className="wallet-create">
          <p>
            Рахунку ще немає. Виберіть початкову суму віртуальних USDT — це не гроші, а
            стартовий баланс симуляції. Створюється один раз; потім баланс зберігається у
            локальному фінансовому журналі програми.
          </p>
          <div className="wallet-presets" role="group" aria-label="Початкова сума">
            {PRESETS.map(value => (
              <button
                key={value}
                type="button"
                className={amount === value ? 'active' : ''}
                onClick={() => setAmount(value)}
              >
                {value} USDT
              </button>
            ))}
          </div>
          <label className="wallet-amount">
            <span>Або своя сума, USDT</span>
            <input
              type="text"
              inputMode="decimal"
              value={amount}
              onChange={event => setAmount(event.target.value)}
              aria-label="Початкова сума віртуального балансу в USDT"
            />
          </label>
          <button type="button" className="wallet-create-btn" onClick={() => void createAccount()} disabled={busy || loading}>
            {busy ? 'Створюємо…' : 'Створити віртуальний рахунок'}
          </button>
        </div>
      )}

      {status && status.initialized && (
        <>
          <div className="wallet-metrics">
            <div className="wallet-metric">
              <span>Доступно</span>
              <b>{status.available_usdt ? `${fmt(status.available_usdt, 2)} USDT` : '—'}</b>
              <small>віртуальні кошти на рахунку</small>
            </div>
            <div className="wallet-metric">
              <span>Зарезервовано</span>
              <b>{status.reserved_usdt ? `${fmt(status.reserved_usdt, 2)} USDT` : '—'}</b>
              <small>кошти під майбутні ордери (поки 0)</small>
            </div>
            <div className="wallet-metric">
              <span>Усі кошти (cash)</span>
              <b>{status.cash_usdt ? `${fmt(status.cash_usdt, 2)} USDT` : '—'}</b>
              <small>запис у локальному журналі</small>
            </div>
          </div>
          <div className="wallet-metrics">
            <div className="wallet-metric">
              <span>Комісії сплачено</span>
              <b>{`${fmt(status.trading_fees_paid_usdt, 4)} USDT`}</b>
              <small>віртуальні комісії симуляції</small>
            </div>
            <div className="wallet-metric">
              <span>Результат угод (до комісій)</span>
              <b>{`${fmt(status.realized_gross_pnl_usdt, 4)} USDT`}</b>
              <small>реалізований результат закритих угод</small>
            </div>
            <div className="wallet-metric">
              <span>Чистий результат угод</span>
              <b>{`${fmt(status.net_trading_result_usdt, 4)} USDT`}</b>
              <small>після комісій; початковий баланс сюди не входить</small>
            </div>
          </div>

          {status.positions.length > 0 && (
            <div className="wallet-positions">
              <h3>Відкриті позиції</h3>
              {status.positions.map(position => (
                <div key={position.symbol} className="wallet-position">
                  <b>{position.symbol}</b>
                  <span>{fmt(position.quantity, 8)} · середня ціна купівлі {position.average_cost_usdt ? `${fmt(position.average_cost_usdt, 2)} USDT` : '—'}</span>
                  <span>собівартість {fmt(position.cost_usdt, 4)} USDT</span>
                  <button
                    type="button"
                    className="wallet-position-sellall"
                    disabled={tradeBusy}
                    onClick={() => void executeSellAll(position.symbol, position.quantity)}
                  >
                    Продати все
                  </button>
                </div>
              ))}
            </div>
          )}

          <div className="wallet-trade">
            <h3>Купівля / продаж (віртуально, за ринковою ціною)</h3>
            <p className="wallet-note">
              Виконання — за свіжою публічною ціною Binance (купівля за Ask, продаж за Bid).
              Немає свіжої ціни — угода відхиляється, застарілі дані не використовуються. Комісія:
              умовний параметр симуляції §17 специфікації (taker {fmt(status.fee_assumptions.taker_rate, 4)}), це не перевірений тариф Binance.
            </p>
            <div className="wallet-trade-row">
              <div className="wallet-side-toggle" role="group" aria-label="Сторона угоди">
                <button type="button" className={side === 'BUY' ? 'active buy' : ''} onClick={() => setSide('BUY')}>Купити</button>
                <button type="button" className={side === 'SELL' ? 'active sell' : ''} onClick={() => setSide('SELL')}>Продати</button>
              </div>
              <label className="wallet-trade-field">
                <span>Монета</span>
                <select value={tradeSymbol} onChange={event => setTradeSymbol(event.target.value)} aria-label="Монета для угоди">
                  {TRADE_SYMBOLS.map(symbol => <option key={symbol} value={symbol}>{symbol}</option>)}
                </select>
              </label>
              <label className="wallet-trade-field">
                <span>{side === 'BUY' ? 'Сума, USDT (разом із комісією)' : 'Кількість монети'}</span>
                <input
                  type="text"
                  inputMode="decimal"
                  value={tradeAmount}
                  onChange={event => setTradeAmount(event.target.value)}
                  aria-label={side === 'BUY' ? 'Сума купівлі в USDT' : 'Кількість монети для продажу'}
                />
              </label>
            </div>
            <p className="wallet-price-hint">
              {prices[tradeSymbol]?.status === 'TIME_UNVERIFIED' && prices[tradeSymbol]?.price
                ? `Остання свіжа ціна ${tradeSymbol}: ${fmt(prices[tradeSymbol].price, 2)} USDT`
                : 'Свіжої ціни зараз немає — виконання стане недоступним, доки Binance не відповість.'}
            </p>
            <button type="button" className="wallet-create-btn" onClick={() => void executeTrade()} disabled={tradeBusy}>
              {tradeBusy ? 'Виконуємо…' : side === 'BUY' ? 'Купити віртуально' : 'Продати віртуально'}
            </button>
            {side === 'SELL' && selectedPosition && (
              <button
                type="button"
                className="wallet-sell-all-btn"
                disabled={tradeBusy}
                onClick={() => void executeSellAll(selectedPosition.symbol, selectedPosition.quantity)}
              >
                Продати все ({fmt(selectedPosition.quantity, 8)} {selectedPosition.symbol.replace('USDT', '')})
              </button>
            )}
            {side === 'SELL' && !selectedPosition && (
              <p className="wallet-price-hint">Цієї монети на рахунку немає — продавати нічого.</p>
            )}
            {tradeResult && (
              <p className="wallet-result"><CheckCircle2 size={14} /> {tradeResult}</p>
            )}
          </div>

          <p className="wallet-note">
            Баланс і позиції відновлюються з фінансового журналу при кожному запуску; перед
            кожною зміною програма зберігає резервну копію журналу.
          </p>
          <button type="button" className="refresh-button" onClick={() => { void load(); void loadPrices(); }} disabled={loading}>
            <RefreshCw size={15} className={loading ? 'spin' : ''} /> Оновити баланс
          </button>
        </>
      )}
    </section>
  );
}
