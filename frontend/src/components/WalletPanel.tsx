import { useCallback, useEffect, useRef, useState } from 'react';
import { AlertCircle, CheckCircle2, RefreshCw, ShieldCheck, Wallet } from 'lucide-react';
import { api, fmt, type EnvironmentsReport, type WalletOrdersReport, type PaperCycleStatus, type PaperTradeResult, type Price, type LimitOrder, type ProtectiveOrderInfo, type RecoveryStatus, type RiskCloseAllResult, type RiskStatus, type WalletSnapshotItem, type WalletStatus } from '../lib/api';
import { fmtPrice, freshnessLabel } from '../lib/presentation';

const AMOUNT_PATTERN = /^\d+(\.\d+)?$/;
// Повна USDT-пара як у backend/desktop (2–20 символів перед USDT), без USDTUSDT.
const TRADE_SYMBOL_PATTERN = /^[A-Z0-9]{2,20}USDT$/;
const isTradeSymbol = (symbol: string) => TRADE_SYMBOL_PATTERN.test(symbol) && symbol !== 'USDTUSDT';
// Українська десяткова кома в числових полях ("10,5") нормалізується в крапку до валідації.
const normalizeAmount = (text: string) => text.trim().replace(',', '.');
// Ціну для полів вводу форматуємо без експоненти й зайвих нулів (PEPE — крихітна).
const formatPriceInput = (value: number): string => {
  if (!Number.isFinite(value) || value <= 0) return '';
  const raw = value < 0.01 ? value.toFixed(10) : value.toFixed(6);
  return raw.replace(/\.?0+$/, '');
};
const pctPrice = (base: string | undefined, pct: number): string | null => {
  const n = Number(base);
  if (!Number.isFinite(n) || n <= 0) return null;
  return formatPriceInput(n * (1 + pct / 100));
};
const PRESETS = ['100', '500', '1000'];
const TRADE_SYMBOLS = ['BTCUSDT', 'ETHUSDT', 'SOLUSDT', 'BNBUSDT', 'XRPUSDT'];

// FEE-001 (0.7.0): фактичний актив комісії угоди — BNB (зі знижкою), базовий
// актив (відкат за браку BNB) або USDT; fee_usdt лишається еквівалентом.
function feeText(result: PaperTradeResult): string {
  if (result.fee_asset === 'BNB') return `${fmt(result.fee_bnb ?? '0', 8)} BNB (екв. ${fmt(result.fee_usdt, 4)} USDT)`;
  if (result.fee_asset === 'BASE') return `${fmt(result.fee_base ?? '0', 8)} ${result.symbol.replace(/USDT$/, '')}`;
  return `${fmt(result.fee_usdt, 4)} USDT`;
}

function errorText(cause: unknown, fallback: string): string {
  return cause instanceof Error && cause.message.trim() ? cause.message : fallback;
}

function pctText(fraction: string | null): string {
  if (!fraction) return '—';
  const value = Number(fraction);
  return Number.isFinite(value) ? `${(value * 100).toFixed(2)}%` : '—';
}

// RA-18 (0.2.51): єдина пігулка ризику — список причин блокування входу.
// Раніше зелена «Входи дозволено» (лише за entries_stopped) могла стояти
// поруч із червоною «ліміти блокують», суперечачи сама собі.
function riskBlockers(risk: RiskStatus): string[] {
  if (risk.new_entry_allowed_preview === false) {
    return risk.entry_preview_reasons?.length
      ? [...risk.entry_preview_reasons]
      : ['Зараз ліміти блокують нові купівлі'];
  }
  const blockers: string[] = [];
  if (risk.entries_stopped) blockers.push('Входи зупинено');
  if (risk.observation_mode) blockers.push('Режим спостереження увімкнено');
  return blockers;
}

function equityBasisText(basis: string): string {
  if (basis === 'MARKET') return 'оцінено за свіжими ринковими цінами';
  if (basis === 'COST') return 'оцінено за собівартістю (немає свіжих цін)';
  if (basis === 'MIXED') return 'частково за ринком, частково за собівартістю';
  if (basis === 'CASH') return 'лише кошти на рахунку';
  return '—';
}


// REC-001 (0.2.15): звірка сховищ після відновлення; поки BLOCKED — нові купівлі (ручні й paper-циклу) гейт відхиляє з [RECONCILIATION_REQUIRED]. Продажі не блокуються ніколи.
// WALLET-002 (0.2.18): ізоляція середовищ — окремі журнали Spot/Futures/BNB/Експерименти.
// Spot лишається єдиним торговим контуром; решта ініціалізується у своїх журналах і баланс Spot не чіпає.
// EXEC-001 (0.2.19): формальні стани ордерів — кожна спроба виконання має стан
// RECEIVED → RISK_CHECKED → FILLED (продажі напряму) або REJECTED з причиною;
// перехід поза машиною станів записати неможливо. Захисні ордери: PLACED →
// TRIGGERED/CANCELLED/DROPPED.
function OrdersSection() {
  const [report, setReport] = useState<WalletOrdersReport | null>(null);
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(async () => {
    try {
      const current = await api.walletOrders();
      if (current) setReport(current);
    } catch (cause) {
      setError(errorText(cause, 'Не вдалося прочитати стани ордерів.'));
    }
  }, []);
  useEffect(() => { void load(); }, [load]);
  return (
    <div className="wallet-backups">
      <h3>Стани ордерів</h3>
      <p className="wallet-price-hint">
        Кожна спроба купівлі/продажу проходить формальні стани: RECEIVED →
        (для купівлі) RISK_CHECKED → FILLED, або REJECTED із причиною гейта.
        Перехід, якого машина станів не дозволяє, записати неможливо.
      </p>
      {error && <p className="wallet-result">{error}</p>}
      {report && report.orders.length === 0 && <p className="wallet-note">Ордерів у цій сесії ще не було.</p>}
      {report?.orders.map(order => (
        <p className="wallet-note" key={order.key}>
          {order.side === 'BUY' ? 'Купівля' : 'Продаж'} {order.symbol}
          {order.amount ? ` · ${order.amount}` : ''} — <b>{order.state}</b>
          {order.reject_reason ? ` · причина відмови: ${order.reject_reason}` : ''}
          {order.filled_quantity ? ` · виконано: ${order.filled_quantity}${order.filled_notional ? ` (${fmt(order.filled_notional, 2)} USDT)` : ''}` : ''}
          {order.impact_bps != null && Number(order.impact_bps) !== 0 ? ` · вплив на ціну: ${order.impact_bps} bps` : ''}
          {order.execution_mode === 'book-walk' ? ' · за книгою заявок' : order.execution_mode === 'top-price-fallback' ? ' · за топ-ціною (книга недоступна)' : ''}
          {' · '}{order.history.map(step => step.state).join(' → ')}
        </p>
      ))}
      {report && report.protective.length > 0 && (
        <div>
          <p className="wallet-note"><b>Захисні ордери:</b></p>
          {report.protective.map(item => (
            <p className="wallet-note" key={item.symbol}>{item.symbol} — {item.state}</p>
          ))}
        </div>
      )}
      <button type="button" className="refresh-button" onClick={() => void load()}>
        <RefreshCw size={14} /> Оновити стани ордерів
      </button>
    </div>
  );
}

function EnvironmentsSection() {
  const [report, setReport] = useState<EnvironmentsReport | null>(null);
  const [amounts, setAmounts] = useState<Record<string, string>>({});
  const [error, setError] = useState<string | null>(null);
  const [busyEnv, setBusyEnv] = useState<string | null>(null);
  const load = useCallback(async () => {
    try {
      const current = await api.walletEnvironments();
      if (current) setReport(current);
    } catch (cause) {
      setError(errorText(cause, 'Не вдалося прочитати середовища гаманця.'));
    }
  }, []);
  useEffect(() => { void load(); }, [load]);
  const initialize = async (name: string) => {
    setBusyEnv(name); setError(null);
    try { setReport(await api.walletEnvironmentInitialize(name, normalizeAmount(amounts[name] ?? ''))); }
    catch (cause) { setError(errorText(cause, 'Ініціалізацію середовища не виконано.')); }
    finally { setBusyEnv(null); }
  };
  return (
    <div className="wallet-backups">
      <h3>Ізоляція середовищ</h3>
      <p className="wallet-price-hint">
        Кожне середовище — окремий журнал: ініціалізація Futures, BNB-резерву чи
        Експериментів не змінює баланс основного Spot-гаманця. Торгівля підключена
        лише до Spot (Futures-симулятор відкладено); комісії Spot можуть
        списуватися в USDT або в BNB зі знижкою — режим обирається нижче.
      </p>
      {error && <p className="wallet-result">{error}</p>}
      {report?.environments.map(env => (
        <div key={env.name}>
          <p className="wallet-note">
            <b>{env.label_uk}</b> — {env.initialized ? `баланс ${env.cash != null ? fmt(env.cash, 2) : '—'} ${env.unit}` : 'не ініціалізовано'}
            {env.tradable ? ' · торговий контур' : ' · без угод'}
            {env.error ? ` · помилка журналу: ${env.error}` : ''}
          </p>
          <p className="wallet-price-hint">{env.note_uk} Журнал: {env.ledger_file}.</p>
          {!env.tradable && !env.initialized && (
            <span>
              <input type="text" inputMode="decimal" value={amounts[env.name] ?? ''}
                     onChange={event => setAmounts(prev => ({...prev, [env.name]: event.target.value}))}
                     aria-label={`Сума ініціалізації: ${env.label_uk} (${env.unit})`} />
              <button type="button" className="refresh-button" disabled={busyEnv === env.name}
                      onClick={() => void initialize(env.name)}>
                <RefreshCw size={14} /> {busyEnv === env.name ? 'Ініціалізуємо…' : `Ініціалізувати (${env.unit})`}
              </button>
            </span>
          )}
        </div>
      ))}
      {report && !report.isolated && <p className="wallet-result">⚠ Журнали середовищ НЕ ізольовані — зверніться до розробника.</p>}
    </div>
  );
}

