import { Fragment, useCallback, useEffect, useMemo, useRef, useState, type CSSProperties } from 'react';
import { Activity, AlertCircle, Bell, BookOpen, Check, CircleHelp, Cpu, Crosshair, ExternalLink, History, LayoutDashboard, Menu, Radar, RefreshCw, ScrollText, Search, Settings, ShieldCheck, Sparkles, TrendingUp, Wallet, Wifi, X } from 'lucide-react';
import { MarketChart } from './components/MarketChart';
import { WalletPanel } from './components/WalletPanel';
import { TradeHistoryPanel } from './components/TradeHistoryPanel';
import { api, candleSelectionMatches, fmt, type CandleSnapshot, type CoinStatistics, type HistoryDatasetStatus, type HistoryParquetStatus, type HistoryStatus, type Price, type PredictionJournalStatus, type LabRaceReport, type TopSignalsReport, type PerBarBulkStatus, type ModelArenaReport, type JointReport, type ExperimentRegistryReport, type ResourceProfileInfo, type InstrumentInfo, type InstrumentRegistryStatus, type PredictionListReport, type ProtectiveOrderInfo, type ScannerPeriod, type ScannerReport, type UniverseTicker, type WalletStatus, type SelfCheckItem, type SelfCheckReport, type NotificationItem, type MySignal, type MySignalsReport, type SignalNotifyType, type SignalSettings, type SignalVotingReport, type StorageReport, type SystemStatus, type Universe } from './lib/api';
import { fmtPrice, formatReceivedTime, freshnessLabel, freshnessTitle, loadWorkspaceSettings, saveWorkspaceSettings, type WorkspaceSettings } from './lib/presentation';

// Єдина версія інтерфейсу: футер колись лишився на 0.1.47, бо магія чисел не оновлювалася разом із бампами.
const APP_VERSION = '0.2.92';
const coins = [
  {symbol:'BTCUSDT', name:'Bitcoin', ticker:'BTC', color:'#f7931a', icon:'₿'},
  {symbol:'ETHUSDT', name:'Ethereum', ticker:'ETH', color:'#8b9eff', icon:'◆'},
  {symbol:'SOLUSDT', name:'Solana', ticker:'SOL', color:'#a785ff', icon:'◎'},
  {symbol:'BNBUSDT', name:'BNB', ticker:'BNB', color:'#f3ba2f', icon:'⬡'},
  {symbol:'XRPUSDT', name:'XRP', ticker:'XRP', color:'#dce3eb', icon:'✕'},
];
const featuredSymbols = coins.map(c=>c.symbol);
function coinMeta(symbol:string){const found=coins.find(c=>c.symbol===symbol);if(found)return found;const ticker=symbol.endsWith('USDT')?symbol.slice(0,-4):symbol;return {symbol,name:ticker,ticker,color:'#9fb4c8',icon:'◆'};}
const HISTORY_INTERVALS = ['1m','3m','5m','15m','1h'];
const HISTORY_INTERVAL_MS: Record<string, number> = {'1m': 60000, '3m': 180000, '5m': 300000, '15m': 900000, '1h': 3600000};
const menuItems = [
  {label:'ОГЛЯД', items:[
    ['Панель керування',LayoutDashboard,'Головний екран: ціни основних монет, пошук по всьому універсу USDT, графік, віртуальний гаманець і стан системи.'],
    ['Сканер монет',Search,'Рух монет за 1г / 24г / 7д / 30д по всьому універсу Binance — лише за закритими свічками.'],
    ['Топ сигналів',Radar,'Об’єднаний шанс угору по топ-монетах на цю хвилину: думка моделей арени одним відсотком на монету, із чесною «Суперечкою моделей», коли вони сперечаються.'],
  ]},
  {label:'ВІРТУАЛЬНА ТОРГІВЛЯ', items:[
    ['Віртуальний гаманець',Wallet,'Віртуальні USDT: створення рахунку, ручні купівля/продаж, позиції та комісії. Реальні кошти не використовуються.'],
    ['Історія операцій',History,'Кожна віртуальна угода з результатом у USDT і відсотках від ціни входу; фільтр: усі, тільки плюси, тільки мінуси.'],
  ]},
  {label:'ДОСЛІДЖЕННЯ', items:[
    ['Битва AI',Crosshair,'Арена моделей: кожен прогноз по свічках — напрям, імовірність угору та фактичний результат; хто вгадує краще.'],
    ['Статистика монет',Activity,'Свічки, прогнози та їхня точність по кожній монеті окремо.'],
    ['Мої сигнали',TrendingUp,'Постійні торгові сигнали консенсусу моделей із правом голосу на парі монета×інтервал: статуси життєвого циклу, SL/TP за ATR, результат після комісій і сповіщення про події.'],
    ['Навчання ШІ',Sparkles,'Навчання моделей на історії цін: бейзлайн, walk-forward, горизонти, мітки, live-прогнози та бектести вибраної монети.'],
  ]},
  {label:'СИСТЕМА', items:[
    ['Стан системи',Cpu,'Стан комп’ютера та підключення Binance, історія, Parquet, датасет і самоперевірка.'],
  ]},
] as const;
const intervals = ['1m','3m','5m','15m','1h']; // 0.2.25: додано 3m; 0.2.27: прибрано 4h/1d (запит користувача)
const intervalLabels:Record<string,string> = {'1m':'1хв','3m':'3хв','5m':'5хв','15m':'15хв','1h':'1год'};
type Connection = 'loading'|'connected'|'degraded'|'disconnected';

function money(value:string|undefined, digits=2) { return value ? `${fmt(value,digits)} USDT` : '—'; }
function changeClass(value:string|undefined) {
  const change=Number(value);
  return change>0?'up':change<0?'down':'flat';
}
function formatChange(value:string|undefined) {
  if(!value)return '—';
  const change=Number(value);
  return `${change>0?'+':''}${fmt(value,2)}%`;
}
function fmtBytes(bytes:number|null|undefined) {
  if(bytes==null)return '—';
  if(bytes>=1024**3)return `${(bytes/1024**3).toFixed(1)} ГБ`;
  if(bytes>=1024**2)return `${(bytes/1024**2).toFixed(1)} МБ`;
  return `${bytes} Б`;
}
// NOTIFY-001 (0.6.0): налаштування сповіщень — localStorage, як keep-awake.
type NotificationSettings = { enabled: boolean; sound: boolean; minLevel: 'all' | 'important' };
const NOTIFY_SETTINGS_KEY = 'crypto-ai-scalper.notifications.v1';
function loadNotificationSettings(): NotificationSettings {
  const fallback: NotificationSettings = {enabled: true, sound: true, minLevel: 'all'};
  try {
    const raw = JSON.parse(localStorage.getItem(NOTIFY_SETTINGS_KEY) ?? 'null') as Partial<NotificationSettings> | null;
    if (!raw) return fallback;
    return {
      enabled: raw.enabled !== false,
      sound: raw.sound !== false,
      minLevel: raw.minLevel === 'important' ? 'important' : 'all',
    };
  } catch { return fallback; }
}
let notifyAudioCtx: AudioContext | null = null;
function playNotificationSound(level: string) {
  try {
    const Ctor = window.AudioContext
      || (window as unknown as {webkitAudioContext?: typeof AudioContext}).webkitAudioContext;
    if (!Ctor) return;
    if (!notifyAudioCtx) notifyAudioCtx = new Ctor();
    const ctx = notifyAudioCtx;
    if (ctx.state === 'suspended') void ctx.resume();
    const tones = level === 'error' ? [220, 174] : level === 'warn' ? [330] : level === 'success' ? [523, 784] : [440];
    let at = ctx.currentTime;
    for (const freq of tones) {
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = 'sine';
      osc.frequency.value = freq;
      gain.gain.setValueAtTime(0.0001, at);
      gain.gain.exponentialRampToValueAtTime(0.12, at + 0.02);
      gain.gain.exponentialRampToValueAtTime(0.0001, at + 0.22);
      osc.connect(gain).connect(ctx.destination);
      osc.start(at);
      osc.stop(at + 0.25);
      at += 0.18;
    }
  } catch { /* звук — допоміжний канал: недоступний AudioContext нічого не ламає */ }
}
function NotifyToast({item, onClose}: {item: NotificationItem; onClose: (id: number) => void}) {
  useEffect(() => {
    const timer = window.setTimeout(() => onClose(item.id), item.level === 'error' ? 20000 : 9000);
    return () => window.clearTimeout(timer);
  }, [item.id, item.level, onClose]);
  return (
    <div className={`notify-toast ${item.level}`} role="status">
      <span className="notify-dot" aria-hidden="true"/>
      <div className="notify-body"><b>{item.title}</b>{item.detail && <small>{item.detail}</small>}</div>
      <button type="button" className="notify-close" aria-label="Закрити сповіщення" onClick={() => onClose(item.id)}>×</button>
    </div>
  );
}
function KyivClock() {
  const [now,setNow]=useState(new Date());
  useEffect(()=>{const id=setInterval(()=>setNow(new Date()),1000); return ()=>clearInterval(id)},[]);
  return <span>{new Intl.DateTimeFormat('uk-UA',{timeZone:'Europe/Kyiv',hour:'2-digit',minute:'2-digit',second:'2-digit'}).format(now)} <small>КИЇВ</small></span>;
}

