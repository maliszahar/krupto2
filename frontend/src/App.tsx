import { useCallback, useEffect, useMemo, useState, type CSSProperties, type ReactNode } from 'react';
import { Activity, AlertCircle, CircleHelp, BookOpen, Check, Clock3, Cpu, Database, ExternalLink, Gauge, HardDrive, HelpCircle, LayoutDashboard, LineChart, Menu, RefreshCw, Search, ShieldCheck, Sparkles, Wifi, X } from 'lucide-react';
import { MarketChart } from './components/MarketChart';
import { api, fmt, type Candle, type Price, type SystemStatus } from './lib/api';

const coins = [
  {symbol:'BTCUSDT', name:'Bitcoin', ticker:'BTC', color:'#f7931a', icon:'₿'},
  {symbol:'ETHUSDT', name:'Ethereum', ticker:'ETH', color:'#8b9eff', icon:'◆'},
  {symbol:'SOLUSDT', name:'Solana', ticker:'SOL', color:'#a785ff', icon:'◎'},
  {symbol:'BNBUSDT', name:'BNB', ticker:'BNB', color:'#f3ba2f', icon:'⬡'},
  {symbol:'XRPUSDT', name:'XRP', ticker:'XRP', color:'#dce3eb', icon:'✕'},
];
const menuItems = [
  {label:'ОГЛЯД', items:[['Панель керування',LayoutDashboard],['Ринок зараз',LineChart],['Сканер монет',Search]]},
  {label:'ВІРТУАЛЬНА ТОРГІВЛЯ', items:[['Віртуальний гаманець',ShieldCheck],['Історія операцій',Database]]},
  {label:'ДОСЛІДЖЕННЯ', items:[['Статистика монет',Activity],['Навчання ШІ',Sparkles]]},
] as const;
const intervals = ['1m','5m','15m','1h','4h','1d'];
const intervalLabels:Record<string,string> = {'1m':'1хв','5m':'5хв','15m':'15хв','1h':'1год','4h':'4год','1d':'1д'};

function money(value:string|undefined, digits=2) { return value ? `$${fmt(value,digits)}` : '—'; }
function KyivClock() {
  const [now,setNow]=useState(new Date());
  useEffect(()=>{const id=setInterval(()=>setNow(new Date()),1000); return ()=>clearInterval(id)},[]);
  return <span>{new Intl.DateTimeFormat('uk-UA',{timeZone:'Europe/Kyiv',hour:'2-digit',minute:'2-digit',second:'2-digit'}).format(now)} <small>КИЇВ</small></span>;
}