function RecoverySection() {
  const [status, setStatus] = useState<RecoveryStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const load = useCallback(async () => {
    try {
      const current = await api.recoveryStatus();
      if (current) setStatus(current);
    } catch (cause) {
      setError(errorText(cause, 'Не вдалося прочитати результат звірки.'));
    }
  }, []);
  useEffect(() => { void load(); }, [load]);
  const reconcileNow = async () => {
    setBusy(true); setError(null);
    try { setStatus(await api.recoveryReconcile()); }
    catch (cause) { setError(errorText(cause, 'Звірку не вдалося виконати.')); }
    finally { setBusy(false); }
  };
  return (
    <div className="wallet-backups">
      <h3>Звірка після відновлення</h3>
      <p className="wallet-price-hint">
        При старті програма звіряє гаманець і захисні ордери між собою. Якщо знайдено
        невідповідність (напр., захисний ордер без позиції або журнал гаманця не пройшов
        перевірку цілісності), НОВІ купівлі заблоковано до чистої звірки — продажі доступні
        завжди. Усуньте причину і натисніть «Звірити зараз».
      </p>
      {error && <p className="wallet-result">{error}</p>}
      {status && (status.blocked
        ? <div className="wallet-result">⛔ Нові купівлі заблоковано (звірка {status.checked_at ? new Date(status.checked_at).toLocaleString('uk-UA') : ''}):
            <ul>{status.issues.map(issue => <li key={issue}>{issue}</li>)}</ul></div>
        : <p className="wallet-note">✓ Сховища узгоджені (позицій: {status.positions_count}, захисних ордерів: {status.protective_orders_count}), нові входи дозволено.</p>)}
      {status?.warnings?.map(warning => <p className="wallet-note" key={warning}>⚠ {warning}</p>)}
      <button type="button" className="refresh-button" disabled={busy} onClick={() => void reconcileNow()}>
        <RefreshCw size={14} /> {busy ? 'Звіряємо…' : 'Звірити зараз'}
      </button>
    </div>
  );
}

function PaperCycleSection() {
  const [status, setStatus] = useState<PaperCycleStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [buyProb, setBuyProb] = useState('0.65');
  const [sellProb, setSellProb] = useState('0.35');
  const [percent, setPercent] = useState('5');
  const [signalStrategy, setSignalStrategy] = useState('logistic');
  const load = useCallback(async () => {
    try {
      const current = await api.paperCycleStatus();
      if (!current) return;
      setStatus(current);
      setBuyProb(String(current.settings.buy_probability));
      setSellProb(String(current.settings.sell_probability));
      setPercent(String(current.settings.order_percent));
      setSignalStrategy(current.settings.signal_strategy ?? 'logistic');
    } catch (cause) {
      setError(errorText(cause, 'Не вдалося прочитати стан paper-циклу.'));
    }
  }, []);
  useEffect(() => { void load(); }, [load]);
  const parseNumber = (text: string) => {
    const value = Number(normalizeAmount(text));
    return Number.isFinite(value) ? value : Number.NaN;
  };
  const save = async (enabled: boolean) => {
    setBusy(true); setNote(null); setError(null);
    try {
      const result = await api.paperCycleSettings({
        enabled,
        signal_strategy: signalStrategy,
        buy_probability: parseNumber(buyProb),
        sell_probability: parseNumber(sellProb),
        order_percent: parseNumber(percent),
      });
      setStatus(previous => previous ? { ...previous, settings: result.settings } : previous);
      setNote(enabled
        ? 'Paper-цикл УВІМКНЕНО: він купуватиме/продаватиме лише цей паперовий гаманець за сигналами watched-серій. Ризик-гейт і далі діє; вимикається однією кнопкою.'
        : 'Paper-цикл вимкнено; фонових угод не буде.');
      await load();
    } catch (cause) {
      setError(errorText(cause, 'Не вдалося зберегти налаштування paper-циклу. Перевірте пороги: купівля 0.5–0.95, продаж 0.05–0.5 і продаж має бути нижчим за купівлю, ордер 0.5–25%.'));
    } finally { setBusy(false); }
  };
  const runOnce = async () => {
    setBusy(true); setNote(null); setError(null);
    try {
      const result = await api.paperCycleRunOnce();
      setStatus(previous => previous ? { ...previous, state: result.state } : previous);
      setNote(result.summary.enabled
        ? `Цикл виконано зараз: рішень (угод/блокувань) ${result.summary.decisions}, пропусків дубів тієї самої свічки ${result.summary.skipped}${result.summary.skipped_stale?`, застарілих сигналів відхилено: ${result.summary.skipped_stale}`:''}.`
        : 'Цикл вимкнений — угод не виконано. Увімкніть його вище, якщо хочете автопрохід.');
      await load();
    } catch (cause) {
      setError(errorText(cause, 'Не вдалося запустити цикл зараз.'));
    } finally { setBusy(false); }
  };
  const settings = status?.settings;
  const state = status?.state;
  return (
    <div className="wallet-backups">
      <h3>Автономний paper-цикл</h3>
      <p className="wallet-price-hint">
        За сильним сигналом обраної стратегії цикл САМ купує або продає у ВАШОМУ паперовому гаманці — лише
        для серій, де ви вже запускали live-прогнози, лише за свіжими цінами Binance і лише якщо
        модуль ризиків дозволяє вхід. Реальних коштів і реальних угод немає. За замовчуванням
        цикл ВИМКНЕНО і нічого не робить.
      </p>
      {error && <p className="wallet-note">{error}</p>}
      <p className="wallet-note">
        Стан: <b>{!status ? 'завантажуємо…' : settings?.enabled ? 'УВІМКНЕНО' : 'Вимкнено'}</b>
        {state ? ` · циклів виконано: ${state.cycles} · куплено: ${state.buys} · продано: ${state.sells} · заблоковано ризиком: ${state.blocked}` : ''}
        {state?.last_cycle_at ? ` · останній цикл: ${new Date(state.last_cycle_at).toLocaleString('uk-UA')}` : ''}
      </p>
      <div className="wallet-risk-settings">
        <label>
          <span>Купівля за ймовірності вгору ≥</span>
          <input type="text" inputMode="decimal" value={buyProb} onChange={event => setBuyProb(event.target.value)} aria-label="Поріг купівлі paper-циклу, ймовірність від 0.5 до 0.95" />
        </label>
        <label>
          <span>Продаж за ймовірності вгору ≤</span>
          <input type="text" inputMode="decimal" value={sellProb} onChange={event => setSellProb(event.target.value)} aria-label="Поріг продажу paper-циклу, ймовірність від 0.05 до 0.5" />
        </label>
        <label>
          <span>Ордер, % вільних коштів</span>
          <input type="text" inputMode="decimal" value={percent} onChange={event => setPercent(event.target.value)} aria-label="Розмір ордера paper-циклу у відсотках вільних коштів, від 0.5 до 25" />
        </label>
        <label>
          <span>Стратегія сигналу</span>
          <select value={signalStrategy} onChange={event => setSignalStrategy(event.target.value)} aria-label="Стратегія сигналу paper-циклу">
            <option value="logistic">AI1 · Genri (logistic)</option>
            <option value="forest">AI2 · Orest (forest)</option>
            <option value="knn">AI3 · Kum (k-NN)</option>
            <option value="multi_1m5m">AI5 · Bliz (multi 1m+5m)</option>
          </select>
        </label>
        <button type="button" disabled={busy || !status} onClick={() => void save(!(settings?.enabled ?? false))}>
          {settings?.enabled ? 'Вимкнути цикл' : 'Увімкнути цикл'}
        </button>
        <button type="button" disabled={busy || !status} onClick={() => void save(settings?.enabled ?? false)}>Зберегти пороги</button>
        <button type="button" disabled={busy || !status} onClick={() => void runOnce()}>Запустити цикл зараз</button>
      </div>
      {note && <p className="wallet-result">{note}</p>}
      {state?.last_error && <p className="wallet-note">Остання помилка циклу: {state.last_error}</p>}
      {state?.funnel && Object.keys(state.funnel.counts).length > 0 && (
        <div>
          <p className="wallet-note">Чому цикл не торгував (останній прохід, FUNNEL-001):</p>
          {Object.entries(state.funnel.counts).map(([code, count]) => (
            <p key={code} className="wallet-note">
              · {state.funnel?.labels[code] ?? code} × {count}
            </p>
          ))}
        </div>
      )}
      {state && state.decisions.length > 0 && (
        <div>
          <p className="wallet-note">Останні рішення циклу:</p>
          {state.decisions.slice(-5).reverse().map((decision, index) => (
            <p key={`${decision.at}-${index}`} className="wallet-note">
              {new Date(decision.at).toLocaleString('uk-UA')} · {decision.symbol} · {decision.action} · p UP={decision.probability_up.toFixed(2)} · {decision.detail}
            </p>
          ))}
        </div>
      )}
    </div>
  );
}

