import { useCallback, useEffect, useState } from 'react';
import { AlertCircle, RefreshCw, ShieldCheck, Wallet } from 'lucide-react';
import { api, fmt, type WalletStatus } from '../lib/api';

const AMOUNT_PATTERN = /^\d+(\.\d+)?$/;
const PRESETS = ['100', '500', '1000'];

function errorText(cause: unknown, fallback: string): string {
  return cause instanceof Error && cause.message.trim() ? cause.message : fallback;
}

export function WalletPanel() {
  const [status, setStatus] = useState<WalletStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [amount, setAmount] = useState('1000');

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
          <p className="wallet-note">
            Баланс відновлюється з фінансового журналу при кожному запуску; перед створенням
            рахунку програма зберегла резервну копію журналу. Купівля і продаж віртуальної
            криптовалюти — наступний крок етапу 05, зараз доступні рахунок і баланс.
          </p>
          <button type="button" className="refresh-button" onClick={() => void load()} disabled={loading}>
            <RefreshCw size={15} className={loading ? 'spin' : ''} /> Оновити баланс
          </button>
        </>
      )}
    </section>
  );
}
