import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { AlertCircle, RefreshCw } from 'lucide-react';
import { api, fmt, type TradeRecord } from '../lib/api';
import { fmtPrice } from '../lib/presentation';

type ResultFilter = 'ALL' | 'PROFIT' | 'LOSS';

function signedUsdt(value: string | null): string {
  if (value === null) return '—';
  const amount = Number(value);
  if (!Number.isFinite(amount)) return '—';
  const sign = amount > 0 ? '+' : amount < 0 ? '-' : '';
  return `${sign}${fmt(Math.abs(amount), 2)} USDT`;
}

function signedPct(value: string | null): string {
  if (value === null) return '—';
  const amount = Number(value);
  if (!Number.isFinite(amount)) return '—';
  const sign = amount > 0 ? '+' : amount < 0 ? '-' : '';
  return `${sign}${fmt(Math.abs(amount), 2)}%`;
}

function pnlClass(value: string | null): string {
  if (value === null) return '';
  const amount = Number(value);
  return amount > 0 ? 'up' : amount < 0 ? 'down' : '';
}

function timeLabel(iso: string): string {
  const date = new Date(iso);
  if (!Number.isFinite(date.getTime())) return '—';
  return new Intl.DateTimeFormat('uk-UA', {
    timeZone: 'Europe/Kyiv', day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit',
  }).format(date);
}