export function WalletPanel({symbols, activeSymbol, onTradeSymbolChange, onOpenCoin}: {
  symbols?: string[];
  activeSymbol?: string;
  onTradeSymbolChange?: (symbol: string) => void;
  onOpenCoin?: (symbol: string) => void;
} = {}) {
  const tradeSymbols = symbols && symbols.length ? symbols : TRADE_SYMBOLS;
  const [status, setStatus] = useState<WalletStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [amount, setAmount] = useState('1000');
  // WALLET-001 (0.2.56): поповнення віртуального балансу (ідемпотентний ключ).
  const [topupAmount, setTopupAmount] = useState('1000');
  const [busyTopup, setBusyTopup] = useState(false);
  const [topupNote, setTopupNote] = useState<string | null>(null);
  const topupKeyRef = useRef(crypto.randomUUID());
  // WALLET-001 (0.2.57): скидання рахунку — лише із явною галочкою підтвердження.
  const [resetConfirm, setResetConfirm] = useState(false);
  const [busyReset, setBusyReset] = useState(false);
  const [resetNote, setResetNote] = useState<string | null>(null);
  const resetKeyRef = useRef(crypto.randomUUID());
  const [side, setSide] = useState<'BUY' | 'SELL'>('BUY');
  const [tradeSymbol, setTradeSymbolState] = useState(
    () => (activeSymbol && isTradeSymbol(activeSymbol) ? activeSymbol : 'BTCUSDT'),
  );
  // Вибір монети тут одразу перемикає графік головної панелі: не треба
  // шукати ту саму монету двічі після повернення з гаманця (0.1.47).
  const adjustPriceField = (current: string, apply: (v: string) => void, pct: number, fallback?: string) => {
    const base = Number(normalizeAmount(current)) || Number(fallback);
    if (!Number.isFinite(base) || base <= 0) {
      // Без ані введеного рівня, ані ціни монети крок нема від чого рахувати.
      // Раніше це виглядало як «кнопка мертва» (0.1.98, повідомлення користувача).
      setTradeError('Немає ціни цієї монети для кроку стопу/тейку: зачекай, поки підвантажиться '
        + 'поточна ціна вище або на головній панелі, або впиши рівень вручну.');
      return;
    }
    apply(formatPriceInput(base * (1 + pct / 100)));
  };
  const setTradeSymbol = (value: string) => {
    const next = value.toUpperCase();
    setTradeSymbolState(next);
    if (isTradeSymbol(next)) onTradeSymbolChange?.(next);
  };
  const [tradeAmount, setTradeAmount] = useState('100');
  const [orderKind, setOrderKind] = useState<'market' | 'limit'>('market');
  const [limitPrice, setLimitPrice] = useState('');
  const [limitOrders, setLimitOrders] = useState<LimitOrder[]>([]);
  const [limitBusy, setLimitBusy] = useState(false);
  const [limitNote, setLimitNote] = useState<string | null>(null);
  const [prices, setPrices] = useState<Record<string, Price>>({});
  const [tradeBusy, setTradeBusy] = useState(false);
  const [tradeError, setTradeError] = useState<string | null>(null);
  const [tradeResult, setTradeResult] = useState<string | null>(null);
  // Ключ ідемпотентності живе до успішної угоди: повторний клік після
  // втрати відповіді не створить другу угоду. Після успіху ключ міняється.
  const tradeKeyRef = useRef<string>(crypto.randomUUID());
  const [risk, setRisk] = useState<RiskStatus | null>(null);
  const [riskError, setRiskError] = useState<string | null>(null);
  const [riskBusy, setRiskBusy] = useState(false);
  const [riskNote, setRiskNote] = useState<string | null>(null);
  const [confirmCloseAll, setConfirmCloseAll] = useState(false);
  const [riskPct, setRiskPct] = useState('0.005');
  const [dailyPct, setDailyPct] = useState('0.02');
  const [drawdownPct, setDrawdownPct] = useState('0.10');
  const [maxPos, setMaxPos] = useState('3');
  const [minVolume, setMinVolume] = useState('1000000');
  const [corrThreshold, setCorrThreshold] = useState('0.80');
  const [maxCorr, setMaxCorr] = useState('1');
  const [orders, setOrders] = useState<ProtectiveOrderInfo[]>([]);
  const [protBusy, setProtBusy] = useState(false);
  const [protNote, setProtNote] = useState<string | null>(null);
  const [protLoadError, setProtLoadError] = useState<string | null>(null);
  const [protSymbol, setProtSymbol] = useState('BTCUSDT');
  const [protSl, setProtSl] = useState('');
  const [protTp, setProtTp] = useState('');
  const [buyStop, setBuyStop] = useState('');
  const [buyTp, setBuyTp] = useState('');
  // SL/TP цієї купівлі прив'язані до ціни попередньої монети: при зміні
  // монети пресети очищаємо, щоб рівні чужого масштабу цін не поїхали
  // в купівлю іншої монети (випадок LAZIO → ZIP на скріншотах 0.1.97).
  const previousTradeSymbolRef = useRef(tradeSymbol);
  useEffect(() => {
    if (previousTradeSymbolRef.current !== tradeSymbol) {
      previousTradeSymbolRef.current = tradeSymbol;
      setBuyStop('');
      setBuyTp('');
    }
  }, [tradeSymbol]);
  // Те саме для захисного ордера: рівні прив'язані до ціни монети позиції.
  // Без очищення після автозміни protSymbol на першу позицію (купівля LAZIO)
  // у полях лишався BTC-масштаб ~49 474 під підписом LAZIOUSDT (0.1.99).
  const previousProtSymbolRef = useRef(protSymbol);
  useEffect(() => {
    if (previousProtSymbolRef.current !== protSymbol) {
      previousProtSymbolRef.current = protSymbol;
      setProtSl('');
      setProtTp('');
    }
  }, [protSymbol]);
  const [snapshots, setSnapshots] = useState<WalletSnapshotItem[] | null>(null);
  const [restoreBusy, setRestoreBusy] = useState<string | null>(null);
  const [restoreNote, setRestoreNote] = useState<string | null>(null);

  const applyRisk = useCallback((data: RiskStatus) => {
    setRisk(data);
    setRiskError(null);
    setRiskPct(data.config.risk_per_trade_pct);
    setDailyPct(data.config.daily_loss_limit_pct);
    setDrawdownPct(data.config.max_drawdown_pct);
    setMaxPos(String(data.config.max_positions));
    setMinVolume(data.config.min_quote_volume_24h ?? '1000000');
    setCorrThreshold(data.config.correlation_threshold ?? '0.80');
    setMaxCorr(String(data.config.max_correlated_positions ?? 1));
  }, []);

  const loadRisk = useCallback(async () => {
    try {
      applyRisk(await api.riskStatus());
    } catch (cause) {
      setRiskError(errorText(cause, 'Не вдалося прочитати стан ризиків.'));
    }
  }, [applyRisk]);

  const loadProtective = useCallback(async () => {
    try {
      setOrders((await api.protectiveStatus()).orders);
      setProtLoadError(null);
    } catch (cause) {
      setProtLoadError(errorText(cause, 'Не вдалося прочитати захисні ордери.'));
    }
  }, []);

  const loadLimitOrders = useCallback(async () => {
    try { setLimitOrders((await api.walletLimitOrders()).orders); }
    catch { /* список лишається попереднім; backend-цикл повторить */ }
  }, []);

  const evaluateLimitOrders = async () => {
    setLimitBusy(true);
    try {
      const report = await api.walletLimitOrdersEvaluate();
      setLimitNote(report.executed.length > 0
        ? `Виконано лімітних ордерів: ${report.executed.length} (за лімітною ціною, комісія maker).`
        : 'Жоден лімітний ордер не перетнув межу зараз.');
      setStatus(await api.walletStatus());
      void loadPrices(); void loadRisk(); void loadLimitOrders();
    } catch (cause) {
      setLimitNote(errorText(cause, 'Не вдалося перевірити лімітні ордери.'));
    } finally { setLimitBusy(false); }
  };

  const cancelLimitOrder = async (orderId: string) => {
    setLimitBusy(true);
    try {
      await api.walletLimitOrderCancel(orderId);
      setLimitNote('Лімітний ордер скасовано.');
      void loadLimitOrders();
    } catch (cause) {
      setLimitNote(errorText(cause, 'Не вдалося скасувати лімітний ордер.'));
    } finally { setLimitBusy(false); }
  };

  // SL/TP спрацювання: перевірка при відкритті сторінки гаманця та кожні 30 с,
  // доки ця сторінка відкрита. Виконання — тільки на backend за свіжим Bid.
  const evaluateProtective = useCallback(async () => {
    try {
      const data = await api.protectiveEvaluate();
      const parts: string[] = [];
      if (data.executed.length > 0) {
        const names = data.executed.map(item =>
          `${item.symbol} (${item.trigger === 'STOP_LOSS' ? 'стоп-лос' : 'тейк-профіт'} за ${fmt(item.trade.price, 2)} USDT)`,
        ).join('; ');
        parts.push(`Спрацював захисний продаж: ${names}.`);
      }
      if (data.failed.length > 0) {
        parts.push(`Не вдалося перевірити: ${data.failed.map(item => `${item.symbol} — ${item.detail}`).join('; ')}`);
      }
      if (parts.length > 0) setProtNote(parts.join(' '));
      if (data.executed.length > 0) {
        setStatus(await api.walletStatus());
        void loadRisk();
      }
      void loadProtective();
    } catch { /* backend недоступний на цій сторінці — перевірка пропускається мовчки */ }
  }, [loadProtective, loadRisk]);

  const ordersRef = useRef<ProtectiveOrderInfo[]>([]);
  useEffect(() => { ordersRef.current = orders; }, [orders]);

  useEffect(() => {
    void loadProtective();
    void evaluateProtective();
    void loadLimitOrders();
    const timer = window.setInterval(() => {
      void loadLimitOrders();
      if (ordersRef.current.length > 0) void evaluateProtective();
    }, 30000);
    return () => window.clearInterval(timer);
  }, [evaluateProtective, loadProtective]);

  useEffect(() => {
    const positions = status?.positions ?? [];
    if (positions.length === 0) return;
    setProtSymbol(previous => (positions.some(position => position.symbol === previous)
      ? previous
      : positions[0].symbol));
  }, [status?.positions]);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      setStatus(await api.walletStatus());
      setError(null);
      void loadRisk();
    } catch (cause) {
      setError(errorText(cause, 'Не вдалося прочитати віртуальний гаманець. Запустіть програму через START.bat.'));
    } finally {
      setLoading(false);
    }
  }, [loadRisk]);

  useEffect(() => { void load(); }, [load]);

  const loadPrices = useCallback(async () => {
    try {
      const snapshot = await api.prices();
      setPrices(previous => {
        const merged = { ...previous };
        for (const quote of snapshot.quotes) {
          const prior = merged[quote.symbol];
          merged[quote.symbol] = !quote.price && prior?.price ? prior : quote;
        }
        return merged;
      });
    } catch { /* ціни для підказки необов'язкові; виконання перевіряє backend */ }
  }, []);

  useEffect(() => { void loadPrices(); }, [loadPrices]);

  // Ціна вибраної монети для угоди: знімок топ-5 не покриває PEPE тощо,
  // тому тягнемо окремий тикер і оновлюємо кожні 5 с, доки форма відкрита.
  useEffect(() => {
    if (!isTradeSymbol(tradeSymbol)) return;
    let cancelled = false;
    // 0.2.46: не накладати 5-с опитування ціни одне на одне, коли відповідь
    // повільна (раніше кожен тік запускав ще один запит до backend).
    let inFlight = false;
    const load = async () => {
      if (inFlight) return;
      inFlight = true;
      try {
        const quote = await api.price(tradeSymbol);
        if (!cancelled) setPrices(previous => ({ ...previous, [tradeSymbol]: quote }));
      } catch { /* підказка необов'язкова; виконання перевіряє сервер */ }
      finally { inFlight = false; }
    };
    void load();
    const timer = window.setInterval(() => { void load(); }, 5000);
    return () => { cancelled = true; window.clearInterval(timer); };
  }, [tradeSymbol]);

  const attemptedSinglesRef = useRef<Set<string>>(new Set());
  // Позиції поза п’ятьма основними монетами: ціна одним запитом /prices/{symbol}.
  useEffect(() => {
    const missing = (status?.positions ?? [])
      .map(position => position.symbol)
      .filter(symbol => !prices[symbol]?.price && !attemptedSinglesRef.current.has(symbol));
    if (missing.length === 0) return;
    missing.forEach(symbol => attemptedSinglesRef.current.add(symbol));
    let cancelled = false;
    void (async () => {
      const fetched: Record<string, Price> = {};
      for (const symbol of missing) {
        try { fetched[symbol] = await api.price(symbol); } catch { /* немає свіжої ціни — покажемо чесне «немає даних» */ }
      }
      if (!cancelled && Object.keys(fetched).length > 0) {
        setPrices(previous => ({...previous, ...fetched}));
      }
    })();
    return () => { cancelled = true; };
  }, [status?.positions, prices]);

  const executeLimitOrder = async (symbol: string, value: string) => {
    const price = normalizeAmount(limitPrice);
    if (!AMOUNT_PATTERN.test(price) || !(Number(price) > 0)) {
      setTradeError('Лімітна ціна має бути додатним числом, наприклад 99000.');
      return;
    }
    setTradeBusy(true);
    setTradeError(null);
    setTradeResult(null);
    try {
      const order = await api.walletLimitOrderCreate({
        symbol, side, limit_price: price,
        ...(side === 'BUY' ? {amount_usdt: value} : {quantity: value}),
      });
      setLimitPrice('');
      setTradeResult(order.status === 'FILLED'
        ? `Лімітний ордер виконано одразу за ${fmtPrice(order.limit_price)}: ${order.side === 'BUY' ? 'куплено' : 'продано'} ${order.fill_quantity ?? '—'} ${order.symbol}.`
        : `Лімітний ордер стоїть: ${order.side === 'BUY' ? 'купівля' : 'продаж'} ${order.symbol} за ${fmtPrice(order.limit_price)}; виконається, коли ринок перетне межу (фонова перевірка кожні ~30 с і кнопка «Перевірити виконання» нижче).`);
      setStatus(await api.walletStatus());
      void loadPrices();
      void loadRisk();
      void loadProtective();
      void loadLimitOrders();
    } catch (cause) {
      setTradeError(errorText(cause, 'Не вдалося поставити лімітний ордер.'));
    } finally {
      setTradeBusy(false);
    }
  };

  const executeTrade = async () => {
    const value = normalizeAmount(tradeAmount);
    if (!AMOUNT_PATTERN.test(value) || !(Number(value) > 0)) {
      setTradeError(side === 'BUY'
        ? 'Сума купівлі має бути додатним числом у USDT, наприклад 100.'
        : 'Кількість для продажу має бути додатним числом, наприклад 0.05.');
      return;
    }
    // Неповний символ на кшталт ZIP: якщо відома пара ZIPUSDT є у списку
    // універсу — доповнюємо самі; інакше чесна підказка замість загального
    // «Цей запит не дозволений» від Electron-валідатора (0.1.97, скріншоти).
    let symbol = tradeSymbol.trim().toUpperCase();
    if (!isTradeSymbol(symbol) && /^[A-Z0-9]{2,20}$/.test(symbol)
      && tradeSymbols.includes(`${symbol}USDT`)) {
      symbol = `${symbol}USDT`;
      setTradeSymbol(symbol);
    }
    if (!isTradeSymbol(symbol)) {
      setTradeError(`Монета «${symbol || '—'}» вказана не повністю: потрібна повна USDT-пара, `
        + 'наприклад BTCUSDT. Обери монету зі списку під полем або допиши USDT вручну.');
      return;
    }
    if (side === 'BUY') {
      const stopText = normalizeAmount(buyStop);
      const takeText = normalizeAmount(buyTp);
      if ((stopText && !AMOUNT_PATTERN.test(stopText)) || (takeText && !AMOUNT_PATTERN.test(takeText))) {
        setTradeError('Стоп-лос і тейк-профіт мають бути додатними числами, наприклад 99500 і 102000, або порожніми.');
        return;
      }
    }
    if (orderKind === 'limit') {
      await executeLimitOrder(symbol, value);
      return;
    }
    if (side === 'SELL') {
      await executeSellAll(symbol, value);
      return;
    }
    setTradeBusy(true);
    setTradeError(null);
    setTradeResult(null);
    try {
      const result = await api.walletBuy(
        symbol, value, tradeKeyRef.current,
        normalizeAmount(buyStop) || undefined, normalizeAmount(buyTp) || undefined,
      );
      tradeKeyRef.current = crypto.randomUUID();
      if (result.side === 'BUY') { setBuyStop(''); setBuyTp(''); }
      setTradeResult(
        `${result.side === 'BUY' ? 'Куплено' : 'Продано'} ${fmt(result.quantity, 8)} ${result.symbol} ` +
        `за ${fmtPrice(result.price)} · комісія ${feeText(result)}` +
        (result.replayed ? ' (повторна відповідь, угоду не дубльовано)' : '') + '.' +
        (result.protective_warning ? ` УВАГА: ${result.protective_warning}` : ''),
      );
      setStatus(await api.walletStatus());
      void loadPrices();
      void loadRisk();
      void loadProtective();
    } catch (cause) {
      setTradeError(errorText(cause, 'Не вдалося виконати віртуальну угоду.'));
    } finally {
      setTradeBusy(false);
    }
  };

  // FEE-001 (0.7.0): збережений режим оплати комісії (USDT | BNB). Зміна
  // одразу перезавантажує статус, щоб пігулка показувала новий режим.
  const chooseFeeMode = async (mode: string) => {
    try {
      await api.setFeeSettings(mode);
      setStatus(await api.walletStatus());
    } catch (cause) {
      setError(errorText(cause, 'Не вдалося змінити режим оплати комісії.'));
    }
  };

  // Продаж усієї позиції одним натисканням: кількість береться з балансу,
  // переписувати вручну довгі цифри (наприклад 0.22057871) не треба.
  const executeSellAll = async (symbol: string, quantityRaw: string) => {
    if (!isTradeSymbol(symbol)) {
      setTradeError('Монета має бути повною USDT-парою, наприклад BTCUSDT.');
      return;
    }
    setTradeBusy(true);
    setTradeError(null);
    setTradeResult(null);
    try {
      const result = await api.walletSell(symbol, quantityRaw.trim().replace(',', '.'), tradeKeyRef.current);
      tradeKeyRef.current = crypto.randomUUID();
      setTradeResult(
        `Продано ${fmt(result.quantity, 8)} ${result.symbol} за ${fmtPrice(result.price)} ` +
        `· комісія ${feeText(result)}` +
        (result.replayed ? ' (повторна відповідь, угоду не дубльовано)' : '') + '.',
      );
      setStatus(await api.walletStatus());
      void loadPrices();
      void loadRisk();
      void loadProtective();
    } catch (cause) {
      setTradeError(errorText(cause, 'Не вдалося продати позицію.'));
    } finally {
      setTradeBusy(false);
    }
  };

  const runRiskAction = async (action: string, note: string) => {
    setRiskBusy(true);
    setRiskNote(null);
    try {
      applyRisk(await api.riskEmergency<RiskStatus>(action));
      setRiskNote(note);
    } catch (cause) {
      setRiskNote(errorText(cause, 'Дія не виконана.'));
    } finally {
      setRiskBusy(false);
    }
  };

  const closeAllPositions = async () => {
    setRiskBusy(true);
    setRiskNote(null);
    try {
      const data = await api.riskEmergency<RiskCloseAllResult>('CLOSE_ALL');
      const failedText = data.failed.length > 0
        ? ` Не вдалося закрити: ${data.failed.map(item => `${item.symbol} — ${item.detail}`).join('; ')}`
        : '';
      setRiskNote(`Закрито позицій: ${data.closed.length}.${failedText}`);
      setConfirmCloseAll(false);
      setStatus(await api.walletStatus());
      void loadRisk();
    } catch (cause) {
      setRiskNote(errorText(cause, 'Не вдалося закрити всі позиції.'));
    } finally {
      setRiskBusy(false);
    }
  };

  const saveRiskSettings = async () => {
    const positionsValue = Number(maxPos);
    const correlatedValue = Number(maxCorr);
    const volumeText = normalizeAmount(minVolume);
    const correlationText = normalizeAmount(corrThreshold);
    if (!AMOUNT_PATTERN.test(normalizeAmount(riskPct)) || !AMOUNT_PATTERN.test(normalizeAmount(dailyPct))
      || !AMOUNT_PATTERN.test(normalizeAmount(drawdownPct)) || !AMOUNT_PATTERN.test(volumeText) || !AMOUNT_PATTERN.test(correlationText) || !/^\d+$/.test(maxPos.trim())
      || !(positionsValue >= 1 && positionsValue <= 20) || !/^\d+$/.test(maxCorr.trim())
      || !(correlatedValue >= 0 && correlatedValue <= 20)) {
      setRiskNote('Перевірте ліміти: частки, мінімальний обсяг і поріг кореляції — невід\'ємні числа (обсяг: 0 = без гейта ліквідності; поріг кореляції: 0 = без гейта, типово 0.8), кількість позицій — ціле від 1 до 20, корельованих — від 0 до 20.');
      return;
    }
    setRiskBusy(true);
    setRiskNote(null);
    try {
      applyRisk(await api.riskSettings(normalizeAmount(riskPct), normalizeAmount(dailyPct), normalizeAmount(drawdownPct), positionsValue, volumeText, correlationText, correlatedValue));
      setRiskNote('Ліміти ризиків збережено.');
    } catch (cause) {
      setRiskNote(errorText(cause, 'Не вдалося зберегти ліміти.'));
    } finally {
      setRiskBusy(false);
    }
  };

  const placeProtective = async () => {
    const stopText = normalizeAmount(protSl);
    const takeText = normalizeAmount(protTp);
    if (!stopText && !takeText) {
      setProtNote('Вкажіть щонайменше стоп-лос або тейк-профіт.');
      return;
    }
    if ((stopText && !AMOUNT_PATTERN.test(stopText)) || (takeText && !AMOUNT_PATTERN.test(takeText))) {
      setProtNote('Стоп-лос і тейк-профіт мають бути додатними числами, наприклад 440 і 460.');
      return;
    }
    setProtBusy(true);
    setProtNote(null);
    try {
      const data = await api.protectivePlace(protSymbol, stopText || null, takeText || null);
      setOrders(data.orders);
      setProtNote(`Захисний ордер для ${protSymbol} встановлено.`);
    } catch (cause) {
      setProtNote(errorText(cause, 'Не вдалося встановити захисний ордер.'));
    } finally {
      setProtBusy(false);
    }
  };

  const cancelProtective = async (symbol: string) => {
    setProtBusy(true);
    setProtNote(null);
    try {
      await api.protectiveCancel(symbol);
      setProtNote(`Захисний ордер для ${symbol} скасовано.`);
      void loadProtective();
    } catch (cause) {
      setProtNote(errorText(cause, 'Не вдалося скасувати захисний ордер.'));
    } finally {
      setProtBusy(false);
    }
  };

  const createAccount = async () => {
    const value = normalizeAmount(amount);
    if (!AMOUNT_PATTERN.test(value) || !(Number(value) > 0)) {
      setError('Сума має бути додатним числом у USDT, наприклад 1000 або 500.50.');
      return;
    }
    setBusy(true);
    setError(null);
    try {
      setStatus(await api.walletInitialize(value));
      void loadRisk();
      void loadProtective();
    } catch (cause) {
      setError(errorText(cause, 'Не вдалося створити віртуальний рахунок.'));
    } finally {
      setBusy(false);
    }
  };

  const executeTopup = async () => {
    const value = normalizeAmount(topupAmount);
    if (!AMOUNT_PATTERN.test(value) || !(Number(value) > 0)) {
      setTopupNote('Сума має бути додатним числом у USDT, наприклад 1000 або 500.50.');
      return;
    }
    setBusyTopup(true);
    setTopupNote(null);
    try {
      const next = await api.walletTopup(value, topupKeyRef.current);
      topupKeyRef.current = crypto.randomUUID();
      setStatus(next);
      setTopupNote(`Поповнено на ${fmt(value, 2)} USDT (віртуальні, журнал доповнено).`);
      void loadRisk();
    } catch (cause) {
      setTopupNote(errorText(cause, 'Не вдалося поповнити віртуальний рахунок.'));
    } finally {
      setBusyTopup(false);
    }
  };

  const executeReset = async () => {
    if (!resetConfirm) {
      setResetNote('Позначте підтвердження нижче, щоб скинути рахунок.');
      return;
    }
    setBusyReset(true);
    setResetNote(null);
    try {
      const next = await api.walletReset(true, resetKeyRef.current);
      resetKeyRef.current = crypto.randomUUID();
      setResetConfirm(false);
      setStatus(next);
      setResetNote('Рахунок скинуто: журнал архівовано поруч із поточним. Задайте початковий баланс заново.');
    } catch (cause) {
      setResetNote(errorText(cause, 'Не вдалося скинути віртуальний рахунок.'));
    } finally {
      setBusyReset(false);
    }
  };

  const selectedPosition = status?.positions.find(position => position.symbol === tradeSymbol);
  const orderFor = (symbol: string) => orders.find(order => order.symbol === symbol);
  // Нереалізований результат позиції за останньою ціною: USDT і % від собівартості.
  const positionPnl = (position: WalletStatus['positions'][number]) => {
    const raw = prices[position.symbol]?.price;
    if (!raw) return null;
    const current = Number(raw);
    const quantity = Number(position.quantity);
    const cost = Number(position.cost_usdt);
    if (!Number.isFinite(current) || !Number.isFinite(quantity) || !Number.isFinite(cost) || cost <= 0) return null;
    const usdt = quantity * current - cost;
    return { current, usdt, pct: (usdt / cost) * 100 };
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
      {resetNote && <p className="wallet-result">{resetNote}</p>}

      {status && status.initialized && (
        <>

          <div className="wallet-topup">
            <label className="wallet-amount">
              <span>Поповнення віртуального балансу, USDT</span>
              <input
                type="text"
                inputMode="decimal"
                value={topupAmount}
                onChange={event => setTopupAmount(event.target.value)}
                aria-label="Сума поповнення віртуального рахунку в USDT"
              />
            </label>
            <button type="button" className="wallet-create-btn" onClick={() => void executeTopup()} disabled={busyTopup}>
              {busyTopup ? 'Поповнюємо…' : 'Поповнити рахунок'}
            </button>
            <small>Віртуальні USDT у той самий журнал (EQUITY:TOPUP); повтор із тим самим ключем не подвоює суму.{status.topups_total_usdt && Number(status.topups_total_usdt) !== 0 ? ` Поповнено загалом: ${fmt(status.topups_total_usdt, 2)} USDT.` : ''}</small>
            {topupNote && <p className="wallet-result">{topupNote}</p>}
          </div>

          <div className="wallet-reset">
            <h3>Скидання віртуального рахунку</h3>
            <p className="wallet-note">
              Журнал буде закрито й архівовано поруч із поточним (файл не видаляється),
              усі позиції та історія зникнуть із гаманця, баланс стане нульовим.
              Далі рахунок створюється заново. Активні захисні/лімітні ордери та
              увімкнений paper-цикл блокують скидання.
            </p>
            <label className="wallet-check">
              <input
                type="checkbox"
                checked={resetConfirm}
                onChange={event => setResetConfirm(event.target.checked)}
              />
              <span>Розумію: усе в цьому гаманці буде скинуто (архів журналу збережеться)</span>
            </label>
            <button
              type="button"
              className="wallet-create-btn"
              onClick={() => void executeReset()}
              disabled={busyReset || !resetConfirm}
            >
              {busyReset ? 'Скидаємо…' : 'Скинути віртуальний рахунок'}
            </button>
          </div>

          {status.positions.length > 0 && (
            <div className="wallet-positions">
              <h3>Відкриті позиції</h3>
              {status.positions.map(position => {
                const order = orderFor(position.symbol);
                const pnl = positionPnl(position);
                return (
                  <div key={position.symbol} className="wallet-position">
                    {onOpenCoin ? <button type="button" className="coin-link wallet-position-symbol" onClick={() => onOpenCoin(position.symbol)} title="Відкрити графік монети">{position.symbol}</button> : <b>{position.symbol}</b>}
                    <span>{fmt(position.quantity, 8)} · середня ціна купівлі {position.average_cost_usdt ? fmtPrice(position.average_cost_usdt) : '—'}</span>
                    <span>собівартість ≈ {fmt(position.cost_usdt, 2)} USDT</span>
                    {pnl ? (
                      <span className={pnl.pct > 0 ? 'up' : pnl.pct < 0 ? 'down' : ''}>
                        {'зараз ≈ '}<span className="position-current-price">{fmtPrice(pnl.current)}</span>{' · '}
                        {pnl.usdt > 0 ? '+' : pnl.usdt < 0 ? '-' : ''}{fmt(Math.abs(pnl.usdt), 2)}{' USDT ('}
                        {pnl.pct > 0 ? '+' : pnl.pct < 0 ? '-' : ''}{fmt(Math.abs(pnl.pct), 2)}{'%)'}
                      </span>
                    ) : (
                      <span>поточна ціна: немає свіжих даних</span>
                    )}
                    <span>
                      {order
                        ? `стоп ${fmtPrice(order.stop_loss_price)} · тейк ${fmtPrice(order.take_profit_price)}`
                        : 'без захисного ордера'}
                    </span>
                    {order && (
                      <button
                        type="button"
                        className="wallet-position-cancel"
                        disabled={protBusy}
                        onClick={() => void cancelProtective(position.symbol)}
                      >
                        Скасувати SL/TP
                      </button>
                    )}
                    <button
                      type="button"
                      className="wallet-position-sellall"
                      disabled={tradeBusy}
                      onClick={() => void executeSellAll(position.symbol, position.quantity)}
                    >
                      Продати все
                    </button>
                  </div>
                );
              })}
            </div>
          )}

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
              <small>віртуальні комісії симуляції{status.bnb_fees_paid && Number(status.bnb_fees_paid) !== 0 ? ` · зокрема в BNB: ${fmt(status.bnb_fees_paid, 8)} BNB` : ''}</small>
            </div>
            <div className="wallet-metric">
              <span>Результат угод (до комісій)</span>
              <b>{`${fmt(status.realized_gross_pnl_usdt, 4)} USDT`}</b>
              <small>реалізований результат закритих угод</small>
            </div>
            <div className="wallet-metric">
              <span>Чистий результат закритих угод</span>
              <b>{`${fmt(status.net_trading_result_usdt, 4)} USDT`}</b>
              <small>після всіх комісій цих угод (купівлі й продажу); початковий баланс не входить{Number(status.buy_fees_open_usdt) !== 0 ? `; окремо комісії відкритих позицій: ${fmt(status.buy_fees_open_usdt, 4)} USDT (визнаються після закриття)` : ''}</small>
            </div>
            <div className="wallet-metric">
              <span>Комісія: актив оплати (FEE-001)</span>
              <b>{status.fee_payment_mode === 'BNB' ? 'BNB (зі знижкою)' : 'USDT'}</b>
              <small>BNB-режим списує комісію монетою BNB за свіжою ціною; за нестачі BNB — чесний відкат у базовий актив угоди</small>
              <span>
                <button type="button" className="data-guide-btn" aria-pressed={status.fee_payment_mode !== 'BNB'} onClick={() => void chooseFeeMode('USDT')}>USDT</button>
                <button type="button" className="data-guide-btn" aria-pressed={status.fee_payment_mode === 'BNB'} onClick={() => void chooseFeeMode('BNB')}>BNB</button>
              </span>
            </div>
          </div>

          <div className="wallet-protective">
            <h3>Захисний стоп / тейк (SL/TP)</h3>
            <p className="wallet-note">
              Якщо свіжий Bid перетне стоп-лос або тейк-профіт, програма продасть усю позицію
              за ринковою ціною. Перевірка спрацювання — при відкритті цієї сторінки, кожні
              30 секунд, поки сторінка відкрита, та кнопкою вручну. Стоп обмежує ризик
              позиції лімітом 0.5% від капіталу.
            </p>
            <div className="wallet-protective-row">
              <label className="wallet-trade-field">
                <span>Монета позиції</span>
                <select value={protSymbol} onChange={event => setProtSymbol(event.target.value)} aria-label="Монета для захисного ордера">
                  {status.positions.map(position => <option key={position.symbol} value={position.symbol}>{position.symbol}</option>)}
                </select>
              </label>
              <label className="wallet-trade-field">
                <span>Стоп-лос</span>
                <div className="wallet-stepper">
                  <input type="text" inputMode="decimal" value={protSl} onChange={event => setProtSl(event.target.value)} placeholder="необов'язково" aria-label="Ціна стоп-лосу" />
                  <button type="button" className="wallet-step-btn" aria-label="Зменшити стоп-лос захисного ордера на 0,5%" onClick={() => adjustPriceField(protSl, setProtSl, -0.5, prices[protSymbol]?.bid ?? prices[protSymbol]?.price)}>−</button>
                  <button type="button" className="wallet-step-btn" aria-label="Збільшити стоп-лос захисного ордера на 0,5%" onClick={() => adjustPriceField(protSl, setProtSl, 0.5, prices[protSymbol]?.bid ?? prices[protSymbol]?.price)}>+</button>
                </div>
              </label>
              <label className="wallet-trade-field">
                <span>Тейк-профіт</span>
                <div className="wallet-stepper">
                  <input type="text" inputMode="decimal" value={protTp} onChange={event => setProtTp(event.target.value)} placeholder="необов'язково" aria-label="Ціна тейк-профіту" />
                  <button type="button" className="wallet-step-btn" aria-label="Зменшити тейк-профіт захисного ордера на 0,5%" onClick={() => adjustPriceField(protTp, setProtTp, -0.5, prices[protSymbol]?.ask ?? prices[protSymbol]?.price)}>−</button>
                  <button type="button" className="wallet-step-btn" aria-label="Збільшити тейк-профіт захисного ордера на 0,5%" onClick={() => adjustPriceField(protTp, setProtTp, 0.5, prices[protSymbol]?.ask ?? prices[protSymbol]?.price)}>+</button>
                </div>
              </label>
              <button type="button" disabled={protBusy || status.positions.length === 0} onClick={() => void placeProtective()}>Встановити</button>
              <button type="button" disabled={protBusy || !orderFor(protSymbol)} onClick={() => void cancelProtective(protSymbol)}>Скасувати ордер</button>
              <button type="button" disabled={protBusy} onClick={() => void evaluateProtective()}>Перевірити спрацювання</button>
            </div>
            {status.positions.length === 0 && (
              <p className="wallet-note">Відкритих позицій немає — спочатку купіть монету.</p>
            )}
            {protLoadError && <p className="wallet-note">Захисні ордери недоступні: {protLoadError}</p>}
            {protNote && <p className="wallet-result">{protNote}</p>}
          </div>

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
              <div className="wallet-side-toggle" role="group" aria-label="Тип ордера">
                <button type="button" className={orderKind === 'market' ? 'active' : ''} onClick={() => setOrderKind('market')}>Ринковий</button>
                <button type="button" className={orderKind === 'limit' ? 'active' : ''} onClick={() => setOrderKind('limit')}>Лімітний</button>
              </div>
              <label className="wallet-trade-field">
                <span>Монета</span>
                <input type="text" list="wallet-trade-symbols" value={tradeSymbol} onChange={event => setTradeSymbol(event.target.value.toUpperCase())}
                  onBlur={() => {
                    const base = tradeSymbol.trim().toUpperCase();
                    if (!isTradeSymbol(base) && /^[A-Z0-9]{2,20}$/.test(base)
                      && tradeSymbols.includes(`${base}USDT`)) {
                      setTradeSymbol(`${base}USDT`);
                    }
                  }}
                  aria-label="Монета для угоди" placeholder="напр. PEPEUSDT" autoComplete="off" spellCheck={false}/>
                <datalist id="wallet-trade-symbols">{tradeSymbols.map(symbol => <option key={symbol} value={symbol}/>)}</datalist>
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
            {orderKind === 'limit' && (
              <div className="wallet-trade-row">
                <label className="wallet-trade-field">
                  <span>Лімітна ціна (за 1 монету, USDT)</span>
                  <input type="text" inputMode="decimal" value={limitPrice} onChange={event => setLimitPrice(event.target.value)} aria-label="Лімітна ціна ордера" placeholder="напр. 99000"/>
                </label>
                <p className="wallet-price-hint">
                  Купівля виконається, коли свіжий Ask ≤ вашої ціни; продаж — коли свіжий Bid ≥ ціни.
                  Виконання — саме за вашою ціною, комісія maker. Перевірка — одразу при постановці,
                  далі у фоні кожні ~30 с і кнопкою «Перевірити виконання» у списку ордерів нижче.
                  SL/TP привʼязуються лише до ринкової купівлі.
                </p>
              </div>
            )}
            {side === 'BUY' && orderKind === 'market' && (
              <>
                <div className="wallet-trade-row">
                  <label className="wallet-trade-field">
                    <span>Стоп-лос (необов'язково)</span>
                    <div className="wallet-stepper">
                      <input type="text" inputMode="decimal" value={buyStop} onChange={event => setBuyStop(event.target.value)} placeholder="необов'язково" aria-label="Стоп-лос для цієї купівлі" />
                      <button type="button" className="wallet-step-btn" aria-label="Зменшити стоп-лос на 0,5%" onClick={() => adjustPriceField(buyStop, setBuyStop, -0.5, prices[tradeSymbol]?.bid ?? prices[tradeSymbol]?.price)}>−</button>
                      <button type="button" className="wallet-step-btn" aria-label="Збільшити стоп-лос на 0,5%" onClick={() => adjustPriceField(buyStop, setBuyStop, 0.5, prices[tradeSymbol]?.bid ?? prices[tradeSymbol]?.price)}>+</button>
                    </div>
                  </label>
                  <label className="wallet-trade-field">
                    <span>Тейк-профіт (необов'язково)</span>
                    <div className="wallet-stepper">
                      <input type="text" inputMode="decimal" value={buyTp} onChange={event => setBuyTp(event.target.value)} placeholder="необов'язково" aria-label="Тейк-профіт для цієї купівлі" />
                      <button type="button" className="wallet-step-btn" aria-label="Зменшити тейк-профіт на 0,5%" onClick={() => adjustPriceField(buyTp, setBuyTp, -0.5, prices[tradeSymbol]?.ask ?? prices[tradeSymbol]?.price)}>−</button>
                      <button type="button" className="wallet-step-btn" aria-label="Збільшити тейк-профіт на 0,5%" onClick={() => adjustPriceField(buyTp, setBuyTp, 0.5, prices[tradeSymbol]?.ask ?? prices[tradeSymbol]?.price)}>+</button>
                    </div>
                  </label>
                </div>
                <div className="wallet-presets">
                  <span>Швидкий стоп від Bid:</span>
                  {[-0.5, -1, -2, -5].map(pct => (
                    <button type="button" key={pct} disabled={!prices[tradeSymbol]?.bid}
                      onClick={() => { const v = pctPrice(prices[tradeSymbol]?.bid, pct); if (v) setBuyStop(v); }}>{pct}%</button>
                  ))}
                  <span>Швидкий тейк від Ask:</span>
                  {[1, 2, 5, 10].map(pct => (
                    <button type="button" key={pct} disabled={!prices[tradeSymbol]?.ask}
                      onClick={() => { const v = pctPrice(prices[tradeSymbol]?.ask, pct); if (v) setBuyTp(v); }}>+{pct}%</button>
                  ))}
                </div>
                <p className="wallet-price-hint">
                  Стоп має бути нижче ціни купівлі, тейк — вище. Коли стоп у цій купівлі вказано,
                  ризик за ним не має перевищувати 0.5% капіталу, інакше модуль ризиків заблокує
                  купівлю. Без стоп-лосу ліміт 0.5% не застосовується: можлива втрата всієї суми
                  цієї купівлі (AUD-03, рішення продукту — ручні купівлі без стопа дозволено).
                  SL/TP тепер перевіряє фоновий цикл програми (AUD-01), а не лише ця сторінка.
                </p>
              </>
            )}
            <p className="wallet-price-hint">
              {prices[tradeSymbol]?.price ? (
                <>
                  Поточна ціна {tradeSymbol}: <b>{fmtPrice(prices[tradeSymbol].price)}</b>
                  {prices[tradeSymbol].bid && prices[tradeSymbol].ask
                    ? <> · Bid {fmtPrice(prices[tradeSymbol].bid)} · Ask {fmtPrice(prices[tradeSymbol].ask)}</>
                    : null}
                  {prices[tradeSymbol].status === 'TIME_UNVERIFIED'
                    ? ' — свіжа, придатна для угоди'
                    : ` (${freshnessLabel(prices[tradeSymbol])}; для угоди потрібна свіжа ціна)`}
                </>
              ) : 'Ціну зараз не отримано — виконання стане недоступним, доки Binance не відповість.'}
            </p>
            {side === 'SELL' && selectedPosition && (
              <p className="wallet-price-hint">
                На рахунку зараз: <b>{fmt(selectedPosition.quantity, 8)} {selectedPosition.symbol.replace('USDT', '')}</b>
                {prices[tradeSymbol]?.price ? <> (≈ {fmt(Number(selectedPosition.quantity) * Number(prices[tradeSymbol].price), 2)} USDT за поточною ціною)</> : null}.
                У полі «Кількість монети» вказуйте кількість монети, НЕ суму в USDT (наприклад, 0.1, а не 50).
              </p>
            )}
            <button type="button" className="wallet-create-btn" onClick={() => void executeTrade()} disabled={tradeBusy}>
              {tradeBusy ? (orderKind === 'limit' ? 'Ставимо…' : 'Виконуємо…')
                : orderKind === 'limit' ? 'Поставити лімітний'
                : side === 'BUY' ? 'Купити віртуально' : 'Продати віртуально'}
            </button>
            {side === 'SELL' && orderKind === 'market' && selectedPosition && (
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
            {tradeError && (
              <p className="wallet-trade-error">{tradeError}</p>
            )}
          </div>

          <div className="wallet-trade">
            <h3>Лімітні ордери (віртуально)</h3>
            <p className="wallet-note">
              Ордери стоять до перетину ринку з лімітною ціною; виконання — за свіжими котируваннями
              Binance, саме за вашою ціною, комісія maker. Активний ордер можна скасувати.
            </p>
            <div className="wallet-trade-row">
              <button type="button" disabled={limitBusy} onClick={() => void evaluateLimitOrders()}>Перевірити виконання</button>
              <button type="button" disabled={limitBusy} onClick={() => void loadLimitOrders()}>Оновити список</button>
            </div>
            {limitOrders.length === 0 && <p className="wallet-note">Лімітних ордерів ще немає.</p>}
            {limitOrders.map(order => (
              <p key={order.id} className="wallet-note">
                {order.side === 'BUY' ? 'Купівля' : 'Продаж'} {order.symbol} за {fmtPrice(order.limit_price)}
                {order.amount_usdt ? ` · ${fmt(order.amount_usdt, 2)} USDT` : ''}
                {order.quantity ? ` · ${fmt(order.quantity, 8)} ${order.symbol.replace('USDT', '')}` : ''}
                {' · '}<b>{order.status}</b>
                {order.status === 'FILLED' && order.fill_quantity ? ` · виконано ${fmt(order.fill_quantity, 8)}` : ''}
                {order.reason ? ` · ${order.reason}` : ''}
                {order.status === 'PLACED' && (
                  <> <button type="button" disabled={limitBusy} onClick={() => void cancelLimitOrder(order.id)}>Скасувати</button></>
                )}
              </p>
            ))}
            {limitNote && <p className="wallet-result">{limitNote}</p>}
          </div>

          {riskError && (
            <p className="wallet-note">Модуль ризиків недоступний: {riskError} Нові купівлі можуть бути заблоковані, поки це не виправлено.</p>
          )}
          {risk && (
            <div className="wallet-risk">
              <h3><ShieldCheck size={14} /> Керування ризиками</h3>
              <p className="wallet-note">
                Модуль може блокувати НОВІ купівлі при порушенні лімітів. Продаж і закриття
                позицій доступні завжди — захисні виходи не блокуються.
              </p>
              <div className="wallet-risk-rows">
                <div>
                  <span>Капітал</span>
                  <b>{risk.equity_usdt ? `${fmt(risk.equity_usdt, 2)} USDT` : '—'}</b>
                  <small>{equityBasisText(risk.equity_basis)}</small>
                </div>
                <div>
                  <span>Збиток сьогодні</span>
                  <b>{pctText(risk.daily_loss_fraction)} / {pctText(risk.config.daily_loss_limit_pct)}</b>
                  <small>денний ліміт збитку</small>
                </div>
                <div>
                  <span>Просадка від максимуму</span>
                  <b>{pctText(risk.drawdown_fraction)} / {pctText(risk.config.max_drawdown_pct)}</b>
                  <small>історичний максимум {risk.adjusted_high_water_mark_usdt ? `${fmt(risk.adjusted_high_water_mark_usdt, 2)} USDT` : '—'}</small>
                </div>
                <div>
                  <span>Відкриті позиції</span>
                  <b>{risk.open_positions_count} / {risk.config.max_positions}</b>
                  <small>нові монети понад ліміт не відкриваються</small>
                </div>
              </div>
              <div className="wallet-risk-pills">
                {riskBlockers(risk).length > 0 ? (
                  <span className="wallet-risk-pill blocked">
                    Зараз ліміти блокують нові купівлі: {riskBlockers(risk).join(' ')}
                  </span>
                ) : (
                  <span className="wallet-risk-pill">Входи дозволено</span>
                )}
              </div>
              {risk.entry_preview_note && (
                <p className="wallet-note">{risk.entry_preview_note}</p>
              )}
              <div className="wallet-risk-actions">
                <button
                  type="button"
                  disabled={riskBusy}
                  onClick={() => void runRiskAction(
                    risk.entries_stopped ? 'RESUME_ENTRIES' : 'STOP_ENTRIES',
                    risk.entries_stopped ? 'Входи відновлено.' : 'Нові входи зупинено. Продаж лишається доступним.',
                  )}
                >
                  {risk.entries_stopped ? 'Відновити входи' : 'Зупинити входи'}
                </button>
                <button
                  type="button"
                  disabled={riskBusy}
                  onClick={() => void runRiskAction(
                    risk.observation_mode ? 'OBSERVATION_OFF' : 'OBSERVATION_ON',
                    risk.observation_mode ? 'Режим спостереження вимкнено.' : 'Режим спостереження увімкнено: нові входи заборонено.',
                  )}
                >
                  {risk.observation_mode ? 'Вимкнути режим спостереження' : 'Режим спостереження'}
                </button>
                {!confirmCloseAll && (
                  <button
                    type="button"
                    className="wallet-risk-closeall"
                    disabled={riskBusy || status.positions.length === 0}
                    onClick={() => setConfirmCloseAll(true)}
                  >
                    Закрити всі позиції
                  </button>
                )}
                {confirmCloseAll && (
                  <>
                    <span>Продати ВСІ відкриті позиції за ринковою ціною?</span>
                    <button type="button" className="wallet-risk-closeall" disabled={riskBusy} onClick={() => void closeAllPositions()}>
                      Так, закрити все
                    </button>
                    <button type="button" disabled={riskBusy} onClick={() => setConfirmCloseAll(false)}>Скасувати</button>
                  </>
                )}
              </div>
              <div className="wallet-risk-settings">
                <label>
                  <span>Ризик на угоду (частка)</span>
                  <input type="text" inputMode="decimal" value={riskPct} onChange={event => setRiskPct(event.target.value)} aria-label="Ризик на угоду, частка капіталу" />
                </label>
                <label>
                  <span>Денний ліміт збитку (частка)</span>
                  <input type="text" inputMode="decimal" value={dailyPct} onChange={event => setDailyPct(event.target.value)} aria-label="Денний ліміт збитку, частка капіталу" />
                </label>
                <label>
                  <span>Максимальна просадка (частка)</span>
                  <input type="text" inputMode="decimal" value={drawdownPct} onChange={event => setDrawdownPct(event.target.value)} aria-label="Максимальна просадка, частка капіталу" />
                </label>
                <label>
                  <span>Макс. одночасних позицій</span>
                  <input type="text" inputMode="numeric" value={maxPos} onChange={event => setMaxPos(event.target.value)} aria-label="Максимум одночасних позицій" />
                </label>
                <label>
                  <span>Мін. обсяг 24г пари (USDT; 0 = без гейта ліквідності)</span>
                  <input type="text" inputMode="decimal" value={minVolume} onChange={event => setMinVolume(event.target.value)} aria-label="Мінімальний 24-годинний обсяг у котирувальній валюті для нового входу" />
                </label>
                <label>
                  <span>Поріг кореляції (0 = без гейта; типово 0.8)</span>
                  <input type="text" inputMode="decimal" value={corrThreshold} onChange={event => setCorrThreshold(event.target.value)} aria-label="Поріг кореляції з відкритими позиціями для нового входу" />
                </label>
                <label>
                  <span>Макс. корельованих відкритих позицій (0 = без гейта)</span>
                  <input type="text" inputMode="numeric" value={maxCorr} onChange={event => setMaxCorr(event.target.value)} aria-label="Максимум уже відкритих позицій, сильно корельованих із кандидатом" />
                </label>
                <button type="button" disabled={riskBusy} onClick={() => void saveRiskSettings()}>Зберегти ліміти</button>
              </div>
              <p className="wallet-note">
                Частки: 0.005 = 0.5%, 0.02 = 2%, 0.10 = 10%. Ризик на угоду рахується від відстані
                до стоп-лосу, коли стоп встановлено (при купівлі або окремим SL/TP вище).
                Кореляція рахується за історією 1m (останні до 200 спільних свічок, мінімум 50);
                без неї новий вхід при відкритих позиціях гейт блокує — зберіть історію
                на сторінці «Стан системи».
              </p>
              {riskNote && <p className="wallet-result">{riskNote}</p>}
            </div>
          )}

          <p className="wallet-note">
            Баланс і позиції відновлюються з фінансового журналу при кожному запуску; перед
            кожною зміною програма зберігає резервну копію журналу.
          </p>
          <RecoverySection />
          <EnvironmentsSection />
          <OrdersSection />
          <PaperCycleSection />
          <div className="wallet-backups">
            <h3>Резервні копії журналу</h3>
            <p className="wallet-price-hint">
              Відновлення повертає журнал до стану копії: спершу копія перевіряється,
              поточний стан зберігається страхувальною копією. Новіші угоди після копії зникнуть.
            </p>
            <button type="button" className="refresh-button" onClick={() => void (async () => {
              try { setSnapshots((await api.walletSnapshots()).snapshots); }
              catch (cause) { setRestoreNote(errorText(cause, 'Не вдалося отримати список копій.')); }
            })()}>
              <RefreshCw size={14} /> {snapshots ? 'Оновити список копій' : 'Показати копії'}
            </button>
            {snapshots && (snapshots.length === 0
              ? <p className="wallet-note">Копій іще немає.</p>
              : snapshots.slice(0, 8).map(item => (
                <div key={item.name} className="wallet-protective-row">
                  <span>{item.name.replace('spot-paper-', '').replace('.sqlite3', '')} · {(item.bytes / 1024).toFixed(1)} КБ</span>
                  <button type="button" disabled={restoreBusy !== null} onClick={() => void (async () => {
                    if (!window.confirm(`Відновити журнал із копії ${item.name}? Поточний стан теж збережеться копією.`)) return;
                    setRestoreBusy(item.name); setRestoreNote(null);
                    try {
                      const restored = await api.walletRestore(item.name);
                      setRestoreNote(`Відновлено зі стану ${restored.restored_from}; страхувальна копія поточного стану: ${restored.safety_backup}.`);
                      await load(); void loadPrices(); void loadRisk(); void loadProtective();
                      setSnapshots((await api.walletSnapshots()).snapshots);
                    } catch (cause) {
                      setRestoreNote(errorText(cause, 'Відновлення не вдалося; журнал не змінено.'));
                    } finally { setRestoreBusy(null); }
                  })()}>
                    {restoreBusy === item.name ? 'Відновлюємо…' : 'Відновити'}
                  </button>
                </div>
              )))}
            {restoreNote && <p className="wallet-result">{restoreNote}</p>}
          </div>
          <button type="button" className="refresh-button" onClick={() => { void load(); void loadPrices(); }} disabled={loading}>
            <RefreshCw size={15} className={loading ? 'spin' : ''} /> Оновити баланс
          </button>
        </>
      )}
    </section>
  );
}