export default function App() {
  const [activeSymbol,setActiveSymbol]=useState('BTCUSDT');
  const [interval,setIntervalValue]=useState('1m');
  const [prices,setPrices]=useState<Record<string,Price>>({});
  const [candles,setCandles]=useState<Candle[]>([]);
  const [system,setSystem]=useState<SystemStatus|null>(null);
  const [connection,setConnection]=useState<'loading'|'live'|'error'>('loading');
  const [error,setError]=useState('');
  const [help,setHelp]=useState(false);
  const [activePage,setActivePage]=useState('Панель керування');
  const [sidebarOpen,setSidebarOpen]=useState(true);
  const [lastUpdated,setLastUpdated]=useState<Date|null>(null);
  const [refreshing,setRefreshing]=useState(false);

  const loadPrices=useCallback(async()=>{
    setRefreshing(true);
    const results=await Promise.allSettled(coins.map(c=>api.price(c.symbol)));
    const next:Record<string,Price>={}; let failures=0;
    const failedSymbols:string[]=[];
    results.forEach((r,i)=>{if(r.status==='fulfilled') next[coins[i].symbol]=r.value; else {failures++;failedSymbols.push(coins[i].symbol)}});
    setPrices(prev=>{
      const stale:Record<string,Price>={};
      for(const symbol of failedSymbols){const old=prev[symbol];if(old){const age=Math.max(0,(Date.now()-Date.parse(old.received_at))/1000);stale[symbol]={...old,status:'STALE',age_seconds:Number.isFinite(age)?Math.round(age*10)/10:old.age_seconds};}}
      return {...prev,...stale,...next};
    });
    const gotLiveData=Object.values(next).some(p=>p.status==='LIVE');
    if(gotLiveData){setConnection('live');setError('');setLastUpdated(new Date())}
    else {setConnection('error');setError('Binance не відповідає. Якщо дані залишилися на екрані, вони можуть бути застарілими.')}
    setRefreshing(false);
  },[]);

  const loadCandles=useCallback(async()=>{
    try { const response=await api.candles(activeSymbol,interval); setCandles(response.candles); }
    catch { setCandles([]); }
  },[activeSymbol,interval]);

  useEffect(()=>{void loadPrices(); void loadCandles(); void api.system().then(setSystem).catch(()=>setSystem(null));
    const priceTimer=setInterval(()=>void loadPrices(),5000);
    const candleTimer=setInterval(()=>void loadCandles(),15000);
    const systemTimer=setInterval(()=>void api.system().then(setSystem).catch(()=>{}),10000);
    return ()=>{clearInterval(priceTimer);clearInterval(candleTimer);clearInterval(systemTimer)};
  },[loadPrices,loadCandles]);

  const selected=prices[activeSymbol];
  const coin=coins.find(c=>c.symbol===activeSymbol)!;
  const sortedCoins=useMemo(()=>coins,[ ]);
  const isStale=selected?.status==='STALE';

  return <div className="app-shell">
    <aside className={`sidebar ${sidebarOpen?'':'collapsed'}`}>
      <div className="brand"><div className="brand-mark"><Activity size={19}/></div>{sidebarOpen&&<div className="brand-copy"><b>CRYPTO<span>AI</span></b><small>SCALPER PRO</small></div>}<button className="sidebar-toggle" onClick={()=>setSidebarOpen(!sidebarOpen)} aria-label="Згорнути меню"><Menu size={17}/></button></div>
      <div className="demo-indicator"><span className="pulse-dot"/>{sidebarOpen&&<><span>РЕЖИМ СПОСТЕРЕЖЕННЯ</span><CircleHelp size={14} onClick={()=>setHelp(true)}/></>}</div>
      <nav>{menuItems.map(section=><div className="nav-section" key={section.label}>{sidebarOpen&&<div className="nav-label">{section.label}</div>}{section.items.map(([label,Icon])=><button key={label} className={`nav-item ${activePage===label?'selected':''}`} onClick={()=>setActivePage(label)} title={sidebarOpen?'':label}><Icon size={17}/>{sidebarOpen&&<span>{label}</span>}{activePage===label&&sidebarOpen&&<i/>}</button>)}</div>)}</nav>
      <div className="sidebar-bottom"><div className="safety-card"><ShieldCheck size={17}/>{sidebarOpen&&<div><b>Торгівля вимкнена</b><small>Тільки публічні дані</small></div>}</div><button className="nav-item help-link" onClick={()=>setHelp(true)}><BookOpen size={17}/>{sidebarOpen&&<span>Проста інструкція</span>}</button><div className="version">{sidebarOpen?'Версія 0.1.0 · ранній доступ':'0.1'}</div></div>
    </aside>

    <main className="main-area">
      <header className="topbar"><div className="crumb"><span>ПАНЕЛЬ</span><b>/</b>{activePage.toUpperCase()}</div><div className="top-right"><div className={`connection ${connection}`}><span className="pulse-dot"/>{connection==='live'?'BINANCE ПІДКЛЮЧЕНО':connection==='loading'?'ПІДКЛЮЧАЄМОСЬ…':'НЕМАЄ ЗВ’ЯЗКУ'}</div><div className="clock"><Clock3 size={15}/><KyivClock/></div><button className="icon-btn" onClick={()=>setHelp(true)} aria-label="Допомога"><HelpCircle size={18}/></button><div className="avatar">К</div></div></header>
      <div className="workspace">
        <section className="page-heading"><div><div className="eyebrow"><span className="eyebrow-line"/>ВАША КРИПТОПАНЕЛЬ</div><h1>Доброго дня <span className="wave">✦</span></h1><p>Ось що відбувається на ринку. Поки що ми лише спостерігаємо.</p></div><button className="refresh-button" onClick={()=>void loadPrices()} disabled={refreshing}><RefreshCw size={15} className={refreshing?'spin':''}/>Оновити дані</button></section>
        <div className="safety-banner"><div className="safety-shield"><ShieldCheck size={19}/></div><div><b>ВІРТУАЛЬНА ПЛАТФОРМА — РЕАЛЬНІ КОШТИ НЕ ВИКОРИСТОВУЮТЬСЯ</b><span>Зараз програма лише читає відкриті ринкові дані. Вона не може розміщувати біржові ордери.</span></div><span className="banner-tag">БЕЗПЕЧНИЙ РЕЖИМ</span></div>

        {activePage!=='Панель керування'&&<div className="coming-notice"><div className="notice-icon"><Sparkles size={18}/></div><div><b>Цей розділ ще готується</b><p>Поки доступні огляд ринку та графік. Інші інструменти з'являтимуться після перевірки безпеки та точності.</p></div><button onClick={()=>setActivePage('Панель керування')}>Повернутися до огляду</button></div>}

        <section className="market-overview"><div className="section-head"><div><h2>Ринок зараз</h2><p>П’ять основних монет · оновлення кожні 5 секунд</p></div><div className="live-label"><span className="pulse-dot"/>{connection==='live'?'ЖИВІ ДАНІ':connection==='loading'?'ЗАВАНТАЖЕННЯ':'ОЧІКУЄМО'}</div></div>
          {connection==='error'&&!Object.keys(prices).length&&<div className="error-note"><AlertCircle size={17}/><div><b>Дані наразі недоступні</b><span>{error || 'Перевірте підключення до інтернету. Ціни не замінюються демонстраційними.'}</span></div><button onClick={()=>void loadPrices()}>Спробувати знову</button></div>}
          <div className="coin-grid">{sortedCoins.map(c=>{const p=prices[c.symbol];const positive=Number(p?.change_24h_pct)>=0;const active=c.symbol===activeSymbol;return <button key={c.symbol} onClick={()=>setActiveSymbol(c.symbol)} className={`coin-card ${active?'active':''}`} style={{'--coin-color':c.color} as CSSProperties}><div className="coin-top"><div className="coin-identity"><span className="coin-icon">{c.icon}</span><div><b>{c.ticker}<i>/USDT</i></b><small>{c.name}</small></div></div><span className={`change ${positive?'up':'down'}`}>{p?(positive?'+':'')+fmt(p.change_24h_pct,2)+'%':'—'}</span></div><div className="coin-price">{p?money(p.price,Number(p.price)<1?5:2):'—'}</div><div className="coin-footer"><span>Обсяг 24г <b>{p?fmt(p.quote_volume_24h,0)+' USDT':'—'}</b></span><span className="mini-spark">{[10,15,9,18,12,21,15,24,17,27].map((h,i)=><i key={i} style={{height:h,opacity:.4+i*.055}}/>)}</span></div></button>})}</div>
        </section>

        <section className="content-grid"><div className="panel chart-panel"><div className="panel-head"><div className="asset-title"><span className="chart-coin" style={{background:coin.color}}>{coin.icon}</span><div><h2>{coin.name} <small>{coin.ticker}/USDT</small></h2><div className="chart-current">{selected?money(selected.price,Number(selected.price)<1?5:2):'—'} {selected&&<span className={Number(selected.change_24h_pct)>=0?'up':'down'}>{Number(selected.change_24h_pct)>=0?'+':''}{fmt(selected.change_24h_pct,2)}%</span>}</div></div></div><div className="chart-actions">{intervals.map(i=><button key={i} className={interval===i?'active':''} onClick={()=>setIntervalValue(i)}>{intervalLabels[i]}</button>)}</div></div>
            {isStale&&<div className="stale-note"><AlertCircle size={14}/>Дані застаріли ({selected.age_seconds} с). Не використовуйте для рішень.</div>}
            <MarketChart candles={candles}/>
            <div className="chart-legend"><span><i className="legend-blue"/>Ціна закриття</span><span>Джерело: Binance Spot</span>{lastUpdated&&<span>Оновлено {lastUpdated.toLocaleTimeString('uk-UA',{hour:'2-digit',minute:'2-digit',second:'2-digit'})}</span>}</div>
          </div>
          <div className="panel quote-panel"><div className="panel-head compact"><div><h2>Коротко про ціну</h2><p>Простими словами: ціна купівлі та продажу</p></div><span className="info-pill"><Wifi size={13}/> SPOT</span></div>
            <div className="quote-values"><div className="quote-value"><span>Покупці готові купити за</span><b className="bid">{selected?money(selected.bid,Number(selected.bid)<1?5:3):'—'}</b><small>Bid · найвища ціна покупця</small></div><div className="quote-value"><span>Продавці готові продати за</span><b className="ask">{selected?money(selected.ask,Number(selected.ask)<1?5:3):'—'}</b><small>Ask · найнижча ціна продавця</small></div></div>
            <div className="spread-box"><div><span>Різниця між цінами</span><CircleHelp size={13} onClick={()=>setHelp(true)}/></div><b>{selected?money(selected.spread,Number(selected.spread)<1?6:4):'—'}</b><small>{selected?fmt(selected.spread_bps,2)+' базисних пунктів':'Bid − Ask'}</small></div>
            <div className="high-low"><div><span>Найвища ціна за добу</span><b>{selected?money(selected.high_24h,Number(selected.high_24h)<1?5:2):'—'}</b></div><div><span>Найнижча ціна за добу</span><b>{selected?money(selected.low_24h,Number(selected.low_24h)<1?5:2):'—'}</b></div></div>
            <div className="plain-tip"><span className="tip-spark">✦</span><p><b>Підказка:</b> різниця Bid та Ask — це не комісія. Це проміжок між ціною покупця і продавця.</p></div>
          </div></section>

        <section className="bottom-grid"><div className="panel table-panel"><div className="panel-head compact"><div><h2>Огляд монет</h2><p>Натисніть на монету, щоб змінити графік</p></div><button className="text-button" onClick={()=>setActivePage('Сканер монет')}>Детальніше <ExternalLink size={13}/></button></div><div className="table-wrap"><table><thead><tr><th>МОНЕТА</th><th>ОСТАННЯ ЦІНА</th><th>ЗМІНА ЗА ДОБУ</th><th>ОБСЯГ 24Г</th><th>СТАН ДАНИХ</th></tr></thead><tbody>{coins.map(c=>{const p=prices[c.symbol];return <tr key={c.symbol} onClick={()=>setActiveSymbol(c.symbol)}><td><span className="table-coin" style={{color:c.color}}>{c.icon}</span><b>{c.ticker}</b><small>{c.name}</small></td><td>{p?money(p.price,Number(p.price)<1?5:2):'—'}</td><td className={p?(Number(p.change_24h_pct)>=0?'up':'down'):''}>{p?(Number(p.change_24h_pct)>=0?'+':'')+fmt(p.change_24h_pct,2)+'%':'—'}</td><td>{p?fmt(p.quote_volume_24h,0)+' USDT':'—'}</td><td><span className={`data-status ${p?.status==='LIVE'?'ok':p?.status==='STALE'?'stale':'off'}`}><i/>{p?.status==='LIVE'?'Актуальні':p?.status==='STALE'?'Застарілі':'Немає даних'}</span></td></tr>})}</tbody></table></div></div>
          <div className="panel system-panel"><div className="panel-head compact"><div><h2>Стан системи</h2><p>Ваш комп’ютер і підключення</p></div><span className="status-check"><Check size={13}/></span></div><div className="system-metrics"><Metric icon={<Cpu size={15}/>} label="Процесор" value={system?.cpu_percent!=null?fmt(system.cpu_percent,0)+'%':'—'} detail="використання"/><Metric icon={<Gauge size={15}/>} label="Пам’ять" value={system?.ram_used_gb!=null?fmt(system.ram_used_gb,1)+' ГБ':'—'} detail={system?.ram_total_gb?`із ${fmt(system.ram_total_gb,0)} ГБ`: 'не визначено'}/><Metric icon={<HardDrive size={15}/>} label="Вільне місце" value={system?.disk_free_gb!=null?fmt(system.disk_free_gb,1)+' ГБ':'—'} detail="на диску з програмою"/><Metric icon={<Wifi size={15}/>} label="Binance" value={connection==='live'?'Зв’язок є':connection==='loading'?'Перевірка':'Немає зв’язку'} detail="публічні дані"/></div><div className="gpu-note"><span className="gpu-icon">▰</span><span>Відеокарта / GPU</span><b>{system?.gpu||'Не перевірено'}</b></div></div></section>
        <footer className="footer"><span>Crypto AI Scalper Pro <b>0.1.0</b></span><span>Дані для дослідження, не фінансова порада.</span><button onClick={()=>setHelp(true)}>Як користуватися?</button></footer>
      </div>
    </main>
    {help&&<div className="modal-backdrop" onClick={()=>setHelp(false)}><section className="help-modal" onClick={e=>e.stopPropagation()}><button className="modal-close" onClick={()=>setHelp(false)}><X size={18}/></button><div className="modal-icon"><BookOpen size={22}/></div><div className="eyebrow">ПОЯСНЮЄМО ПРОСТО</div><h2>Перша прогулянка програмою</h2><p className="modal-intro">Це інструмент, який показує ринок. Він не бере ваші гроші й не може торгувати на біржі.</p><div className="help-steps"><HelpStep n="1" title="Виберіть монету" text="Натисніть на картку BTC, ETH, SOL, BNB або XRP — графік нижче переключиться."/><HelpStep n="2" title="Подивіться ціну" text="Ціна оновлюється приблизно кожні 5 секунд із відкритого джерела Binance."/><HelpStep n="3" title="Bid та Ask — це просто" text="Bid — скільки зараз готовий заплатити покупець. Ask — за скільки продавець погоден продати. Різниця між ними не є комісією."/><HelpStep n="4" title="Якщо даних немає" text="Перевірте інтернет і натисніть «Оновити дані». Програма не вигадує ціни, коли джерело недоступне."/></div><div className="modal-warning"><ShieldCheck size={17}/><span>Усі функції торгівлі поки вимкнені. Жодні реальні кошти не використовуються.</span></div><button className="modal-done" onClick={()=>setHelp(false)}>Зрозуміло</button></section></div>}
  </div>;
}
function Metric({icon,label,value,detail}:{icon:ReactNode;label:string;value:string;detail:string}){return <div className="metric"><span className="metric-icon">{icon}</span><div className="metric-copy"><span>{label}</span><b>{value}</b><small>{detail}</small></div></div>}
function HelpStep({n,title,text}:{n:string;title:string;text:string}){return <div className="help-step"><span>{n}</span><div><b>{title}</b><p>{text}</p></div></div>}