export default function App() {
  // Відновлюємо вибір монети/періоду/меню з минулого запуску; битий запис
  // валідатор відхиляє, і тоді діють звичайні значення за промовчанням.
  const [savedSettings]=useState<WorkspaceSettings|null>(()=>loadWorkspaceSettings(
    coins.map(c=>c.symbol),
    intervals,
    menuItems.flatMap(section=>section.items.map(item=>item[0])),
  ));
  const [activeSymbol,setActiveSymbol]=useState(savedSettings?.symbol ?? 'BTCUSDT');
  const [interval,setIntervalValue]=useState(savedSettings?.interval && intervals.includes(savedSettings.interval) ? savedSettings.interval : '1m'); // 0.2.27: старий вибір 4h/1d не лишає висячого інтервалу
  const [prices,setPrices]=useState<Record<string,Price>>({});
  const [candleResult,setCandleResult]=useState<{symbol:string;interval:string;data:CandleSnapshot;receivedAt:Date}|null>(null);
  const [candleError,setCandleError]=useState<{key:string;message:string}|null>(null);
  const [system,setSystem]=useState<SystemStatus|null>(null);
  const [resProfile,setResProfile]=useState<ResourceProfileInfo|null>(null);
  const [resNote,setResNote]=useState('');
  const [instStatus,setInstStatus]=useState<InstrumentRegistryStatus|null>(null);
  const [instBusy,setInstBusy]=useState(false);
  const [instSymbol,setInstSymbol]=useState('');
  const [instInfo,setInstInfo]=useState<InstrumentInfo|null>(null);
  const [instResult,setInstResult]=useState('');
  const syncInstruments=async()=>{setInstBusy(true);setInstResult('');try{const r=await api.instrumentsSync();const counts=r.diff.counts;setInstResult(`Снапшот записано: ${r.symbols} символів. Змін від попереднього снапшоту: нових лістингів ${counts.listed}, зникло з реєстру ${counts.removed}, зупинено (не TRADING) ${counts.halted}, відновлено ${counts.resumed}, змін фільтрів ${counts.filter_changes}.`);try{setInstStatus(await api.instrumentsStatus());}catch{/* статус лишається попереднім */}}catch(error){setInstResult(error instanceof Error?error.message:'Синхронізацію реєстру не вдалося виконати.');}finally{setInstBusy(false);}};
  const lookupInstrument=async()=>{const sym=instSymbol.trim().toUpperCase();if(!sym)return;if(!/^[A-Z0-9]{2,20}USDT$/.test(sym)){setInstInfo(null);setInstResult('Потрібна повна USDT-пара (напр. BTCUSDT), а не короткий тікер — реєстр інструментів шукає саме пару.');return;}try{setInstInfo(await api.instrumentInfo(sym));setInstResult('');}catch(error){setInstInfo(null);setInstResult(error instanceof Error?error.message:'Символ не знайдено в реєстрі.');}};
  const chooseResourceProfile=async(name:string)=>{try{const r=await api.systemResourcesSettings(name);setResProfile(r);setResNote(`Профіль ресурсів збережено: «${r.profiles[r.profile]?.label_uk??r.profile}».`);}catch(error){setResNote(error instanceof Error?error.message:'Не вдалося зберегти профіль ресурсів.');}};
  const [history,setHistory]=useState<HistoryStatus|null>(null);
  const [historyBusy,setHistoryBusy]=useState(false);
  const [parquet,setParquet]=useState<HistoryParquetStatus|null>(null);
  const [parquetBusy,setParquetBusy]=useState(false);
  const [dataset,setDataset]=useState<HistoryDatasetStatus|null>(null);
  const [datasetBusy,setDatasetBusy]=useState(false);
  const [predictionJournal,setPredictionJournal]=useState<PredictionJournalStatus|null>(null);
  const [autoBusy,setAutoBusy]=useState(false);
  const [autoLoadingBusy,setAutoLoadingBusy]=useState(false);
  const [trainingError,setTrainingError]=useState<string|null>(null);
  const [historyLoaded,setHistoryLoaded]=useState(false);
  const [parquetLoaded,setParquetLoaded]=useState(false);
  const [datasetLoaded,setDatasetLoaded]=useState(false);
  const [selfcheckLoaded,setSelfcheckLoaded]=useState(false);
  const [baselinesBusy,setBaselinesBusy]=useState(false);
  const [perBarBusy,setPerBarBusy]=useState(false);
  const [perBarAllBusy,setPerBarAllBusy]=useState(false);
  // 0.2.91 (ARENA-UI): живий статус масового прогону для панелі «Арена ШІ»
  // на сторінці навчання (прогрес-бар, поточна монета, міні-лог) і стан
  // спойлера технічних інструментів. Лише відображення — логіка прогону,
  // його обробники та запити не змінюються.
  const [bulkStatus,setBulkStatus]=useState<PerBarBulkStatus|null>(null);
  const [activityLog,setActivityLog]=useState<string[]>([]);
  const [arenaToolsOpen,setArenaToolsOpen]=useState(false);
  const bulkActivityRef=useRef('');
  // 0.2.92: точності попереднього та поточного завантаження арени — стрілки
  // тренду на табло показують реальну зміну між завантаженнями (без вигадок).
  const arenaPrevAccuracyRef=useRef<Map<string,number>>(new Map());
  const arenaFetchedAccuracyRef=useRef<Map<string,number>>(new Map());
  const [liveBusy,setLiveBusy]=useState(false);
  const [backtestBusy,setBacktestBusy]=useState(false);
  // BACKTEST-001 (0.1.104): вибір стратегії правила та виду моделі бектесту.
  const [backtestStrategy,setBacktestStrategy]=useState('momentum');
  const [backtestModelKind,setBacktestModelKind]=useState('logistic');
  // BACKTEST-003 (0.1.111): необов'язкові бар'єри стоп/тейк для бектестів (% від входу).
  const [backtestStopLoss,setBacktestStopLoss]=useState('');
  const [backtestTakeProfit,setBacktestTakeProfit]=useState('');
  // 0.1.105: горизонт прогнозу моделі бектесту (бари).
  const [backtestHorizon,setBacktestHorizon]=useState('5');
  // LAB-001 (0.2.64): лабораторія змагань режимів на віртуальних грошах.
  const [labBusy,setLabBusy]=useState(false);
  const [labBudget,setLabBudget]=useState('10000');
  const [labHorizon,setLabHorizon]=useState('5');
  const [labReport,setLabReport]=useState<LabRaceReport|null>(null);
  // SIG-001 (0.2.66): обʼєднані сигнали топ-монет на цю хвилину.
  const [signalsBusy,setSignalsBusy]=useState(false);
  const [signalsLimit,setSignalsLimit]=useState('8');
  const [signalsReport,setSignalsReport]=useState<TopSignalsReport|null>(null);
  const [mySignalsReport,setMySignalsReport]=useState<MySignalsReport|null>(null);
  const [mySignalsNote,setMySignalsNote]=useState('');
  const [mySignalsTab,setMySignalsTab]=useState<'ACTIVE'|'COMPLETED'|'INVALIDATED'|'HISTORY'>('ACTIVE');
  const [expandedSignalId,setExpandedSignalId]=useState<string|null>(null);
  const [signalSettings,setSignalSettings]=useState<SignalSettings|null>(null);
  const [signalMinAccuracy,setSignalMinAccuracy]=useState(60);
  const [votingSymbol,setVotingSymbol]=useState('BTCUSDT');
  const [votingInterval,setVotingInterval]=useState('1m');
  const [votingReport,setVotingReport]=useState<SignalVotingReport|null>(null);
  const [votingBusy,setVotingBusy]=useState(false);
  const [notifyLatestId,setNotifyLatestId]=useState(0);
  const [notifyReadId,setNotifyReadId]=useState<number>(()=>{try{return Number(localStorage.getItem('crypto-ai-scalper.notifications.readId.v1')??'0')||0;}catch{return 0;}});
  const [notifyPanelOpen,setNotifyPanelOpen]=useState(false);
  const [notifyHistory,setNotifyHistory]=useState<NotificationItem[]>([]);
  const mySignalsInFlightRef=useRef(false);
  const signalSettingsSaveTimer=useRef<number|null>(null);
  const notifyBaselineRef=useRef(false);
  const loadMySignals=useCallback(async()=>{
    if(mySignalsInFlightRef.current)return;
    mySignalsInFlightRef.current=true;
    try{ setMySignalsReport(await api.mySignals()); setMySignalsNote(''); }
    catch(cause){ setMySignalsNote(cause instanceof Error&&cause.message?cause.message:'Не вдалося завантажити сигнали.'); }
    finally{ mySignalsInFlightRef.current=false; }
  },[]);
  const loadSignalSettings=useCallback(async()=>{
    try{
      const data=await api.signalSettings();
      setSignalSettings(data);
      setSignalMinAccuracy(data.min_accuracy_pct);
    }catch{/* блок налаштувань покаже дефолти */}
  },[]);
  const loadVoting=useCallback(async()=>{
    setVotingBusy(true);
    try{ setVotingReport(await api.signalVoting(votingSymbol.trim().toUpperCase()||'BTCUSDT',votingInterval)); }
    catch{ setVotingReport(null); }
    finally{ setVotingBusy(false); }
  },[votingSymbol,votingInterval]);
  const saveSignalThreshold=(value:number)=>{
    setSignalMinAccuracy(value);
    if(signalSettingsSaveTimer.current)window.clearTimeout(signalSettingsSaveTimer.current);
    signalSettingsSaveTimer.current=window.setTimeout(()=>{
      void api.saveSignalSettings({min_accuracy_pct:value})
        .then(data=>{ setSignalSettings(data); void loadVoting(); void loadMySignals(); })
        .catch(()=>void loadSignalSettings());
    },400);
  };
  const [signalsNote,setSignalsNote]=useState<string|null>(null);
  const [wfBusy,setWfBusy]=useState(false);
  const [historyDetailsOpen,setHistoryDetailsOpen]=useState(false);
  const [priceError,setPriceError]=useState<string|null>(null);
  const [selfcheck,setSelfcheck]=useState<SelfCheckReport|null>(null);
  const [storageReport,setStorageReport]=useState<StorageReport|null>(null);
  const [storageBusy,setStorageBusy]=useState(false);
  const [storageNote,setStorageNote]=useState('');
  const [selfcheckBusy,setSelfcheckBusy]=useState(false);
  const [selfcheckCountdown,setSelfcheckCountdown]=useState(30);
  const [keepAwake,setKeepAwake]=useState(()=>{try{return localStorage.getItem('crypto-ai-scalper.keep-awake.v1')==='1'}catch{return false}});
  const [notifySettings,setNotifySettings]=useState<NotificationSettings>(loadNotificationSettings);
  const [toasts,setToasts]=useState<NotificationItem[]>([]);
  const [notifyTestNote,setNotifyTestNote]=useState('');
  const [historyNote,setHistoryNote]=useState<string|null>(null);
  const [historyFailed,setHistoryFailed]=useState<string[]>([]);
  const [historyProgress,setHistoryProgress]=useState<{done:number;total:number;interval:string}|null>(null); // 0.2.29: інтервал у підписі прогону
  const [universe,setUniverse]=useState<Universe|null>(null);
  const [coinSearch,setCoinSearch]=useState('');
  const [tableFilter,setTableFilter]=useState<'all'|'gainers'|'losers'|'volume'>('all');
  const [visibleCount,setVisibleCount]=useState(20);
  const [universeTickers,setUniverseTickers]=useState<Record<string,UniverseTicker>|null>(null);
  const [scanPeriod,setScanPeriod]=useState<'24h'|ScannerPeriod>('24h');
  const [scanReports,setScanReports]=useState<Record<string,ScannerReport>>({});
  const [scanLoadingPeriod,setScanLoadingPeriod]=useState<string|null>(null);
  const [scanError,setScanError]=useState<string|null>(null);
  const [scanDirection,setScanDirection]=useState<'all'|'gainers'|'losers'|'volume'>('all');
  const [scanSearch,setScanSearch]=useState('');
  const [statsReport,setStatsReport]=useState<CoinStatistics|null>(null);
  const [statsLoading,setStatsLoading]=useState(false);
  const [statsError,setStatsError]=useState<string|null>(null);
  const [statsSearch,setStatsSearch]=useState('');
  const [statsSort,setStatsSort]=useState<'predictions'|'accuracy'|'candles'>('predictions');
  const [statsFilter,setStatsFilter]=useState<'all'|'accurate'|'profitable'|'most'|'insufficient'|'negative'>('all');
  const statsInFlightRef=useRef(false);
  const loadStatistics=useCallback(async()=>{
    if(statsInFlightRef.current)return;
    statsInFlightRef.current=true;
    setStatsLoading(true);setStatsError(null);
    try{const report=await api.coinStatistics();if(report)setStatsReport(report);}
    catch(cause){setStatsError(cause instanceof Error&&cause.message?cause.message:'Не вдалося зібрати статистику монет.');}
    finally{statsInFlightRef.current=false;setStatsLoading(false)}
  },[]);
  // PRED-002 (0.1.106): сторінка «Битва AI» — список прогнозів по свічках із результатами.
  const [predReport,setPredReport]=useState<PredictionListReport|null>(null);
  const [predLoading,setPredLoading]=useState(false);
  const [predError,setPredError]=useState<string|null>(null);
  const [predSearch,setPredSearch]=useState('');
  const [predFilter,setPredFilter]=useState<'all'|'pending'|'correct'|'wrong'>('all');
  const [predLimit,setPredLimit]=useState(100);
  // DIAG-001n (0.2.84): без guard повільні завантаження «Битви AI» накладалися
  // через поллінг/«Оновити» і множили навантаження на backend (тайм-аути в логу).
  const predInFlightRef=useRef(false);
  const arenaInFlightRef=useRef(false);
  const jointInFlightRef=useRef(false);
  const expInFlightRef=useRef(false);
  const loadPredictions=useCallback(async()=>{
    if(predInFlightRef.current)return;
    predInFlightRef.current=true;
    setPredLoading(true);setPredError(null);
    try{const report=await api.predictionsList(predLimit);if(report)setPredReport(report);}
    catch(cause){setPredError(cause instanceof Error&&cause.message?cause.message:'Не вдалося завантажити прогнози.');}
    finally{predInFlightRef.current=false;setPredLoading(false)}
  },[predLimit]);
  // AI-арена (0.1.110): аналітика кожної моделі за записаними прогнозами.
  const [arenaReport,setArenaReport]=useState<ModelArenaReport|null>(null);
  // DIAG-001k (0.2.82): матриця «модель+монета», сортування арени.
  const [jointReport,setJointReport]=useState<JointReport|null>(null);
  const [jointCoin,setJointCoin]=useState<string|null>(null);
  const [arenaSort,setArenaSort]=useState<'accuracy'|'brier'|'log_loss'|'scored'|'return_net'|'global'|'champion'|'firsts'|'top3'|'avg_rank'|'stability'>('accuracy');
  const loadArena=useCallback(async()=>{
    if(arenaInFlightRef.current)return;
    arenaInFlightRef.current=true;
    try{const report=await api.predictionsArena();if(report){arenaPrevAccuracyRef.current=arenaFetchedAccuracyRef.current;const fetched=new Map<string,number>();(report.models??[]).forEach(row=>{if(row.strategy&&row.accuracy_pct!=null)fetched.set(row.strategy,row.accuracy_pct);});arenaFetchedAccuracyRef.current=fetched;setArenaReport(report);}}
    catch{/* арена необов'язкова: список прогнозів показуємо й без неї */}
    finally{arenaInFlightRef.current=false}
  },[]);
  const loadJoint=useCallback(async()=>{
    if(jointInFlightRef.current)return;
    jointInFlightRef.current=true;
    try{const report=await api.predictionsJoint();if(report)setJointReport(report);}
    catch{/* матриця необов'язкова: арена показується й без неї */}
    finally{jointInFlightRef.current=false}
  },[]);
  // STAT-002 (0.2.12): реєстр експериментів — усі прогони журналу, включно з негативними.
  const [expReport,setExpReport]=useState<ExperimentRegistryReport|null>(null);
  const loadExperiments=useCallback(async()=>{
    if(expInFlightRef.current)return;
    expInFlightRef.current=true;
    try{const report=await api.predictionsExperiments();if(report)setExpReport(report);}
    catch{/* реєстр необов'язковий: сторінка житиме й без нього */}
    finally{expInFlightRef.current=false}
  },[]);
  const [tickersFetchedAt,setTickersFetchedAt]=useState<string|null>(null);
  const tableSentinelRef=useRef<HTMLDivElement|null>(null);
  const [walletPositions,setWalletPositions]=useState<WalletStatus['positions']>([]);
  const [protectiveOrders,setProtectiveOrders]=useState<ProtectiveOrderInfo[]>([]);
  const [sellingSymbol,setSellingSymbol]=useState<string|null>(null);
  const [positionsNote,setPositionsNote]=useState<string|null>(null);
  const [connection,setConnection]=useState<Connection>('loading');
  // LATENCY-001 (0.2.14): локальні тривалості запитів до Binance (не RTT).
  const [fetchTimings,setFetchTimings]=useState<Record<string,{last_ms:number;avg_ms:number;samples:number}>|undefined>(undefined);
  const [error,setError]=useState('');
  const [help,setHelp]=useState(false);
  // 0.2.68: сторінку «Прогнози» перейменовано на «Битва AI» — збережений
  // старий вибір користувача мʼяко переносимо на нову назву.
  const [activePage,setActivePage]=useState(savedSettings?.page==='Прогнози'?'Битва AI':(savedSettings?.page ?? 'Панель керування'));
  const [sidebarOpen,setSidebarOpen]=useState(savedSettings?.sidebarOpen ?? true);
  useEffect(()=>{saveWorkspaceSettings({symbol:activeSymbol,interval,sidebarOpen,page:activePage})},[activeSymbol,interval,sidebarOpen,activePage]);
  // DIAG-001p (0.2.86): реєстр експериментів рендериться порціями по 20 —
  // усі ~2691 рядок одним масивом гальмували сторінку «Битва AI». Прокрутка
  // вниз (коліщатко миші) і кнопка «Показати ще» додають по 20, як у
  // таблиці огляду монет; заголовок із загальними підсумками незмінний.
  const [expVisibleCount,setExpVisibleCount]=useState(20);
  const expSentinelRef=useRef<HTMLDivElement|null>(null);
  const expWasLoadedRef=useRef(false);
  useEffect(()=>{if(expReport&&!expWasLoadedRef.current){expWasLoadedRef.current=true;setExpVisibleCount(20)}},[expReport]);
  useEffect(()=>{
    const node=expSentinelRef.current;if(!node||!expReport)return;
    const total=expReport.experiments.length;
    const loadMore=()=>setExpVisibleCount(count=>total?Math.min(count+20,total):count);
    let observer:IntersectionObserver|null=null;
    if(typeof IntersectionObserver!=='undefined'){
      observer=new IntersectionObserver(entries=>{if(entries.some(entry=>entry.isIntersecting))loadMore()},{rootMargin:'0px'});
      observer.observe(node);
    }
    const onScrollOrWheel=()=>{const rect=node.getBoundingClientRect();if(rect.top<=window.innerHeight)loadMore()};
    window.addEventListener('wheel',onScrollOrWheel,{capture:true,passive:true});
    window.addEventListener('scroll',onScrollOrWheel,{capture:true,passive:true});
    window.addEventListener('resize',onScrollOrWheel,{passive:true});
    return ()=>{observer?.disconnect();window.removeEventListener('wheel',onScrollOrWheel,{capture:true});window.removeEventListener('scroll',onScrollOrWheel,{capture:true});window.removeEventListener('resize',onScrollOrWheel)};
  },[expReport,expVisibleCount,activePage]);
  useEffect(()=>{if(activePage==='Статистика монет')void loadStatistics();},[activePage,loadStatistics]);
  // DIAG-001m (0.2.83): legacy-агрегат перебудовується у фоні — опитуємо
  // бекенд, доки LONG/SHORT/FLAT і впевненість не стануть доступні самі.
  useEffect(()=>{if(activePage!=='Статистика монет'||statsReport?.prediction_fields_ready!==false)return;const timer=setInterval(()=>void loadStatistics(),5000);return()=>clearInterval(timer)},[activePage,statsReport?.prediction_fields_ready,loadStatistics]);
  useEffect(()=>{if(activePage!=='Битва AI'||(jointReport?.ready!==false&&arenaReport?.joint_ready!==false))return;const timer=setInterval(()=>{void loadArena();void loadJoint();},5000);return()=>clearInterval(timer)},[activePage,jointReport?.ready,arenaReport?.joint_ready,loadArena,loadJoint]);
  useEffect(()=>{if(activePage==='Битва AI'){void loadPredictions();void loadArena();void loadExperiments();void loadJoint();}},[activePage,loadPredictions,loadArena,loadExperiments,loadJoint]);
  // 0.2.91 (ARENA-UI): табло гладіаторів на сторінці «Навчання ШІ» живиться
  // тим самим звітом арени, що й сторінка «Битва AI» (існуючий loadArena).
  useEffect(()=>{if(activePage==='Навчання ШІ')void loadArena();},[activePage,loadArena]);
  // Міні-лог активності панелі «Арена ШІ»: рядок на зміну фази/монети
  // масового прогону та на нотатки навчання; однакові поспіль — без дублів.
  useEffect(()=>{
    const push=(line:string)=>setActivityLog(previous=>previous[previous.length-1]===line?previous:[...previous.slice(-5),line]);
    const stamp=()=>new Date().toLocaleTimeString('uk-UA',{hour12:false});
    const status=bulkStatus;
    if(status){
      const key=`bulk|${status.done}|${status.current??''}|${status.running}|${status.error??''}|${status.cancelled}`;
      if(bulkActivityRef.current!==key){
        bulkActivityRef.current=key;
        if(status.error)push(`[${stamp()}] ⚠ Зупинилося на монеті ${status.done}/${status.total}: ${status.error}`);
        else if(status.cancelled)push(`[${stamp()}] ⏹ Зупинено вручну на ${status.done}/${status.total} монет: записано ${status.recorded} прогнозів`);
        else if(status.running&&status.current)push(`[${stamp()}] ⚡ Усі 7 моделей переходять до обробки ${status.current} · готово ${status.done}/${status.total} монет · записано прогнозів ${status.recorded}…`);
        else if(status.running)push(`[${stamp()}] Йде навчання: ${status.done}/${status.total} монет (${status.interval??historyInterval})…`);
        else if(status.total>0)push(`[${stamp()}] ✓ Готово: ${status.done}/${status.total} монет, записано ${status.recorded} прогнозів`);
      }
    }
    if(historyNote)push(`[${stamp()}] ${historyNote.length>170?`${historyNote.slice(0,170)}…`:historyNote}`);
  },[bulkStatus,historyNote]);
  useEffect(()=>{if(activePage!=='Мої сигнали')return; void loadMySignals(); const timer=window.setInterval(()=>void loadMySignals(),5000); return()=>window.clearInterval(timer);},[activePage,loadMySignals]);
  useEffect(()=>{if(activePage==='Мої сигнали'){void loadSignalSettings(); void loadVoting();}},[activePage,loadSignalSettings,loadVoting]);
  // Клік по назві монети на будь-якій сторінці: обираємо монету всюди (графік,
  // гаманець), переходимо на головну панель і прокручуємо до графіка.
  const openCoin=(symbol:string)=>{
    setActiveSymbol(symbol);
    setActivePage('Панель керування');
    window.setTimeout(()=>{try{document.getElementById('coin-chart')?.scrollIntoView?.({behavior:'smooth',block:'start'})}catch{}},80);
  };
  const [refreshing,setRefreshing]=useState(false);
  const [retryAfterSeconds,setRetryAfterSeconds]=useState(0);
  const priceInFlight=useRef(false);
  const walletInFlight=useRef(false);
  const staleAfterSecondsRef=useRef(15);
  const candleInFlight=useRef(new Set<string>());
  const selfcheckInFlight=useRef(false);
  const selfcheckReportRef=useRef<SelfCheckReport|null>(null);
  const selfcheckCountdownRef=useRef(30);
  const currentCandleSelection=useRef({symbol:activeSymbol,interval});
  currentCandleSelection.current={symbol:activeSymbol,interval};
  useEffect(()=>{
    if(system&&Number.isFinite(system.stale_after_seconds)&&system.stale_after_seconds>0) staleAfterSecondsRef.current=system.stale_after_seconds;
  },[system]);

  const loadPrices=useCallback(async()=>{
    if(priceInFlight.current)return;
    priceInFlight.current=true;
    setRefreshing(true);
    try {
      const snapshot=await api.prices();
      setPrices(previous=>{const merged={...previous};for(const quote of snapshot.quotes){const prior=merged[quote.symbol];merged[quote.symbol]=!quote.price&&prior?.price?prior:quote;}return merged;});
      const state=snapshot.status.toLowerCase() as Exclude<Connection,'loading'>;
      setConnection(state);
      setFetchTimings(snapshot.fetch_timings);
      const retryAfter=snapshot.retry_after_seconds??0;
      setRetryAfterSeconds(retryAfter);
      const qualityErrors=snapshot.quotes.filter(quote=>quote.status==='UNAVAILABLE'&&quote.error)
        .map(quote=>`${quote.symbol}: ${quote.error}`);
      setError(retryAfter>0
        ?`Binance тимчасово обмежив запити. Зачекайте приблизно ${retryAfter} с; програма не надсилатиме нові запити до завершення паузи.`
        :state==='connected'?'':state==='degraded'
          ?qualityErrors.length?`Отримано не всі котирування. Відхилено: ${qualityErrors.join(' · ')}`
            :'Отримано не всі котирування. Частина монет може не мати даних або показувати застарілу відповідь.'
          :qualityErrors.length?`Котирування відхилені перевіркою якості: ${qualityErrors.join(' · ')}`
            :'Від Binance не отримано котирувань. Перевірте інтернет-з’єднання.');
    } catch (cause) {
      setPrices(previous=>Object.fromEntries(Object.entries(previous).map(([symbol,quote])=>{
        if(!quote.local_receive_time)return [symbol,{...quote,status:'STALE',warning:'Не вдалося оновити котирування. Показано останню отриману відповідь.'}];
        const age=Math.max(0,(Date.now()-Date.parse(quote.local_receive_time))/1000);
        const status=Number.isFinite(age)&&age<=staleAfterSecondsRef.current?'CACHED':'STALE';
        return [symbol,{...quote,status,local_receive_age_seconds:Number.isFinite(age)?Math.round(age*10)/10:undefined,
          warning:'Не вдалося оновити котирування. Показано останню відповідь із локального кешу.'}];
      })));
      setConnection('disconnected');
      setRetryAfterSeconds(0);
      setError(cause instanceof Error?cause.message:'Не вдалося зв’язатися з локальним сервером даних.');
    } finally {
      priceInFlight.current=false;
      setRefreshing(false);
    }
  },[]);

  const loadCandles=useCallback(async()=>{
    const symbol=activeSymbol, selectedInterval=interval, key=`${symbol}:${selectedInterval}`;
    if(candleInFlight.current.has(key))return;
    candleInFlight.current.add(key);
    try {
      const response=await api.candles(symbol,selectedInterval);
      if(candleSelectionMatches(symbol,selectedInterval,currentCandleSelection.current.symbol,currentCandleSelection.current.interval)) {
        setCandleResult({symbol,interval:selectedInterval,data:response,receivedAt:new Date()});
        setCandleError(null);
      }
    } catch (cause) {
      if(candleSelectionMatches(symbol,selectedInterval,currentCandleSelection.current.symbol,currentCandleSelection.current.interval)) {
        setCandleError({key,message:cause instanceof Error?cause.message:'Не вдалося перевірити свічки Binance.'});
      }
    } finally {
      candleInFlight.current.delete(key);
    }
  },[activeSymbol,interval]);

  useEffect(()=>{void loadPrices();const timer=setInterval(()=>void loadPrices(),5000);return()=>clearInterval(timer)},[loadPrices]);
  useEffect(()=>{void loadCandles();const timer=setInterval(()=>void loadCandles(),15000);return()=>clearInterval(timer)},[loadCandles]);
  useEffect(()=>{let inFlight=false;const load=()=>{if(inFlight)return;inFlight=true;void api.system().then(setSystem).catch(()=>setSystem(null)).finally(()=>{inFlight=false})};load();const timer=setInterval(load,10000);return()=>clearInterval(timer)},[]);
  useEffect(()=>{let alive=true;void(async()=>{try{const r=await api.systemResources();if(alive)setResProfile(r);}catch{/* профіль ресурсів недоступний — панель покаже «—» */}})();return()=>{alive=false;}},[]);
  useEffect(()=>{let alive=true;void(async()=>{try{const s=await api.instrumentsStatus();if(alive)setInstStatus(s);}catch{/* реєстр недоступний — панель покаже «—» */}})();return()=>{alive=false;}},[]);
  useEffect(()=>{const loadUniverse=()=>{void api.universe().then(setUniverse).catch(()=>{})};loadUniverse();const timer=setInterval(loadUniverse,60000);return()=>clearInterval(timer)},[]);
  useEffect(()=>{const loadTickers=()=>{void api.marketUniverseTickers().then(result=>{setUniverseTickers(result.tickers);setTickersFetchedAt(result.fetched_at)}).catch(()=>{})};loadTickers();const timer=setInterval(loadTickers,60000);return()=>clearInterval(timer)},[]);
  const loadWalletPositions=useCallback(async()=>{
    // 0.2.46: без guard повільний опитувач гаманця накладався сам на себе
    // кожні 15 с і множив навантаження саме тоді, коли backend і так важко.
    if(walletInFlight.current)return;
    walletInFlight.current=true;
    try{
      try{const s=await api.walletStatus();setWalletPositions(s?.initialized?s.positions??[]:[])}catch{setWalletPositions([])}
      try{const pr=await api.protectiveStatus();setProtectiveOrders(pr?.orders??[])}catch{setProtectiveOrders([])}
    }finally{walletInFlight.current=false}
  },[]);
  useEffect(()=>{void loadWalletPositions();const timer=setInterval(()=>void loadWalletPositions(),15000);return()=>clearInterval(timer)},[loadWalletPositions]);
  const closePosition=async(position:WalletStatus['positions'][number])=>{
    try{if(typeof window.confirm==='function'&&!window.confirm(`Закрити позицію ${position.symbol}? Продасться вся кількість (${position.quantity}) за поточним Bid.`))return}catch{}
    setSellingSymbol(position.symbol);setPositionsNote(null);
    try{
      await api.walletSell(position.symbol,position.quantity,crypto.randomUUID());
      setPositionsNote(`Позицію ${position.symbol} закрито.`);
    }catch(cause){
      setPositionsNote(cause instanceof Error&&cause.message?cause.message:'Не вдалося закрити позицію.');
    }finally{setSellingSymbol(null);void loadWalletPositions()}
  };
  const loadHistory=useCallback(async()=>{try{setHistory(await api.historyStatus())}catch{setHistory(null)}finally{setHistoryLoaded(true)}},[]);
  useEffect(()=>{void loadHistory()},[loadHistory]);
  const loadParquet=useCallback(async()=>{try{setParquet(await api.historyParquetStatus())}catch{setParquet(null)}finally{setParquetLoaded(true)}},[]);
  useEffect(()=>{void loadParquet()},[loadParquet]);
  const loadDataset=useCallback(async()=>{try{setDataset(await api.historyDatasetStatus())}catch{setDataset(null)}finally{setDatasetLoaded(true)}},[]);
  useEffect(()=>{void loadDataset()},[loadDataset]);
  const predictionJournalInFlightRef=useRef(false);
  const loadPredictionJournal=useCallback(async()=>{if(predictionJournalInFlightRef.current)return;predictionJournalInFlightRef.current=true;try{setPredictionJournal(await api.predictionJournalStatus())}catch{setPredictionJournal(null)}finally{predictionJournalInFlightRef.current=false}},[]);
  useEffect(()=>{void loadPredictionJournal()},[loadPredictionJournal]);
  const loadStorage=useCallback(async(includeUnpinned=false)=>{
    try{setStorageReport(includeUnpinned?await api.systemStorageCleanup({apply:false,include_unpinned_parquet:true}):await api.systemStorage())}catch{/* наступне оновлення спробує ще раз */}
  },[]);
  const runStorageCleanup=async(includeUnpinned:boolean)=>{
    setStorageBusy(true);setStorageNote('');
    try{
      const report=await api.systemStorageCleanup({apply:true,include_unpinned_parquet:includeUnpinned});
      setStorageReport(report);
      setStorageNote(`Прибрано файлів: ${report.deleted_files??0} · звільнено ${fmtBytes(report.deleted_bytes??0)}${report.errors?.length?` · помилок видалення: ${report.errors.length}`:''}. Історія, гаманець і журнали очисткою не чіпаються.`);
      void loadHistory();void loadParquet();
    }catch{setStorageNote('Очистка не виконалась — натисніть «Що можна прибрати?» і спробуйте ще раз.')}
    finally{setStorageBusy(false)}
  };
  const loadSelfcheck=useCallback(async(force=false)=>{
    if(selfcheckInFlight.current)return;
    selfcheckInFlight.current=true;
    setSelfcheckBusy(true);
    try{const report=await api.systemSelfcheck(force);selfcheckReportRef.current=report;setSelfcheck(report);void loadHistory();void loadParquet();void loadDataset();void loadPredictionJournal();void loadStorage()}catch{/* наступна автоматична перевірка повторить */}finally{selfcheckInFlight.current=false;setSelfcheckBusy(false);setSelfcheckLoaded(true)}
  },[]);
  useEffect(()=>{void loadSelfcheck();const timer=setTimeout(()=>{const report=selfcheckReportRef.current;if(!report||report.status!=='ok'){selfcheckCountdownRef.current=30;setSelfcheckCountdown(30);void loadSelfcheck()}},3000);return()=>clearTimeout(timer)},[loadSelfcheck]); // 0.1.80: на старті ще одна перевірка за 3 с, якщо перша не показала «ок»
  const collectParquet=async()=>{setParquetBusy(true);setHistoryNote(null);try{const histInterval=HISTORY_INTERVALS.includes(interval)?interval:'1m';const data=await api.historyParquetExport('ALL',histInterval);const rows=data.results.reduce((sum,item)=>sum+item.rows,0);setHistoryNote(`Експортовано в Parquet (${histInterval}): ${data.results.length} файлів, ${rows.toLocaleString('en-US')} рядків.${data.skipped.length?` Пропущено без свічок: ${data.skipped.length}.`:''}${data.failed.length?` Не вдалося (${data.failed.length}): ${data.failed.slice(0,8).map(item=>item.symbol).join(', ')}${data.failed.length>8?'…':''}.`:''}`);void loadParquet()}catch(cause){setHistoryNote(cause instanceof Error&&cause.message?cause.message:'Не вдалося експортувати в Parquet. Потрібно один раз запустити SETUP.bat (встановлює pyarrow) і перезапустити програму.')}finally{setParquetBusy(false)}};
  const applyKeepAwake=(enabled:boolean)=>{try{localStorage.setItem('crypto-ai-scalper.keep-awake.v1',enabled?'1':'0')}catch{};window.marketApi?.setKeepAwake?.(enabled)?.catch(()=>{})};
  useEffect(()=>{if(keepAwake)applyKeepAwake(true)},[]); // blocker не переживає перезапуск програми
  // NOTIFY-001 (0.6.0): polling сповіщень кожні 5 с; курсор рухається завжди
  // (вимкнені сповіщення не накопичують беклог на ввімкнення), показ/звук —
  // лише за налаштуваннями (enabled, minLevel, sound).
  const notifySettingsRef=useRef(notifySettings);
  useEffect(()=>{notifySettingsRef.current=notifySettings},[notifySettings]);
  const notifyLastIdRef=useRef(0);
  const showNotifications=(items: NotificationItem[])=>{
    const settings=notifySettingsRef.current;
    if(!settings.enabled)return;
    const fresh=items.filter(item=>settings.minLevel==='all'||item.level==='warn'||item.level==='error');
    if(fresh.length===0)return;
    setToasts(prev=>[...prev,...fresh].slice(-5));
    if(settings.sound)for(const item of fresh.slice(-3))playNotificationSound(item.level);
  };
  const closeToast=useCallback((id:number)=>setToasts(prev=>prev.filter(item=>item.id!==id)),[]);
  useEffect(()=>{
    let cancelled=false;
    let inFlight=false; // 0.2.71: поки попередній poll чекає backend, нових не плодимо — під навантаженням вони лише накладалися й множили тайм-аути в консолі
    const poll=async()=>{
      if(inFlight)return;
      inFlight=true;
      try{
        const report=await api.notifications(notifyLastIdRef.current);
        if(cancelled)return;
        notifyLastIdRef.current=report.latest_id;
        setNotifyLatestId(report.latest_id);
        if(!notifyBaselineRef.current){
          notifyBaselineRef.current=true;
          if(!localStorage.getItem('crypto-ai-scalper.notifications.readId.v1')){
            setNotifyReadId(report.latest_id);
            try{localStorage.setItem('crypto-ai-scalper.notifications.readId.v1',String(report.latest_id));}catch{}
          }
        }
        showNotifications(report.items);
      }catch{/* наступний poll повторить */}
      finally{inFlight=false}
    };
    void poll();
    const timer=window.setInterval(()=>void poll(),5000);
    return ()=>{cancelled=true;window.clearInterval(timer)};
  },[]);
  const updateNotifySettings=(patch: Partial<NotificationSettings>)=>{
    setNotifySettings(prev=>{
      const next={...prev,...patch};
      try{localStorage.setItem(NOTIFY_SETTINGS_KEY,JSON.stringify(next))}catch{}
      return next;
    });
  };
  const saveSignalNotify=(patchBody:{enabled?:boolean;sound?:boolean;types?:Partial<Record<SignalNotifyType,boolean>>})=>{
    setSignalSettings(prev=>{
      if(!prev)return prev;
      return {...prev,notifications:{...prev.notifications,
        ...(patchBody.enabled!==undefined?{enabled:patchBody.enabled}:{}),
        ...(patchBody.sound!==undefined?{sound:patchBody.sound}:{}),
        types:{...prev.notifications.types,...(patchBody.types??{})}}};
    });
    if(patchBody.enabled!==undefined)updateNotifySettings({enabled:patchBody.enabled});
    if(patchBody.sound!==undefined)updateNotifySettings({sound:patchBody.sound});
    void api.saveSignalSettings({notifications:patchBody}).then(setSignalSettings).catch(()=>void loadSignalSettings());
  };
  const notifyUnread=Math.max(0,notifyLatestId-notifyReadId);
  const toggleNotifyPanel=async()=>{
    const open=!notifyPanelOpen;
    setNotifyPanelOpen(open);
    if(!open)return;
    try{ const report=await api.notifications(0,200); setNotifyHistory(report.items); }
    catch{ setNotifyHistory([]); }
    setNotifyReadId(notifyLatestId);
    try{localStorage.setItem('crypto-ai-scalper.notifications.readId.v1',String(notifyLatestId));}catch{}
  };
  const sendTestNotification=async()=>{
    try{
      const item=await api.notificationsTest();
      notifyLastIdRef.current=Math.max(notifyLastIdRef.current,item.id);
      showNotifications([item]);
      setNotifyTestNote('Надіслано. Якщо сповіщення вимкнені вище — воно не покажеться, але канал працює.');
    }catch{setNotifyTestNote('Не вдалося надіслати тестове сповіщення — спробуйте ще раз.')}
  };
  const toggleKeepAwake=(enabled:boolean)=>{setKeepAwake(enabled);applyKeepAwake(enabled)};
  // 0.2.30: папка даних програми (запит користувача — дані на F: біля програми,
  // а не в AppData на C:). Поточний шлях/IPC дає оболонка; перенесення робить
  // головний процес (зупинка backend → копія → перевірка → перезапуск).
  type DataDirInfo={current:string;source:string;defaultDir:string;pointerPath:string;programDir:string;programDataDir:string};
  const [dataDirInfo,setDataDirInfo]=useState<DataDirInfo|null>(null);
  const [dataDirBusy,setDataDirBusy]=useState(false);
  const [dataDirNote,setDataDirNote]=useState<string|null>(null);
  const loadDataDir=async()=>{try{const info=await window.marketApi?.getDataDir?.();if(info)setDataDirInfo(info as DataDirInfo)}catch{/* одна браузерна перевірка не критична */}};
  useEffect(()=>{if(activePage==='Налаштування'){void loadDataDir(); void loadSignalSettings();}},[activePage,loadSignalSettings]);
  const migrateDataDir=async(mode:'program'|'custom'|'default')=>{
    setDataDirBusy(true);setDataDirNote(null);
    try{
      const result=await window.marketApi?.migrateDataDir?.(mode);
      if(!result)setDataDirNote('Змінити папку даних можна лише у застосунку (не у браузерному прев’ю).');
      else if(result.cancelled)setDataDirNote(null);
      else if(result.already)setDataDirNote(`Дані вже лежать тут: ${result.current}`);
      else if(result.ok)setDataDirNote(`Готово: дані тепер у папці ${result.target} (${result.files} файлів). Стара папка лишилася резервною копією.`);
      else setDataDirNote('Операцію скасовано.');
    }catch(cause){
      const raw=cause instanceof Error&&cause.message?cause.message:'Не вдалося перенести дані.';
      setDataDirNote(raw.replace(/^Error invoking remote method '[^']+':\s*/,''));
    }finally{setDataDirBusy(false);void loadDataDir()}
  };
  const collectDataset=async()=>{setDatasetBusy(true);setHistoryNote(null);try{const histInterval=HISTORY_INTERVALS.includes(interval)?interval:'1m';const data=await api.historyDatasetBuild('ALL',histInterval);const labels:Record<string,string>={OK:'дані цілі',DEGRADED:'є прогалини в даних',INVALID:'є невалідні серії',INCOMPLETE:'зібрано не повністю'};const labelCounts=data.label_counts;const labelPct=data.label_counts_pct;const labelNote=data.total_labeled_rows!=null&&labelCounts?` Міток triple-barrier: розмічено ${data.total_labeled_rows.toLocaleString('en-US')} (спочатку тейк ${(labelCounts.TP_FIRST??0).toLocaleString('en-US')} (${labelPct?.TP_FIRST??'—'}%), спочатку стоп ${(labelCounts.SL_FIRST??0).toLocaleString('en-US')} (${labelPct?.SL_FIRST??'—'}%), час вийшов ${(labelCounts.TIMEOUT??0).toLocaleString('en-US')} (${labelPct?.TIMEOUT??'—'}%), обидві межі в одній свічці ${(labelCounts.AMBIGUOUS??0).toLocaleString('en-US')} (${labelPct?.AMBIGUOUS??'—'}%)).`:'';setHistoryNote(`Датасет ${data.dataset_id} (${histInterval}): ${labels[data.status]??data.status}. Серій ${data.series_count} (цілих: ${data.ok_count}, із прогалинами: ${data.degraded_count}, невалідних: ${data.invalid_count}, помилок: ${data.error_count}${data.skipped_count?`, виключено без Parquet: ${data.skipped_count}`:''}), рядків: ${data.total_rows.toLocaleString('en-US')}.${data.total_missing_steps?` Пропущено свічок загалом: ${data.total_missing_steps.toLocaleString('en-US')}.`:''}${data.degraded_count&&data.first_degraded?.length?` Серії з прогалинами: ${data.first_degraded.map(item=>`${item.symbol} (${item.interval}): пропущено свічок ${item.missing_steps}`).join(', ')}${data.degraded_count>data.first_degraded.length?` та інші (${data.degraded_count-data.first_degraded.length})`:''}.`:''} Повних рядків ознак: ${data.total_feature_rows.toLocaleString('en-US')} (11 ознак; перші 25 свічок кожної серії — прогрів).${labelNote}${data.error_count?` Помилок серій: ${data.error_count}${data.first_errors?.length?` (перші: ${data.first_errors.map(item=>`${item.symbol}: ${item.issue}`).join('; ')})`:''}.`:''}${data.skipped_count&&data.first_skipped?.length?` Виключено без Parquet (авто): ${data.first_skipped.map(item=>item.symbol).join(', ')} — не помилка, монета не тягнеться для цього інтервалу.`:''}`);void loadDataset()}catch(cause){setHistoryNote(cause instanceof Error&&cause.message?cause.message:'Не вдалося зібрати датасет. Спершу експортуйте історію в Parquet.')}finally{setDatasetBusy(false)}};
  const journalNote=(data:{journal?:{seq:number};journal_error?:string})=>data.journal?` Запис у журнал прогнозів: №${data.journal.seq}.`:data.journal_error?` ${data.journal_error}`:'';
  const failTraining=(message:string)=>{setHistoryNote(message);setTrainingError(message);};
  const collectBaselines=async()=>{setBaselinesBusy(true);setHistoryNote(null);setTrainingError(null);try{const histInterval=HISTORY_INTERVALS.includes(interval)?interval:'1m';const data=await api.historyBaselines(activeSymbol,histInterval,5);const momentum=data.strategies.momentum;const naive=data.strategies.always_up;setHistoryNote(`Бейзлайн ${data.symbol} (${histInterval}, горизонт ${data.horizon_bars} барів): momentum ${momentum.accuracy_pct}% точності на тесті (${data.test_rows} рядків) проти наївного «завжди вгору» ${naive.accuracy_pct}%. Це точка відліку, не сигнал.${journalNote(data)}`);void loadPredictionJournal()}catch(cause){failTraining(cause instanceof Error&&cause.message?cause.message:'Не вдалося оцінити бейзлайни. Спершу експортуйте історію в Parquet; треба щонайменше ~95 свічок цієї монети.')}finally{setBaselinesBusy(false)}};
  const collectWalkForward=async()=>{setWfBusy(true);setHistoryNote(null);setTrainingError(null);try{const histInterval=HISTORY_INTERVALS.includes(interval)?interval:'1m';const data=await api.historyBaselines(activeSymbol,histInterval,5,5);const logistic=data.strategies.logistic;const naive=data.strategies.always_up;const trendRegimes=data.regime_breakdown?.trend;const regimeNote=trendRegimes?` Режими тренду (logistic): угору ${trendRegimes.up?.logistic?.accuracy_pct??'—'}%, униз ${trendRegimes.down?.logistic?.accuracy_pct??'—'}%, діапазон ${trendRegimes.range?.logistic?.accuracy_pct??'—'}%.`:'';setHistoryNote(`Walk-forward ${data.symbol} (${histInterval}, горизонт ${data.horizon_bars} барів, фолдів ${data.folds_count??5}): logistic ${logistic?logistic.accuracy_pct+'%':'немає даних'}, forest ${data.strategies.forest?data.strategies.forest.accuracy_pct+'%':'немає даних'}, boosting ${data.strategies.boosting?data.strategies.boosting.accuracy_pct+'%':'немає даних'} проти наївного «завжди вгору» ${naive.accuracy_pct}% на ${data.test_rows} тестових рядках${logistic?.brier_score!=null?` (Brier ${logistic.brier_score}${logistic.calibration?`, ECE ${logistic.calibration.expected_calibration_error}`:''})`:''}.${logistic?.advantage_verdict?` Вердикт: ${logistic.advantage_verdict==='ADVANTAGE_CONFIRMED'?'перевагу logistic над наївними правилами ПІДТВЕРДЖЕНО (статистично значущо: поправлений 95% ДІ точності вище за majority)':`перевагу НЕ підтверджено (потрібні accuracy вища за більшість класу, Brier < 0.25 і статистично значуща перевага — поправлений на ${logistic.accuracy_ci95_adjusted?'2 моделі ':''}95% ДІ Вілсона вище за majority; зараз ${logistic.advantage_margin_pct??'—'} п.п. до більшості на ${logistic.scored?fmt(logistic.scored,0)+' рядках':'цих даних'})`}.`:''}${regimeNote}${logistic?.calibration_correction?` Калібрувальне виправлення (Platt, logistic; налаштоване на першій половині тесту, виміряне на другій): log-loss ${logistic.calibration_correction.eval_log_loss_raw?.toFixed(4)??'—'} → ${logistic.calibration_correction.eval_log_loss_calibrated?.toFixed(4)??'—'}, Brier ${logistic.calibration_correction.eval_brier_raw?.toFixed(4)??'—'} → ${logistic.calibration_correction.eval_brier_calibrated?.toFixed(4)??'—'}${logistic.calibration_correction.eval_log_loss_isotonic!=null?`, isotonic log-loss ${logistic.calibration_correction.eval_log_loss_raw?.toFixed(4)??'—'} → ${logistic.calibration_correction.eval_log_loss_isotonic.toFixed(4)} (кращий метод: ${logistic.calibration_correction.best_method==='isotonic'?'ізотонічне':'Platt'})`:''}.`:''} Це надійніша перевірка, але все ще не сигнал.${journalNote(data)}`);void loadPredictionJournal()}catch(cause){failTraining(cause instanceof Error&&cause.message?cause.message:'Не вдалося виконати walk-forward. Спершу експортуйте історію в Parquet; на весь рядок треба щонайменше ~240 свічок цієї монети.')}finally{setWfBusy(false)}};
  const collectHorizonComparison=async()=>{
    setWfBusy(true);setHistoryNote(null);setTrainingError(null);
    try{
      const histInterval=HISTORY_INTERVALS.includes(interval)?interval:'1m';
      const data=await api.historyHorizonComparison(activeSymbol,histInterval,5);
      const pct=(value:number|null|undefined)=>value==null?'—':`${value}%`;
      const parts=data.comparisons.map(item=>{
        if(item.error||!item.strategies)return `${item.horizon_bars} барів: немає даних`;
        return `${item.horizon_bars}: logistic ${pct(item.strategies.logistic?.accuracy_pct)}, forest ${pct(item.strategies.forest?.accuracy_pct)}, завжди угору ${pct(item.strategies.always_up?.accuracy_pct)}`;
      });
      setHistoryNote(`Порівняння горизонтів ${data.symbol} (${histInterval}, walk-forward, фолдів ${data.folds_count}): ${parts.join(' · ')}. Горизонт — на скільки свічок уперед дивиться прогноз; це порівняння моделей, не торговий сигнал.${journalNote(data)}`);void loadPredictionJournal();
    }catch(cause){
      failTraining(cause instanceof Error&&cause.message?cause.message:'Не вдалося порівняти горизонти. Спершу експортуйте історію в Parquet і зіберіть датасет; на серію треба щонайменше ~240 свічок цієї монети.');
    }finally{setWfBusy(false)}
  };
  const collectTripleBarrier=async()=>{
    setWfBusy(true);setHistoryNote(null);setTrainingError(null);
    try{
      const histInterval=HISTORY_INTERVALS.includes(interval)?interval:'1m';
      const data=await api.historyTripleBarrier(activeSymbol,histInterval);
      const pct=(name:string)=>data.counts_pct?.[name]??'—';
      setHistoryNote(`Triple-barrier мітки ${data.symbol} (${histInterval}, тейк ${data.tp_mult}×ATR / стоп ${data.sl_mult}×ATR / вертикаль ${data.vertical_bars} барів): спочатку тейк ${data.counts.TP_FIRST} (${pct('TP_FIRST')}%), спочатку стоп ${data.counts.SL_FIRST} (${pct('SL_FIRST')}%), час вийшов ${data.counts.TIMEOUT} (${pct('TIMEOUT')}%), обидві межі в одній свічці ${data.counts.AMBIGUOUS} (${pct('AMBIGUOUS')}%); розмічено ${data.labeled_rows} з ${data.rows_total}. Це розмітка для майбутніх моделей, не сигнал.${journalNote(data)}`);void loadPredictionJournal();
    }catch(cause){
      failTraining(cause instanceof Error&&cause.message?cause.message:'Не вдалося порахувати triple-barrier мітки. Спершу експортуйте історію в Parquet; на серію треба щонайменше ~100 свічок цієї монети.');
    }finally{setWfBusy(false)}
  };
  const collectPerBarPredictions=async()=>{
    setPerBarBusy(true);setHistoryNote(null);setTrainingError(null);
    try{
      const histInterval=HISTORY_INTERVALS.includes(interval)?interval:'1m';
      const data=await api.historyPerBarPredictions(activeSymbol,histInterval,5);
      setHistoryNote(`Прогнози по свічках ${data.symbol} (${histInterval}, ${data.strategy}, горизонт ${data.horizon_bars} барів): записано ${data.predictions_recorded??0} прогнозів у журнал по свічках (AI1–AI3 і AI6 — напрям угору/униз, AI4 — очікуваний рух у %; окремі записи кожної моделі), влучень AI1 ${data.correct} з ${data.scored}${data.accuracy_pct!=null?` (${data.accuracy_pct}%)`:''}${data.brier_score!=null?`, Brier ${data.brier_score}`:''}${data.regression?` AI4 відстань: помилка ходу MAE ${data.regression.mae_return_pct??'—'}%, напрям AI4 ${data.regression.accuracy_pct??'—'}%.`:''}${data.multi&&data.multi.scored>0?` AI5 (1m+5m): напрям угору ${data.multi.accuracy_pct??'—'}%, очікуваний рух MAE ${data.multi.mae_return_pct??'—'}%.`:''} Це перевірка на закритих свічках із відомим результатом, не сигнал.${data.prediction_log_error?` ${data.prediction_log_error}`:''}${journalNote(data)}`);
      void loadPredictionJournal();
    }catch(cause){
      failTraining(cause instanceof Error&&cause.message?cause.message:'Не вдалося записати прогнози по свічках. Спершу експортуйте історію в Parquet і зберіть датасет.');
    }finally{setPerBarBusy(false)}
  };
  // 0.2.68: опитування фонового масового прогону переживає тимчасові
  // збої звʼязку — під важким тренуванням backend іноді відповідає
  // довше за IPC-тайм-аут, і раніше один такий збій мовчки вбивав
  // спостереження (у користувача тренування «ставало» на 140-й монеті,
  // хоча задача у програмі ще йшла). Терпимо до 10 поспіль невдач
  // (~30 с), далі — чесна помилка нагору, прогін у програмі не чіпаємо.
  const pollPerBarAll=async(initial:PerBarBulkStatus,onTick:(current:PerBarBulkStatus)=>void):Promise<PerBarBulkStatus>=>{
    let status=initial;
    let failures=0;
    while(status?.running){
      onTick(status);
      setBulkStatus(status); // 0.2.91: жива панель «Арена ШІ» бачить прогрес
      await new Promise(resolve=>setTimeout(resolve,3000));
      try{
        status=await api.historyPerBarAllStatus();
        failures=0;
      }catch(cause){
        failures+=1;
        if(failures>=10)throw cause;
      }
    }
    if(status)setBulkStatus(status); // фінальний стан — для панелі арени
    return status;
  };
  const collectPerBarPredictionsAll=async()=>{
    const histInterval=HISTORY_INTERVALS.includes(interval)?interval:'1m';
    setPerBarAllBusy(true); setHistoryNote(null);setTrainingError(null);
    try{
      // 0.2.35: прогін живе у backend (фонова задача) — фронт лише опитує
      // статус. Так прогін не вмирає від тайм-аутів і його видно/зупиняти
      // можна з будь-якої сторінки програми.
      const status=await pollPerBarAll(await api.historyPerBarAll(histInterval,5), current=>{
        setHistoryNote(`Прогнози по всіх монетах (${histInterval}): ${current.done}/${current.total} монет — записано нових прогнозів: ${current.recorded}${current.skipped_done?` · готових пропущено: ${current.skipped_done}`:''}${current.failed.length?` · пропущено ${current.failed.length}`:''}${current.current?` · зараз ${current.current}`:''}… Прогін іде у фоні програми: можна ходити по сторінках, але не закривайте програму.`);
      });
      if(status.error){
        failTraining(`Масовий прогін зупинився на монеті ${status.done}/${status.total}: ${status.error} Записано нових прогнозів: ${status.recorded}. Повторний запуск безпечний — готові монети пропустяться.`);
      }else if(status.cancelled){
        setHistoryNote(`Масовий прогін зупинено вручну на монеті ${status.done}/${status.total}: записано нових прогнозів ${status.recorded}${status.skipped_done?`, готових пропущено: ${status.skipped_done}`:''}. Повторний запуск безпечний — готові монети пропустяться швидко.`);
      }else{
        setHistoryNote(`Масовий прогін завершено: ${status.done} монет (${histInterval}), записано ${status.recorded} нових прогнозів по свічках (AI1–AI3 і AI6 — напрям угору/униз, AI4 — очікуваний рух у %, на 1m ще AI5 1m+5m; окремі записи кожної моделі)${status.skipped_done?`, готових пропущено: ${status.skipped_done}`:''}${status.failed.length?`; пропущено ${status.failed.length}: ${status.failed.slice(0,8).join(', ')}${status.failed.length>8?'…':''}`:''}. Це перевірки на закритих свічках, не сигнали; арена моделей оновлена під цим блоком.`);
      }
      void loadPredictionJournal();
    }catch(cause){
      failTraining(`${cause instanceof Error&&cause.message?cause.message:'Не вдалося запустити масовий прогін прогнозів по свічках.'} Якщо прогін уже стартував — він міг лишитися у фоні програми: повторний запуск безпечний, готові монети пропустяться.`);
    }finally{setPerBarAllBusy(false)}
  };
  const collectLivePredictions=async(fromHistory=false)=>{
    setLiveBusy(true);setHistoryNote(null);setTrainingError(null);
    try{
      const histInterval=HISTORY_INTERVALS.includes(interval)?interval:'1m';
      const data=fromHistory
        ? await api.historyLiveFromHistory(activeSymbol,histInterval,5)
        : await api.historyLivePredictions(activeSymbol,histInterval,5);
      setHistoryNote(`${fromHistory?'Live-прогнози з історії':'Live-прогнози'} ${data.symbol} (${histInterval}, ${data.strategy}, горизонт ${data.horizon_bars} барів): нових прогнозів ${data.predicted_new??0} (результат ще не настав), закрито старих ${data.resolved??0}${data.pending_total!=null?`, усього очікує результату: ${data.pending_total}`:''}. Прогноз за закритою свічкою — оцінка моделі, не сигнал.${data.latest_explanation?` Найновіший сигнал ${data.latest_explanation.direction} (p↑=${data.latest_explanation.probability_up}): головне — ${data.latest_explanation.top.map(item=>`${item.feature} (${item.contribution>0?'+':''}${item.contribution})`).join(', ')} (внески ознак у logit; пояснення, не гарантія).`:''}${data.resolution_error?` ${data.resolution_error}`:''}${data.prediction_log_error?` ${data.prediction_log_error}`:''}${journalNote(data)}`);
      void loadPredictionJournal();
    }catch(cause){
      failTraining(cause instanceof Error&&cause.message?cause.message:'Не вдалося записати live-прогнози. Спершу експортуйте історію в Parquet і зберіть датасет.');
    }finally{setLiveBusy(false)}
  };
  const collectTripleBarrierModel=async()=>{
    setWfBusy(true);setHistoryNote(null);setTrainingError(null);
    try{
      const histInterval=HISTORY_INTERVALS.includes(interval)?interval:'1m';
      const data=await api.historyTripleBarrierModel(activeSymbol,histInterval);
      setHistoryNote(`Модель міток ${data.symbol} (${histInterval}, ${data.strategy}, тейк ${data.tp_mult}×ATR / стоп ${data.sl_mult}×ATR / вертикаль ${data.vertical_bars} барів): вчиться передбачати, що швидше — тейк чи стоп; влучень ${data.correct} з ${data.scored}${data.accuracy_pct!=null?` (${data.accuracy_pct}%)`:''}${data.decisive_share_pct!=null?`; вирішальних барів ${data.decisive_share_pct}% (${data.decisive_rows} з ${data.labeled_rows}) — точність лише за ними`:''} проти більшості класу ${data.majority_accuracy_pct??'—'}%${data.brier_score!=null?`, Brier ${data.brier_score}`:''}; навчено на ${data.train_rows} рядках (ембарго ${data.embargo_rows})${data.forest_accuracy_pct!=null?`; forest (дерева) на тих самих рядках: ${data.forest_correct} з ${data.forest_scored} (${data.forest_accuracy_pct}%, Brier ${data.forest_brier_score})`:''}; таймаут/неоднозначні (${data.excluded_timeout_rows+data.excluded_ambiguous_rows} рядків) у навчання не ввійшли. Це оцінка розмітки, не сигнал.${journalNote(data)}`);
      void loadPredictionJournal();
    }catch(cause){
      failTraining(cause instanceof Error&&cause.message?cause.message:'Не вдалося навчити модель міток. Спершу експортуйте історію в Parquet і зберіть датасет; треба більше розмічених свічок із визначеним першим дотиком.');
    }finally{setWfBusy(false)}
  };
  // BACKTEST-003 (0.1.111): бар'єри з полів; порожнє поле = без бар'єра.
  const backtestBarriers=()=>{
    const stopLossPct=backtestStopLoss.trim()===''?undefined:Number(backtestStopLoss);
    const takeProfitPct=backtestTakeProfit.trim()===''?undefined:Number(backtestTakeProfit);
    return {stopLossPct:stopLossPct!==undefined&&Number.isFinite(stopLossPct)?stopLossPct:undefined,
      takeProfitPct:takeProfitPct!==undefined&&Number.isFinite(takeProfitPct)?takeProfitPct:undefined};
  };
  const barrierNote=(data:{stop_loss_pct?:number|null;take_profit_pct?:number|null;barrier_exits?:number|null;ambiguous_exits?:number|null})=>(
    data.stop_loss_pct==null&&data.take_profit_pct==null?''
    :` Бар'єри: стоп ${data.stop_loss_pct??'вимк.'}%, тейк ${data.take_profit_pct??'вимк.'}% від входу; виходів за бар'єрами ${data.barrier_exits??0} (із них неоднозначних свічок ${data.ambiguous_exits??0} — стоп першим, консервативно).`
  );
  const collectBacktest=async()=>{
    setBacktestBusy(true);setHistoryNote(null);setTrainingError(null);
    try{
      const histInterval=HISTORY_INTERVALS.includes(interval)?interval:'1m';
      const data=await api.historyBacktest(activeSymbol,histInterval,backtestStrategy,backtestBarriers());
      setHistoryNote(`Бектест ${data.symbol} (${histInterval}, ${data.strategy}, комісія ${(data.fee_rate_each_side*100).toFixed(2)}% за бік): угод ${data.trades} (виграшних ${data.wins}), фінальний капітал ${data.final_equity.toLocaleString('en-US')} USDT (${data.total_return_pct}%), buy&hold ${data.buy_hold_return_pct}%, комісій сплачено ${data.fees_paid.toLocaleString('en-US')} USDT, макс. просадка ${data.max_drawdown_pct}%, у ринку ${data.exposure_pct??'—'}% часу.${barrierNote(data)} Це симуляція на минулих свічках (сигнал — на закритті, угода — за відкриттям наступної), не результат і не сигнал.${data.data_sha256?` Відбиток даних #${data.data_sha256.slice(0,8)} — повторний прогін на незмінених даних дасть ті самі цифри.`:''}${journalNote(data)}`);
      void loadPredictionJournal();
    }catch(cause){
      failTraining(cause instanceof Error&&cause.message?cause.message:'Не вдалося прогнати бектест. Спершу експортуйте історію в Parquet; треба щонайменше ~95 свічок цієї монети.');
    }finally{setBacktestBusy(false)}
  };
  const collectBacktestModel=async()=>{
    setBacktestBusy(true);setHistoryNote(null);setTrainingError(null);
    try{
      const histInterval=HISTORY_INTERVALS.includes(interval)?interval:'1m';
      const data=await api.historyBacktestModel(activeSymbol,histInterval,backtestModelKind,Number(backtestHorizon),backtestBarriers());
      setHistoryNote(`Бектест моделі ${data.symbol} (${histInterval}, горизонт ${data.horizon_bars??backtestHorizon}, ${data.strategy}, комісія ${(data.fee_rate_each_side*100).toFixed(2)}% за бік): угод ${data.trades} (виграшних ${data.wins}), фінальний капітал ${data.final_equity.toLocaleString('en-US')} USDT (${data.total_return_pct}%), buy&hold ${data.buy_hold_return_pct}%, комісій сплачено ${data.fees_paid.toLocaleString('en-US')} USDT, макс. просадка ${data.max_drawdown_pct}%, у ринку ${data.exposure_pct??'—'}% часу; перетренувань ${data.retrains??'—'} на зростаючому вікні (без підглядання в майбутнє).${barrierNote(data)} Це симуляція на минулих свічках, не результат і не сигнал.${data.data_sha256?` Відбиток даних #${data.data_sha256.slice(0,8)} — повторний прогін на незмінених даних дасть ті самі цифри.`:''}${journalNote(data)}`);
      void loadPredictionJournal();
    }catch(cause){
      failTraining(cause instanceof Error&&cause.message?cause.message:'Не вдалося прогнати бектест моделі. Спершу експортуйте історію в Parquet; треба більше розмічених свічок для тренування моделі.');
    }finally{setBacktestBusy(false)}
  };
  const labModeLabel=(name:string|null|undefined):string=>{
    const labels:Record<string,string>={combo:'COMBO (голосування)',logistic:'Genri (логістична модель)',forest:'Orest (ліс дерев)',boosting:'Hrom (бустинг)',book_agent:'Knyha (AI7 · книга + лідер гонки)',momentum:'Імпульс',mean_reversion:'Повернення до середнього',rsi_rule:'Правило RSI',sr_bounce:'Відскок від рівнів S/R',candle_pattern:'Свічкові патерни',volume_breakout:'Пробій на обсязі',whale_flow:'Великі гравці (обсяг)',always_up:'Завжди вгору (наївне)'};
    return name?labels[name]??name:'—';
  };
  const labVoteWord=(vote:number|null|undefined):string=>vote===1?'вгору':vote===-1?'вниз':'флет';
  const collectLabRace=async()=>{
    setLabBusy(true);setHistoryNote(null);
    try{
      const histInterval=HISTORY_INTERVALS.includes(interval)?interval:'1m';
      const budget=Number(labBudget);
      if(!Number.isFinite(budget)||budget<=0){setHistoryNote('Бюджет лабораторії має бути додатним числом, наприклад 10000.');return}
      const horizonRaw=Math.trunc(Number(labHorizon));
      const horizon=Number.isFinite(horizonRaw)&&horizonRaw>=1&&horizonRaw<=60?horizonRaw:5;
      const data=await api.labRace(activeSymbol,histInterval,budget,horizon);
      setLabReport(data);
      setHistoryNote(`Лабораторія ${data.symbol} (${histInterval}, горизонт ${data.horizon_bars}): кожен із ${data.modes.length} режимів торгував на однаковому віртуальному бюджеті ${fmt(data.budget_usdt)} USDT із комісією ${(data.fee_rate_each_side*100).toFixed(2)}% за бік — справжній гаманець не задіяно. Лідери: загалом ${labModeLabel(data.leaders.total)}; найкращий день ${labModeLabel(data.leaders.day)}; тиждень ${labModeLabel(data.leaders.week)}; місяць ${labModeLabel(data.leaders.month)}. Це перевірка книжкових правил і моделей на минулому, не торговий сигнал.`);
    }catch(cause){
      setHistoryNote(cause instanceof Error&&cause.message?cause.message:'Не вдалося прогнати лабораторію. Спершу експортуйте історію в Parquet; треба щонайменше кілька сотень свічок цієї монети.');
    }finally{setLabBusy(false)}
  };
  const signalModelLabel=(strategy:string):string=>{
    const labels:Record<string,string>={logistic:'Genri',forest:'Orest',knn:'Kum',regression:'Krok',multi_1m5m:'Bliz',boosting:'Hrom',book_agent:'Knyha'};
    return labels[strategy]??strategy;
  };
  const collectTopSignals=async()=>{
    setSignalsBusy(true);setSignalsNote(null);
    try{
      const histInterval=HISTORY_INTERVALS.includes(interval)?interval:'1m';
      const limitRaw=Math.trunc(Number(signalsLimit));
      const limit=Number.isFinite(limitRaw)&&limitRaw>=1&&limitRaw<=25?limitRaw:8;
      const data=await api.topSignals(histInterval,limit);
      setSignalsReport(data);
      const strongestUp=data.coins.find(coin=>coin.direction==='up');
      setSignalsNote(strongestUp
        ?`Сигнали зараз (${histInterval}): найсильніший угору — ${strongestUp.symbol} (шанс ${strongestUp.combined_prob_up!=null?Math.round(strongestUp.combined_prob_up*100)+'%':'—'}, ${strongestUp.signal_label.toLowerCase()}). Ваги моделей: ${data.weights_basis==='arena_accuracy'?'за доведеною точністю з арени «Битва AI»':'рівні (арена ще не назбирала статистики)'}. Це обʼєднана думка моделей на закритих свічах, не фінансова порада.`
        :'Сигнали зараз рахуються — жодна монета не дала сигналу угору вище суперечки; таблиця нижче показує чесний розклад по кожній.');
    }catch(cause){
      setSignalsNote(cause instanceof Error&&cause.message?cause.message:'Не вдалося порахувати сигнали. Спершу зберіть історію свічок на сторінці «Стан системи»; треба щонайменше 300 свічок на монету.');
    }finally{setSignalsBusy(false)}
  };
  const collectHistory=async(mode:'FEATURED'|'ALL',intervalOverride?:string)=>{
    setHistoryBusy(true);setHistoryNote(null);setHistoryFailed([]);
    try{
      const histInterval=intervalOverride&&HISTORY_INTERVALS.includes(intervalOverride)?intervalOverride:HISTORY_INTERVALS.includes(interval)?interval:'1m';
      let targets:string[];
      if(mode==='ALL'){
        // По одній парі за раз (0.1.66): фронт бачить прогрес і може
        // чесно показати «іде прогін», а не чекати одну довгу відповідь.
        let symbols=universe?.symbols;
        if(!symbols||!symbols.length){
          try{const loaded=await api.universe();symbols=loaded.symbols;setUniverse(loaded)}catch{symbols=[]}
        }
        targets=symbols&&symbols.length?symbols:[...featuredSymbols];
        // Свіжі й цілі пари повторно не качаємо (0.1.72): повторні натискання
        // автоматики тоді займають секунди, а не хвилини.
        try{
          const status=await api.historyStatus();
          const stepMs=HISTORY_INTERVAL_MS[histInterval]??60000;
          const nowMs=Date.now();
          // 0.2.39: вікно свіжості — щонайменше 2 години (було 3 кроки: для 1m
          // серії «старіли» за 3 хвилини, і кожен запуск качав універс заново).
          const fresh=new Set(status.entries.filter(entry=>entry.interval===histInterval&&entry.candles>0&&entry.gaps_total===0&&entry.last_open_time_ms!=null&&(nowMs-entry.last_open_time_ms)<=Math.max(10*stepMs,2*3600*1000)).map(entry=>entry.symbol));
          const needed=targets.filter(symbol=>!fresh.has(symbol));
          if(fresh.size&&needed.length<targets.length)setHistoryNote(`Докачую лише відсутні, застарілі та з прогалинами пари (${histInterval}): ${needed.length} з ${targets.length}…`);
          if(!needed.length){
            setHistoryNote(`Історія всіх пар (${histInterval}) уже свіжа й без прогалин — пропускаю.`);
            return {added:0,failed:[],aborted:false,skipped_unavailable:[] as string[]};
          }
          targets=needed;
        }catch{/* статус недоступний — качаємо всі пари, як раніше */}
      }else{
        targets=[...featuredSymbols];
      }
      let added=0;const failed:string[]=[];const skippedUnavailable:string[]=[];let consecutiveFailed=0;let aborted=false;
      setHistoryProgress({done:0,total:targets.length,interval:histInterval});
      for(let index=0;index<targets.length;index++){
        const target=targets[index];
        // Короткий зрив зв'язку (0.1.67): та сама пара пробується ще двічі
        // з паузами 1 с і 2 с — прогін продовжується сам, без повторного
        // натискання. Вісім невдач поспіль — стоп циклу (зв'язок ліг):
        // готові пари вже на диску, наступний запуск докачає лише відсутні.
        let ok=false;let lastError='';
        for(let attempt=0;attempt<3;attempt++){
          try{
            const data=await api.historyBackfill(target,histInterval);
            added+=data.results.reduce((sum,item)=>sum+item.added,0);
            if(data.failed.length)failed.push(...data.failed.map(item=>item.symbol));
            // 0.2.41: пара без історії на Binance — пропуск, а не помилка;
            // backend уже позначив її, повторно не пробуватимемо 7 днів.
            if(data.skipped_unavailable?.length)skippedUnavailable.push(...data.skipped_unavailable.map(item=>item.symbol));
            ok=true;break;
          }catch(cause){
            lastError=cause instanceof Error&&cause.message?cause.message:'';
            if(attempt<2)await new Promise(resolve=>setTimeout(resolve,attempt===0?1000:2000));
          }
        }
        if(ok){consecutiveFailed=0}else{failed.push(target+(lastError?`: ${lastError}`:''));consecutiveFailed++;}
        setHistoryProgress({done:index+1,total:targets.length,interval:histInterval});
        if(consecutiveFailed>=8){aborted=true;break;}
      }
      setHistoryFailed(failed);
      setHistoryNote(aborted
        ?`Збірку перервано: зв’язок з Binance перервався (завантажено свічок ${histInterval}: +${added.toLocaleString('en-US')}). Натисніть кнопку ще раз — уже завантажені пари не перекачуються, докачаються лише відсутні.`
        :`Завантажено свічок ${histInterval}: +${added.toLocaleString('en-US')}.${failed.length?` Не вдалося (${failed.length}): ${failed.slice(0,8).join(', ')}${failed.length>8?'…':''}.`:''}${skippedUnavailable.length?` Пропущено пар без історії на Binance: ${skippedUnavailable.length} (${skippedUnavailable.slice(0,8).join(', ')}${skippedUnavailable.length>8?'…':''}) — вони позначені в програмі, повторно не пробуватимуться 7 днів.`:''}`);
      void loadHistory();
      return {added,failed,aborted,skipped_unavailable:skippedUnavailable};
    }catch(cause){
      setHistoryNote(cause instanceof Error&&cause.message?cause.message:'Не вдалося завантажити історію.');
    }finally{
      setHistoryBusy(false);setHistoryProgress(null);
    }
  };
  const selected=prices[activeSymbol];
  const coin=coinMeta(activeSymbol);
  const allSymbols=useMemo(()=>{const base=[...featuredSymbols];for(const symbol of universe?.symbols??[])if(!base.includes(symbol))base.push(symbol);return base;},[universe]);
  const displayQuote=(symbol:string):Price|undefined=>{const live=prices[symbol];if(live)return live;const tick=universeTickers?.[symbol];if(!tick)return undefined;return {symbol,status:'TIME_UNVERIFIED',price:tick.price,change_24h_pct:tick.change_24h_pct,quote_volume_24h:tick.quote_volume_24h,high_24h:tick.high_24h||undefined,low_24h:tick.low_24h||undefined,local_receive_time:tickersFetchedAt??undefined};};
  const loadScanner=async(period:ScannerPeriod,refresh=false)=>{
    setScanLoadingPeriod(period);setScanError(null);
    try{
      const report=await api.marketScanner(period,refresh);
      setScanReports(previous=>({...previous,[period]:report}));
    }catch(cause){
      setScanError(cause instanceof Error&&cause.message?cause.message:'Не вдалося зібрати дані сканера. Спробуйте оновити трохи згодом.');
    }finally{setScanLoadingPeriod(null)}
  };
  const selectScanPeriod=(period:'24h'|ScannerPeriod)=>{
    setScanPeriod(period);setVisibleCount(20);
    if(period!=='24h'&&!scanReports[period])void loadScanner(period);
  };
  const activeScanReport=scanPeriod!=='24h'?scanReports[scanPeriod]:undefined;
  const scanCoinBySymbol=useMemo(()=>{const map:Record<string,ScannerReport['coins'][number]>={};for(const coin of activeScanReport?.coins??[])map[coin.symbol]=coin;return map;},[activeScanReport]);
  const tableCoins=useMemo(()=>{const query=coinSearch.trim().toUpperCase();if(scanPeriod!=='24h'){if(!activeScanReport)return[];const changeOf=(symbol:string)=>scanCoinBySymbol[symbol]?.change_pct??0;const volumeOf=(symbol:string)=>Number(scanCoinBySymbol[symbol]?.quote_volume_24h??0)||0;let source=activeScanReport.coins.map(coin=>coin.symbol).filter(symbol=>!query||symbol.includes(query));if(tableFilter==='gainers')source=source.filter(symbol=>changeOf(symbol)>0).sort((a,b)=>changeOf(b)-changeOf(a));else if(tableFilter==='losers')source=source.filter(symbol=>changeOf(symbol)<0).sort((a,b)=>changeOf(a)-changeOf(b));else if(tableFilter==='volume')source=source.sort((a,b)=>volumeOf(b)-volumeOf(a));return source.map(coinMeta);}let source=query?allSymbols.filter(symbol=>symbol.includes(query)):allSymbols;if(tableFilter!=='all'&&universeTickers){const numeric=(symbol:string,field:'change_24h_pct'|'quote_volume_24h')=>Number(universeTickers[symbol]?.[field]??0)||0;source=source.filter(symbol=>universeTickers[symbol]).sort((a,b)=>tableFilter==='gainers'?numeric(b,'change_24h_pct')-numeric(a,'change_24h_pct'):tableFilter==='losers'?numeric(a,'change_24h_pct')-numeric(b,'change_24h_pct'):numeric(b,'quote_volume_24h')-numeric(a,'quote_volume_24h'));}return source.map(coinMeta);},[allSymbols,coinSearch,tableFilter,universeTickers,scanPeriod,activeScanReport,scanCoinBySymbol]);
  const visibleTableCoins=tableCoins.slice(0,visibleCount);
  useEffect(()=>{
    const node=tableSentinelRef.current;if(!node)return;
    const loadMore=()=>setVisibleCount(count=>tableCoins.length?Math.min(count+20,tableCoins.length):count);
    let observer:IntersectionObserver|null=null;
    if(typeof IntersectionObserver!=='undefined'){
      // DIAG-001j: rootMargin=0 — підвантажуємо лише коли sentinel
      // СПРАВДІ у видимій області. Раніше 240px передфутаж + страховий
      // таймер кожні 2 с розгортали таблицю до сотень рядків без жодного
      // скролу користувача (скарга 27.12: «не прокручував униз»).
      observer=new IntersectionObserver(entries=>{if(entries.some(entry=>entry.isIntersecting))loadMore()},{rootMargin:'0px'});
      observer.observe(node);
    }
    // Запасний шлях: події коліщатка/прокрутки (0.1.53 — на Windows
    // користувача IntersectionObserver сам по собі не спрацьовував).
    // Працюємо тільки коли низ таблиці вже у видимій області.
    const onScrollOrWheel=()=>{const rect=node.getBoundingClientRect();if(rect.top<=window.innerHeight)loadMore()};
    window.addEventListener('wheel',onScrollOrWheel,{capture:true,passive:true});
    window.addEventListener('scroll',onScrollOrWheel,{capture:true,passive:true});
    window.addEventListener('resize',onScrollOrWheel,{passive:true});
    return ()=>{observer?.disconnect();window.removeEventListener('wheel',onScrollOrWheel,{capture:true});window.removeEventListener('scroll',onScrollOrWheel,{capture:true});window.removeEventListener('resize',onScrollOrWheel)};
  },[tableCoins.length,visibleCount,tableFilter,coinSearch,activePage]);
  const historyInterval=HISTORY_INTERVALS.includes(interval)?interval:'1m';
  // Підказка послідовності підготовки даних (0.1.54): кнопки є, а порядок
  // «коли що натискати» користувач не бачив. Рахуємо готовність кроків із
  // фактичних станів (історія → Parquet → датасет) і підказуємо наступний.
  const guideCandles=history?history.entries.filter(entry=>entry.interval===historyInterval).reduce((sum,entry)=>sum+entry.candles,0):0;
  const guideParquetEntries=parquet?parquet.entries.filter(entry=>entry.interval===historyInterval&&entry.rows>0):[];
  // 0.1.87: тривога лише при суттєвому відставанні експорту (≥1000 рядків),
  // як у самоперевірці. Графік постійно дописує хвіст — кілька свіжих свічок
  // у кількох серіях це норма, а не «!».
  const guideParquetStale=guideParquetEntries.reduce((sum,entry)=>sum+(entry.rows_behind??0),0)>=1000;
  const guideDatasetEntry=dataset?.datasets.find(entry=>entry.interval===historyInterval);
  // INCOMPLETE/INVALID (є помилкові серії) — не «готовий»: автоматика сама перезбирає (0.1.62).
  const guideDatasetReady=!!guideDatasetEntry&&(guideDatasetEntry.status==='OK'||guideDatasetEntry.status==='DEGRADED')&&guideDatasetEntry.error_count===0;
  // DEGRADED придатний для бейзлайнів, але автоматика має його долікувати (0.1.75).
  const guideDatasetComplete=!!guideDatasetEntry&&guideDatasetEntry.status==='OK'&&guideDatasetEntry.error_count===0;
  // Застарілий Parquet не блокує: датасет будується з наявного експорту,
  // оновити його можна будь-коли кнопкою кроку 2. Головна кнопка підказки
  // одразу виконує наступний крок, щоб не шукати дію очима по панелі.
  // Один клік «зробити все автоматично» (0.1.56): інтервал обрано на
  // графіку (1m/5m/…), далі ланцюжок історія → Parquet → датасет →
  // бейзлайн/walk-forward виконується сам; при першій помилці зупиняється
  // і пише, що робити вручну (або надіслати текст розробнику).
  const runAutoPipeline=async()=>{
    if(autoBusy)return;
    setAutoBusy(true);setAutoLoadingBusy(true);setHistoryNote(null);setTrainingError(null);
    const histInterval=HISTORY_INTERVALS.includes(interval)?interval:'1m';
    try{
      if(!guideCandles){
        setHistoryNote(`Автоматика · крок 1/5: збираю історію ${histInterval} основних монет…`);
        const targets=featuredSymbols.includes(activeSymbol)?featuredSymbols:[...featuredSymbols,activeSymbol];
        let added=0;const failed:string[]=[];
        for(const target of targets){try{const data=await api.historyBackfill(target,histInterval);added+=data.results.reduce((sum,item)=>sum+item.added,0);if(data.failed.length)failed.push(...data.failed.map(item=>item.symbol))}catch(cause){failed.push(target+(cause instanceof Error&&cause.message?`: ${cause.message}`:''))}}
        void loadHistory();
        if(!added)throw new Error(`історію не зібрано (${failed.slice(0,3).join('; ')||'порожньо'})`);
      }else{
        setHistoryNote(`Автоматика · крок 1/5: історія ${histInterval} уже є (${guideCandles.toLocaleString('en-US')} свічок) — пропускаю.`);
      }
      // 0.2.25: автоматика готує ВСІ інтервали історії (1m, 3m, 5m, 15m, 1h), а не лише
      // обраний на графіку — інакше перемикання інтервалу одразу світиться жовтим
      // «не готово» (скарга користувача). Свіжі серії пропускаються всередині кроків.
      let datasetStatus:string|null=null;let universeFailedCount=0;let universeSkippedCount=0;
      for(const iv of HISTORY_INTERVALS){
        const isSelected=iv===histInterval;
        let collected=false;let exported=false;
        let dEntry:{interval:string;error_count?:number;status?:string}|null=null;
        try{const ds=await api.historyDatasetStatus();setDataset(ds);dEntry=ds.datasets.find(item=>item.interval===iv)??null;}catch{/* статус недоступний — вирішуємо без нього */}
        const datasetHasErrors=(dEntry?.error_count??0)>0||dEntry?.status==='INCOMPLETE'||dEntry?.status==='INVALID';
        // 0.2.39: історію докачуємо лише коли датасету інтервалу ще немає,
        // він із помилками, або свічок узагалі немає. Раніше — для кожного
        // невибраного інтервалу ЗАВЖДИ, а DEGRADED-датасет ніколи не вважався
        // «готовим», тож автоматика вічно перекачувала вже завантажені свічки.
        const historyCandlesIv=history?history.entries.filter(entry=>entry.interval===iv).reduce((sum,entry)=>sum+entry.candles,0):0;
        const hasGapsIv=history?history.entries.some(entry=>entry.interval===iv&&entry.gaps_total>0):false;
        const needsHistory=!dEntry||datasetHasErrors||historyCandlesIv===0||hasGapsIv;
        if(needsHistory){
          setHistoryNote(`Автоматика · інтервал ${iv}: докачую історію всього універсу Binance (відсутні й застарілі пари; свіжі пропускаються)…`);
          const universeResult=await collectHistory('ALL',iv);
          collected=true;
          if(universeResult?.failed.length)universeFailedCount+=universeResult.failed.length;
          if(universeResult?.skipped_unavailable?.length)universeSkippedCount+=universeResult.skipped_unavailable.length;
          if(universeResult?.aborted)throw new Error('зв’язок з Binance перервався під час докачки універсу. Завантажені пари збережено — натисніть автоматику ще раз, докачаються лише відсутні.');
        }
        let pEntries:{rows:number;rows_behind?:number}[]=[];
        try{const ps=await api.historyParquetStatus();setParquet(ps);pEntries=ps.entries.filter(entry=>entry.interval===iv);}catch{/* статус недоступний — експортуємо, як раніше */}
        const staleRows=pEntries.reduce((sum,entry)=>sum+(entry.rows_behind??0),0);
        // 0.2.32: датасет цього інтервалу з помилковими серіями — експорт
        // примусово (інакше помилка Parquet лишається назавжди: для
        // невибраних інтервалів експорт ішов лише за stale>=1000).
        if(!pEntries.some(entry=>entry.rows>0)||staleRows>=1000||datasetHasErrors||(isSelected&&(collected||guideParquetStale))){
          setHistoryNote(`Автоматика · інтервал ${iv}: експортую історію в Parquet…`);
          const exportedRes=await api.historyParquetExport('ALL',iv);
          exported=true;
          void loadParquet();
          if(!exportedRes.results.length)throw new Error(`Parquet не створився для інтервалу ${iv}: немає зібраних свічок або експорт завершився без файлів`);
        }
        if(!dEntry||collected||exported){
          setHistoryNote(`Автоматика · інтервал ${iv}: збираю датасет…`);
          const built=await api.historyDatasetBuild('ALL',iv);
          if(isSelected)datasetStatus=built.status;
          void loadDataset();
          setHistoryNote(`Автоматика · інтервал ${iv}: датасет ${built.dataset_id} (${built.status}) зібрано.`);
        }else{
          setHistoryNote(`Автоматика · інтервал ${iv}: історія, Parquet і датасет уже готові — пропускаю.`);
        }
      }
      setAutoLoadingBusy(false);setHistoryNote(`Автоматика · крок 4/5: міряю бейзлайн і walk-forward для ${activeSymbol}…`);
      const base=await api.historyBaselines(activeSymbol,histInterval,5);
      const wf=await api.historyBaselines(activeSymbol,histInterval,5,5);
      // 0.2.41: навчання саме запускається останнім кроком автоматики —
      // масовий прогін прогнозів по всіх монетах на обраному інтервалі
      // (той самий фоновий job, що й кнопка «Прогнози по всіх монетах»;
      // готові монети пропускаються без повторного тренування).
      let trainingText='';
      try{
        const dsNow=await api.historyDatasetStatus();setDataset(dsNow);
        const entry=dsNow.datasets.find(item=>item.interval===histInterval) as {total_rows?:number}|undefined;
        if(entry&&(entry.total_rows??0)>0){
          setHistoryNote(`Автоматика · крок 5/5: треную прогнози по всіх монетах (${histInterval}) — прогін іде у фоні програми, прогрес видно тут, а зупинити можна кнопкою «Зупинити масовий прогін» нижче…`);
          setPerBarAllBusy(true);
          const status=await pollPerBarAll(await api.historyPerBarAll(histInterval,5), current=>{
            setHistoryNote(`Автоматика · крок 5/5 · Тренування (${histInterval}): ${current.done}/${current.total} монет — записано нових прогнозів: ${current.recorded}${current.skipped_done?` · готових пропущено: ${current.skipped_done}`:''}${current.failed.length?` · пропущено ${current.failed.length}`:''}${current.current?` · зараз ${current.current}`:''}…`);
          });
          if(!status||typeof status!=='object')throw new Error('backend не повернув статус тренування');
          trainingText=status.error?` Тренування зупинилося на монеті ${status.done}/${status.total}: ${status.error} Записано нових прогнозів: ${status.recorded}. Повторний запуск автоматики безпечний — готові монети пропустяться.`:status.cancelled?` Тренування зупинено вручну на монеті ${status.done}/${status.total}: записано нових прогнозів ${status.recorded}.`:` Тренування прогнозів завершено: ${status.done}/${status.total} монет, записано нових прогнозів ${status.recorded}${status.skipped_done?`, готових пропущено ${status.skipped_done}`:''}${status.failed.length?`, пропущено монет ${status.failed.length}`:''}.`;
          void loadPredictionJournal();
        }else{
          trainingText=' Тренування пропущено: для цього інтервалу ще немає готового датасету.';
        }
      }catch(cause){
        trainingText=` Тренування тимчасово не вдалося: ${cause instanceof Error&&cause.message?cause.message:'помилка'} — наступна автоматика сама дожене (готові монети пропускаються), або натисніть «Прогнози по всіх монетах» вручну.`;
      }finally{setPerBarAllBusy(false)}
      setHistoryNote(`Автоматика завершила всі кроки (${histInterval}): бейзлайн momentum ${base.strategies.momentum.accuracy_pct}% точності, walk-forward logistic ${wf.strategies.logistic?wf.strategies.logistic.accuracy_pct+'%':'немає даних'}, forest ${wf.strategies.forest?wf.strategies.forest.accuracy_pct+'%':'немає даних'}${wf.strategies.logistic?.advantage_verdict?`. Вердикт logistic: ${wf.strategies.logistic.advantage_verdict==='ADVANTAGE_CONFIRMED'?'перевагу ПІДТВЕРДЖЕНО':'перевагу НЕ підтверджено'}`:''}. Це довідкові цифри, не торгові сигнали.${trainingText}${datasetStatus&&datasetStatus!=='OK'?` Увага: датасет після перезбірки лишився ${datasetStatus} — прогалини ще є; натисніть автоматику ще раз або надішліть діагностику кнопкою «Логи» внизу меню.`:''}${universeFailedCount?` Увага: не вдалося завантажити історію для ${universeFailedCount} пар — повний список у діагностиці (кнопка «Логи» внизу меню), датасет може лишитися неповним, доки ці пари не завантажаться.`:''}${universeSkippedCount?` · Пар без історії на Binance пропущено: ${universeSkippedCount} — вони позначені в програмі, і автоматика пропускатиме їх протягом 7 днів без повторних запитів.`:''}`);
    }catch(cause){
      const message=cause instanceof Error&&cause.message?cause.message:'невідома помилка';
      setHistoryNote(`Автоматика зупинилася: ${message}. Нічого самому не виправляти — або натисніть потрібну кнопку кроку в підказці ще раз вручну, або надішліть цей текст розробнику.`);
    }finally{setAutoBusy(false);setAutoLoadingBusy(false)}
  };
  // 0.2.42: тренування саме стартує при запуску програми — масовий прогін
  // прогнозів по всіх інтервалах по черзі (1m перша: AI5 для неї бере
  // останню закриту 5m свічку з уже завантаженої історії). Готові монети
  // пропускаються без повторного тренування, тож кожен наступний запуск
  // програми — лише швидке сканування та дозапис нового. Зупинка —
  // кнопкою «Зупинити масовий прогін».
  // 0.2.90: стан масового тренування живе у backend — крапка біля
  // «Навчання ШІ» синхронізується звідти, навіть якщо прогін стартував
  // до першого відкриття сторінки або опитування на самій сторінці
  // перервалося тайм-аутом мосту.
  useEffect(()=>{
    let cancelled=false;
    let wasRunning=false;
    const sync=async()=>{
      try{
        const status=await api.historyPerBarAllStatus();
        if(cancelled||!status||typeof status!=='object')return;
        setBulkStatus(status); // 0.2.91: панель «Арена ШІ» живе від статусу backend
        if(status.running){wasRunning=true;setPerBarAllBusy(true);}
        else{
          setPerBarAllBusy(false);
          if(wasRunning){
            wasRunning=false;
            setHistoryNote(status.error?`Масовий прогін тренування зупинився на монеті ${status.done}/${status.total}: ${status.error} Записано нових прогнозів: ${status.recorded}. Повторний запуск безпечний — готові монети пропустяться.`:status.cancelled?`Масовий прогін тренування зупинено вручну на монеті ${status.done}/${status.total}: записано нових прогнозів ${status.recorded}.`:`Масовий прогін тренування завершено: ${status.done}/${status.total} монет (${status.interval??'—'}), записано нових прогнозів: ${status.recorded}${status.skipped_done?`, готових пропущено: ${status.skipped_done}`:''}${Array.isArray(status.failed)&&status.failed.length?`, пропущено ${status.failed.length}: ${status.failed.slice(0,8).join(', ')}`:''}.`);
            void loadPredictionJournal();
            void loadArena(); // 0.2.91: точність на табло гладіаторів — свіжа після прогону
          }
        }
        const details=Array.isArray(status.failed_details)?status.failed_details.filter(item=>item&&typeof item.symbol==='string'&&typeof item.error==='string'):[];
        const firstDetail=details[0];
        const failedCount=Array.isArray(status.failed)?status.failed.length:0;
        const message=status.error?`Масовий прогін тренування зупинився: ${status.error}`:failedCount?`Масовий прогін тренування не вдалося завершити для ${failedCount} монет${firstDetail?`: ${firstDetail.symbol} — ${firstDetail.error}`:Array.isArray(status.failed)?`: ${status.failed.slice(0,5).join(', ')}`:''}. Деталі — на сторінці «Навчання ШІ».`:null;
        if(message)setTrainingError(message);
        else if(status.running)setTrainingError(null);
      }catch{/* наступний тік повторить */}
    };
    void sync();
    const timer=window.setInterval(()=>void sync(),5000);
    return()=>{cancelled=true;window.clearInterval(timer)};
  },[]);
  const launchTrainingRef=useRef(false);
  useEffect(()=>{
    if(launchTrainingRef.current)return;
    launchTrainingRef.current=true;
    void (async()=>{
      try{
        const initial=await api.historyPerBarAllStatus();
        if(!initial||typeof initial!=='object'||initial.running)return;
        // 0.2.44: пауза 20 с перед стартом — свіжий backend і перші опитування
        // графіка/цін не повинні конкурувати з тренуванням за CPU (на 0.2.42
        // свічки ловили тайм-аути бюджету саме в перші секунди).
        setHistoryNote('Автозапуск тренування почнеться за кілька секунд — програма спершу стабілізує графік і ціни…');
        await new Promise(resolve=>setTimeout(resolve,20000));
        const recheck=await api.historyPerBarAllStatus();
        if(!recheck||typeof recheck!=='object'||recheck.running)return;
        // 0.2.60: на свіжій базі (жодної монети з 300+ свічками) масовий прогін
        // кожним інтервалом падав чесною 422-йкою — автозапуск лише засмічував
        // консоль. Те саме правило, що в backend (_per_bar_bulk_symbols);
        // статус історії недоступний — ідемо старим шляхом (цикл + catch).
        let intervalsToRun:string[]=HISTORY_INTERVALS;
        try{
          const hs=await api.historyStatus();
          if(hs&&Array.isArray(hs.entries)){
            intervalsToRun=HISTORY_INTERVALS.filter(iv=>hs.entries.some(entry=>entry.interval===iv&&Number(entry.candles??0)>=300));
          }
        }catch{/* статус історії недоступний — лишаємо повний цикл */}
        if(!intervalsToRun.length){
          setHistoryNote('Автозапуск тренування пропущено: ще немає монет із щонайменше 300 свічок — спершу зберіть історію в «Стан системи» та експортуйте в Parquet.');
          return;
        }
        const summaries:string[]=[];
        for(const iv of intervalsToRun){
          // пауза між інтервалами — інтерфейс отримує чистий час на поллінги
          if(iv!==intervalsToRun[0])await new Promise(resolve=>setTimeout(resolve,5000));
          setPerBarAllBusy(true);
          setHistoryNote(`Автозапуск тренування (${iv}): запускаю масовий прогін прогнозів по всіх монетах…`);
          let status:PerBarBulkStatus;
          try{
            status=await pollPerBarAll(await api.historyPerBarAll(iv,5), current=>{
              setHistoryNote(`Автозапуск тренування · ${iv}: ${current.done}/${current.total} монет — записано нових прогнозів: ${current.recorded}${current.skipped_done?` · готових пропущено: ${current.skipped_done}`:''}${current.failed.length?` · пропущено ${current.failed.length}`:''}${current.current?` · зараз ${current.current}`:''}… Зупинити можна кнопкою «Зупинити масовий прогін» нижче.`);
            });
          }catch{
            summaries.push(`${iv}: опитування перервалося — прогін міг лишитися у фоні програми; повторний запуск безпечний (готові монети пропустяться)`);
            continue;
          }
          if(!status||typeof status!=='object')break;
          if(status.error){
            setHistoryNote(`Автозапуск тренування (${iv}) зупинився: ${status.error} Записано нових прогнозів: ${status.recorded}. Повторний запуск безпечний — готові монети пропустяться.`);
            return;
          }
          if(status.cancelled){
            setHistoryNote(`Автозапуск тренування зупинено вручну на інтервалі ${iv} (${status.done}/${status.total} монет, записано нових прогнозів ${status.recorded}).`);
            return;
          }
          summaries.push(`${iv}: ${status.done}/${status.total} монет, +${status.recorded} прогнозів${status.skipped_done?` (готових пропущено ${status.skipped_done})`:''}${status.failed.length?`, пропущено ${status.failed.length}`:''}`);
        }
        if(summaries.length)setHistoryNote(`Автозапуск тренування завершено: ${summaries.join(' · ')}.`);
        void loadPredictionJournal();
      }catch{/* backend недоступний на старті — автозапуск мовчки пропускається */}
      finally{/* 0.2.90: busy-стан масового прогону веде sync-ефект статусу backend — тут не скидаємо, інакше крапка гасла, поки прогін іде */}
    })();
  },[]);
  useEffect(()=>{if(featuredSymbols.includes(activeSymbol))return;let cancelled=false;setPriceError(null);const load=async()=>{try{const quote=await api.price(activeSymbol);if(!cancelled){setPrices(previous=>({...previous,[activeSymbol]:quote}));setPriceError(null)}}catch(cause){if(!cancelled)setPriceError(cause instanceof Error&&cause.message?cause.message:'немає відповіді від локального сервера')}};void load();const timer=setInterval(()=>void load(),5000);return()=>{cancelled=true;clearInterval(timer)}},[activeSymbol]);
  const sortedCoins=useMemo(()=>coins,[]);
  const candleSelectionMatchesCurrent=candleResult&&candleSelectionMatches(candleResult.symbol,candleResult.interval,activeSymbol,interval);
  const visibleCandles=candleSelectionMatchesCurrent?candleResult.data.candles:[];
  const candlesReceivedAt=candleSelectionMatchesCurrent?candleResult.receivedAt:null;
  const candleErrorForSelection=candleError?.key===`${activeSymbol}:${interval}`?candleError.message:null;
  // Локальні перевірки вибраної монети (бекенд вибір інтерфейсу не знає).
  const localChecks: SelfCheckItem[] = [
    ...(featuredSymbols.includes(activeSymbol) ? [] : [{
      id: 'coin-price', title: `Ціна монети ${activeSymbol}`,
      status: (selected?.price ? 'ok' : 'error') as SelfCheckItem['status'],
      detail: selected?.price
        ? `Остання ціна ${fmt(selected.price, Number(selected.price) < 1 ? 5 : 2)} USDT (${freshnessLabel(selected)})`
        : (priceError ?? 'Ціну ще не отримано'),
      advice: selected?.price ? '' : 'Програма повторює запит кожні 5 секунд сама; конкретну помилку видно над графіком.',
    }]),
    ...(candleErrorForSelection ? [{
      id: 'coin-candles', title: `Свічки графіка ${activeSymbol}`,
      status: 'error' as SelfCheckItem['status'],
      detail: candleErrorForSelection,
      advice: 'Зачекайте хвилину й натисніть «Оновити дані»; якщо повторюється — перевірте інтернет.',
    }] : visibleCandles.length === 0 && !featuredSymbols.includes(activeSymbol) ? [{
      id: 'coin-candles', title: `Свічки графіка ${activeSymbol}`,
      status: 'warn' as SelfCheckItem['status'],
      detail: 'Свічки ще завантажуються…', advice: 'Зачекайте кілька секунд.',
    }] : []),
  ];
  const selfcheckOverall: SelfCheckItem['status'] = !selfcheck && localChecks.every(c => c.status === 'ok') ? 'ok'
    : ([selfcheck?.status, ...localChecks.map(c => c.status)].includes('error') ? 'error'
      : [selfcheck?.status, ...localChecks.map(c => c.status)].includes('warn') ? 'warn' : 'ok');
  // 0.1.73: поки світиться жовте/червоне (або ще немає результату), кнопка
  // «Перевірити ще раз» натискається сама кожні 30 секунд; при «ок» — стоп.
  const selfcheckNeedsRecheck=!selfcheck||selfcheckOverall!=='ok';
  useEffect(()=>{
    if(!selfcheckNeedsRecheck){selfcheckCountdownRef.current=30;setSelfcheckCountdown(30);return;}
    selfcheckCountdownRef.current=30;
    setSelfcheckCountdown(30);
    const timer=setInterval(()=>{
      selfcheckCountdownRef.current-=1;
      if(selfcheckCountdownRef.current<=0){
        selfcheckCountdownRef.current=30;
        void loadSelfcheck();
      }
      setSelfcheckCountdown(selfcheckCountdownRef.current);
    },1000);
    return()=>clearInterval(timer);
  },[loadSelfcheck,selfcheckNeedsRecheck]);
  const candleSnapshot=candleSelectionMatchesCurrent?candleResult.data:null;
  const isStale=selected?.status==='CACHED'||selected?.status==='STALE';
  const cacheWarning=selected?.status==='CACHED'
    ?`Запит не оновив дані. Показано кешовану відповідь віком ${fmt(selected.local_receive_age_seconds,0)} с.`
    :`Відповідь віком ${fmt(selected?.local_receive_age_seconds,0)} с застаріла й може не відображати поточний ринок.`;
  const statusLabel=connection==='connected'?'BINANCE API ВІДПОВІДАЄ':connection==='degraded'?'ЧАСТКОВІ ДАНІ':connection==='loading'?'ПЕРЕВІРЯЄМО…':'НЕМАЄ ЗВ’ЯЗКУ';
  const statusSummary=connection==='connected'?'УСІ ВІДПОВІДІ ОТРИМАНО':connection==='degraded'?'НЕ ВСІ МОНЕТИ МАЮТЬ СВІЖУ ВІДПОВІДЬ':connection==='loading'?'ОЧІКУЄМО':'ДАНІ НЕДОСТУПНІ';

  const [showLogs,setShowLogs]=useState(false);
  const [logsCopied,setLogsCopied]=useState(false);
  const [logsErrorsCopied,setLogsErrorsCopied]=useState(false);
  const [logsProblemSnapshot,setLogsProblemSnapshot]=useState<string[]|null>(null);
  const [logsChecksSnapshot,setLogsChecksSnapshot]=useState<string[]|null>(null);
  const diagnosticsText=[
    'Crypto AI Scalper Pro 2 Z — діагностика для розробника',
    `Версія: ${APP_VERSION}`,
    `Час: ${new Date().toLocaleString('uk-UA',{timeZone:'Europe/Kyiv',hour12:false})}`,
    `Підключення Binance: ${statusLabel}`,
    `Процесор: ${system?.cpu_percent??'—'}% · Пам’ять: ${system?.ram_used_gb??'—'} із ${system?.ram_total_gb??'—'} ГБ · Диск вільно (дані${system?.disk_drive?` ${system.disk_drive}`:''}): ${system?.disk_free_gb??'—'} ГБ${system?.program_disk_free_gb!=null?` · Диск програми${system.program_disk_drive?` ${system.program_disk_drive}`:''}: ${system.program_disk_free_gb} ГБ`:''} · GPU: ${system?.gpu||'немає даних'}${system?.vram_total_mb!=null?` · VRAM ${system.vram_used_mb!=null?`${system.vram_used_mb} із `:''}${system.vram_total_mb} МБ`:''}`,
    `Універс: ${universe?`${universe.count} пар · джерело ${universe.source}${universe.error?` · помилка: ${universe.error}`:''}`:'немає даних'}`,
    `Історія: ${history?`${history.entries.filter(entry=>entry.interval===historyInterval).reduce((sum,entry)=>sum+entry.candles,0)} свічок (${historyInterval}) · ${(history.total_bytes/1024/1024).toFixed(1)} МБ${history.last_error?` · last_error: ${history.last_error}`:''}`:'немає даних'}`,
    `Parquet: ${parquet?`${parquet.files} файлів · ${parquet.total_rows} рядків · застарілих файлів: ${parquet.stale_files}`:'немає даних'}`,
    `Датасет: ${guideDatasetEntry?`${guideDatasetEntry.status} · рядків: ${guideDatasetEntry.total_rows} · помилок серій: ${guideDatasetEntry.error_count}${guideDatasetEntry.skipped_count?` · виключено без Parquet: ${guideDatasetEntry.skipped_count}`:''} · невалідних серій: ${guideDatasetEntry.invalid_count}`:'не зібрано'}`,
    `Журнал прогнозів: ${predictionJournal?`${predictionJournal.count} записів${predictionJournal.invalid_lines?` · пошкоджених рядків: ${predictionJournal.invalid_lines}`:''}`:'немає даних'}`,
    `Прогнозів по свічках: ${predictionJournal?.prediction_log?`${predictionJournal.prediction_log.count} записів${predictionJournal.prediction_log.pending?` · очікує результат: ${predictionJournal.prediction_log.pending}`:''}${predictionJournal.prediction_log.invalid_lines?` · пошкоджених рядків: ${predictionJournal.prediction_log.invalid_lines}`:''}`:'немає даних'}`,
    `Не завантажені пари історії (остання збірка): ${historyFailed.length?`${historyFailed.length}: ${historyFailed.join(', ')}`:'немає'}`,
    `Перші помилки серій датасету: ${guideDatasetEntry?.first_errors?.length?guideDatasetEntry.first_errors.map(item=>`${item.symbol}: ${item.issue}`).join(' · '):'—'}`,
    `Нота програми: ${historyNote||'—'}`,
    'Самоперевірка:',
    ...(showLogs&&logsChecksSnapshot?logsChecksSnapshot:selfcheck?selfcheck.checks.map(item=>`  [${item.status}] ${item.title}: ${item.detail}${item.advice&&item.status!=='ok'?` Що робити: ${item.advice}`:''}`):['  (ще завантажується…)']),
  ].join('\n');
  const copyLogs=async()=>{try{await navigator.clipboard.writeText(diagnosticsText);setLogsCopied(true)}catch{setLogsCopied(false)}};
  const problemLines=[
    ...(selfcheck?selfcheck.checks.filter(item=>item.status!=='ok').map(item=>`[${item.status}] ${item.title}: ${item.detail}${item.advice?` Що робити: ${item.advice}`:''}`):[]),
    ...(historyFailed.length?[`Не завантажені пари історії: ${historyFailed.join(', ')}`]:[]),
    ...(guideDatasetEntry?.first_errors?.length?guideDatasetEntry.first_errors.map(item=>`${item.symbol}: ${item.issue}`):[]),
  ];
  const displayedProblemLines=showLogs&&logsProblemSnapshot!==null?logsProblemSnapshot:problemLines;
  const openLogs=()=>{
    setLogsProblemSnapshot(problemLines);
    setLogsChecksSnapshot(selfcheck?selfcheck.checks.map(item=>`  [${item.status}] ${item.title}: ${item.detail}${item.advice&&item.status!=='ok'?` Що робити: ${item.advice}`:''}`):['  (ще завантажується…)']);
    setShowLogs(true);setLogsCopied(false);setLogsErrorsCopied(false);void loadSelfcheck();
  };
  const errorsText=[
    'Помилки та проблеми — Crypto AI Scalper Pro 2 Z (копія для розробника)',
    `Версія: ${APP_VERSION}`,
    `Час: ${new Date().toLocaleString('uk-UA',{timeZone:'Europe/Kyiv',hour12:false})}`,
    ...(displayedProblemLines.length?displayedProblemLines.map(line=>`• ${line}`):['Помилок не знайдено: усі перевірки самоперевірки — ок.']),
  ].join('\n');
  const copyErrors=async()=>{try{await navigator.clipboard.writeText(errorsText);setLogsErrorsCopied(true)}catch{setLogsErrorsCopied(false)}};
  const statsQuery=statsSearch.trim().toUpperCase();
  const statsRows=(statsReport?.coins??[])
    .filter(row=>!statsQuery||row.symbol.includes(statsQuery))
    .filter(row=>{
      const rank=row.confidence_level?.rank??(row.scored>=2000?3:row.scored>=500?2:row.scored>=100?1:0);
      if(statsFilter==='accurate'||statsFilter==='most')return rank>=2;
      if(statsFilter==='insufficient')return rank===0;
      if(statsFilter==='profitable')return row.return_net_pct!=null&&row.return_net_pct>0;
      if(statsFilter==='negative')return row.return_net_pct!=null&&row.return_net_pct<0;
      return true;
    })
    .slice()
    .sort((a,b)=>statsSort==='accuracy'?(b.accuracy_pct??-1)-(a.accuracy_pct??-1):statsSort==='candles'?b.candles-a.candles:b.predictions-a.predictions);
  const confidenceOf=(scored:number)=>scored>=2000?{key:'high',label:'Висока довіра',rank:3,scored}:scored>=500?{key:'verified',label:'Перевірена статистика',rank:2,scored}:scored>=100?{key:'preliminary',label:'Попередній результат',rank:1,scored}:{key:'insufficient',label:'Недостатньо даних',rank:0,scored};
  const confidenceBadge=(level?:{key:string;label:string;rank:number;scored:number}|null)=>level?<span className={`confidence-badge confidence-rank-${level.rank}`} title={`Оцінено прогнозів: ${fmt(level.scored,0)}`}>{level.label}</span>:<span>—</span>;
  const strategyShort=(strategy:string)=>strategy==='logistic'?'AI1 · Genri':strategy==='forest'?'AI2 · Orest':strategy==='knn'?'AI3 · Kum':strategy==='regression'?'AI4 · Krok':strategy==='multi_1m5m'?'AI5 · Bliz':strategy==='boosting'?'AI6 · Hrom':strategy==='book_agent'?'AI7 · Knyha':strategy;
  const statsPanel=(
    <section className="panel table-panel">
      <div className="panel-head compact"><div><h2>Статистика монет</h2><p>Скільки свічок зібрано, скільки прогнозів зроблено й наскільки вони виявилися вірними — по кожній монеті окремо. Точність рахується лише за вирішеними прогнозами зі справжнім рухом ціни: FLAT (ціна за горизонт не зрушилася) не є ні влучанням, ні промахом. Brier — середня похибка ймовірності, нижче значення краще.</p></div><input className="coin-search" type="search" value={statsSearch} onChange={event=>setStatsSearch(event.target.value)} placeholder="Пошук монети, напр. PEPE…" aria-label="Пошук монети в статистиці монет"/><button type="button" className="text-button" disabled={statsLoading} title="Перезібрати статистику з усіх сховищ" onClick={()=>void loadStatistics()}>Оновити</button></div>
      <div className="table-filters" role="group" aria-label="Сортування статистики монет">{([['predictions','За прогнозами'],['accuracy','За точністю'],['candles','За свічками']] as const).map(([value,label])=><button type="button" key={value} className={statsSort===value?'active':''} title={value==='accuracy'?'Монети без вирішених прогнозів — внизу списку':''} onClick={()=>setStatsSort(value)}>{label}</button>)}</div>
      <div className="table-filters" role="group" aria-label="Фільтр статистики монет">{([['all','Усі монети'],['accurate','Найточніші (перевірені)'],['profitable','Найприбутковіші'],['most','Найбільше перевірених'],['insufficient','Недостатньо даних'],['negative','Негативна прибутковість']] as const).map(([value,label])=><button type="button" key={value} className={statsFilter===value?'active':''} onClick={()=>setStatsFilter(value)}>{label}</button>)}</div>
      <p className="table-filter-note">{statsReport?`Монет із даними: ${statsReport.totals.coins_with_data} · свічок у сховищі: ${fmt(statsReport.totals.candles,0)} · прогнозів по свічках: ${fmt(statsReport.totals.predictions,0)} · загальна точність: ${statsReport.totals.accuracy_pct==null?'—':statsReport.totals.accuracy_pct.toFixed(2)+'%'}${statsReport.totals.accuracy_ci95?` (95% ДІ ${statsReport.totals.accuracy_ci95[0].toFixed(1)}–${statsReport.totals.accuracy_ci95[1].toFixed(1)}%)`:''}${statsReport.totals.effective_bars!=null&&statsReport.totals.scored?` · оцінено ${fmt(statsReport.totals.scored,0)} прогнозів на ${fmt(statsReport.totals.effective_bars,0)} унікальних свічках — інтервал чесно ціниться за свічками, не за записами моделей (RA-03)`:''}${statsReport.totals.coins_scored?` · монет із прогнозами: ${statsReport.totals.coins_scored} — за чистої монетки випадково «значущими» були б ~${statsReport.totals.expected_false_positives??'—'}; після поправки на множинне порівняння значущих лишається ${statsReport.totals.significant_adjusted_coins??'—'} (без поправки: ${statsReport.totals.significant_coins??'—'})`:''} · очікує результату: ${statsReport.totals.pending} · прогонів оцінки в журналі: ${statsReport.totals.journal_runs}`:'Завантажуємо статистику з усіх сховищ…'}</p>
      {statsError&&<p className="table-filter-note" role="alert">{statsError}</p>}
      {statsReport?.prediction_fields_ready===false&&<p className="table-filter-note">Колонки LONG / SHORT / FLAT і «Впевненість» ще перебудовуються у фоні зі старої накопиченої статистики — сторінка сама оновиться щойно перебудова завершиться, нічого натискати не треба.</p>}
      <div className="table-wrap"><table><thead><tr><th>МОНЕТА</th><th>СВІЧОК</th><th>PARQUET</th><th>ПРОГНОЗІВ</th><th>ВИРІШЕНО</th><th>ВІРНО / ХИБНО</th><th>ТОЧНІСТЬ</th><th>BRIER ↓</th><th>LOG-LOSS ↓</th><th>LONG / SHORT / FLAT</th><th>ВПЕВНЕНІСТЬ</th><th>РІВЕНЬ</th><th>НАЙКРАЩА МОДЕЛЬ</th><th>ІНТЕРВАЛ</th><th>ЧИСТИЙ РЕЗУЛЬТАТ</th><th>ОЧІКУЄ</th><th>ПРОГОНІВ</th><th>ОСТАННІЙ БЕКТЕСТ</th></tr></thead><tbody>{statsRows.map(row=>{const meta=coinMeta(row.symbol);return <tr key={row.symbol} onClick={()=>openCoin(row.symbol)} title="Відкрити графік монети"><td><span className="table-coin" style={{color:meta.color}}>{meta.icon}</span><b>{meta.ticker}</b><small>{meta.name}</small></td><td>{fmt(row.candles,0)}</td><td title={row.parquet_coverage_pct!=null?`У Parquet: ${fmt(row.parquet_rows,0)} рядків з ${fmt(row.candles,0)} свічок (${row.parquet_coverage_pct}%)`:undefined}>{fmt(row.parquet_rows,0)}</td><td>{fmt(row.predictions,0)}</td><td>{fmt(row.resolved,0)}</td><td>{fmt(row.correct,0)} / {fmt(row.wrong??row.scored-row.correct,0)}</td><td className={row.accuracy_pct==null?'':changeClass(String(row.accuracy_pct))} title={row.accuracy_ci95?`95% довірчий інтервал точності: ${row.accuracy_ci95[0].toFixed(1)}–${row.accuracy_ci95[1].toFixed(1)}%${row.accuracy_ci95_adjusted?` · з поправкою на всі перевірені монети (Бонферроні): ${row.accuracy_ci95_adjusted[0].toFixed(1)}–${row.accuracy_ci95_adjusted[1].toFixed(1)}%`:''} · оцінено ${fmt(row.scored,0)} з ${fmt(row.resolved,0)} вирішених${row.effective_bars!=null&&row.effective_bars<row.scored?` на ${fmt(row.effective_bars,0)} унікальних свічках (інтервал — за свічками, усі стратегії на тих самих свічках)`:''}${row.resolved_rate_pct!=null?` (вирішено ${row.resolved_rate_pct}% від усіх прогнозів)`:''}`:undefined}>{row.accuracy_pct==null?'—':row.accuracy_pct.toFixed(2)+'%'}</td><td>{row.brier==null?'—':row.brier.toFixed(4)}</td><td title={row.log_loss!=null?'Середня втрата за імовірностями оцінених прогнозів; у монетки — 0.6931, нижче краще':undefined}>{row.log_loss==null?'—':row.log_loss.toFixed(4)}</td><td title="Прогнози угору (LONG) / вниз (SHORT) / FLAT-факт (не оцінюється)">{row.pred_up==null?'—':`${fmt(row.pred_up,0)} / ${fmt(row.pred_down??0,0)} / ${fmt(row.flat_actual??0,0)}`}</td><td>{row.mean_confidence==null?'—':(row.mean_confidence*100).toFixed(1)+'%'}</td><td>{confidenceBadge(row.confidence_level)}</td><td title={row.best_model?`Точність ${row.best_model.accuracy_pct}% · оцінено ${fmt(row.best_model.scored,0)}`:undefined}>{row.best_model?strategyShort(row.best_model.strategy):<span title="Недостатньо даних: жодна модель не має ≥100 оцінених прогнозів на цій монеті">—</span>}</td><td>{row.best_interval?row.best_interval.interval:'—'}</td><td title={row.return_net_pct==null?'Немає даних: фактичний рух ціни записано лише в AI4/AI5':`Середня знакова зміна ціни за горизонт мінус round-trip комісія 0.2% (без прослизання)${row.return_profit_factor!=null?` · Profit Factor ${row.return_profit_factor}`:''}`}>{row.return_net_pct==null?'—':`${row.return_net_pct>=0?'+':''}${row.return_net_pct.toFixed(3)}%`}</td><td>{row.pending}</td><td>{row.journal_runs}</td><td title={row.last_backtest?`buy&hold ${row.last_backtest.buy_hold_return_pct??'—'}% · комісій сплачено ${row.last_backtest.fees_paid??'—'} USDT · макс. просадка ${row.last_backtest.max_drawdown_pct??'—'}%${row.last_backtest.data_sha256?` · відбиток даних #${row.last_backtest.data_sha256.slice(0,8)}`:''}${row.last_backtest.seq!=null?` · запис журналу №${row.last_backtest.seq}`:''}`:undefined}>{row.last_backtest?`${row.last_backtest.strategy??'—'} ${row.last_backtest.total_return_pct!=null?row.last_backtest.total_return_pct+'%':'—'} · у ринку ${row.last_backtest.exposure_pct??'—'}%`:'—'}</td></tr>})}{statsRows.length===0&&<tr><td colSpan={18}>{statsLoading?'Збираємо статистику…':'Поки немає монет із даними: зберіть історію свічок і запустіть оцінку або live-прогнози — рядки зʼявляться тут автоматично.'}</td></tr>}</tbody></table></div>
      <div className="table-more-row"><span>Показано {statsRows.length} монет · клік по монеті відкриває графік</span></div>
      <p className="table-filter-note">Формули й знаменники (COINSTATS-001): точність = влучних / оцінених (лише UP/DOWN-результати; FLAT не оцінюється); Brier і log-loss — середні за тими самими оціненими прогнозами (монетка: Brier 0.25, log-loss 0.6931 — нижче краще); «Parquet» — рядків із свічок монети (підказка до комірки показує відсоток покриття з обома числами); «Вирішено» — закритих прогнозів із усіх записаних (підказка до точності показує частку). «—» означає чесне «невідомо/0 даних», а не нуль. Методика (DIAG-001k, 0.2.82): записи оцінки (walk-forward) завжди UP/DOWN, а live-резолюції можуть бути FLAT — FLAT виключається з оцінених, тож знаменники двох джерел трохи різні; точність не дорівнює прибутковості: «Чистий результат» — середня знакова фактична зміна ціни за горизонт мінус round-trip комісія 0.2% (taker 0.1%×2, без прослизання), а actual_return записано лише в AI4/AI5 (в інших — «—»). Рівень довіри залежить від кількості ОЦІНЕНИХ прогнозів (менше 100 — недостатньо даних; 100–499 — попередній; 500–1999 — перевірена; ≥2000 — висока), а не від відсотка точності. Найкраща модель/інтервал обираються за нижньою межею 95% ДІ серед ≥100 оцінених.</p>
    </section>
  );
  const arenaModelName=(strategy:string)=>strategy==='logistic'?'AI1 · Genri (logistic)':strategy==='forest'?'AI2 · Orest (forest)':strategy==='knn'?'AI3 · Kum (k-NN)':strategy==='regression'?'AI4 · Krok (відстань %)':strategy==='multi_1m5m'?'AI5 · Bliz (1m+5m спільна)':strategy==='boosting'?'AI6 · Hrom (boosting)':strategy==='book_agent'?'AI7 · Knyha (книга+лідер)':strategy;
  const arenaModelHint=(strategy:string)=>strategy==='logistic'?'Genri (AI1): лінійна модель — зважує 11 ознак минулого руху за формулою логістичної регресії й каже шанс угору. Швидка й стабільна, але бачить лише прямі залежності.':strategy==='forest'?'Orest (AI2): ліс із 25 дерев рішень; кожне вчиться на випадковій добірці свічок і частині ознак, а відповідь — середній голос лісу. Бачить складні патерни, але важчий за Genri.':strategy==='knn'?'Kum (AI3): знаходить найближчі схожі свічки в історії за ознаками й рахує, як часто після таких самих ситуацій ціна йшла вгору. Нічого не узагальнює — лише памʼятає подібне.':strategy==='regression'?'Krok (AI4): прогнозує не шанс, а сам відсоток ходу за 5 свічок (зі знаком — угору чи вниз). Вчиться на числовому русі ціни.':strategy==='multi_1m5m'?'Bliz (AI5): працює на двох хвилинках одразу — ознаки 1m плюс закриті свічки 5m. Бачить і дрібний рух, і більший контекст; дає шанс угору й очікуваний рух.':strategy==='book_agent'?'Knyha (AI7): вчиться на 11 ознаках плюс книжкових сигналах (рівні S/R, свічкові патерни, пробій на обсязі, потік великих гравців), а ще — на гонці режимів: на кожному перетренуванні найкращий за минуле режим стає її підказкою. Шукає силу там, де книжка і переможці гонки згодні.':strategy==='boosting'?'Hrom (AI6): 60 раундів — кожне нове дерево вчиться на помилках попередніх і маленькими кроками наближає шанс до правди. Зазвичай найсильніший, але найважчий за часом.':'Модель арени: прогнозує напрям на закритих свічках.';
  // STAT-002 (0.2.12): людські назви видів прогонів для реєстру експериментів.
  const experimentKindName=(kind:string)=>kind==='baseline_run'?'Оцінка моделі':kind==='backtest_run'?'Бектест':kind==='per_bar_predictions'?'Прогнози по свічках':kind==='triple_barrier_model'?'Модель міток':kind==='horizon_comparison'?'Порівняння горизонтів':kind==='triple_barrier_labels'?'Мітки':kind==='live_predictions'?'Live-прогнози':kind;
  // DIAG-001k (0.2.82): Wilson 95% на клієнті для агрегованих joint-клітинок.
  const wilson95=(correct:number,scored:number):[number,number]|null=>{
    if(scored<=0)return null;const z=1.96;const p=correct/scored;const d=1+z*z/scored;
    const c=p+z*z/(2*scored);const m=z*Math.sqrt((p*(1-p)+z*z/(4*scored))/scored);
    return [Math.max(0,100*(c-m)/d),Math.min(100,100*(c+m)/d)];
  };
  const arenaLeaders=arenaReport?.leaders??(arenaReport?.models?.[0]?.scored?[arenaReport.models[0].strategy]:[]);
  const arenaRowsSorted=[...(arenaReport?.models??[])].sort((a,b)=>{
    const desc=(va:number|null|undefined,vb:number|null|undefined)=>(vb??-Infinity)-(va??-Infinity);
    const ascNullLast=(va:number|null|undefined,vb:number|null|undefined)=>(va??Infinity)-(vb??Infinity);
    if(arenaSort==='brier')return ascNullLast(a.brier,b.brier)||b.scored-a.scored;
    if(arenaSort==='log_loss')return ascNullLast(a.log_loss,b.log_loss)||b.scored-a.scored;
    if(arenaSort==='scored')return b.scored-a.scored;
    if(arenaSort==='return_net')return desc(a.return_net_pct,b.return_net_pct)||b.scored-a.scored;
    // DIAG-001q (0.2.87): режими рейтингу за монетами.
    if(arenaSort==='global')return desc(a.global_score,b.global_score)||b.scored-a.scored;
    if(arenaSort==='champion')return desc(a.champion_score,b.champion_score)||b.scored-a.scored;
    if(arenaSort==='firsts')return desc(a.global_first_places,b.global_first_places)||desc(a.global_score,b.global_score);
    if(arenaSort==='top3')return desc(a.global_top3,b.global_top3)||desc(a.global_score,b.global_score);
    if(arenaSort==='avg_rank')return ascNullLast(a.global_avg_rank,b.global_avg_rank)||desc(a.global_score,b.global_score);
    if(arenaSort==='stability')return desc(a.global_stability,b.global_stability)||desc(a.global_score,b.global_score);
    return desc(a.accuracy_pct,b.accuracy_pct)||b.scored-a.scored;
  });
  const jointBySymbol=(()=>{const map=new Map<string,Map<string,{scored:number;correct:number}>>();for(const cell of jointReport?.cells??[]){const byModel=map.get(cell.symbol)??new Map();map.set(cell.symbol,byModel);const agg=byModel.get(cell.strategy)??{scored:0,correct:0};agg.scored+=cell.scored;agg.correct+=cell.correct;byModel.set(cell.strategy,agg);}return map;})();
  const jointBestRows=[...jointBySymbol.entries()].map(([symbol,byModel])=>{
    let best:{strategy:string;scored:number;correct:number;lower:number}|null=null;
    for(const [strategy,agg] of byModel){if(agg.scored<100)continue;const ci=wilson95(agg.correct,agg.scored);const lower=ci?ci[0]:0;if(!best||lower>best.lower||(lower===best.lower&&agg.scored>best.scored))best={strategy,scored:agg.scored,correct:agg.correct,lower};}
    return best?{symbol,...best}:null;
  }).filter((row):row is NonNullable<typeof row>=>row!==null).sort((a,b)=>b.lower-a.lower||b.scored-a.scored);
  const arenaLeader=(arenaReport?.models??[]).find(row=>row.scored>0);
  const arenaVerdict=arenaLeaders.length>1
    ?`На одному рівні статистично: ${arenaLeaders.map(arenaModelName).join(', ')} — їхні 95% довірчі інтервали перетинаються, тому штучного переможця не оголошуємо.`
    :arenaLeader
    ?(arenaLeader.accuracy_ci95&&arenaLeader.accuracy_ci95[0]>50
      ?`Попереду ${arenaModelName(arenaLeader.strategy)}: її 95% довірчий інтервал (${arenaLeader.accuracy_ci95[0].toFixed(1)}–${arenaLeader.accuracy_ci95[1].toFixed(1)}%) не накриває 50% — на записаних даних вона статистично краща за монетку.`
      :`Формальний лідер — ${arenaModelName(arenaLeader.strategy)}, але її 95% довірчий інтервал накриває 50%: статистично від монетки ще не відрізняється, треба більше прогнозів.`)
    :null;
  const predQuery=predSearch.trim().toUpperCase();
  const predRows=(predReport?.predictions??[])
    .filter(row=>!predQuery||row.symbol.includes(predQuery))
    .filter(row=>predFilter==='all'||(predFilter==='pending'?!row.resolved:predFilter==='correct'?row.correct===true:row.resolved&&row.correct===false));
  const predictionsPanel=(
    <section className="panel table-panel">
      <div className="panel-head compact"><div><h2>Битва AI</h2><p>Кожен прогноз моделі по свічках: куди, на її думку, піде ціна за горизонт, і що сталося насправді. «Очікує» — горизонт ще не настав, результат підтягнеться сам, коли свічки доростуть. FLAT (ціна за горизонт не зрушилася) — ні влучання, ні промах. Це записи моделі для перевірки її якості, не торгові сигнали.</p></div><input className="coin-search" type="search" value={predSearch} onChange={event=>setPredSearch(event.target.value)} placeholder="Пошук монети, напр. PEPE…" aria-label="Пошук монети в прогнозах"/><button type="button" className="text-button" disabled={predLoading} title="Перезавантажити список прогнозів" onClick={()=>{void loadPredictions();void loadArena();void loadExperiments();void loadJoint();}}>Оновити</button></div>
      {arenaReport&&arenaReport.models.length>0&&(<div><h3>Арена моделей — хто краще вгадує</h3><p className="table-filter-note">AI1 Genri (logistic), AI2 Orest (forest) і AI3 Kum (k-NN) кажуть шанс угору, а AI4 Krok (відстань) — очікуваний рух у % зі знаком, AI6 Hrom (boosting) — градієнтні дерева, шанс угору, AI7 Knyha (book_agent) — шанс угору на книжкових ознаках і лідері гонки режимів, а AI5 Bliz (1m+5m, лише на хвилинках) — шанс угору й очікуваний рух разом, із підказкою закритих 5m свічок; усі на одних і тих самих свічках, по всіх записаних монетах разом. Щоб у AI2, AI3, AI4, AI6 та AI7 була своя статистика на ваших даних — натисніть «Прогнози по свічках» на сторінці «Навчання ШІ»: записи допишуться для всіх моделей (на 1m — включно з AI5, якщо є історія 5m; повторно натискати безпечно, дублів не буде).</p><div className="table-filters" role="group" aria-label="Режим рейтингу арени моделей">{([['accuracy','Точність прогнозів'],['global','Глобальне лідерство'],['champion','Загальний чемпіон']] as const).map(([value,label])=><button type="button" key={value} className={arenaSort===value?'active':''} title={value==='accuracy'?'Рейтинг за загальною точністю всіх прогнозів':value==='global'?'Рейтинг за місцями моделей на спільних монетах: перші місця, TOP-3/TOP-10, середнє місце, стабільність':'50% точність прогнозів + 50% глобальне лідерство; обидва показники видно окремо в таблиці'} onClick={()=>setArenaSort(value)}>{label}</button>)}</div><div className="table-filters" role="group" aria-label="Сортування арени моделей">{([['accuracy','За точністю'],['brier','За Brier ↓'],['log_loss','За log-loss ↓'],['scored','За кількістю прогнозів'],['return_net','За чистим результатом'],['firsts','За 1 місцями'],['top3','За TOP-3'],['avg_rank','За середнім місцем ↑'],['stability','За стабільністю']] as const).map(([value,label])=><button type="button" key={value} className={arenaSort===value?'active':''} onClick={()=>setArenaSort(value)}>{label}</button>)}</div><div className="table-wrap"><table><thead><tr><th>МОДЕЛЬ</th><th>ПРОГНОЗІВ</th><th>МОНЕТ</th><th>ВІРНО / ХИБНО</th><th>ТОЧНІСТЬ (95% ДІ)</th><th>ПОМИЛКА ВІДСТАНІ</th><th>BRIER ↓</th><th>LOG-LOSS ↓</th><th>LONG / SHORT / FLAT</th><th>ВПЕВНЕНІСТЬ</th><th>ЧИСТИЙ РЕЗУЛЬТАТ</th><th title="Глобальне лідерство: 30% перші місця · 25% TOP-3 · 15% TOP-10 · 15% середнє місце · 15% стабільність на спільних монетах">ГЛОБАЛЬНИЙ БАЛ</th><th>1 МІСЦЬ</th><th>TOP-3 / TOP-5 / TOP-10</th><th>СЕР. МІСЦЕ</th><th>СЕР. ТОЧНІСТЬ ПО МОНЕТАХ</th><th>СТАБІЛЬНІСТЬ</th><th title="Загальний чемпіон: 50% нижня межа Wilson загальної точності + 50% глобальний бал">ЧЕМПІОН</th><th>РІВЕНЬ</th></tr></thead><tbody>{arenaRowsSorted.map(row=><tr key={row.strategy}><td><b className="has-tooltip" data-tooltip={arenaModelHint(row.strategy)}>{arenaModelName(row.strategy)}</b>{arenaLeaders.length===1&&arenaLeaders[0]===row.strategy&&<span> ★ найточніша</span>}</td><td>{fmt(row.predictions,0)}</td><td>{fmt(row.coins,0)}</td><td>{fmt(row.correct,0)} / {fmt(row.wrong??row.scored-row.correct,0)}</td><td title={row.accuracy_ci95?`95% довірчий інтервал: ${row.accuracy_ci95[0].toFixed(1)}–${row.accuracy_ci95[1].toFixed(1)}%`:undefined}>{row.accuracy_pct==null?'—':row.accuracy_pct.toFixed(2)+'%'} {row.accuracy_ci95?`(${row.accuracy_ci95[0].toFixed(1)}–${row.accuracy_ci95[1].toFixed(1)}%)`:''}{row.by_interval&&(<small>{['1m','3m','5m'].map(iv=>row.by_interval?.[iv]?`${iv}: ${row.by_interval[iv].accuracy_pct??'—'}%`:null).filter(Boolean).join(' · ')}</small>)}</td><td>{row.mae_return_pct==null?'—':row.mae_return_pct.toFixed(2)+'%'}</td><td>{row.brier==null?'—':row.brier.toFixed(4)}</td><td>{row.log_loss==null?'—':row.log_loss.toFixed(4)}</td><td title="Прогнози угору (LONG) / вниз (SHORT) / FLAT-факт (не оцінюється)">{row.pred_up==null?'—':`${fmt(row.pred_up,0)} / ${fmt(row.pred_down??0,0)} / ${fmt(row.flat_actual??0,0)}`}</td><td>{row.mean_confidence==null?'—':(row.mean_confidence*100).toFixed(1)+'%'}</td><td title={row.return_net_pct==null?'Немає даних: фактичний рух ціни (actual_return_pct) записано лише в AI4/AI5':`Середня знакова зміна ціни за горизонт мінус round-trip комісія 0.2% (без прослизання)${row.return_profit_factor!=null?` · Profit Factor ${row.return_profit_factor}`:''}`}>{row.return_net_pct==null?'—':`${row.return_net_pct>=0?'+':''}${row.return_net_pct.toFixed(3)}%`}</td><td title={row.global_score==null?'Глобальне лідерство недоступне: немає монет, де всі моделі мають щонайменше 100 перевірених прогнозів на спільному інтервалі й горизонті':'Глобальний бал: 30% перші місця · 25% TOP-3 · 15% TOP-10 · 15% середнє місце · 15% стабільність (нормалізовано між моделями)'}>{row.global_score==null?'—':<><b>{row.global_score.toFixed(1)}</b>{row.global_rank!=null&&<small> #{row.global_rank}</small>}</>}{arenaReport.global_summary?.leaders.includes(row.strategy)&&<span> ★ глобальний лідер</span>}</td><td title={row.global_coins==null?undefined:`Із ${row.global_coins} монет у спільному порівнянні`}>{row.global_first_places==null?'—':fmt(row.global_first_places,0)}</td><td>{row.global_top3==null?'—':`${fmt(row.global_top3,0)} / ${fmt(row.global_top5??0,0)} / ${fmt(row.global_top10??0,0)}`}</td><td>{row.global_avg_rank==null?'—':row.global_avg_rank.toFixed(2)}</td><td>{row.global_mean_accuracy_pct==null?'—':row.global_mean_accuracy_pct.toFixed(2)+'%'}</td><td title={row.global_stability_cv==null?undefined:`Коефіцієнт варіації точності між монетами: ${(row.global_stability_cv*100).toFixed(1)}% — що нижчий, то стабільніша модель`}>{row.global_stability==null?'—':(row.global_stability*100).toFixed(1)+'%'}</td><td title="Загальний чемпіон: 50% нижня межа Wilson загальної точності + 50% глобальний бал">{row.champion_score==null?'—':<><b>{row.champion_score.toFixed(1)}</b>{row.champion_rank!=null&&<small> #{row.champion_rank}</small>}</>}{arenaReport.global_summary?.champion_leaders.includes(row.strategy)&&<span> ★ чемпіон</span>}</td><td>{confidenceBadge(row.confidence_level)}</td></tr>)}</tbody></table></div>{arenaVerdict&&<p className="table-filter-note">{arenaVerdict}</p>}{arenaReport.global_summary&&!arenaReport.global_summary.ready&&<p className="table-filter-note">Глобальне лідерство ще недоступне: немає монет, де всі сім моделей мали б щонайменше {arenaReport.global_summary.min_scored} перевірених прогнозів на спільному інтервалі й горизонті (монет із недостатніми даними: {arenaReport.global_summary.insufficient_coins.length}).</p>}{arenaReport.global_summary?.ready&&(<div><h3>Перші місця за монетами</h3><p className="table-filter-note">{`Монет у спільному порівнянні: ${arenaReport.global_summary.common_coins} — на кожній усі сім моделей мають щонайменше ${arenaReport.global_summary.min_scored} перевірених прогнозів на одному інтервалі й горизонті, ранг визначається за нижньою межею Wilson 95% ДІ точності (незавершені прогнози не рахуються, кількість прогнозів переваги не дає — кожна монета важить однаково). Монет із недостатніми даними: ${arenaReport.global_summary.insufficient_coins.length} (список нижче). Глобальний бал: 30% перші місця · 25% TOP-3 · 15% TOP-10 · 15% середнє місце · 15% стабільність; показники вкладені навмисно (1 місце входить у TOP-3/TOP-10), а середнє місце й стабільність врівноважують поодинокі випадкові перемоги.`}</p>{[...arenaReport.models].sort((a,b)=>(b.global_score??-Infinity)-(a.global_score??-Infinity)).map(row=><details key={row.strategy}><summary><b>{arenaModelName(row.strategy)}</b> — перші місця: {row.global_first_places??0} монет</summary><p className="table-filter-note">{(row.first_place_coins??[]).length===0?'Немає монет, де модель була першою серед усіх семи.':(row.first_place_coins??[]).slice(0,100).map(c=>`${c.symbol} (${c.interval??'—'} ×${c.horizon_bars}, ${c.accuracy_pct.toFixed(1)}%)`).join(' · ')+((row.first_place_coins?.length??0)>100?` … і ще ${(row.first_place_coins?.length??0)-100}`:'')}</p></details>)}{arenaReport.global_summary.insufficient_coins.length>0&&<details><summary>Монети з недостатніми даними ({arenaReport.global_summary.insufficient_coins.length})</summary><p className="table-filter-note">{arenaReport.global_summary.insufficient_coins.join(' · ')}</p></details>}</div>)}</div>)}
      {jointReport&&(<div><h3>Найкраще поєднання: модель + монета</h3><p className="table-filter-note">Найкраща модель кожної монети за нижньою межею 95% довірчого інтервалу точності (лише пари з ≥100 оціненими прогнозами; короткі вдалі серії лідером не стають). Клік по рядку — усі моделі цієї монети.</p>{!jointReport.ready?<p className="table-filter-note">Матриця ще перебудовується у фоні (старий формат накопиченої статистики) — загляньте сюди за хвилину або натисніть «Оновити».</p>:jointBestRows.length===0?<p className="table-filter-note">Недостатньо даних для визначення лідера: жодна пара модель+монета ще не має ≥100 оцінених прогнозів.</p>:<><div className="table-wrap"><table><thead><tr><th>МОНЕТА</th><th>НАЙКРАЩА МОДЕЛЬ</th><th>ТОЧНІСТЬ (95% ДІ)</th><th>ОЦІНЕНО</th><th>РІВЕНЬ</th></tr></thead><tbody>{jointBestRows.slice(0,100).map(row=>{const ci=wilson95(row.correct,row.scored);return <tr key={row.symbol} onClick={()=>setJointCoin(jointCoin===row.symbol?null:row.symbol)} title="Усі моделі монети"><td><b>{row.symbol}</b></td><td>{arenaModelName(row.strategy)}</td><td>{row.scored?`${(100*row.correct/row.scored).toFixed(2)}%${ci?` (${ci[0].toFixed(1)}–${ci[1].toFixed(1)}%)`:''}`:'—'}</td><td>{fmt(row.scored,0)}</td><td>{confidenceBadge(confidenceOf(row.scored))}</td></tr>})}</tbody></table></div>{jointBestRows.length>100&&<p className="table-filter-note">Показано перші 100 монет за нижньою межею ДІ; повний список — у розділі «Статистика монет».</p>}{jointCoin&&jointBySymbol.get(jointCoin)&&(<p className="table-filter-note">{jointCoin}: {[...jointBySymbol.get(jointCoin)!.entries()].sort((a,b)=>b[1].scored-a[1].scored).map(([strategy,agg])=>{const ci=wilson95(agg.correct,agg.scored);return `${arenaModelName(strategy)} — ${agg.scored?`${(100*agg.correct/agg.scored).toFixed(1)}%${ci?` (ДІ ${ci[0].toFixed(1)}–${ci[1].toFixed(1)}%)`:''}`:'—'} (оцінено ${fmt(agg.scored,0)})`}).join(' · ')}</p>)}</>}</div>)}
      <div className="table-filters" role="group" aria-label="Фільтр прогнозів за результатом">{([['all','Всі'],['pending','Очікують'],['correct','Влучили'],['wrong','Промахнулися']] as const).map(([value,label])=><button type="button" key={value} className={predFilter===value?'active':''} onClick={()=>setPredFilter(value)}>{label}</button>)}</div>
      <p className="table-filter-note">{predReport?`Прогнозів у журналі: ${fmt(predReport.totals.count,0)} · очікує результату: ${fmt(predReport.totals.pending,0)} · вирішено: ${fmt(predReport.totals.resolved,0)} · влучень: ${fmt(predReport.totals.correct,0)} з ${fmt(predReport.totals.scored,0)} оцінених (${predReport.totals.accuracy_pct==null?'—':predReport.totals.accuracy_pct.toFixed(2)+'%'}${predReport.totals.accuracy_ci95?` · 95% ДІ ${predReport.totals.accuracy_ci95[0].toFixed(1)}–${predReport.totals.accuracy_ci95[1].toFixed(1)}%`:''}${predReport.totals.accuracy_ci95_adjusted?` · з поправкою за ${predReport.totals.symbols_scored??'—'} монет(у): ${predReport.totals.accuracy_ci95_adjusted[0].toFixed(1)}–${predReport.totals.accuracy_ci95_adjusted[1].toFixed(1)}%`:''}${predReport.totals.brier!=null?` · Brier ${predReport.totals.brier.toFixed(4)}`:''}${predReport.totals.log_loss!=null?` · log-loss ${predReport.totals.log_loss.toFixed(4)}`:''})`:'Завантажуємо прогнози…'}</p>
      {predError&&<p className="table-filter-note" role="alert">{predError}</p>}
      <div className="table-wrap"><table><thead><tr><th>МОНЕТА</th><th>СВІЧКА</th><th>ГОРИЗОНТ</th><th>ПРОГНОЗ МОДЕЛІ</th><th>ІМОВІРНІСТЬ УГОРУ</th><th>ФАКТ</th><th>РЕЗУЛЬТАТ</th></tr></thead><tbody>{predRows.map(row=>{const meta=coinMeta(row.symbol);return <tr key={row.record_id} onClick={()=>openCoin(row.symbol)} title="Відкрити графік монети"><td><span className="table-coin" style={{color:meta.color}}>{meta.icon}</span><b>{meta.ticker}</b><small>{meta.name}</small></td><td>{row.bar_open_time_ms?new Intl.DateTimeFormat('uk-UA',{timeZone:'Europe/Kyiv',day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit'}).format(new Date(row.bar_open_time_ms)):'—'}</td><td>{row.horizon_bars??'—'}</td><td>{row.predicted_direction==='UP'?'▲ угору':row.predicted_direction==='DOWN'?'▼ униз':(row.predicted_direction??'—')}{row.predicted_return_pct!=null?` (${row.predicted_return_pct>0?'+':''}${row.predicted_return_pct.toFixed(2)}%)`:''}</td><td>{row.predicted_probability_up!=null?(row.predicted_probability_up*100).toFixed(1)+'%':'—'}</td><td>{!row.resolved?'ще не настав':row.actual_direction==='UP'?'▲ угору':row.actual_direction==='DOWN'?'▼ униз':(row.actual_direction??'—')}{row.actual_return_pct!=null?` (${row.actual_return_pct>0?'+':''}${row.actual_return_pct.toFixed(2)}%)`:''}</td><td>{!row.resolved?'○ очікує':row.actual_direction==='FLAT'?'— FLAT, не оцінено':row.correct?'✓ влучив':'✗ промах'}</td></tr>})}{predRows.length===0&&<tr><td colSpan={7}>{predLoading?'Завантажуємо прогнози…':predReport&&predReport.totals.count===0?'Прогнозів ще немає: на сторінці «Навчання ШІ» натисніть «Прогнози по свічках» або «Live з історії» для монети графіка — записи зʼявляться тут.':'За цим фільтром нічого немає.'}</td></tr>}</tbody></table></div>
      <div className="table-more-row"><span>Показано {predRows.length} прогнозів · клік по монеті відкриває графік</span>{predReport&&predReport.totals.count>predLimit&&predLimit<500&&<button type="button" className="text-button" disabled={predLoading} onClick={()=>setPredLimit(Math.min(500,predLimit+100))}>{`Показати ще (зараз ${predLimit})`}</button>}</div>
      {predReport?.reliability?.some(bin=>bin.count>0)&&(<div><h3>Калібрування ймовірностей</h3><p className="table-filter-note">Лише вирішені прогнози (поза навчанням моделі). Кожен рядок — прогнози, яким модель дала імовірність угору в цьому діапазоні: «модель каже» — її середня імовірність, «насправді угору» — фактична частка зростання ціни. Близькі значення колонок = модель каже правду; «модель каже 80%, насправді 55%» = завищена впевненість.</p><div className="table-wrap"><table><thead><tr><th>ІМОВІРНІСТЬ МОДЕЛІ</th><th>ПРОГНОЗІВ</th><th>МОДЕЛЬ КАЖЕ</th><th>НАСПРАВДІ УГОРУ</th></tr></thead><tbody>{(predReport.reliability??[]).filter(bin=>bin.count>0).map(bin=><tr key={bin.bin}><td>{bin.low_pct}–{bin.high_pct}%</td><td>{fmt(bin.count,0)}</td><td>{bin.predicted_pct!=null?bin.predicted_pct.toFixed(1)+'%':'—'}</td><td>{bin.actual_pct!=null?bin.actual_pct.toFixed(1)+'%':'—'}</td></tr>)}</tbody></table></div>{predReport.calibration_correction&&<p className="table-filter-note">Калібрувальне виправлення (Platt; чесна перевірка: налаштоване на першій половині журналу, виміряне на другій половині): log-loss {predReport.calibration_correction.eval_log_loss_raw?.toFixed(4)??'—'} → {predReport.calibration_correction.eval_log_loss_calibrated?.toFixed(4)??'—'}, Brier {predReport.calibration_correction.eval_brier_raw?.toFixed(4)??'—'} → {predReport.calibration_correction.eval_brier_calibrated?.toFixed(4)??'—'}, похибка калібрування {predReport.calibration_correction.eval_ece_raw?.toFixed(4)??'—'} → {predReport.calibration_correction.eval_ece_calibrated?.toFixed(4)??'—'}. Параметри виправлення за всім журналом: a={predReport.calibration_correction.suggested_a??'—'}, b={predReport.calibration_correction.suggested_b??'—'} (виправлена імовірність = σ(a·logit(p)+b) — так можна було б звузити завищену впевненість моделі).</p>}{predReport.calibration_correction?.eval_log_loss_isotonic!=null&&<p className="table-filter-note">Ізотонічне калібрування (PAVA; той самий чесний поділ першої/другої половини журналу): log-loss {predReport.calibration_correction.eval_log_loss_raw?.toFixed(4)??'—'} → {predReport.calibration_correction.eval_log_loss_isotonic.toFixed(4)}, Brier {predReport.calibration_correction.eval_brier_raw?.toFixed(4)??'—'} → {predReport.calibration_correction.eval_brier_isotonic?.toFixed(4)??'—'}; кращий метод на другій половині: {predReport.calibration_correction.best_method==='isotonic'?'ізотонічне':'Platt'}.</p>}</div>)}
      {expReport&&expReport.experiments.length>0&&(<div><h3>Реєстр експериментів</h3><p className="table-filter-note">Усі прогони журналу, згруповані за експериментами — включно з негативними результатами: вони зберігаються нарівні з позитивними, щоб не можна було «вибрати вдалі» і сховати невдалі. Експериментів: {expReport.totals.experiments} · прогонів у реєстрі: {expReport.totals.experiment_runs} (записів журналу: {expReport.totals.journal_records}) · негативних прогонів: {expReport.totals.negative_runs} у {expReport.totals.experiments_with_negatives} експеримент(ах). Негативний прогін — за власним чесним критерієм: вердикт «перевагу не підтверджено» для ймовірнісних моделей, точність &lt;50% для правил і погорових підсумків, точність не вища за більшість класу для моделі міток, від'ємна дохідність для бектестів.</p><div className="table-wrap"><table><thead><tr><th>ЕКСПЕРИМЕНТ</th><th>ПРОГОНІВ</th><th>НАЙКРАЩИЙ</th><th>НАЙГІРШИЙ</th><th>НЕГАТИВНИХ</th><th>ОСТАННІЙ ПРОГІН</th></tr></thead><tbody>{expReport.experiments.slice(0,expVisibleCount).map(row=><tr key={`${row.kind}|${row.symbol}|${row.strategy}|${row.variant}`}><td><b>{experimentKindName(row.kind)} · {row.symbol}</b><small>{row.strategy||'—'} · {row.variant} · {row.interval}</small></td><td>{fmt(row.runs,0)}</td><td>{row.best_pct==null?'—':`${row.metric_label} ${row.best_pct}%`}</td><td>{row.worst_pct==null?'—':`${row.metric_label} ${row.worst_pct}%`}</td><td>{row.negative_runs>0?`✗ ${row.negative_runs}`:'—'}</td><td>{row.last_seq!=null?`№${row.last_seq}`:'—'}</td></tr>)}</tbody></table></div><div ref={expSentinelRef} className="table-sentinel" aria-hidden="true"/><div className="table-more-row">{expVisibleCount<expReport.experiments.length&&<button type="button" className="text-button" onClick={()=>setExpVisibleCount(count=>Math.min(count+20,expReport.experiments.length))}>Показати ще · залишилось {expReport.experiments.length-expVisibleCount}</button>}<span>{`Показано ${Math.min(expVisibleCount,expReport.experiments.length)} з ${expReport.experiments.length}${expVisibleCount<expReport.experiments.length?' · крутіть коліщатком униз — підвантажиться ще':''}`}</span></div></div>)}
    </section>
  );
  const scannerPeriodButtons=([['24h','24г','Зміна ціни за останні 24 години (ticker Binance)'],['7d','7д','Зміна ціни за 7 закритих денних свічок (сканер, Stage 09)'],['30d','30д','Зміна ціни за 30 закритих денних свічок (сканер, Stage 09)'],['1h','1г','Зміна ціни за останні 60 закритих хвилинних свічок (сканер, Stage 09)']] as const).map(([value,label,title])=><button type="button" key={value} className={scanPeriod===value?'active':''} title={title} disabled={scanLoadingPeriod===value} onClick={()=>selectScanPeriod(value)}>{scanLoadingPeriod===value?'…':label}</button>);
  const scanChangeHeader=scanPeriod==='24h'?'ЗМІНА ЗА ДОБУ':scanPeriod==='1h'?'ЗМІНА ЗА ГОДИНУ':scanPeriod==='7d'?'ЗМІНА ЗА 7 ДНІВ':'ЗМІНА ЗА 30 ДНІВ';
  const scannerRows:{symbol:string;price:string;changePct:number;quoteVolume24h?:string|null;opportunityScore?:number|null;opportunityTitle?:string}[]=scanPeriod==='24h'
    ?Object.entries(universeTickers??{}).map(([symbol,ticker])=>({symbol,price:ticker.price,changePct:Number(ticker.change_24h_pct)||0,quoteVolume24h:ticker.quote_volume_24h}))
    :(activeScanReport?.coins??[]).map(coin=>{const c=coin.opportunity_components;return{symbol:coin.symbol,price:coin.price,changePct:coin.change_pct,quoteVolume24h:coin.quote_volume_24h,opportunityScore:coin.opportunity_score??null,opportunityTitle:c?`momentum ${c.momentum!=null?Math.round(c.momentum*100):'—'} · сталість руху ${c.consistency!=null?Math.round(c.consistency*100):'—'} · обсяг (персентиль) ${c.volume!=null?Math.round(c.volume*100):'—'} (SCAN-002)`:undefined}});
  const scannerQuery=scanSearch.trim().toUpperCase();
  const scannerVisibleRows=scannerRows
    .filter(row=>!scannerQuery||row.symbol.includes(scannerQuery))
    .filter(row=>scanDirection==='all'||(scanDirection==='gainers'?row.changePct>0:scanDirection==='losers'?row.changePct<0:true))
    .slice()
    .sort((a,b)=>scanDirection==='losers'?a.changePct-b.changePct:scanDirection==='volume'?(Number(b.quoteVolume24h??0)||0)-(Number(a.quoteVolume24h??0)||0):b.changePct-a.changePct)
    .slice(0,100);
  const scannerStatusLine=scanPeriod==='24h'
    ?(universeTickers?`Джерело: Binance ticker/24hr · пар: ${Object.keys(universeTickers).length} · оновлено ${tickersFetchedAt?new Date(tickersFetchedAt).toLocaleTimeString('uk-UA'):''}`:'Завантажуємо 24-годинні дані Binance по всьому універсу…')
    :activeScanReport?`Джерело: закриті свічки Binance (${activeScanReport.interval}) · пар в універсі: ${activeScanReport.symbols_total} · з ціною за період: ${activeScanReport.count} · не вдалося: ${activeScanReport.failed} · замало історії: ${activeScanReport.insufficient} · оновлено ${new Date(activeScanReport.fetched_at).toLocaleTimeString('uk-UA')}${activeScanReport.cached?' (кеш)':''}`
    :'Збираємо сканер по всьому універсу Binance — кілька секунд…';
  const scannerPanel=(
    <section className="panel table-panel">
      <div className="panel-head compact"><div><h2>Сканер монет</h2><p>Найцікавіші рухи по всьому універсу Binance. Зміна рахується лише за закритими свічками — це пошук монет для перегляду, не сигнал і не рекомендація.</p></div><input className="coin-search" type="search" value={scanSearch} onChange={event=>setScanSearch(event.target.value)} placeholder="Пошук монети, напр. PEPE…" aria-label="Пошук монети в сканері монет"/><button type="button" className="text-button" disabled={scanLoadingPeriod===scanPeriod||(scanPeriod==='24h'&&!universeTickers)} title="Перезібрати сканер зараз (запит до Binance по всьому універсу)" onClick={()=>{if(scanPeriod!=='24h')void loadScanner(scanPeriod,true);}}>Оновити</button></div>
      <div className="table-filters" role="group" aria-label="Період і напрям сканера монет">{scannerPeriodButtons}<span className="table-filter-sep"/>{([['all','Усі'],['gainers','▲ Зростання'],['losers','▼ Падіння'],['volume','За обсягом']] as const).map(([value,label])=><button type="button" key={value} className={scanDirection===value?'active':''} onClick={()=>setScanDirection(value)}>{label}</button>)}</div>
      <p className="table-filter-note">{scannerStatusLine}</p>
      {scanPeriod!=='24h'&&activeScanReport?.opportunity_score_note&&<p className="table-filter-note">{activeScanReport.opportunity_score_note}</p>}
      {scanError&&scanPeriod!=='24h'&&<p className="table-filter-note" role="alert">{scanError}</p>}
      <div className="table-wrap"><table><thead><tr><th>#</th><th>МОНЕТА</th><th>ЦІНА</th><th>{scanChangeHeader}</th><th>ОБСЯГ 24Г</th><th title="Оцінка можливості SCAN-002: прозорий ранг сканера (momentum/сталість руху/обсяг), окремий від імовірності моделей; сигналом не є">МОЖЛИВІСТЬ</th></tr></thead><tbody>{scannerVisibleRows.map((row,index)=>{const meta=coinMeta(row.symbol);return <tr key={row.symbol} onClick={()=>openCoin(row.symbol)} title="Відкрити графік монети"><td>{index+1}</td><td><span className="table-coin" style={{color:meta.color}}>{meta.icon}</span><b>{meta.ticker}</b><small>{meta.name}</small></td><td>{fmtPrice(row.price)}</td><td className={changeClass(String(row.changePct))}>{formatChange(String(row.changePct))}</td><td>{row.quoteVolume24h?fmt(Number(row.quoteVolume24h),0)+' USDT':'—'}</td><td title={row.opportunityTitle}>{row.opportunityScore!=null?row.opportunityScore.toFixed(1):'—'}</td></tr>})}{scannerVisibleRows.length===0&&<tr><td colSpan={6}>{scanLoadingPeriod?'Збираємо дані сканера…':scanPeriod!=='24h'&&scanError?'Помилка сканера — текст угорі; натисніть «Оновити».':'Немає монет за цим фільтром і пошуком.'}</td></tr>}</tbody></table></div>
      <div className="table-more-row"><span>Показано {scannerVisibleRows.length} з {scannerRows.length}{scannerRows.length>100?' (перші 100)':''} · клік по монеті відкриває графік</span></div>
    </section>
  );
  const trainingCandles=history?.entries.find(entry=>entry.symbol===activeSymbol&&entry.interval===historyInterval)?.candles??0;
  const trainingLiveReady=guideDatasetReady||trainingCandles>=95; // мінімум бекенду live: 60 розмічених + горизонт 5 + 30 запасу
  // 0.2.91 (ARENA-UI): табло гладіаторів панелі «Арена ШІ». Точність і
  // рейтинг — з того самого звіту арени (accuracy_pct), що й сторінка
  // «Битва AI»; статус — з живого стану масового прогону: під час прогону
  // усі моделі рахуються на кожній монеті, а AI5 — лише на інтервалі 1m
  // (як і в самому прогоні).
  const ARENA_MODEL_ORDER=['logistic','forest','knn','regression','multi_1m5m','boosting','book_agent'];
  const arenaAccuracyByStrategy=new Map<string,number>();
  (arenaReport?.models??[]).forEach(row=>{if(row.strategy&&row.accuracy_pct!=null)arenaAccuracyByStrategy.set(row.strategy,row.accuracy_pct);});
  const arenaRankedStrategies=[...arenaAccuracyByStrategy.entries()].sort((a,b)=>b[1]-a[1]).map(([strategy])=>strategy);
  // 0.2.92: табло впорядковано за спаданням точності (як макет користувача);
  // моделі без точності лишаються внизу у вихідному порядку AI1–AI7.
  const arenaBoardOrder=[...ARENA_MODEL_ORDER].sort((a,b)=>{
    const accA=arenaAccuracyByStrategy.get(a);const accB=arenaAccuracyByStrategy.get(b);
    if(accA==null&&accB==null)return ARENA_MODEL_ORDER.indexOf(a)-ARENA_MODEL_ORDER.indexOf(b);
    if(accA==null)return 1;
    if(accB==null)return -1;
    return accB-accA;
  });
  const arenaBoardRank=(strategy:string)=>{const index=arenaRankedStrategies.indexOf(strategy);return index>=0?index+1:null;};
  const bulkRunning=Boolean(bulkStatus?.running)||perBarAllBusy;
  const bulkDoneCount=bulkStatus?.done??0;
  const bulkTotalCount=bulkStatus?.total??0;
  const bulkProgressPct=bulkTotalCount>0?Math.min(100,Math.round(bulkDoneCount/bulkTotalCount*100)):0;
  // 0.2.92: чесна оцінка залишку часу прогону за фактичним темпом від
  // started_at у статусі backend; без стартових даних ETA немає.
  const bulkStartedMs=bulkStatus?.started_at?Date.parse(bulkStatus.started_at):NaN;
  const bulkEtaMinutes=bulkRunning&&bulkDoneCount>0&&bulkTotalCount>bulkDoneCount&&Number.isFinite(bulkStartedMs)?Math.max(1,Math.round((Date.now()-bulkStartedMs)/bulkDoneCount*(bulkTotalCount-bulkDoneCount)/60000)):null;
  const pluralMinutes=(value:number)=>value%10===1&&value%100!==11?'хвилину':value%10>=2&&value%10<=4&&(value%100<12||value%100>14)?'хвилини':'хвилин';
  const arenaModelStatus=(strategy:string)=>{
    const inThisRun=strategy!=='multi_1m5m'||!bulkStatus?.interval||bulkStatus.interval==='1m';
    if(bulkRunning&&inThisRun)return '🟢 В бою';
    if(bulkRunning)return '⚪ Очікує';
    return arenaAccuracyByStrategy.has(strategy)?'💤 Завершено':'⚪ Очікує';
  };
  const trainingPanel=(
    <section className="panel system-panel training-panel">
      <div className="panel-head compact"><div><h2>Навчання ШІ</h2><p>Моделі тренуються та перевіряються на історії монети з графіка ({activeSymbol} · {historyInterval}). Кожна кнопка рахує результат на минулих даних і записує його в журнал прогнозів — це оцінки моделей, не торгові сигнали.</p></div><button type="button" className="text-button" title="Відкрити сторінку «Стан системи», де збираються історія, Parquet і датасет" onClick={()=>setActivePage('Стан системи')}>Підготувати дані</button></div>
      <p className="table-filter-note">{guideDatasetReady?`Датасет готовий (${guideDatasetEntry?.status} · рядків ${guideDatasetEntry?.total_rows?.toLocaleString('en-US')??'—'}) — кнопки навчання активні для ${activeSymbol} (${historyInterval}).`:`Датасет ще не готовий: натисніть «Підготувати дані» або кнопку автоматики на сторінці «Стан системи» (історія → Parquet → датасет). Кнопка «Live з історії» доступна раніше — їй потрібна лише зібрана історія ${activeSymbol}.`}</p>
      {trainingError&&<small className="history-error" role="alert">{trainingError}</small>}
      <div className="arena-launch">
        <div className="arena-title">НАВЧАННЯ ШІ: АРЕНА 7 МОДЕЛЕЙ</div>
        <div className="arena-launch-buttons">
          <button type="button" className="arena-launch-btn" onClick={()=>void collectPerBarPredictionsAll()} disabled={!guideDatasetReady||perBarBusy||perBarAllBusy} title="Масовий прогін тренування: прогнози по свічках моделей для всіх монет із щонайменше 300 свічок на інтервалі графіка; готові монети пропускаються без повторного тренування, прогін іде у фоні програми">{perBarAllBusy?'⏳ ЙДЕ НАВЧАННЯ…':'▶ ЗАПУСТИТИ'}</button>
          <button type="button" className="arena-stop-btn" onClick={()=>{void api.historyPerBarAllCancel()}} disabled={!perBarAllBusy} title="Зупинити масовий прогін тренування у фоні програми">■ ЗУПИНИТИ</button>
        </div>
        <div className="arena-status-line" role="status">{bulkRunning?<><span>🟢 СТАТУС: ТРИВАЄ НАВЧАННЯ 7 МОДЕЛЕЙ</span><br/><span>В роботі: {bulkTotalCount} монет | Таймфрейми: [ 1m ] [ 3m ] [ 5m ]</span></>:bulkStatus?.error?<span>🔴 СТАТУС: ПРОГІН ЗУПИНИВСЯ З ПОМИЛКОЮ — дивіться червону нотатку вище</span>:bulkTotalCount>0?<span>💤 СТАТУС: НАВЧАННЯ ЗАВЕРШЕНО: {bulkDoneCount}/{bulkTotalCount} монет</span>:<span>⚪ СТАТУС: ОЧІКУЄ ЗАПУСКУ</span>}</div>
        <div className="arena-progress" role="progressbar" aria-label="Прогрес навчання всіх монет" aria-valuemin={0} aria-valuemax={100} aria-valuenow={bulkProgressPct}><span style={{width:`${bulkProgressPct}%`}}/></div>
        <div className="arena-progress-text">{bulkTotalCount>0?`${bulkProgressPct}% (Оброблено: ${bulkDoneCount} з ${bulkTotalCount} монет)`:'Прогрес з’явиться під час масового прогону'}</div>
        {bulkStatus?.current&&<div className="arena-current">Зараз навчається на: <b>{bulkStatus.current}</b>{bulkStatus.interval?` | Інтервал: ${bulkStatus.interval}`:''}{bulkEtaMinutes!=null?` | Залишилось приблизно: ~${bulkEtaMinutes} ${pluralMinutes(bulkEtaMinutes)}`:''}</div>}
      </div>
      <div className="arena-board-title">ТАБЛО ГЛАДІАТОРІВ <span>(Хто як вгадує прямо зараз)</span></div><div className="arena-board table-wrap"><table><thead><tr><th>#</th><th>МОДЕЛЬ ШІ</th><th>МІСЦЕ В БОЮ</th><th>СТАТУС</th><th>ТАЙМФРЕЙМИ</th><th>ТОЧНІСТЬ</th></tr></thead><tbody>{arenaBoardOrder.map(strategy=>{const accuracy=arenaAccuracyByStrategy.get(strategy);const rank=arenaBoardRank(strategy);const medal=rank===1?'🥇 ':rank===2?'🥈 ':rank===3?'🥉 ':'';const previousAccuracy=arenaPrevAccuracyRef.current.get(strategy);const trend=accuracy!=null&&previousAccuracy!=null&&accuracy!==previousAccuracy?(accuracy>previousAccuracy?' ▲':' ▼'):'';return <tr key={strategy}><td>{rank??'—'}</td><td><b>{medal}{arenaModelName(strategy)}</b>{rank===1&&<div className="arena-model-sub"><span className="arena-crown" title="Найточніша модель арени за точністю">👑</span> лідер точності</div>}</td><td>{rank===1?'1-е місце':rank===2?'2-е місце':rank===3?'3-є місце':'—'}</td><td>{arenaModelStatus(strategy)}</td><td>{strategy==='multi_1m5m'?'1m / 5m':'1m / 3m / 5m'}</td><td>{accuracy!=null?accuracy.toFixed(1)+'%'+trend:'—'}</td></tr>;})}</tbody></table></div>
      <div className="arena-log" aria-label="Стрічка поточної активності навчання"><div className="arena-log-title">Живий радар (що відбувається в цю секунду)</div>{activityLog.length?activityLog.slice(-3).map((line,index)=><div className="arena-log-line" key={`${index}-${line}`}>{line}</div>):<div className="arena-log-line">Поки тихо — запустіть навчання кнопкою вище або будь-якою кнопкою в технічному блоці нижче.</div>}</div>
      <button type="button" className="arena-tools-toggle" aria-expanded={arenaToolsOpen} onClick={()=>setArenaToolsOpen(open=>!open)}>{arenaToolsOpen?'▼':'▶'} ⚙️ Розширені технічні налаштування та кнопки (Натисніть, щоб розгорнути)</button>
      <div className={arenaToolsOpen?'arena-tools-body':'arena-tools-body closed'}>
      <div className="history-block">
        <button type="button" onClick={()=>void collectBaselines()} disabled={!guideDatasetReady||baselinesBusy} title="Базові правила руху ціни на тестових даних — точка відліку для моделей">{baselinesBusy?'Міряємо…':`Бейзлайн ${activeSymbol}`}</button>
        <button type="button" onClick={()=>void collectWalkForward()} disabled={!guideDatasetReady||wfBusy} title="Кілька часових вікон поспіль: тренування росте, тестовий блок бачиться вперше; включно з logistic і forest">{wfBusy?'Міряємо…':`Walk-forward ${activeSymbol}`}</button>
        <button type="button" onClick={()=>void collectHorizonComparison()} disabled={!guideDatasetReady||wfBusy}>{wfBusy?'Порівнюємо…':`Порівняти горизонти ${activeSymbol}`}</button>
        <button type="button" onClick={()=>void collectTripleBarrier()} disabled={!guideDatasetReady||wfBusy}>{wfBusy?'Міряємо…':`Мітки triple-barrier ${activeSymbol}`}</button>
        <button type="button" onClick={()=>void collectTripleBarrierModel()} disabled={!guideDatasetReady||wfBusy} title="Модель вчиться передбачати самі мітки: що швидше настане після свічки — тейк чи стоп">{wfBusy?'Міряємо…':`Модель міток ${activeSymbol}`}</button>
        <button type="button" onClick={()=>void collectPerBarPredictions()} disabled={!guideDatasetReady||perBarBusy||perBarAllBusy}>{perBarBusy?'Пишемо прогнози…':`Прогнози по свічках ${activeSymbol}`}</button><button type="button" onClick={()=>void collectPerBarPredictionsAll()} disabled={!guideDatasetReady||perBarBusy||perBarAllBusy} title="PRED-002 масовий прогін: прогнози по свічках (AI1+AI2+AI3+AI4+AI6, на 1m ще AI5 1m+5m) для всіх монет із щонайменше 300 свічок на поточному інтервалі; прогрес — у ноті нижче; прогін іде у фоні в програмі, готові монети пропускаються без повторного тренування">{perBarAllBusy?'Рахуємо по всіх монетах…':'Прогнози по всіх монетах'}</button>{perBarAllBusy&&<button type="button" onClick={()=>{void api.historyPerBarAllCancel()}}>Зупинити масовий прогін</button>}
        <button type="button" onClick={()=>void collectLivePredictions()} disabled={!guideDatasetReady||liveBusy}>{liveBusy?'Пишемо прогнози…':`Live-прогнози ${activeSymbol}`}</button>
        <button type="button" onClick={()=>void collectLivePredictions(true)} disabled={!trainingLiveReady||liveBusy} title="Прогнози для найновіших свічок напряму з історії, без Parquet і датасету">{liveBusy?'Пишемо прогнози…':`Live з історії ${activeSymbol}`}</button>
        <label>Стратегія бектесту <select aria-label="Стратегія бектесту" value={backtestStrategy} onChange={event=>setBacktestStrategy(event.target.value)}><option value="momentum">momentum (рух за 5 свічок)</option><option value="mean_reversion">mean_reversion (проти руху)</option><option value="rsi_rule">rsi_rule (RSI + знак ret_1)</option></select></label>
        <button type="button" onClick={()=>void collectBacktest()} disabled={!guideDatasetReady||backtestBusy}>{backtestBusy?'Рахуємо…':`Бектест ${activeSymbol}`}</button>
        <label>Модель бектесту <select aria-label="Модель бектесту" value={backtestModelKind} onChange={event=>setBacktestModelKind(event.target.value)}><option value="logistic">AI1 · Genri (logistic)</option><option value="forest">AI2 · Orest (forest)</option><option value="boosting">AI6 · Hrom (boosting)</option><option value="book_agent">AI7 · Knyha (книга+лідер)</option></select></label>
        <label>Stop-loss бектесту, % <input aria-label="Stop-loss бектесту, %" inputMode="decimal" placeholder="порожньо = без стопа" value={backtestStopLoss} onChange={event=>setBacktestStopLoss(event.target.value)} /></label>
        <label>Take-profit бектесту, % <input aria-label="Take-profit бектесту, %" inputMode="decimal" placeholder="порожньо = без тейка" value={backtestTakeProfit} onChange={event=>setBacktestTakeProfit(event.target.value)} /></label>
        <label>Горизонт моделі <select aria-label="Горизонт бектесту моделі" value={backtestHorizon} onChange={event=>setBacktestHorizon(event.target.value)}><option value="1">1 бар</option><option value="5">5 барів</option><option value="15">15 барів</option><option value="30">30 барів</option></select></label>
        <button type="button" onClick={()=>void collectBacktestModel()} disabled={!guideDatasetReady||backtestBusy} title="Навчена модель із перетренуванням на зростаючому вікні торгує на минулих свічках із комісією">{backtestBusy?'Рахуємо…':`Бектест моделі ${activeSymbol}`}</button>
        <span>Історія {activeSymbol}: <b>{trainingCandles?`${trainingCandles.toLocaleString('en-US')} свічок (${historyInterval})`:'ще не зібрано'}</b></span>
        <span>Датасет: <b>{guideDatasetEntry?`${guideDatasetEntry.status} · ${guideDatasetEntry.total_rows.toLocaleString('en-US')} рядків`:'ще не зібрано'}</b></span>
        <span>Журнал прогнозів: <b>{predictionJournal?`${predictionJournal.count} записів`:'—'}</b></span>
        <span>Прогнозів по свічках: <b>{predictionJournal?.prediction_log?`${predictionJournal.prediction_log.count} · очікує результату: ${predictionJournal.prediction_log.pending}`:'—'}</b></span>
        {historyNote&&<small>{historyNote}</small>}
        <small>Що натискати: спочатку «Бейзлайн» і «Walk-forward» — базові перевірки руху ціни; «Модель міток» — окреме навчання на розмітці тейк/стоп; «Бектест моделі» — торгівля навченої моделі на минулих свічках із комісією. Монета й інтервал беруться з головного графіка — зміни їх на панелі керування.</small>
      </div></div>
    </section>
  );
  // SIG-001 (0.2.69): топ сигналів винесено з глибини «Стан системи» в окремий розділ меню —
  // користувач не міг його знайти («де мій топ сигналів»); тепер пункт є і в бічному меню,
  // і кнопкою праворуч угорі, а сама таблиця живе тут.
  const signalsPanel=(
<section className="panel system-panel signals-panel"><div className="panel-head compact"><div><h2>Топ сигналів</h2><p>Один відсоток угору на монету — обʼєднана думка моделей арени, зважена їхньою доведеною точністю. Якщо моделі сперечаються (хтось каже угору, хтось униз) — чесно пишемо «Суперечка», а не вигаданий сигнал. Рахується по свіжих закритих свічах із історії, горизонт 5 свічок.</p></div></div><div className="history-block signals-controls"><span><label>Монет у топі <select aria-label="Кількість монет у топі сигналів" value={signalsLimit} onChange={event=>setSignalsLimit(event.target.value)}><option value="5">5</option><option value="8">8</option><option value="15">15</option></select></label> <button type="button" className="data-guide-btn" disabled={signalsBusy} onClick={()=>void collectTopSignals()} title="SIG-001: кандидати — найбільші за обсягом USDT-пари Binance; монети без історії пропускаються чесно. Ваги — точність моделей з арени (сторінка «Битва AI»).">{signalsBusy?'Рахуємо сигнали…':`Топ монет (${historyInterval}) зараз`}</button></span>{signalsNote&&<small className="signals-note">{signalsNote}</small>}{signalsBusy&&<small className="signals-note">Рахуємо сигнали по свіжих закритих свічах — це може тривати довше кількох секунд.</small>}{signalsReport&&(<><div className="table-wrap lab-wrap"><table className="lab-table"><thead><tr><th>#</th><th>МОНЕТА</th><th>ШАНС УГОРУ</th><th>СИГНАЛ</th><th>ГОЛОСИ «УГОРУ»</th><th>МОДЕЛІ</th><th>KROK, % ХОДУ</th></tr></thead><tbody>{signalsReport.coins.map((coin,index)=>(<tr key={coin.symbol} className={coin.direction==='up'?'lab-leader':''}><td>{index+1}</td><td><b>{coin.symbol}</b></td><td className={coin.combined_prob_up!=null&&coin.combined_prob_up>=0.5?'up':'down'}>{coin.combined_prob_up!=null?Math.round(coin.combined_prob_up*100)+'%':'—'}</td><td>{coin.signal_label}</td><td>{coin.agreement_up_pct!=null?fmt(coin.agreement_up_pct,0)+'%':'—'}</td><td>{coin.models.map(model=><span key={model.strategy} title={`${signalModelLabel(model.strategy)}: шанс угору ${model.prob_up!=null?Math.round(model.prob_up*100)+'%':'—'}, вага ${model.weight}`}>{signalModelLabel(model.strategy)} {model.prob_up!=null?`${Math.round(model.prob_up*100)}%${model.prob_up>=0.5?'↑':'↓'}`:'—'} </span>)}</td><td>{coin.regression?`${coin.regression.predicted_return_pct>=0?'+':''}${fmt(coin.regression.predicted_return_pct)}% ${coin.regression.direction==='UP'?'↑':'↓'}`:'—'}</td></tr>))}</tbody></table></div><small>Ваги моделей: {signalsReport.weights_basis==='arena_accuracy'?(Object.entries(signalsReport.weights).filter(([,weight])=>weight>0).map(([name,weight])=>`${signalModelLabel(name)} ${fmt(weight,1)}`).join(' · ')||'—'):'рівні (арена ще не назбирала ≥30 оцінених прогнозів на модель)'}. Розглянуто кандидатів: {signalsReport.considered} із {signalsReport.candidates_total}; пропущено без історії/даних: {signalsReport.skipped.length}{signalsReport.skipped.length?` (${signalsReport.skipped.slice(0,5).map(item=>item.symbol).join(', ')}${signalsReport.skipped.length>5?'…':''})`:''}. {signalsReport.note??''}</small></>)}{!signalsReport&&<small className="signals-note">Натисніть кнопку вище — програма натренує моделі на останніх закритих свічах обраного інтервалу й покаже топ монет одним відсотком на кожну.</small>}</div></section>
  );
  const SIGNAL_STATUS_LABELS: Record<string,string>={NEW:'Новий',ACTIVE:'Активний',STRENGTHENING:'Посилюється',WEAKENING:'Ослаб',INVALIDATED:'Скасовано',EXPIRED:'Час вийшов',COMPLETED:'Завершено'};
  const SIGNAL_NOTIFY_LABELS: Record<SignalNotifyType,string>={new:'Новий перспективний сигнал',strong:'Сильний сигнал (високий консенсус)',strengthened:'Посилення сигналу',weakened:'Ослаблення сигналу',invalidated:'Скасування сигналу',tp:'Досягнення Take Profit',sl:'Спрацювання Stop Loss',completed:'Завершення сигналу'};
  const signalTimeLabel=(ms?:number|null)=>ms?new Intl.DateTimeFormat('uk-UA',{timeZone:'Europe/Kyiv',day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit'}).format(new Date(ms)):'—';
  const signalGateReasonLabel=(reason:string)=>({ok:'допущено',insufficient_data:'недостатньо перевірених прогнозів (<100)',below_threshold:'точність нижча за поріг',joint_not_ready:'статистика арени ще перебудовується'} as Record<string,string>)[reason]??reason;
  const mySignalsVisible: MySignal[]=(()=>{
    if(!mySignalsReport)return [];
    if(mySignalsTab==='ACTIVE')return mySignalsReport.signals;
    if(mySignalsTab==='COMPLETED')return mySignalsReport.history.filter(s=>s.status==='COMPLETED'||s.status==='EXPIRED');
    if(mySignalsTab==='INVALIDATED')return mySignalsReport.history.filter(s=>s.status==='INVALIDATED');
    return [...mySignalsReport.signals,...mySignalsReport.history];
  })();
  const mySignalsPanel=(
<div className="panel system-panel my-signals-panel">
  <div className="panel-head compact"><div><h2>Мої сигнали</h2>
  <p>Постійні сигнали консенсусу моделей із правом голосу на парі монета×інтервал (щонайменше {mySignalsReport?.gate_min_scored??100} перевірених прогнозів і історична точність не нижча за поріг): SL — {mySignalsReport?.assumptions.sl_atr_mult??1}×ATR, TP1 — {mySignalsReport?.assumptions.tp1_atr_mult??2}×ATR, TP2 — {mySignalsReport?.assumptions.tp2_atr_mult??3}×ATR, час життя — {mySignalsReport?.assumptions.expiry_bars??15} свічок. Нетто-результат — мінус round-trip комісія {mySignalsReport?.assumptions.fee_roundtrip_pct??0.2}% і припущене прослизання {(mySignalsReport?.assumptions.slippage_per_side_pct??0.05)*2}% (припущення моделі, не записані виконання). Жодних ордерів і реальних коштів: це аналітика поверх журналу прогнозів. Рушій сканує у фоні кожні 20 с незалежно від відкритої сторінки; ця сторінка оновлюється кожні 5 с.{mySignalsReport?.updated_at_ms?` Останній тік сканера: ${signalTimeLabel(mySignalsReport.updated_at_ms)}.`:' Ще не було першого тіка сканера.'}</p></div>
  <button type="button" className="text-button" onClick={()=>{void loadMySignals(); void loadVoting();}}>Оновити</button></div>
  <div className="history-block">
    <div><b>Право голосу AI-моделей</b> <span>Допущено для вибраної пари: <b>{votingReport?votingReport.admitted_count:'—'} із 7</b>{votingBusy?' · оновлюємо…':''}</span></div>
    <span><label>Мінімальна точність AI-моделі для права голосу <input type="range" min={50} max={95} step={1} value={signalMinAccuracy} onChange={event=>saveSignalThreshold(Number(event.target.value))} aria-label="Мінімальна точність AI-моделі для права голосу"/> <input type="number" min={50} max={95} step={1} value={signalMinAccuracy} onChange={event=>{const value=Number(event.target.value); if(Number.isInteger(value)&&value>=50&&value<=95)saveSignalThreshold(value);}} aria-label="Мінімальна точність для права голосу, відсотки"/> %</label></span>
    <span>
      <label>Монета <input list="voting-coins" value={votingSymbol} onChange={event=>setVotingSymbol(event.target.value)} aria-label="Монета для таблиці права голосу" placeholder="BTCUSDT"/><datalist id="voting-coins">{coins.map(coin=><option key={coin.symbol} value={coin.symbol}/>)}</datalist></label>
      <label> Інтервал <select value={votingInterval} onChange={event=>setVotingInterval(event.target.value)} aria-label="Інтервал для таблиці права голосу"><option value="1m">1m</option><option value="3m">3m</option><option value="5m">5m</option></select></label>
    </span>
    {votingReport?(<div className="table-wrap"><table><thead><tr><th>МОДЕЛЬ</th><th>ТОЧНІСТЬ</th><th>ПЕРЕВІРЕНО ПРОГНОЗІВ</th><th>ГОЛОС</th><th>ПРАВО ГОЛОСУ</th></tr></thead><tbody>
      {votingReport.rows.map(row=>(
        <tr key={row.strategy}>
          <td><b>{signalModelLabel(row.strategy)}</b> <small>{row.strategy}</small></td>
          <td>{row.accuracy_pct!=null?row.accuracy_pct.toFixed(1)+'%':'—'}</td>
          <td>{fmt(row.scored,0)}</td>
          <td>{row.vote?`${row.vote.direction==='UP'?'↑ угору':'↓ униз'}${row.vote.probability_up!=null?` (${Math.round(row.vote.probability_up*100)}%)`:''}${row.vote.fresh?'':' · застарілий'}`:'немає свіжого прогнозу'}</td>
          <td>{row.admitted?<span className="signal-badge st-ACTIVE">голосує</span>:<span className="signal-badge st-INVALIDATED">не голосує</span>} <small>{signalGateReasonLabel(row.reason)}</small></td>
        </tr>))}
    </tbody></table></div>):<small>{votingBusy?'Рахуємо право голосу…':'Таблиця права голосу недоступна (запит упав або журнал ще не готовий).'}</small>}
    <small>Застосування миттєве для таблиці; формування сигналів підхопить поріг з наступного тіка сканера (≤20 с). Модель без ≥{votingReport?.gate_min_scored??100} перевірених прогнозів на монеті×інтервалі не голосує, навіть із високою точністю; виключені моделі не впливають на консенсус.</small>
  </div>
  <div className="th-filter" role="group" aria-label="Вкладки сигналів">
    {([['ACTIVE','Активні'],['COMPLETED','Завершені'],['INVALIDATED','Скасовані'],['HISTORY','Історія']] as const).map(([tab,label])=>(
      <button key={tab} type="button" className="text-button" style={{fontWeight:mySignalsTab===tab?700:400,textDecoration:mySignalsTab===tab?'underline':'none'}} onClick={()=>setMySignalsTab(tab)}>{label}{mySignalsReport?` (${tab==='ACTIVE'?mySignalsReport.active_count:tab==='COMPLETED'?mySignalsReport.history.filter(s=>s.status==='COMPLETED'||s.status==='EXPIRED').length:tab==='INVALIDATED'?mySignalsReport.history.filter(s=>s.status==='INVALIDATED').length:mySignalsReport.active_count+mySignalsReport.history_total})`:''}</button>
    ))}
  </div>
  {mySignalsNote&&<p className="wallet-note">{mySignalsNote}</p>}
  {!mySignalsReport?<p className="wallet-note">Завантажуємо сигнали…</p>:(
  <div className="table-wrap"><table>
    <thead><tr><th>МОНЕТА</th><th>НАПРЯМ</th><th>ІНТЕРВАЛ</th><th>СТВОРЕНО</th><th>ВХІД</th><th>STOP LOSS</th><th>TAKE PROFIT 1</th><th>TAKE PROFIT 2</th><th>R/R</th><th>СТАТУС</th><th>РЕЗУЛЬТАТ</th><th>ГОЛОСИ</th></tr></thead>
    <tbody>
      {mySignalsVisible.slice(0,100).map(signal=>(
        <Fragment key={signal.id}>
          <tr onClick={()=>setExpandedSignalId(prev=>prev===signal.id?null:signal.id)} title="Деталі сигналу: голоси моделей і події" style={{cursor:'pointer'}}>
            <td><button type="button" className="coin-link" onClick={event=>{event.stopPropagation(); openCoin(signal.symbol);}} title="Відкрити графік монети">{signal.symbol}</button></td>
            <td className={signal.direction==='LONG'?'up':'down'}>{signal.direction==='LONG'?'LONG ↑':'SHORT ↓'}</td>
            <td>{signal.interval}</td>
            <td>{signalTimeLabel(signal.created_at_ms)}</td>
            <td>{fmtPrice(signal.entry_price)}</td>
            <td>{fmtPrice(signal.sl_price)}</td>
            <td>{fmtPrice(signal.tp1_price)}{signal.tp1_hit?' ✓':''}</td>
            <td>{fmtPrice(signal.tp2_price)}</td>
            <td title={`R/R до TP1: ${signal.risk_reward_tp1} · до TP2: ${signal.risk_reward_tp2}`}>{signal.risk_reward_tp1}</td>
            <td><span className={`signal-badge st-${signal.status}`}>{SIGNAL_STATUS_LABELS[signal.status]??signal.status}</span></td>
            <td>{signal.result_gross_pct!=null?<span className={signal.result_gross_pct>=0?'up':'down'}>{signal.result_gross_pct>=0?'+':''}{signal.result_gross_pct.toFixed(2)}%</span>:'—'}{signal.result_net_pct!=null&&<small title="Нетто: мінус round-trip комісія та припущене прослизання"> · {signal.result_net_pct>=0?'+':''}{signal.result_net_pct.toFixed(2)}% net</small>}</td>
            <td>{signal.votes_for}/{signal.admitted_count}{signal.one_model&&<span className="signal-flag">1 модель</span>}{signal.strong&&<span className="signal-flag">сильний консенсус</span>}</td>
          </tr>
          {expandedSignalId===signal.id&&(
          <tr><td colSpan={12}>
            <div><b>{signal.symbol} · {signal.direction} · {signal.interval}</b> — деталі <small> Поточна ціна: {signal.current_price!=null?fmtPrice(signal.current_price):'—'} · ATR: {fmt(signal.atr)} · R/R TP1 {signal.risk_reward_tp1} · TP2 {signal.risk_reward_tp2}{signal.ended_at_ms?` · завершено ${signalTimeLabel(signal.ended_at_ms)}`:''}</small></div>
            <div className="table-wrap"><table><thead><tr><th>МОДЕЛЬ</th><th>ГОЛОС</th><th>ІМОВІРНІСТЬ УГОРУ</th><th>ТОЧНІСТЬ МОДЕЛІ</th><th>ПЕРЕВІРЕНО</th></tr></thead><tbody>
              {Object.entries(signal.votes).map(([strategy,vote])=>(
                <tr key={strategy}><td>{signalModelLabel(strategy)}</td><td>{vote.direction==='UP'?'↑ угору':'↓ униз'}</td><td>{vote.probability_up!=null?Math.round(vote.probability_up*100)+'%':'—'}</td><td>{vote.accuracy_pct!=null?vote.accuracy_pct.toFixed(1)+'%':'—'}</td><td>{fmt(vote.scored,0)}</td></tr>))}
            </tbody></table></div>
            <small>Події: {(signal.events??[]).map(event=>`${signalTimeLabel(event.at_ms)} — ${SIGNAL_STATUS_LABELS[event.status]??event.status}`).join(' · ')||'—'} · Результат: грос {signal.result_gross_pct!=null?`${signal.result_gross_pct>=0?'+':''}${signal.result_gross_pct.toFixed(2)}%`:'—'}, нетто {signal.result_net_pct!=null?`${signal.result_net_pct>=0?'+':''}${signal.result_net_pct.toFixed(2)}%`:'—'} (мінус комісія {mySignalsReport.assumptions.fee_roundtrip_pct}% і прослизання {mySignalsReport.assumptions.slippage_per_side_pct*2}% — припущення).</small>
          </td></tr>)}
        </Fragment>))}
      {mySignalsVisible.length===0&&(<tr><td colSpan={12}>{mySignalsTab==='ACTIVE'?(mySignalsReport.gate_ready?'Активних сигналів немає: сканер шукає більшість допущених моделей на парі монета×інтервал. Якщо жодна модель не має ≥100 перевірених прогнозів із точністю від порога — сигнал чесно не створюється.':'Статистика арени ще перебудовується — право голосу тимчасово недоступне, нових сигналів немає.'):'Немає записів у цій вкладці.'}</td></tr>)}
      {mySignalsVisible.length>100&&(<tr><td colSpan={12}><small>Показано перші 100; усього у вкладці: {mySignalsVisible.length}.</small></td></tr>)}
    </tbody>
  </table></div>)}
  <small>Клацніть рядок — деталі сигналу (голоси, події, результат). Клацніть монету — відкрити графік. Один активний сигнал на пару монета×інтервал: дублікати не створюються.</small>
</div>);
  const settingsPanel=(
<div className="panel settings-panel"><div className="panel-head compact"><div><h2>Налаштування</h2><p>Параметри програми</p></div></div><label className="keep-awake-row has-tooltip" data-tooltip="Під час довгого навчання моделей ПК не засне сам, але екран може гаснути. Вимкнеться саме при закритті програми."><input type="checkbox" checked={keepAwake} onChange={event=>toggleKeepAwake(event.target.checked)}/> Не давати ПК засинати (екран може гаснути)</label><div className="data-dir-block"><b>Сповіщення</b><label className="keep-awake-row has-tooltip" data-tooltip="Сповіщення показуються поверх програми, коли щось відбувається: виконання угоди, спрацювання захисного чи лімітного ордера, блокування циклу. Вимкнення тут миттєве; серверне кільце подій при цьому просто перестає показуватися."><input type="checkbox" checked={notifySettings.enabled} onChange={event=>updateNotifySettings({enabled:event.target.checked})}/> Показувати сповіщення про угоди та події</label><label className="keep-awake-row"><input type="checkbox" checked={notifySettings.sound} disabled={!notifySettings.enabled} onChange={event=>updateNotifySettings({sound:event.target.checked})}/> Звук сповіщень</label><label className="keep-awake-row">Рівень важливості <select aria-label="Рівень важливості сповіщень" value={notifySettings.minLevel} disabled={!notifySettings.enabled} onChange={event=>updateNotifySettings({minLevel:event.target.value as NotificationSettings['minLevel']})}><option value="all">Усі події</option><option value="important">Тільки попередження та помилки</option></select></label><span><button type="button" onClick={()=>playNotificationSound('success')}>Перевірити звук</button><button type="button" onClick={()=>void sendTestNotification()}>Надіслати тестове сповіщення</button></span><small>Однакові події за хвилину не повторюються (anti-spam на сервері): звук не лунатиме серією. Тости зникають самі (звичайні — за 9 с, помилки — за 20 с) або хрестиком.</small>{notifyTestNote&&<small>{notifyTestNote}</small>}</div><div className="data-dir-block"><b>Сповіщення сигналів</b><label className="keep-awake-row"><input type="checkbox" checked={signalSettings?.notifications.enabled??true} onChange={event=>saveSignalNotify({enabled:event.target.checked})}/> Усі сповіщення про сигнали</label><label className="keep-awake-row"><input type="checkbox" checked={signalSettings?.notifications.sound??notifySettings.sound} onChange={event=>saveSignalNotify({sound:event.target.checked})}/> Звук сповіщень про сигнали</label>{(Object.keys(SIGNAL_NOTIFY_LABELS) as SignalNotifyType[]).map(type=>(<label key={type} className="keep-awake-row"><input type="checkbox" checked={signalSettings?.notifications.types[type]??true} disabled={signalSettings?!signalSettings.notifications.enabled:false} onChange={event=>saveSignalNotify({types:{[type]:event.target.checked}})}/> {SIGNAL_NOTIFY_LABELS[type]}</label>))}<small>Вимкнення сповіщень не зупиняє сканування: сигнали далі формуються, оновлюються в реальному часі та зберігаються в історії розділу «Мої сигнали». Майстер-перемикач і звук синхронізуються з тостами угорі.</small></div><div className="data-dir-block"><b>Папка даних програми</b><span>Зараз дані лежать тут: <b>{dataDirInfo?.current??system?.data_dir??'—'}</b>{dataDirInfo?` (${dataDirInfo.source==='pointer'?'папка біля програми':dataDirInfo.source==='env'?'задано змінною середовища':'стандартна папка AppData'})`:''}</span><small>Тут зберігаються історія свічок, Parquet, датасети, журнали прогнозів і гаманець. Можна тримати дані в папці програми (на тому самому диску, що й програма) або обрати іншу папку: програма зупинить сервер, скопіює та перевірить дані й перезапуститься. Стара папка не видаляється — лишається резервною копією.</small><span><button type="button" disabled={dataDirBusy||!dataDirInfo||dataDirInfo.current===dataDirInfo.programDataDir} onClick={()=>void migrateDataDir('program')}>Дані — у папці програми</button><button type="button" disabled={dataDirBusy} onClick={()=>void migrateDataDir('custom')}>Обрати іншу папку…</button>{dataDirInfo?.source==='pointer'&&<button type="button" disabled={dataDirBusy} onClick={()=>void migrateDataDir('default')}>Повернути стандартну папку (AppData)</button>}</span>{dataDirBusy&&<small>Перенесення… програма може ненадовго зависнути — іде копіювання даних.</small>}{dataDirNote&&<small>{dataDirNote}</small>}</div><p className="settings-note">Підготовка даних для аналізу та самоперевірка комп’ютера — на сторінці «Стан системи». Інші налаштування з’являтимуться в наступних етапах разом із можливостями, до яких вони належать.</p></div>
  );
  // 0.2.24: тонка лінія процесу + бейдж процесу, поки йде будь-яка важка/фонова задача; 0.2.28: бейдж перейменовано на «ЗАГРУЗКА» за запитом користувача
  // (скарга користувача: під час завантаження/рахунку «Стан системи» світилося «ГОТОВО»).
  const trainingBusy=baselinesBusy||wfBusy||perBarBusy||perBarAllBusy||liveBusy||backtestBusy||(autoBusy&&!autoLoadingBusy);
  const startupLoading=connection==='loading'||!historyLoaded||!parquetLoaded||!datasetLoaded||!selfcheckLoaded;
  const dataLoadingBusy=startupLoading||historyBusy||parquetBusy||datasetBusy||autoLoadingBusy;
  const anyTaskBusy=dataLoadingBusy||trainingBusy||signalsBusy;
  const systemPanel=(
<div className="panel system-panel"><div className="panel-head compact"><div><h2>Стан системи</h2><p>Ваш комп’ютер і підключення</p></div><span className={`status-check ${system?'':'offline'}`} title={system?'Системні метрики оновлюються':'Не вдалося отримати системні метрики'}>{system?<Check size={13}/>:<AlertCircle size={13}/>}</span></div>{anyTaskBusy&&<div className="system-busy-line" role="progressbar" aria-label="Іде фонова задача" title="Іде фонова задача — зачекайте"><span/></div>}<div className="system-compact-rows"><span>Процесор <b>{system?.cpu_percent!=null?fmt(system.cpu_percent,1)+'%':'—'}</b></span><span>Пам’ять <b>{system?.ram_used_gb!=null&&system?.ram_total_gb?`${fmt(system.ram_used_gb,1)} із ${fmt(system.ram_total_gb,0)} ГБ`:system?.ram_used_gb!=null?fmt(system.ram_used_gb,1)+' ГБ':'—'}</b></span><span>Диск вільно (дані{system?.disk_drive?` ${system.disk_drive}`:''}) <b>{system?.disk_free_gb!=null?fmt(system.disk_free_gb,1)+' ГБ':'—'}</b></span>{system?.program_disk_free_gb!=null&&<span>Диск програми{system.program_disk_drive?` ${system.program_disk_drive}`:''} <b>{fmt(system.program_disk_free_gb,1)} ГБ</b></span>}<span>GPU <b>{system?.gpu||'Не перевірено'}{system?.vram_total_mb!=null?` · VRAM ${system.vram_used_mb!=null?`${system.vram_used_mb.toLocaleString('en-US')} із `:''}${system.vram_total_mb.toLocaleString('en-US')} МБ`:''}</b></span><span>Binance API <b>{statusLabel}</b></span>{fetchTimings&&(fetchTimings.ticker||fetchTimings.klines)&&<span title="Локальні виміри тривалості НАШИХ запитів до Binance (мережа + TLS + час сервера + обробка відповіді). Це НЕ RTT і не затримка вашої мережі окремо.">Запити Binance (локально, не RTT) <b>{fetchTimings.ticker?`котирування ~${Math.round(fetchTimings.ticker.avg_ms)} мс`:''}{fetchTimings.ticker&&fetchTimings.klines?' · ':''}{fetchTimings.klines?`свічки ~${Math.round(fetchTimings.klines.avg_ms)} мс`:''}</b></span>}</div><div className="history-block"><span>Ресурсний профіль: <b>{resProfile?`${resProfile.profiles[resProfile.profile]?.label_uk??resProfile.profile} (${resProfile.background_workers} важкі задачі паралельно, резерв памʼяті ${fmt(resProfile.ram_reserve_gb,1)} ГБ${resProfile.profile_source==='auto'?' · авто за залізом':''})`:'—'}</b></span><span>{Object.entries(resProfile?.profiles??{}).map(([name,info])=>(<button key={name} type="button" className="data-guide-btn" aria-pressed={resProfile?.profile===name} title={info.description_uk} onClick={()=>void chooseResourceProfile(name)}>{resProfile?.profile===name?'✓ ':''}{info.label_uk}</button>))}</span><small>Важкі задачі ({resProfile?resProfile.background_tasks.join(', '):'експорт, датасет, моделі, бектести'}) мають нижчий пріоритет: ціни, гаманець і продажі ніколи не чекають за ними в черзі. Якщо вільної памʼяті менше за резерв профілю, важка задача зупиниться з підказкою [RESOURCE_GUARD]. {resProfile?.gpu_note??''}</small>{resProfile?.ram_guard_blocked&&<small className="history-error">Зараз RAM-guard зупинить важкі задачі: вільно менше резерву профілю.</small>}{resNote&&<small>{resNote}</small>}</div><div className="history-block"><span>Реєстр інструментів: <b>{instStatus?(instStatus.records?`відомо символів ${instStatus.symbols_known} · снапшотів ${instStatus.snapshots} · останній запис ${instStatus.last_recorded_at_ms?new Date(instStatus.last_recorded_at_ms).toLocaleString('uk-UA'):''}`:'ще немає синхронізацій'):'—'}</b></span><button type="button" className="data-guide-btn" disabled={instBusy} onClick={()=>void syncInstruments()}>{instBusy?'Синхронізуємо…':'Синхронізувати реєстр інструментів'}</button><span><input type="text" value={instSymbol} onChange={event=>setInstSymbol(event.target.value)} placeholder="Монета, напр. BTCUSDT" aria-label="Монета для пошуку в реєстрі інструментів" /> <button type="button" className="data-guide-btn" onClick={()=>void lookupInstrument()}>Показати в реєстрі</button></span><small>Реєстр фіксує статуси й торгові фільтри Binance (tick/step/мінімуми) лише в моменти синхронізацій: лістинги, зупинки та зміни фільтрів видно як різницю між снапшотами. Дата першого лістингу, якої Binance публічно не дає, не вигадується.</small>{instInfo&&<small>{`${instInfo.symbol}: вперше побачено ${new Date(instInfo.first_seen.recorded_at_ms).toLocaleString('uk-UA')}; останній запис: статус ${instInfo.latest.status??'—'}, tick ${instInfo.latest.tick_size??'—'}, step ${instInfo.latest.step_size??'—'}, мін. кількість ${instInfo.latest.min_qty??'—'}, мін. нотишнл ${instInfo.latest.min_notional??'—'} (записів: ${instInfo.history.length}).`}</small>}{instResult&&<small>{instResult}</small>}</div><div className="history-block"><span>Історія свічок {historyInterval}: <b>{history?`${history.entries.filter(entry=>entry.interval===historyInterval).reduce((sum,entry)=>sum+entry.candles,0).toLocaleString('en-US')} свічок · ${(history.total_bytes/1024/1024).toFixed(1)} МБ усього`:'—'}</b></span><div className="data-guide" role="note" aria-label="Підготовка даних: порядок кнопок"><b>Як зібрати дані для аналізу — натисніть кнопку автоматики: вона зробить усе по черзі для ВСІХ інтервалів (1m, 3m, 5m, 15m, 1h), щоб перемикання графіка не світилося жовтим «не готово», а наприкінці сама натренує прогнози по всіх монетах на обраному інтервалі графіка:</b><button type="button" className={`data-guide-auto${guideDatasetComplete?'':' pulse-attention'}`} disabled={autoBusy||historyBusy||parquetBusy||datasetBusy||baselinesBusy||wfBusy||perBarBusy||liveBusy} onClick={()=>void runAutoPipeline()}>{autoBusy?'Автоматика працює…':'Зробити все автоматично (усі інтервали): історія → Parquet → датасет → бейзлайн → тренування'}</button>{historyProgress&&(<span className="auto-progress"><span className="auto-progress-label">Іде прогін, зачекайте: інтервал {historyProgress.interval} — завантажено {historyProgress.done} з {historyProgress.total} пар…</span><span className="auto-progress-track"><span className="auto-progress-fill" style={{width:`${historyProgress.total?Math.round(historyProgress.done/historyProgress.total*100):0}%`}}/></span></span>)}<span>{guideCandles?'✓':'○'} 1 · Історія свічок з Binance{guideCandles?` (${guideCandles.toLocaleString('en-US')} свічок для ${historyInterval})`:''} <button type="button" className="data-guide-btn" disabled={historyBusy} onClick={()=>void collectHistory('FEATURED')}>{guideCandles?'Оновити історію':'Зібрати історію'}</button></span><span>{guideParquetEntries.length&&!guideParquetStale?'✓':guideParquetStale?'!':'○'} 2 · Експорт у Parquet{guideParquetEntries.length?` (${guideParquetEntries.length} файлів${guideParquetStale?', є застарілі — бажано оновити':''})`:''} <button type="button" className="data-guide-btn" disabled={parquetBusy||!guideCandles} onClick={()=>void collectParquet()}>Експортувати</button></span><span>{guideDatasetComplete?'✓':guideDatasetEntry?'!':'○'} 3 · Датасет{guideDatasetEntry?` (${guideDatasetEntry.status}, помилок серій: ${guideDatasetEntry.error_count})`:''} <button type="button" className="data-guide-btn" disabled={datasetBusy||guideParquetEntries.length===0} onClick={()=>void collectDataset()}>Зібрати датасет</button></span><span>○ 4 · Бейзлайн, Walk-forward, горизонти, мітки, прогнози, live і бектест (після датасету) <button type="button" className="data-guide-btn" disabled={!guideDatasetReady||baselinesBusy} title={!guideDatasetReady?'Спочатку зберіть датасет (крок 3)':''} onClick={()=>void collectBaselines()}>Бейзлайн {activeSymbol}</button> <button type="button" className="data-guide-btn" disabled={!guideDatasetReady||wfBusy} title={!guideDatasetReady?'Спочатку зберіть датасет (крок 3)':''} onClick={()=>void collectWalkForward()}>Walk-forward</button> <button type="button" className="data-guide-btn" disabled={!guideDatasetReady||wfBusy} title={!guideDatasetReady?'Спочатку зберіть датасет (крок 3)':''} onClick={()=>void collectHorizonComparison()}>Горизонти</button> <button type="button" className="data-guide-btn" disabled={!guideDatasetReady||wfBusy} title={!guideDatasetReady?'Спочатку зберіть датасет (крок 3)':''} onClick={()=>void collectTripleBarrier()}>Мітки</button> <button type="button" className="data-guide-btn" disabled={!guideDatasetReady||perBarBusy} title={!guideDatasetReady?'Спочатку зберіть датасет (крок 3)':''} onClick={()=>void collectPerBarPredictions()}>Прогнози</button> <button type="button" className="data-guide-btn" disabled={!guideDatasetReady||liveBusy} title={!guideDatasetReady?'Спочатку зберіть датасет (крок 3)':''} onClick={()=>void collectLivePredictions()}>Live</button> <button type="button" className="data-guide-btn" disabled={!guideDatasetReady||liveBusy} title={!guideDatasetReady?'Спочатку зберіть датасет (крок 3)':''} onClick={()=>void collectLivePredictions(true)}>Live-історія</button> <button type="button" className="data-guide-btn" disabled={!guideDatasetReady||wfBusy} title={!guideDatasetReady?'Спочатку зберіть датасет (крок 3)':''} onClick={()=>void collectTripleBarrierModel()}>Модель</button> <button type="button" className="data-guide-btn" disabled={!guideDatasetReady||backtestBusy} title={!guideDatasetReady?'Спочатку зберіть датасет (крок 3)':''} onClick={()=>void collectBacktest()}>Бектест</button> <button type="button" className="data-guide-btn" disabled={!guideDatasetReady||backtestBusy} title={!guideDatasetReady?'Спочатку зберіть датасет (крок 3)':''} onClick={()=>void collectBacktestModel()}>Бектест-модель</button></span><small>Що робити кнопками кроку 4: Бейзлайн і Walk-forward — перевіряють моделі руху ціни; Горизонти — ті самі на 1/5/15/30 свічок уперед; Мітки — показують, що було далі після кожної свічки; Прогнози — прогноз по кожній тестовій свічці з її результатом; Live — прогноз для найновіших свічок, чий результат ще не настав (Live-історія бере свічки напряму з історії, без експорту в Parquet); Модель — вчиться вгадувати самі мітки (спочатку тейк чи стоп). Бектест — торгує правилом на минулих свічках із комісією й порівнює з buy&hold; Бектест-модель — те саме, але угодами керує навчена logistic-модель. Усі кнопки кроку 4 — лише перевірки на даних, не торгові сигнали.</small></div><button type="button" onClick={()=>void collectHistory('FEATURED')} disabled={historyBusy}>{historyBusy?'Завантажуємо…':'Історія основних 5 монет'}</button><button type="button" onClick={()=>void collectHistory('ALL')} disabled={historyBusy} title="Усі USDT-пари універсу Binance (300+ монет, включно зі щойно випущеними): може тривати кілька хвилин, частину пар може відхилити ліміт Binance — буде показано чесно">{historyBusy?'Завантажуємо…':`Історія всього універсу${universe?` (${universe.count})`:''}`}</button><button type="button" onClick={()=>void collectParquet()} disabled={parquetBusy} title="Створює колонкові Parquet-файли з уже збереженої історії — для майбутніх етапів аналізу. Вихідна історія (JSONL) не змінюється">{parquetBusy?'Експортуємо…':`Експорт у Parquet (${historyInterval})`}</button><button type="button" onClick={()=>void collectDataset()} disabled={datasetBusy} title="DATA-003: перевіряє Parquet-копію (ціни, прогалини, дисципліну received_at) і записує версійний маніфест датасету для майбутніх етапів. Вихідні дані не змінюються">{datasetBusy?'Перевіряємо…':`Зібрати датасет (${historyInterval})`}</button><button type="button" onClick={()=>void collectBaselines()} disabled={baselinesBusy} title="ML-003: міряє найпростіші правила прогнозу руху (momentum тощо) на тестових даних із чесним часовим розділенням. Це точка відліку для майбутніх моделей, не торговий сигнал">{baselinesBusy?'Міряємо…':`Бейзлайн ${activeSymbol}`}</button><button type="button" onClick={()=>void collectWalkForward()} disabled={wfBusy} title="ML-002: та сама оцінка, але кількома часовими вікнами поспіль (walk-forward із захисним проміжком): тренування росте, кожен тестовий блок бачиться вперше. Включно з логістичною регресією (ML-001 старт). Надійніше за один спліт, але це все ще не торговий сигнал">{wfBusy?'Міряємо…':`Walk-forward ${activeSymbol}`}</button><button type="button" onClick={()=>void collectHorizonComparison()} disabled={wfBusy} title="Stage 08: ті самі моделі на горизонтах прогнозу 1, 5, 15 і 30 свічок уперед (walk-forward). Показує, на якій дистанції моделі тримаються краще за наївне правило. Це порівняння, не торговий сигнал">{wfBusy?'Порівнюємо…':`Порівняти горизонти ${activeSymbol}`}</button><button type="button" onClick={()=>void collectTripleBarrier()} disabled={wfBusy} title="LABEL-001: кожну свічку розмальовано за тим, що було далі — спочатку тейк, спочатку стоп, час вийшов або обидві межі в одній свічці (бар'єри в ATR). Це розмітка для майбутніх моделей, не торговий сигнал">{wfBusy?'Міряємо…':`Мітки triple-barrier ${activeSymbol}`}</button><button type="button" onClick={()=>void collectPerBarPredictions()} disabled={perBarBusy} title="PRED-002: логістична модель прогнозує кожну тестову свічку (імовірність зростання на горизонті 5 барів), і кожен прогноз із фактичним результатом пишеться в append-only журнал по свічках. Це історична перевірка, не торговий сигнал">{perBarBusy?'Пишемо прогнози…':`Прогнози по свічках ${activeSymbol}`}</button><button type="button" onClick={()=>void collectLivePredictions()} disabled={liveBusy} title="PRED-002 live: модель прогнозує найновіші закриті свічки, результат яких ще не настав. Прогноз пишеться в журнал очікуваним (pending), а пізніше — коли дані доростуть — закривається фактичним результатом окремим resolution-записом. Це оцінка моделі, не торговий сигнал">{liveBusy?'Пишемо прогнози…':`Live-прогнози ${activeSymbol}`}</button><button type="button" onClick={()=>void collectLivePredictions(true)} disabled={liveBusy} title="PRED-002 live з історії: ті самі прогнози для найновіших закритих свічок, але дані беруться напряму з JSONL-історії (графік її постійно дописує) — експорт у Parquet не потрібен. Старі pending закриваються фактичними результатами. Це оцінка моделі, не торговий сигнал">{liveBusy?'Пишемо прогнози…':`Live з історії ${activeSymbol}`}</button><button type="button" onClick={()=>void collectTripleBarrierModel()} disabled={wfBusy} title="LABEL-001 модель: логістична модель на причинних ознаках вчиться передбачати самі triple-barrier мітки — що швидше настане після свічки, тейк (2×ATR) чи стоп (1×ATR). Таймаут і неоднозначні свічки в навчання не входять. Це оцінка розмітки, не торговий сигнал">{wfBusy?'Міряємо…':`Модель міток ${activeSymbol}`}</button><button type="button" onClick={()=>void collectBacktest()} disabled={backtestBusy} title="BACKTEST-001: симуляція правила momentum (довга позиція, поки рух за 5 свічок угору) на всій історії монети — сигнал на закритті, угода за відкриттям наступної свічки, комісія 0.1% за бік. Порівняння з buy&hold на тому самому періоді. Це вимірювання на минулому, не торговий сигнал">{backtestBusy?'Рахуємо…':`Бектест ${activeSymbol}`}</button><button type="button" onClick={()=>void collectBacktestModel()} disabled={backtestBusy} title="BACKTEST-001 модель: логістична модель із перетренуванням на зростаючому вікні (кожні 100 розмічених свічок, ембарго = горизонт) торгує на невидимих їй свічках із комісією 0.1% за бік; порівняння з buy&hold на тому самому тестовому періоді. Це вимірювання на минулому, не торговий сигнал">{backtestBusy?'Рахуємо…':`Бектест моделі ${activeSymbol}`}</button><span>Parquet: <b>{parquet?`${parquet.files} файлів · ${parquet.total_rows.toLocaleString('en-US')} рядків · ${(parquet.total_bytes/1024/1024).toFixed(1)} МБ`:'—'}</b>{parquet&&(parquet.stale_rows_behind??0)>=1000&&<span className="history-error">{` · застарілих файлів: ${parquet.stale_files} (відставання ~${parquet.stale_rows_behind?.toLocaleString('en-US')} рядків; оновиться автоматично у фоні)`}</span>}</span><span title={dataset?.datasets?.[0]?.degraded_series?.length?`Серії з прогалинами: ${dataset?.datasets?.[0]?.degraded_series?.map(s=>`${s.symbol} (${s.interval})`).join(', ')}`:undefined}>Датасет: <b>{dataset?.count?`${dataset.datasets[0]?.status??'—'} · ${dataset.datasets[0]?.total_rows?.toLocaleString('en-US')??0} рядків${dataset.datasets[0]?.total_labeled_rows!=null?` · міток: ${dataset.datasets[0]?.total_labeled_rows?.toLocaleString('en-US')}`:''}`:'ще не зібрано'}</b></span><span>Журнал прогнозів: <b>{predictionJournal?`${predictionJournal.count} записів`:'—'}</b>{predictionJournal&&predictionJournal.invalid_lines>0&&<span className="history-error">{` · пошкоджених рядків: ${predictionJournal.invalid_lines}`}</span>}</span><span>Прогнозів по свічках: <b>{predictionJournal?.prediction_log?`${predictionJournal.prediction_log.count}`:'—'}</b>{predictionJournal?.prediction_log&&predictionJournal.prediction_log.pending>0&&<span>{` · очікує результат: ${predictionJournal.prediction_log.pending}`}</span>}{predictionJournal?.prediction_log&&predictionJournal.prediction_log.invalid_lines>0&&<span className="history-error">{` · пошкоджених рядків: ${predictionJournal.prediction_log.invalid_lines}`}</span>}</span>{historyNote&&<small>{historyNote}</small>}{history?.last_error&&<small className="history-error">{history.last_error}</small>}{universe?.error&&<small className="history-error">{universe.source==='FALLBACK_FEATURED_5'?'Універс Binance недоступний: ':'Список монет застарів (показано кеш): '}{universe.error}</small>}<button type="button" onClick={()=>{const next=!historyDetailsOpen;setHistoryDetailsOpen(next);if(next)void loadHistory()}} aria-expanded={historyDetailsOpen}>{historyDetailsOpen?'Сховати деталі':'Деталі історії'}</button>{historyDetailsOpen&&(<div className="history-details">{!history||history.entries.every(entry=>entry.candles===0)?<small>Історія ще порожня — натисніть «Історія основних 5 монет».</small>:(<div className="table-wrap"><table><thead><tr><th>МОНЕТА</th><th>ІНТЕРВАЛ</th><th>СВІЧОК</th><th>ОСТАННЯ СВІЧКА</th><th>ПРОГАЛИНИ</th></tr></thead><tbody>{[...history.entries].filter(entry=>entry.candles>0).sort((a,b)=>a.symbol.localeCompare(b.symbol)||a.interval.localeCompare(b.interval)).map(entry=>(<tr key={`${entry.symbol}_${entry.interval}`}><td><b>{entry.symbol}</b></td><td>{entry.interval}</td><td>{entry.candles.toLocaleString('en-US')}</td><td>{entry.last_open_time_ms?new Intl.DateTimeFormat('uk-UA',{timeZone:'Europe/Kyiv',day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit'}).format(new Date(entry.last_open_time_ms)):'—'}</td><td className={entry.gaps_total?'down':''}>{entry.gaps_total||'—'}</td></tr>))}</tbody></table></div>)}</div>)}</div><div className="history-block"><span>Лабораторія режимів (LAB-001): <b>COMBO, Genri, Orest, Hrom, Knyha і книжкові правила змагаються на однаковому віртуальному бюджеті</b> — рівні підтримки/опору, свічкові патерни, пробій на обсязі та потік великих гравців (обсяг свічок). Справжній гаманець лабораторія не чіпає: лише віртуальні гроші, комісія паперового гаманця і чесні метрики (результат після комісії, виграші/програші, просадка, найкращі день/тиждень/місяць).</span><span><label>Бюджет, USDT <input type="text" inputMode="decimal" value={labBudget} onChange={event=>setLabBudget(event.target.value)} aria-label="Бюджет лабораторії, USDT" placeholder="10000" /></label> <label>Горизонт, свічок <input type="text" inputMode="numeric" value={labHorizon} onChange={event=>setLabHorizon(event.target.value)} aria-label="Горизонт лабораторії, свічок" placeholder="5" /></label> <button type="button" className="data-guide-btn" disabled={labBusy} onClick={()=>void collectLabRace()} title="LAB-001: усі режими торгують на тій самій історії Parquet із однаковим віртуальним бюджетом; ML-режими перетреновуються на зростаючому вікні з ембарго = горизонт. Гаманець не задіяно.">{labBusy?'Лабораторія працює…':`Запустити лабораторію ${activeSymbol}`}</button></span>{labReport&&(<><div className="table-wrap lab-wrap"><table className="lab-table"><thead><tr><th>РЕЖИМ</th><th>ФІНАЛ, USDT</th><th>ЧИСТИЙ РЕЗУЛЬТАТ, %</th><th>УГОД (ВИГР./ПРОГР.)</th><th>ВИГРАШНИХ, %</th><th>КОМІСІЇ, USDT</th><th>МАКС. ПРОСАДКА, %</th><th>У РИНКУ, %</th><th>НАЙКРАЩИЙ ДЕНЬ, USDT</th><th>НАЙКРАЩИЙ ТИЖДЕНЬ, USDT</th><th>НАЙКРАЩИЙ МІСЯЦЬ, USDT</th></tr></thead><tbody>{labReport.modes.map(mode=>{const badges=[labReport.leaders.total===mode.name?'лідер загалом':null,labReport.leaders.day===mode.name?'найкращий день':null,labReport.leaders.week===mode.name?'найкращий тиждень':null,labReport.leaders.month===mode.name?'найкращий місяць':null].filter(Boolean);return (<tr key={mode.name} className={badges.length?'lab-leader':''}><td><b>{labModeLabel(mode.name)}</b>{badges.map(badge=><span key={badge} className="lab-badge">{badge}</span>)}</td><td>{fmt(mode.final_equity)}</td><td className={mode.net_pct>=0?'up':'down'}>{mode.net_pct>=0?'+':''}{fmt(mode.net_pct)}%</td><td>{mode.trades} ({mode.wins}/{mode.losses})</td><td>{mode.win_rate_pct!=null?fmt(mode.win_rate_pct,1)+'%':'—'}</td><td>{fmt(mode.fees_paid)}</td><td>{fmt(mode.max_drawdown_pct)}%</td><td>{fmt(mode.exposure_pct,1)}%</td><td className={mode.best_day_usdt>=0?'up':'down'}>{mode.best_day_usdt>=0?'+':''}{fmt(mode.best_day_usdt)}</td><td className={mode.best_week_usdt>=0?'up':'down'}>{mode.best_week_usdt>=0?'+':''}{fmt(mode.best_week_usdt)}</td><td className={mode.best_month_usdt>=0?'up':'down'}>{mode.best_month_usdt>=0?'+':''}{fmt(mode.best_month_usdt)}</td></tr>)})}</tbody></table></div><small>Лідери: загалом — {labModeLabel(labReport.leaders.total)} · найкращий день — {labModeLabel(labReport.leaders.day)} · тиждень — {labModeLabel(labReport.leaders.week)} · місяць — {labModeLabel(labReport.leaders.month)}. Торги стартують із бару {labReport.start_bar} (з {labReport.bars} свічок, розмічено {labReport.labeled_rows}); ML-режими навчаються лише на минулому з ембарго = горизонт, книжкові правила причинні (без погляду в майбутнє).</small>{labReport.combo_votes&&<small>Останні голоси COMBO (бар {labReport.combo_votes.bar_index}): підсумок — {labVoteWord(labReport.combo_votes.combo)}; тренд {labVoteWord(labReport.combo_votes.trend)}, імпульс {labVoteWord(labReport.combo_votes.momentum)}, RSI {labVoteWord(labReport.combo_votes.rsi_rule)}, рівні S/R {labVoteWord(labReport.combo_votes.sr_bounce)}, свічки {labVoteWord(labReport.combo_votes.candle_pattern)}, пробій на обсязі {labVoteWord(labReport.combo_votes.volume_breakout)}, великі гравці {labVoteWord(labReport.combo_votes.whale_flow)}, Genri {labVoteWord(labReport.combo_votes.logistic)}, Orest {labVoteWord(labReport.combo_votes.forest)}, Hrom {labVoteWord(labReport.combo_votes.boosting)}, Knyha (довідково, у COMBO не голосує) {labVoteWord(labReport.combo_votes.book_agent)}.</small>}</>)}</div><div className="history-block"><span>Контроль диска (STOR-001): <b>{storageReport?`бюджет історії+Parquet ${fmtBytes(storageReport.used_bytes)} із ${fmtBytes(storageReport.budget_bytes)} (${storageReport.budget_used_pct??'—'}%) · вільно ${fmtBytes(storageReport.free_bytes)} · резерв ${storageReport.reserve_ok===false?'МЕНШЕ РЕЗЕРВУ':storageReport.reserve_ok?'у нормі':'невідомо'}`:'—'}</b></span>{storageReport&&storageReport.cleanup.categories.filter(category=>category.files.length>0).map(category=>(<span key={category.id}>{category.label}: <b>{category.files.length} файл(и) · {fmtBytes(category.total_bytes)}</b></span>))}{storageReport&&storageReport.cleanup.total_reclaimable_bytes===0&&<span>Прибирати нічого: тимчасових і осиротілих файлів немає.</span>}<small>{storageReport?.protected_note??'Гаманець, журнали прогнозів, стан циклу, реєстр ордерів і JSONL-історія очисткою не видаляються ніколи — видаляються лише похідні дані.'}</small><span><button type="button" className="data-guide-btn" disabled={storageBusy} onClick={()=>void loadStorage(true)} title="Сухий звіт: тимчасові файли, осиротілі та незакріплені Parquet. Нічого не видаляє.">Що можна прибрати?</button><button type="button" className="data-guide-btn" disabled={storageBusy||!storageReport||storageReport.cleanup.categories.filter(category=>category.id!=='unpinned_parquet').every(category=>category.files.length===0)} onClick={()=>void runStorageCleanup(false)} title="Видаляє лише старі тимчасові файли записів та Parquet без JSONL-джерела. Історія, гаманець і журнали не чіпаються.">Прибрати тимчасові й осиротілі</button><button type="button" className="data-guide-btn" disabled={storageBusy||!storageReport||!storageReport.cleanup.categories.some(category=>category.id==='unpinned_parquet'&&category.files.length>0)} onClick={()=>void runStorageCleanup(true)} title="Додатково видаляє Parquet, не закріплені жодним датасетом; їх перебудує кнопка «Експорт у Parquet».">Також незакріплені Parquet</button><button type="button" className="data-guide-btn" disabled={storageBusy} onClick={()=>void loadStorage()}>Оновити звіт</button></span>{storageBusy&&<small>Очищаємо похідні дані…</small>}{storageNote&&<small>{storageNote}</small>}</div><div className="selfcheck-block"><div className="selfcheck-head"><span>Самоперевірка: <b className={`selfcheck-overall ${selfcheck?selfcheckOverall:'pending'}`}>{!selfcheck?'перевіряємо…':selfcheckOverall==='ok'?'все працює':selfcheckOverall==='warn'?'є зауваження':'є проблеми'}</b></span><button type="button" onClick={()=>void loadSelfcheck(true)} disabled={selfcheckBusy}>{selfcheckBusy?'Перевіряємо…':'Перевірити ще раз'}</button>{selfcheckNeedsRecheck&&<small className="selfcheck-auto-note">сама повториться через {selfcheckCountdown} с</small>}</div>{selfcheck?[...selfcheck.checks,...localChecks].map(item=>(<div key={item.id} className="selfcheck-row"><span className={`selfcheck-dot ${item.status}`}/><div><b>{item.title}</b><small>{item.detail}</small>{item.advice&&item.status!=='ok'&&<small className="selfcheck-advice">Що робити: {item.advice}</small>}</div></div>)):<small className="selfcheck-pending">Завантажуємо результати самоперевірки…</small>}</div></div>
  );
  // «Готово» = дані зібрано й немає критичних помилок; warn-дрібниці (1 застарілий файл) статус не тримають (0.1.72).
  const dataReady=guideDatasetReady&&connection==='connected'&&!history?.last_error&&!parquet?.last_error&&!universe?.error&&!(selfcheck?.checks.some(item=>item.status==='error'));
  return <div className="app-shell"><div className="notify-stack" aria-live="polite">{toasts.map(item=><NotifyToast key={item.id} item={item} onClose={closeToast}/>)}</div>
    <aside className={`sidebar ${sidebarOpen?'':'collapsed'}`}>
      <div className="brand"><div className="brand-mark"><Activity size={19}/></div>{sidebarOpen&&<div className="brand-copy"><b>CRYPTO<span>AI</span></b><small>SCALPER PRO 2 Z</small><span className="brand-clock" title="Поточний час (Київ)"><KyivClock/></span></div>}<button className="sidebar-toggle has-tooltip" data-tooltip={sidebarOpen?'Згорнути меню: лишити тільки значки.':'Розгорнути меню з назвами розділів.'} onClick={()=>setSidebarOpen(!sidebarOpen)} aria-label={sidebarOpen?'Згорнути меню':'Розгорнути меню'}><Menu size={17}/></button></div>
      <div className="demo-indicator"><span className="pulse-dot"/>{sidebarOpen&&<><span>РЕЖИМ СПОСТЕРЕЖЕННЯ</span><CircleHelp size={14} onClick={()=>setHelp(true)}/></>}</div>
      <nav>{menuItems.map(section=><div className="nav-section" key={section.label}>{sidebarOpen&&<div className="nav-label">{section.label}</div>}{section.items.map(([label,Icon,description])=><button key={label} className={`nav-item has-tooltip ${activePage===label?'selected':''}${label==='Стан системи'&&!dataReady?' needs-attention':''}`} data-tooltip={description} onClick={()=>setActivePage(label)}><Icon size={17}/>{sidebarOpen&&<span>{label}</span>}{label==='Стан системи'&&sidebarOpen&&<span className={`nav-status-chip ${dataLoadingBusy?'busy':dataReady?'ok':'warn'}`} title={dataLoadingBusy?'Програма ще завантажує дані — зачекайте':dataReady?'Дані готові, зауважень немає':'Дані ще не готові або є зауваження — відкрийте розділ «Стан системи»'}>{dataLoadingBusy?'ЗАГРУЗКА':dataReady?'ГОТОВО':'НЕ ГОТОВО'}</span>}{label==='Навчання ШІ'&&trainingError&&<span className="training-dot error" role="img" aria-label={`Помилка тренування: ${trainingError}`} title={`Помилка тренування: ${trainingError}`}/>}{label==='Навчання ШІ'&&!trainingError&&trainingBusy&&<span className="training-dot running" role="img" aria-label="Триває тренування ШІ" title="Триває тренування ШІ"/>}{activePage===label&&sidebarOpen&&<i/>}</button>)}</div>)}</nav>
      <div className="sidebar-bottom"><div className="safety-card"><ShieldCheck size={17}/>{sidebarOpen&&<div><b>Віртуальні угоди</b><small>Реальні кошти не використовуються</small></div>}</div><button type="button" className={`nav-item side-action${activePage==='Налаштування'?' selected':''}`} onClick={()=>setActivePage('Налаштування')} title="Налаштування програми"><Settings size={17}/>{sidebarOpen&&<span>Налаштування</span>}</button><button type="button" className="nav-item side-action" onClick={openLogs} title="Діагностика та логи: скопіювати текст і надіслати розробнику"><ScrollText size={17}/>{sidebarOpen&&<span>Логи</span>}{problemLines.length>0&&<span className="side-alert-dot"/>}</button><button className="nav-item help-link has-tooltip" data-tooltip="Проста інструкція: що вміє програма і як нею користуватись." onClick={()=>setHelp(true)}><BookOpen size={17}/>{sidebarOpen&&<span>Проста інструкція</span>}</button><div className="version">{sidebarOpen?`Версія ${APP_VERSION} · ранній доступ`:APP_VERSION}</div></div>
    </aside>

    <main className="main-area">
      <header className="topbar"><div className="top-left"><div className="crumb"><span>ПАНЕЛЬ</span><b>/</b>{activePage.toUpperCase()}</div><div className="system-widget" title="Система: процесор, пам’ять, відеокарта, диск і підключення Binance">
<SysBar label="CPU" percent={system?.cpu_percent??null} color="#2ee06f"/>
<SysBar label="RAM" percent={system?.ram_used_gb!=null&&system?.ram_total_gb?(system.ram_used_gb/system.ram_total_gb*100):null} color="#1f9d55"/>
<SysBar label="GPU" percent={system?.gpu_percent??null} color="#3b82f6"/>
<SysBar label="VRAM" percent={system?.vram_percent??null} color="#60a5fa"/>
<SysBar label="HDD" percent={system?.disk_free_gb!=null&&system?.disk_total_gb?((system.disk_total_gb-system.disk_free_gb)/system.disk_total_gb*100):null} color="#a855f7"/>
<div className="sys-item"><span className={`glow-dot ${connection}`}/><span className="sys-label">BINANCE API</span></div>
</div></div><div className="top-right"><span className="notify-wrap"><button type="button" className="notify-bell-btn" onClick={()=>void toggleNotifyPanel()} aria-label="Сповіщення" title="Історія сповіщень: нові сигнали, TP/SL і зміни статусів"><Bell size={14}/><span>Сповіщення</span>{notifyUnread>0&&<span className="notify-badge">{notifyUnread>99?'99+':notifyUnread}</span>}</button>{notifyPanelOpen&&(<div className="notify-panel">{notifyHistory.length===0?<p className="wallet-note">Сповіщень поки немає.</p>:[...notifyHistory].reverse().slice(0,50).map(item=>(<button type="button" key={item.id} className="notify-item" onClick={()=>{setNotifyPanelOpen(false); if(item.category==='signal')setActivePage('Мої сигнали');}}><b>{item.title}</b><small>{item.detail}</small><small>{String(item.ts).slice(0,16).replace('T',' ')}</small></button>))}</div>)}</span><button type="button" className={`top-signals-btn${activePage==='Топ сигналів'?' selected':''}`} onClick={()=>setActivePage('Топ сигналів')} aria-label="Топ сигналів" title="Топ сигналів: обʼєднаний шанс угору по топ-монетах на цю хвилину"><Radar size={14}/><span>Топ сигналів</span></button><span className="topbar-safety" title="Віртуальна платформа: реальні кошти не використовуються. Програма читає відкриті ринкові дані та виконує лише віртуальні (paper) угоди у гаманці; реальні біржові ордери вона розміщувати не може."><ShieldCheck size={13}/><span className="topbar-safety-text">БЕЗПЕЧНИЙ РЕЖИМ</span></span><button type="button" className="refresh-circle has-tooltip tooltip-left" data-tooltip={retryAfterSeconds>0?`Binance тимчасово обмежив запити. Зачекайте ще приблизно ${retryAfterSeconds} с.`:'Запитати свіжі ціни п’яти основних монет у Binance зараз.'} onClick={()=>void loadPrices()} disabled={refreshing||retryAfterSeconds>0} aria-label="Оновити дані" title="Оновити дані"><RefreshCw size={15} className={refreshing?'spin':''}/>{(connection==='disconnected'||connection==='degraded'||priceError)&&<span className="refresh-alert" title={priceError?`Не вдалося оновити ціну вибраної монети: ${priceError}`:'Дані цін зараз не оновлюються'}>!</span>}</button></div></header>
      <div className="workspace">
        

        {activePage!=='Віртуальний гаманець'&&walletPositions.length>0&&(
          <section className="positions-bar" aria-label="Відкриті позиції">
            <div className="positions-bar-head"><b>Відкриті позиції</b><span>{walletPositions.length} · натисніть назву монети — відкриється її графік</span></div>
            {walletPositions.map(position=>{
              const currentRaw=prices[position.symbol]?.price??universeTickers?.[position.symbol]?.price;
              const current=Number(currentRaw);const cost=Number(position.cost_usdt);const quantity=Number(position.quantity);
              const pnlUsdt=currentRaw&&Number.isFinite(current)&&Number.isFinite(cost)&&cost>0?quantity*current-cost:null;
              const order=protectiveOrders.find(item=>item.symbol===position.symbol);
              return <div key={position.symbol} className="positions-bar-row">
                <button type="button" className="positions-close-btn" disabled={sellingSymbol===position.symbol} title="Закрити позицію: продати всю кількість за поточним Bid" onClick={()=>void closePosition(position)}>Закрити</button>
                <button type="button" className="coin-link" onClick={()=>openCoin(position.symbol)} title="Відкрити графік монети">{position.symbol}</button>
                <span>{fmt(position.quantity,8)} · середня {position.average_cost_usdt?fmtPrice(position.average_cost_usdt):'—'}</span>
                <span>собівартість ≈ {fmt(position.cost_usdt,2)} USDT</span>
                {currentRaw?<span>зараз ≈ <span className="position-current-price">{fmtPrice(currentRaw)}</span></span>:<span>зараз: немає даних</span>}
                {pnlUsdt!=null&&<span className={pnlUsdt>0?'up':pnlUsdt<0?'down':''}>{pnlUsdt>0?'+':pnlUsdt<0?'-':''}{fmt(Math.abs(pnlUsdt),2)} USDT ({pnlUsdt>0?'+':pnlUsdt<0?'-':''}{fmt(Math.abs(pnlUsdt/cost*100),2)}%)</span>}
                <span>{order?`стоп ${fmtPrice(order.stop_loss_price)} · тейк ${fmtPrice(order.take_profit_price)}`:'без захисного ордера'}</span>
              </div>;
            })}
            {positionsNote&&<div className="positions-note">{positionsNote}</div>}
          </section>
        )}

        {activePage==='Віртуальний гаманець'
          ? <WalletPanel symbols={allSymbols} activeSymbol={activeSymbol} onTradeSymbolChange={setActiveSymbol} onOpenCoin={openCoin}/>
          : activePage==='Історія операцій'
            ? <TradeHistoryPanel onOpenCoin={openCoin}/>
            : activePage==='Топ сигналів'?signalsPanel:activePage==='Мої сигнали'?mySignalsPanel:activePage==='Стан системи'?systemPanel:activePage==='Налаштування'?settingsPanel:activePage==='Статистика монет'?statsPanel:activePage==='Сканер монет'?scannerPanel:activePage==='Навчання ШІ'?trainingPanel:activePage==='Битва AI'?predictionsPanel:activePage!=='Панель керування'&&<div className="coming-notice"><div className="notice-icon"><Sparkles size={18}/></div><div><b>Цей розділ ще готується</b><p>Поки доступні огляд ринку, графік і віртуальний гаманець. Інші інструменти з'являтимуться після перевірки безпеки та точності.</p></div><button onClick={()=>setActivePage('Панель керування')}>Повернутися до огляду</button></div>}

        {activePage==='Панель керування'&&(<>
        <section className="market-overview"><div className="section-head"><div><h2>Ринок зараз</h2><p>П’ять основних монет · запит приблизно кожні 5 секунд</p></div><div className={`live-label ${connection}`}><span className="pulse-dot"/>{statusSummary}</div></div>
          {connection!=='connected'&&error&&<div className="error-note"><AlertCircle size={17}/><div><b>{connection==='degraded'?'Частина даних неповна':'Дані наразі не підтверджені'}</b><span>{error}</span></div><button onClick={()=>void loadPrices()}>Спробувати знову</button></div>}
          <div className="coin-grid">{sortedCoins.map(c=>{const p=prices[c.symbol];const active=c.symbol===activeSymbol;return <button key={c.symbol} onClick={()=>openCoin(c.symbol)} className={`coin-card ${active?'active':''}`} style={{'--coin-color':c.color} as CSSProperties}><div className="coin-top"><div className="coin-identity"><span className="coin-icon">{c.icon}</span><div><b>{c.ticker}<i>/USDT</i></b><small>{c.name}</small></div></div><span className={`change ${changeClass(p?.change_24h_pct)}`}>{formatChange(p?.change_24h_pct)}</span></div><div className="coin-price">{fmtPrice(p?.price)}</div><div className="coin-footer"><span>Обсяг 24г <b>{p?.quote_volume_24h?fmt(p.quote_volume_24h,0)+' USDT':'—'}</b></span><span title={freshnessTitle(p)} className={`data-status ${p?.status==='TIME_UNVERIFIED'?'unknown':p?.status==='CACHED'||p?.status==='STALE'?'stale':'off'}`}><i/>{freshnessLabel(p)}</span></div></button>})}</div>
        </section>

        <section className="content-grid"><div className="panel chart-panel" id="coin-chart"><div className="panel-head"><div className="asset-title"><span className="chart-coin" style={{background:coin.color}}>{coin.icon}</span><div><h2>{coin.name} <small>{coin.ticker}/USDT</small></h2><div className="chart-current">{selected?.price?fmtPrice(selected.price):'—'} {selected?.change_24h_pct&&<span className={changeClass(selected.change_24h_pct)}>{formatChange(selected.change_24h_pct)}</span>}</div></div></div><div className="chart-actions">{intervals.map(i=><button key={i} className={interval===i?'active':''} onClick={()=>setIntervalValue(i)}>{intervalLabels[i]}</button>)}</div></div>
            {isStale&&<div className="stale-note"><AlertCircle size={14}/>{cacheWarning}</div>}
            {candleErrorForSelection&&<div className="stale-note"><AlertCircle size={14}/>{visibleCandles.length?'Не вдалося оновити свічки. Показано останні отримані дані. ':'Не вдалося завантажити свічки. '}{candleErrorForSelection}</div>}
            {!selected&&!featuredSymbols.includes(activeSymbol)&&<div className="stale-note"><AlertCircle size={14}/>{priceError?`Не вдалося отримати свіжу ціну ${activeSymbol}: ${priceError} Повторні спроби — кожні 5 секунд.`:`Завантажуємо ціну ${activeSymbol}…`}</div>}
            {visibleCandles.length===0&&!candleErrorForSelection&&<div className="stale-note"><AlertCircle size={14}/>{`Завантажуємо свічки ${activeSymbol} (${interval}) з Binance…`}</div>}
            <MarketChart candles={visibleCandles} interval={interval}/>
            <div className="chart-legend"><span><i className="legend-blue"/>Свічки з відповіді Binance</span><span>Час події свічки — час відкриття</span>{candleSnapshot&&<span>{`Кількість ${candleSnapshot.received_count}/${candleSnapshot.expected_count} · вік останньої ${fmt(candleSnapshot.latest_age_seconds,1)} с`}</span>}{candlesReceivedAt&&<span>{formatReceivedTime(candlesReceivedAt)}</span>}</div>
          </div>
          <div className="panel quote-panel"><div className="panel-head compact"><div><h2>Коротко про ціну</h2><p>Bid та Ask із публічної відповіді Binance</p></div><span className="info-pill"><Wifi size={13}/> SPOT</span></div>
            {isStale&&<div className="stale-note"><AlertCircle size={14}/>{cacheWarning}</div>}
            <div className="quote-values"><div className="quote-value"><span>Покупці готові купити за</span><b className="bid">{selected?.bid?money(selected.bid,6):'—'}</b><small>Bid · найвища ціна покупця</small></div><div className="quote-value"><span>Продавці готові продати за</span><b className="ask">{selected?.ask?money(selected.ask,6):'—'}</b><small>Ask · найнижча ціна продавця</small></div></div>
            <div className="spread-box"><div><span>Різниця між цінами</span><CircleHelp size={13} onClick={()=>setHelp(true)}/></div><b>{selected?.spread?money(selected.spread,Number(selected.spread)<1?6:4):'—'}</b><small>{selected?.spread_bps?fmt(selected.spread_bps,2)+' базисних пунктів':'Bid − Ask'}</small></div>
            <div className="high-low"><div><span>Найвища ціна за добу</span><b>{fmtPrice(selected?.high_24h)}</b></div><div><span>Найнижча ціна за добу</span><b>{fmtPrice(selected?.low_24h)}</b></div></div>
            <div className="plain-tip"><span className="tip-spark">✦</span><p><b>Підказка:</b> різниця Bid та Ask — це не комісія. Це проміжок між ціною покупця і продавця.</p></div>
          </div></section>

        <section className="bottom-grid"><div className="panel table-panel"><div className="panel-head compact"><div><h2>Огляд монет</h2><p>Натисніть на монету, щоб змінити графік{universe?(universe.source==='FALLBACK_FEATURED_5'?' · Універс тимчасово недоступний — показано основні 5':` · Універс Binance: ${universe.count} USDT-пар${universe.source==='BINANCE_EXCHANGEINFO_CACHE'?' (кеш — список може бути застарілим)':''}`):''}</p></div><input className="coin-search" type="search" value={coinSearch} onChange={event=>{setCoinSearch(event.target.value);setVisibleCount(20)}} placeholder="Пошук монети, напр. PEPE…" aria-label="Пошук монети в універсі Binance"/><button className="text-button" onClick={()=>setActivePage('Сканер монет')}>Детальніше <ExternalLink size={13}/></button></div><div className="table-filters" role="group" aria-label="Напрям і період фільтра огляду монет">{([['all','Усі'],['gainers','▲ Зростання'],['losers','▼ Падіння'],['volume','За обсягом']] as const).map(([value,label])=><button type="button" key={value} className={tableFilter===value?'active':''} onClick={()=>{setTableFilter(value);setVisibleCount(20)}}>{label}</button>)}<span className="table-filter-sep"/>{scannerPeriodButtons}{scanPeriod==='24h'?(universe&&<span className="table-filter-note">Універс Binance: {universe.count} пар</span>):activeScanReport?<span className="table-filter-note">Сканер за закритими свічками · пар з даними: {activeScanReport.count} · не вдалося: {activeScanReport.failed} · оновлено {new Date(activeScanReport.fetched_at).toLocaleTimeString('uk-UA')}{activeScanReport.cached?' (кеш)':''} <button type="button" className="text-button" disabled={scanLoadingPeriod===scanPeriod} onClick={()=>void loadScanner(scanPeriod,true)}>Оновити</button></span>:scanLoadingPeriod?<span className="table-filter-note">Сканер збирає дані по всьому універсу — кілька секунд…</span>:null}{scanError&&scanPeriod!=='24h'&&<span className="table-filter-note" role="alert">{scanError}</span>}</div><div className="table-wrap"><table><thead><tr><th>МОНЕТА</th><th>ОСТАННЯ ЦІНА</th><th>{scanChangeHeader}</th><th>ОБСЯГ 24Г</th><th>СТАН ДАНИХ</th></tr></thead><tbody>{visibleTableCoins.map(c=>{const p=displayQuote(c.symbol);const scan=scanCoinBySymbol[c.symbol];const periodPrice=scanPeriod!=='24h'?scan?.price:p?.price;const periodChange=scanPeriod!=='24h'?(scan?String(scan.change_pct):undefined):p?.change_24h_pct;const periodVolume=scanPeriod!=='24h'?(scan?.quote_volume_24h??p?.quote_volume_24h):p?.quote_volume_24h;return <tr key={c.symbol} onClick={()=>openCoin(c.symbol)} title="Відкрити графік монети"><td><span className="table-coin" style={{color:c.color}}>{c.icon}</span><b>{c.ticker}</b><small>{c.name}</small></td><td>{fmtPrice(periodPrice)}</td><td className={periodChange?changeClass(periodChange):''}>{formatChange(periodChange)}</td><td>{periodVolume?fmt(Number(periodVolume),0)+' USDT':'—'}</td><td>{scanPeriod!=='24h'?<span className="data-status unknown" title="Ціна і зміна — за закритими свічками Binance на момент сканування"><i/>Закриті свічки</span>:<span title={freshnessTitle(p)} className={`data-status ${p?.status==='TIME_UNVERIFIED'?'unknown':p?.status==='CACHED'||p?.status==='STALE'?'stale':'off'}`}><i/>{freshnessLabel(p)}</span>}</td></tr>})}</tbody></table></div><div ref={tableSentinelRef} className="table-sentinel" aria-hidden="true"/><div className="table-more-row">{visibleTableCoins.length<tableCoins.length&&<button type="button" className="text-button" onClick={()=>setVisibleCount(count=>Math.min(count+20,tableCoins.length))}>Показати ще · залишилось {tableCoins.length-visibleTableCoins.length}</button>}<span>{scanPeriod!=='24h'?(scanLoadingPeriod&&!activeScanReport?'Збираємо сканер по всьому універсу…':scanError&&!activeScanReport?scanError:`Показано ${visibleTableCoins.length} з ${tableCoins.length}${visibleTableCoins.length<tableCoins.length?' · крутіть коліщатком униз — підвантажиться ще':''}`):tableFilter!=='all'&&!universeTickers?'Завантажуємо ринкові дані для фільтра…':`Показано ${visibleTableCoins.length} з ${tableCoins.length}${visibleTableCoins.length<tableCoins.length?' · крутіть коліщатком униз — підвантажиться ще':''}`}</span></div></div>
          </section>
        </>)}
        <footer className="footer"><span>Crypto AI Scalper Pro  2 Z <b>{APP_VERSION}</b></span><span>Дані для дослідження, не фінансова порада.</span><button onClick={()=>setHelp(true)}>Як користуватися?</button></footer>
      </div>
    </main>
    {showLogs&&<div className="modal-backdrop" onClick={()=>setShowLogs(false)}><div className="help-modal logs-modal" role="dialog" aria-label="Діагностика та логи" onClick={event=>event.stopPropagation()}><button type="button" className="modal-close" onClick={()=>setShowLogs(false)} aria-label="Закрити діагностику"><X size={16}/></button><h2>Діагностика для розробника</h2><p className="modal-intro">Тут зібрано стан програми: версія, підключення, історія, Parquet, датасет і самоперевірка. Натисніть «Копіювати діагностику» та надішліть текст у чат — за ним видно проблему і без скріншотів.</p><textarea className="logs-text" readOnly value={diagnosticsText} aria-label="Текст діагностики"/>{displayedProblemLines.length>0&&<div className="logs-problems"><b>Проблеми в програмі (стан на момент відкриття):</b>{displayedProblemLines.map((line,index)=><p key={index}>{line}</p>)}</div>}<div className="logs-actions"><button type="button" className="modal-done" onClick={()=>void copyLogs()}>{logsCopied?'Скопійовано ✓ — вставте текст у чат':'Копіювати діагностику'}</button><button type="button" className="logs-copy-errors" onClick={()=>void copyErrors()}>{logsErrorsCopied?'Скопійовано ✓ — тільки помилки':'Копіювати тільки помилки'}</button></div></div></div>}{help&&<div className="modal-backdrop" onClick={()=>setHelp(false)}><section className="help-modal" onClick={e=>e.stopPropagation()}><button className="modal-close" onClick={()=>setHelp(false)}><X size={18}/></button><div className="modal-icon"><BookOpen size={22}/></div><div className="eyebrow">ПОЯСНЮЄМО ПРОСТО</div><h2>Перша прогулянка програмою</h2><p className="modal-intro">Це інструмент, який показує ринок. Він не бере ваші гроші й не може торгувати на біржі.</p><div className="help-steps"><HelpStep n="1" title="Виберіть монету" text="Натисніть на картку BTC, ETH, SOL, BNB або XRP — графік нижче переключиться."/><HelpStep n="2" title="Подивіться відповідь джерела" text="Програма оновлює відповідь приблизно кожні 5 секунд. Це не гарантує точного часу ринкової події."/><HelpStep n="3" title="Bid та Ask — це просто" text="Bid — скільки зараз готовий заплатити покупець. Ask — за скільки продавець готовий продати. Різниця між ними не є комісією."/><HelpStep n="4" title="Якщо даних немає" text="Перевірте інтернет і натисніть «Оновити дані». Програма не вигадує ціни, коли джерело недоступне."/></div><div className="modal-warning"><ShieldCheck size={17}/><span>Доступні лише віртуальні (paper) угоди у гаманці. Реальні кошти не використовуються.</span></div><button className="modal-done" onClick={()=>setHelp(false)}>Зрозуміло</button></section></div>}
  </div>;
}
function SysBar({label,percent,color}:{label:string;percent:number|null;color:string}){const value=percent==null?null:Math.max(0,Math.min(100,percent));return <div className="sys-item"><span className="sys-label">{label}</span><span className="sys-track"><span className="sys-fill" style={{width:`${value??0}%`,background:color}}/></span><span className="sys-value">{value==null?'—':`${Math.round(value)}%`}</span></div>}
function HelpStep({n,title,text}:{n:string;title:string;text:string}){return <div className="help-step"><span>{n}</span><div><b>{title}</b><p>{text}</p></div></div>}