/** Журнал віртуальних угод: плюс/мінус по кожному продажу + відсоток від ціни входу. */
export function TradeHistoryPanel({onOpenCoin}: {onOpenCoin?: (symbol: string) => void} = {}) {
  const [trades, setTrades] = useState<TradeRecord[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [filter, setFilter] = useState<ResultFilter>('ALL');
  // DIAG-001r (0.2.88): таблиця рендериться порціями по 20 (як огляд монет
  // і реєстр експериментів) — тисячі рядків одразу гальмували сторінку.
  const [visibleCount, setVisibleCount] = useState(20);
  const sentinelRef = useRef<HTMLDivElement | null>(null);

  const load = useCallback(async () => {
    try {
      const data = await api.walletTrades();
      setTrades(data.trades);
      setError(null);
    } catch (cause) {
      setError(cause instanceof Error && cause.message.trim()
        ? cause.message
        : 'Не вдалося прочитати історію угод. Запустіть програму через START.bat.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const summary = useMemo(() => {
    const sells = trades.filter(trade => trade.side === 'SELL' && trade.realized_net_pnl_usdt !== null);
    const wins = sells.filter(trade => Number(trade.realized_net_pnl_usdt) > 0);
    const losses = sells.filter(trade => Number(trade.realized_net_pnl_usdt) < 0);
    const totalNet = sells.reduce((sum, trade) => sum + Number(trade.realized_net_pnl_usdt), 0);
    const winRate = sells.length ? (wins.length / sells.length) * 100 : null;
    return { sells: sells.length, wins: wins.length, losses: losses.length, totalNet, winRate };
  }, [trades]);

  useEffect(() => { setVisibleCount(20); }, [trades, filter]);

  const bySymbol = useMemo(() => {
    const totals = new Map<string, { sells: number; net: number; basis: number }>();
    for (const trade of trades) {
      if (trade.side !== 'SELL' || trade.realized_net_pnl_usdt === null) continue;
      const entry = totals.get(trade.symbol) ?? { sells: 0, net: 0, basis: 0 };
      entry.sells += 1;
      entry.net += Number(trade.realized_net_pnl_usdt);
      entry.basis += Number(trade.cost_basis_released_usdt ?? 0);
      totals.set(trade.symbol, entry);
    }
    return [...totals.entries()]
      .map(([symbol, entry]) => ({ symbol, ...entry, pct: entry.basis > 0 ? (entry.net / entry.basis) * 100 : null }))
      .sort((a, b) => b.net - a.net);
  }, [trades]);

  const visible = useMemo(() => {
    if (filter === 'ALL') return trades;
    return trades.filter(trade => {
      if (trade.side !== 'SELL' || trade.realized_net_pnl_usdt === null) return false;
      const amount = Number(trade.realized_net_pnl_usdt);
      return filter === 'PROFIT' ? amount > 0 : amount < 0;
    });
  }, [trades, filter]);

  useEffect(() => {
    const node = sentinelRef.current;
    if (!node) return;
    const loadMore = () => setVisibleCount(count => visible.length ? Math.min(count + 20, visible.length) : count);
    let observer: IntersectionObserver | null = null;
    if (typeof IntersectionObserver !== 'undefined') {
      observer = new IntersectionObserver(entries => {
        if (entries.some(entry => entry.isIntersecting)) loadMore();
      }, {rootMargin: '0px'});
      observer.observe(node);
    }
    const onScrollOrWheel = () => {
      const rect = node.getBoundingClientRect();
      if (rect.top <= window.innerHeight) loadMore();
    };
    window.addEventListener('wheel', onScrollOrWheel, {capture: true, passive: true});
    window.addEventListener('scroll', onScrollOrWheel, {capture: true, passive: true});
    window.addEventListener('resize', onScrollOrWheel, {passive: true});
    return () => {
      observer?.disconnect();
      window.removeEventListener('wheel', onScrollOrWheel, {capture: true});
      window.removeEventListener('scroll', onScrollOrWheel, {capture: true});
      window.removeEventListener('resize', onScrollOrWheel);
    };
  }, [visible.length, visibleCount]);

  const filterButton = (value: ResultFilter, label: string) => (
    <button
      type="button"
      className={filter === value ? 'active' : ''}
      aria-pressed={filter === value}
      onClick={() => setFilter(value)}
    >{label}</button>
  );

  return (
    <div className="panel trade-history-panel">
      <div className="panel-head compact">
        <div>
          <h2>Історія операцій</h2>
          <p>Кожна віртуальна купівля/продаж із журналу гаманця. Результат продажу — чистий: після комісії продажу і розподіленої частки вхідної комісії; відсоток — від собівартості разом із цією часткою.</p>
        </div>
        <button type="button" className="text-button" onClick={() => void load()}>
          <RefreshCw size={13}/> Оновити
        </button>
      </div>

      {error && (
        <div className="error-note" role="alert">
          <AlertCircle size={17}/>
          <div><b>Історію не завантажено</b><span>{error}</span></div>
        </div>
      )}

      {loading ? (
        <p className="wallet-note">Завантажуємо історію угод…</p>
      ) : trades.length === 0 ? (
        <p className="wallet-note">Ще немає жодної угоди. Купіть щось на сторінці «Віртуальний гаманець» — тут з’явиться запис із результатом.</p>
      ) : (
        <>
          <div className="th-summary">
            <div className="wallet-metric">
              <span>Продажів із результатом</span>
              <b>{summary.sells}</b>
              <small>угод у журналі: {trades.length}</small>
            </div>
            <div className="wallet-metric">
              <span>Прибуткових</span>
              <b className="up">{summary.wins}{summary.winRate !== null ? ` · ${fmt(summary.winRate, 1)}%` : ''}</b>
              <small>успішних із {summary.sells}</small>
            </div>
            <div className="wallet-metric">
              <span>Збиткових</span>
              <b className="down">{summary.losses}</b>
              <small>продажів у мінус</small>
            </div>
            <div className="wallet-metric">
              <span>Сумарний чистий результат</span>
              <b className={summary.totalNet > 0 ? 'up' : summary.totalNet < 0 ? 'down' : ''}>
                {`${summary.totalNet > 0 ? '+' : summary.totalNet < 0 ? '-' : ''}${fmt(Math.abs(summary.totalNet), 2)} USDT`}
              </b>
              <small>після комісій, без відкритих позицій</small>
            </div>
          </div>

          <div className="th-filter" role="group" aria-label="Фільтр за результатом">
            {filterButton('ALL', 'Усі угоди')}
            {filterButton('PROFIT', 'Тільки плюси')}
            {filterButton('LOSS', 'Тільки мінуси')}
          </div>

          {visible.length === 0 ? (
            <p className="wallet-note">Немає угод із таким результатом.</p>
          ) : (
            <>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>ЧАС</th><th>МОНЕТА</th><th>СТОРОНА</th><th>ЦІНА</th><th>КІЛЬКІСТЬ</th>
                    <th>СУМА</th><th>КОМІСІЯ</th><th>РЕЗУЛЬТАТ</th><th>РЕЗУЛЬТАТ, % ВІД ВХОДУ</th>
                  </tr>
                </thead>
                <tbody>
                  {visible.slice(0, visibleCount).map((trade, index) => (
                    <tr key={`${trade.idempotency_key}-${index}`}>
                      <td>{timeLabel(trade.created_at)}</td>
                      <td>{onOpenCoin ? <button type="button" className="coin-link" onClick={() => onOpenCoin(trade.symbol)} title="Відкрити графік монети">{trade.symbol}</button> : <b>{trade.symbol}</b>}</td>
                      <td className={trade.side === 'BUY' ? 'up' : 'down'}>{trade.side === 'BUY' ? 'Купівля' : 'Продаж'}</td>
                      <td>{fmtPrice(trade.price)}</td>
                      <td>{fmt(trade.quantity, 8)}</td>
                      <td>{fmt(trade.gross_notional_usdt, 2)} USDT</td>
                      <td title={trade.fee_asset === 'BNB' ? `еквівалент ${fmt(trade.fee_usdt, 4)} USDT` : undefined}>{trade.fee_asset === 'BNB' ? `${fmt(trade.fee_bnb ?? '0', 8)} BNB` : trade.fee_asset === 'BASE' ? `${fmt(trade.fee_base ?? '0', 8)} ${trade.symbol.replace(/USDT$/, '')}` : `${fmt(trade.fee_usdt, 4)} USDT`}</td>
                      <td className={pnlClass(trade.realized_net_pnl_usdt)}>{signedUsdt(trade.realized_net_pnl_usdt)}</td>
                      <td className={pnlClass(trade.realized_pnl_pct)}>{signedPct(trade.realized_pnl_pct)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div ref={sentinelRef} className="table-sentinel" aria-hidden="true" />
            <div className="table-more-row">
              {visibleCount < visible.length && (
                <button type="button" className="text-button" onClick={() => setVisibleCount(count => Math.min(count + 20, visible.length))}>
                  Показати ще · залишилось {visible.length - visibleCount}
                </button>
              )}
              <span>{`Показано ${Math.min(visibleCount, visible.length)} з ${visible.length}${visibleCount < visible.length ? ' · крутіть коліщатком униз — підвантажиться ще' : ''}`}</span>
            </div>
            </>
          )}

          {bySymbol.length > 0 && (
            <div className="th-by-symbol">
              <h3>Результат за монетами (що краще працює)</h3>
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr><th>МОНЕТА</th><th>ПРОДАЖІВ</th><th>ЧИСТИЙ РЕЗУЛЬТАТ</th><th>% ВІД СОБІВАРТОСТІ</th></tr>
                  </thead>
                  <tbody>
                    {bySymbol.map(row => (
                      <tr key={row.symbol}>
                        <td>{onOpenCoin ? <button type="button" className="coin-link" onClick={() => onOpenCoin(row.symbol)} title="Відкрити графік монети">{row.symbol}</button> : <b>{row.symbol}</b>}</td>
                        <td>{row.sells}</td>
                        <td className={row.net > 0 ? 'up' : row.net < 0 ? 'down' : ''}>
                          {`${row.net > 0 ? '+' : row.net < 0 ? '-' : ''}${fmt(Math.abs(row.net), 2)} USDT`}
                        </td>
                        <td className={row.pct === null ? '' : row.pct > 0 ? 'up' : row.pct < 0 ? 'down' : ''}>
                          {row.pct === null ? '—' : `${row.pct > 0 ? '+' : row.pct < 0 ? '-' : ''}${fmt(Math.abs(row.pct), 2)}%`}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </>
      )}
    </div>
  );
}
