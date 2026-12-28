export type QuoteStatus = 'TIME_UNVERIFIED' | 'CACHED' | 'STALE' | 'UNAVAILABLE';
export type Price = {
  symbol: string;
  status: QuoteStatus;
  price?: string; bid?: string; ask?: string; spread?: string;
  spread_bps?: string; change_24h_pct?: string; volume_24h?: string;
  quote_volume_24h?: string; high_24h?: string; low_24h?: string;
  event_time_ms?: number | null;
  local_receive_time?: string;
  local_receive_age_seconds?: number;
  source?: string;
  freshness_note?: string;
  warning?: string;
  error?: string;
};
export type UniverseTicker = {
  price: string;
  change_24h_pct: string;
  quote_volume_24h: string;
  high_24h: string;
  low_24h: string;
};
export type UniverseTickers = {
  tickers: Record<string, UniverseTicker>;
  count: number;
  fetched_at: string;
};
export type ScannerPeriod = '1h' | '7d' | '30d';
export type ScannerCoin = {
  symbol: string;
  price: string;
  change_pct: number;
  quote_volume_24h?: string | null;
  // SCAN-002 (0.3.0): оцінка можливості сканера (не імовірність моделі).
  opportunity_score?: number | null;
  opportunity_components?: {
    score?: number | null; momentum?: number | null;
    consistency?: number | null; volume?: number | null;
  } | null;
};
export type ScannerReport = {
  period: ScannerPeriod;
  interval: string;
  bars_back: number;
  coins: ScannerCoin[];
  opportunity_weights?: Record<string, number> | null;
  opportunity_score_note?: string | null;
  count: number;
  symbols_total: number;
  failed: number;
  insufficient: number;
  universe_source?: string | null;
  fetched_at: string;
  cached: boolean;
};
export type CoinStatRow = {
  symbol: string;
  candles: number;
  parquet_rows: number;
  predictions: number;
  resolved: number;
  scored: number;
  correct: number;
  // RA-03 (0.2.49): distinct candles behind pooled scored (all strategies
  // on the same candles); accuracy_ci95 is priced by these, not records.
  effective_bars?: number;
  accuracy_pct: number | null;
  accuracy_ci95?: [number, number] | null;
  // STAT-003 completion (0.2.11): Bonferroni-adjusted interval over the
  // whole scored-coin family + whether each interval clears 50%.
  accuracy_ci95_adjusted?: [number, number] | null;
  significant?: boolean;
  significant_adjusted?: boolean;
  // COINSTATS-001 (0.2.13): derived rates with explicit denominators.
  parquet_coverage_pct?: number | null;
  resolved_rate_pct?: number | null;
  log_loss?: number | null;
  brier: number | null;
  // DIAG-001k (0.2.82): помилки, FK-розклад напрямів, впевненість, рівень
  // довіри (за scored) і сировина чистого результату.
  wrong?: number;
  flat_actual?: number;
  pred_up?: number | null; pred_down?: number | null;
  mean_confidence?: number | null;
  return_mean_pct?: number | null; return_net_pct?: number | null;
  return_profit_factor?: number | null;
  confidence_level?: ConfidenceLevel | null;
  pending: number;
  journal_runs: number;
  last_backtest?: {
    seq?: number; strategy?: string | null; model?: string | null;
    horizon_bars?: number | null; interval?: string;
    total_return_pct?: number | null; buy_hold_return_pct?: number | null;
    final_equity?: number | null; trades?: number | null; wins?: number | null;
    fees_paid?: number | null; max_drawdown_pct?: number | null;
    exposure_pct?: number | null; data_sha256?: string | null;
  } | null;
  // DIAG-001k (0.2.82): найкращі модель/інтервал монети (з joint-матриці).
  best_model?: { strategy: string; scored: number; correct: number;
                 accuracy_pct: number; accuracy_ci95?: [number, number] | null } | null;
  best_interval?: { interval: string; scored: number; correct: number;
                    accuracy_pct: number; accuracy_ci95?: [number, number] | null } | null;
};
export type PredictionListItem = {
  record_id: string;
  symbol: string;
  interval: string;
  horizon_bars: number;
  bar_index: number | null;
  bar_open_time_ms: number | null;
  predicted_direction: string | null;
  predicted_probability_up: number | null;
  predicted_return_pct?: number | null;
  actual_return_pct?: number | null;
  actual_direction: string | null;
  correct: boolean | null;
  resolved: boolean;
  strategy?: string | null;
  model_version?: string | null;
  recorded_at?: string;
};
export type ReliabilityBin = {
  bin: number; low_pct: number; high_pct: number; count: number;
  predicted_pct: number | null; actual_pct: number | null;
};
// CAL-001 completion (0.2.11): split-half Platt correction report.
export type CalibrationCorrection = {
  method: string; fit_rows: number; eval_rows: number;
  eval_log_loss_raw: number | null; eval_log_loss_calibrated: number | null;
  eval_brier_raw: number | null; eval_brier_calibrated: number | null;
  eval_ece_raw: number | null; eval_ece_calibrated: number | null;
  platt_a: number | null; platt_b: number | null;
  suggested_a: number | null; suggested_b: number | null;
  eval_log_loss_isotonic?: number | null; eval_brier_isotonic?: number | null;
  eval_ece_isotonic?: number | null; best_method?: string | null;
  suggested_isotonic?: [number, number][] | null;
};
export type PredictionListReport = {
  predictions: PredictionListItem[];
  totals: {
    count: number; pending: number; resolved: number; scored: number;
    correct: number; accuracy_pct: number | null;
    accuracy_ci95?: [number, number] | null;
    accuracy_ci95_adjusted?: [number, number] | null; symbols_scored?: number;
    effective_bars?: number; // RA-03 (0.2.49): distinct candles behind scored
    brier: number | null;
    log_loss?: number | null;
  };
  reliability?: ReliabilityBin[];
  calibration_correction?: CalibrationCorrection | null;
  invalid_lines: number;
};
export type CoinStatistics = {
  coins: CoinStatRow[];
  totals: {
    coins_with_data: number; candles: number; parquet_rows: number;
    predictions: number; resolved: number; scored: number; correct: number;
    accuracy_pct: number | null; accuracy_ci95?: [number, number] | null;
    effective_bars?: number; // RA-03 (0.2.49): distinct candles behind scored
    // STAT-003 completion (0.2.11): multiple-testing family accounting.
    coins_scored?: number; expected_false_positives?: number;
    significant_coins?: number; significant_adjusted_coins?: number;
    log_loss?: number | null; parquet_coverage_pct?: number | null;
    pending: number; journal_runs: number; flat_actual?: number;
  };
  invalid_lines: { predictions?: number; journal?: number };
  // DIAG-001m (0.2.83): false = legacy-агрегат ще перебудовується у фоні
  // (LONG/SHORT/FLAT і впевненість тимчасово «—», сторінка перепитає сама).
  prediction_fields_ready?: boolean;
  generated_at: string;
};
// REC-001 (0.2.15): вердикт звірки після відновлення.
export type RecoveryStatus = {
  status: string; blocked: boolean;
  issues: string[]; warnings: string[];
  checked_at: string;
  positions_count: number; protective_orders_count: number;
};
export type PaperCycleSettings = {
  enabled: boolean;
  // 0.2.47 (RA-01): закріплена стратегія сигналу циклу.
  signal_strategy: string;
  buy_probability: number;
  sell_probability: number;
  order_percent: number;
};
export type PaperCycleDecision = {
  at: string; symbol: string; interval: string; horizon_bars: number;
  action: string; probability_up: number; strategy?: string;
  // FUNNEL-001 (0.3.0): машинний код причини рішення (BLOCKED тощо).
  reason_code?: string | null;
  bar_open_time_ms: number | null; bar_index: number | null; detail: string;
};
// FUNNEL-001 (0.3.0): «чому не торгує» — фактичні коди причин проходу.
export type PaperCycleFunnelEntry = {
  symbol?: string | null; interval?: string | null;
  horizon_bars?: number | null; probability_up?: number | null;
  has_position?: boolean | null; reason_code: string;
};
export type PaperCycleFunnel = {
  counts: Record<string, number>;
  series: PaperCycleFunnelEntry[];
  labels: Record<string, string>;
};
export type PaperCycleState = {
  cycles: number; buys: number; sells: number; blocked: number;
  last_cycle_at: string | null; last_error: string | null;
  decisions: PaperCycleDecision[];
  last_by_series: Record<string, { bar_id: string; action: string }>;
  funnel?: PaperCycleFunnel | null;
};
export type PaperCycleStatus = {
  settings: PaperCycleSettings;
  state: PaperCycleState;
  mode: string;
  funnel?: PaperCycleFunnel | null;
};
export type PriceSnapshot = {
  quotes: Price[];
  status: 'CONNECTED' | 'DEGRADED' | 'DISCONNECTED';
  symbols_total: number;
  quotes_received: number;
  quotes_cached: number;
  quotes_stale: number;
  last_cycle_success: boolean;
  retry_after_seconds?: number | null;
  event_time_verified: boolean;
  // LATENCY-001 (0.2.14): локальні тривалості наших запитів (НЕ RTT).
  fetch_timings?: Record<string, {last_ms: number; avg_ms: number; samples: number}>;
};
export type SelfCheckItem = {
  id: string;
  title: string;
  status: 'ok' | 'warn' | 'error';
  detail: string;
  advice: string;
};
export type SelfCheckReport = {
  status: 'ok' | 'warn' | 'error';
  checked_at: string;
  checks: SelfCheckItem[];
};
// 0.2.94: чорний список для відображення (дзеркало EXCLUDED_UNIVERSE_SYMBOLS
// у backend/app/market.py): стабільні пари проти USDT практично не
// коливаються — не показуємо їх у списках монет, статистиці та сигналах.
export const EXCLUDED_SYMBOLS: ReadonlySet<string> = new Set(['SNDKBUSDT','USDCUSDT','FDUSDUSDT','TUSDUSDT','USDPUSDT','DAIUSDT']);
export type Universe = {
  symbols: string[];
  count: number;
  featured: string[];
  source: 'BINANCE_EXCHANGEINFO' | 'BINANCE_EXCHANGEINFO_CACHE' | 'FALLBACK_FEATURED_5';
  discovered_at: string | null;
  error: string | null;
};
export type Candle = { time: number; event_time_ms: number; open: string; high: string; low: string; close: string; volume: string; closed: boolean };
export type CandleSnapshot = {
  candles: Candle[];
  status: 'FRESH';
  expected_count: number;
  received_count: number;
  latest_age_seconds: number;
  stale_after_seconds: number;
  server_time_ms: number;
};
export function candleSelectionMatches(dataSymbol: string, dataInterval: string, selectedSymbol: string, selectedInterval: string): boolean {
  return dataSymbol === selectedSymbol && dataInterval === selectedInterval;
}
// RES-001 (0.2.16): ресурсний профіль і стан гейта важких задач.
export type ResourceProfileEntry = {
  label_uk: string; background_workers: number; ram_reserve_pct: number;
  ram_reserve_gb: number; description_uk: string;
};
export type ResourceProfileInfo = {
  profile: string; profile_source: string; saved_profile: string | null;
  suggested_profile: string;
  profiles: Record<string, ResourceProfileEntry>;
  background_workers: number; background_active: number;
  ram_reserve_gb: number; ram_guard_blocked: boolean;
  hardware: { cpu_count: number; ram_total_gb: number | null; ram_available_gb: number | null; gpu: string | null; vram_total_mb: number | null };
  gpu_mode: string; gpu_note: string;
  background_tasks: string[]; interactive_note: string;
};
// INSTRUMENT-001 (0.2.17): point-in-time реєстр інструментів.
// WALLET-002 (0.2.18): ізоляція середовищ гаманця.
export type WalletEnvironment = {
  name: string; label_uk: string; unit: string; tradable: boolean;
  ledger_file: string; note_uk: string;
  initialized: boolean; cash: string | null; positions_count: number;
  error: string | null;
};
export type EnvironmentsReport = {
  environments: WalletEnvironment[];
  isolated: boolean; active_trading_environment: string; note: string;
};
// EXEC-001 (0.2.19): формальні стани ордерів.
export type WalletOrderRecord = {
  key: string; symbol: string; side: string; amount: string | null;
  state: string; terminal: boolean; reject_reason: string | null;
  execution_mode: string | null; filled_quantity: string | null;
  filled_notional: string | null; impact_bps: string | null;
  history: {state: string; at: string; reason: string}[];
};
export type WalletOrdersReport = {
  orders: WalletOrderRecord[];
  protective: {symbol: string; state: string}[];
  order_states: string[]; protective_states: string[]; note: string;
};
export type InstrumentRegistryStatus = {
  version: string; symbols_known: number; records: number; snapshots: number;
  first_recorded_at_ms: number | null; last_recorded_at_ms: number | null; invalid_lines: number;
};
export type InstrumentRecord = {
  recorded_at_ms: number; symbol: string; status: string | null; quote_asset: string | null;
  tick_size: string | null; step_size: string | null; min_qty: string | null; min_notional: string | null;
};
export type InstrumentInfo = {
  symbol: string; first_seen: InstrumentRecord; latest: InstrumentRecord;
  history: InstrumentRecord[]; note: string;
};
export type InstrumentSyncResult = {
  recorded_at_ms: number; symbols: number; written: number; previous_snapshot_at_ms: number | null;
  diff: {
    listed: string[]; removed: string[]; halted: string[]; resumed: string[];
    filter_changes: {symbol: string; field: string; old: string | null; new: string | null}[];
    counts: {listed: number; removed: number; halted: number; resumed: number; filter_changes: number};
  };
};
export type SystemStatus = {
  cpu_percent: number | null;
  ram_used_gb: number | null;
  ram_total_gb: number | null;
  disk_free_gb: number | null;
  disk_total_gb: number | null;
  disk_drive?: string | null;
  data_dir?: string;
  program_disk_free_gb?: number | null;
  program_disk_total_gb?: number | null;
  program_disk_drive?: string | null;
  // STOR-001 (0.4.0): резерв вільного місця на томі даних.
  disk_min_free_gb?: number | null;
  disk_reserve_ok?: boolean | null;
  gpu: string;
  gpu_percent: number | null;
  vram_percent: number | null;
  vram_used_mb: number | null;
  vram_total_mb: number | null;
  poll_interval_seconds: number;
  stale_after_seconds: number;
};
// STOR-001 (0.4.0): контроль диска — бюджет/резерв і план очистки похідних даних.
export type StorageCleanupFile = { path: string; bytes: number };
export type StorageCleanupCategory = {
  id: string; label: string; files: StorageCleanupFile[]; total_bytes: number;
};
export type StorageReport = {
  budget_bytes: number;
  used_bytes: number;
  budget_used_pct: number | null;
  free_bytes: number | null;
  min_free_bytes: number;
  reserve_ok: boolean | null;
  cleanup: {
    categories: StorageCleanupCategory[];
    total_reclaimable_bytes: number;
    include_unpinned_parquet: boolean;
  };
  protected_note: string;
  checked_at: string;
  applied?: boolean;
  deleted_files?: number;
  deleted_bytes?: number;
  errors?: string[];
};
export type WalletPosition = {
  symbol: string;
  quantity: string;
  cost_usdt: string;
  average_cost_usdt: string | null;
};
export type WalletStatus = {
  initialized: boolean;
  quote_asset: string;
  cash_usdt: string;
  reserved_usdt: string;
  available_usdt: string;
  mode: string;
  positions: WalletPosition[];
  trading_fees_paid_usdt: string;
  realized_gross_pnl_usdt: string;
  net_trading_result_usdt: string;
  net_result_closed_usdt: string;
  buy_fees_open_usdt: string;
  fee_payment_mode?: string;
  bnb_fees_paid?: string;
  topups_total_usdt?: string;
  fee_assumptions: {
    maker_rate: string;
    taker_rate: string;
    bnb_discount: string;
    source: string;
    as_of: string;
    note: string;
  };
};
export type FeeSettings = { mode: string; supported: string[]; bnb_discount: string };
export type WalletSnapshotItem = { name: string; bytes: number };
export type WalletSnapshots = { snapshots: WalletSnapshotItem[]; count: number; mode: string };
export type WalletRestoreResult = {
  restored_from: string; safety_backup: string; initialized: boolean;
  cash_usdt: string; positions: number; mode: string;
};
export type TradeRecord = {
  side: 'BUY' | 'SELL';
  symbol: string;
  price: string;
  quantity: string;
  gross_notional_usdt: string;
  fee_usdt: string;
  fee_asset?: string;
  fee_bnb?: string;
  fee_base?: string;
  cash_change_usdt: string;
  cost_basis_released_usdt: string | null;
  realized_gross_pnl_usdt: string | null;
  realized_net_pnl_usdt: string | null;
  realized_pnl_pct: string | null;
  allocated_buy_fee_usdt: string | null;
  created_at: string;
  idempotency_key: string;
};
export type TradeHistory = {
  trades: TradeRecord[];
  count: number;
  mode: string;
};
export type PaperTradeResult = {
  side: 'BUY' | 'SELL';
  symbol: string;
  price: string;
  quantity: string;
  gross_notional_usdt: string;
  fee_usdt: string;
  fee_asset?: string;
  fee_bnb?: string;
  fee_base?: string;
  fee_rate: string;
  cash_change_usdt: string;
  cost_basis_released_usdt: string | null;
  realized_gross_pnl_usdt: string | null;
  idempotency_key: string;
  replayed: boolean;
  protective_warning?: string | null;
  mode: string;
};
export type RiskStatus = {
  initialized: boolean;
  equity_usdt: string | null;
  equity_basis: string;
  config: {
    risk_per_trade_pct: string;
    daily_loss_limit_pct: string;
    max_drawdown_pct: string;
    max_positions: number;
    max_leverage: string;
    min_quote_volume_24h?: string;
    correlation_threshold?: string;
    max_correlated_positions?: number;
  };
  day_date: string | null;
  day_start_adjusted_equity_usdt: string | null;
  adjusted_high_water_mark_usdt: string | null;
  external_net_total_usdt: string;
  daily_loss_fraction: string | null;
  drawdown_fraction: string | null;
  open_positions_count: number;
  entries_stopped: boolean;
  observation_mode: boolean;
  new_entry_allowed_preview: boolean | null;
  // RA-18 (0.2.51): часткове превʼю входу з кодами/причинами для однієї пігулки.
  entry_preview_codes?: string[];
  entry_preview_reasons?: string[];
  entry_preview_partial?: boolean;
  entry_preview_note?: string;
  per_trade_risk_basis: string;
  mode: string;
};
export type RiskCloseAllResult = {
  closed: PaperTradeResult[];
  failed: { symbol: string; detail: string }[];
  mode: string;
};
export type ProtectiveOrderInfo = {
  symbol: string;
  stop_loss_price: string | null;
  take_profit_price: string | null;
  reference_price: string;
  created_at: string;
  quantity: string | null;
  average_cost_usdt: string | null;
  fresh_bid: string | null;
  state: string;
};
export type ProtectiveStatus = {
  initialized: boolean;
  orders: ProtectiveOrderInfo[];
  mode: string;
};
export type HistoryEntry = {
  symbol: string;
  interval: string;
  candles: number;
  first_open_time_ms: number | null;
  last_open_time_ms: number | null;
  gaps_total: number;
  gaps: number[];
  conflicts: number;
  bytes: number;
  sha256: string | null;
  checksum_ok: boolean;
};
export type HistoryStatus = {
  entries: HistoryEntry[];
  total_candles: number;
  total_bytes: number;
  disk_limit_bytes: number;
  // STOR-001 (0.4.0): резерв вільного місця та частка бюджету.
  min_free_bytes?: number;
  free_bytes?: number | null;
  reserve_ok?: boolean | null;
  budget_used_pct?: number | null;
  all_checksums_ok: boolean;
  supported_intervals: string[];
  last_error: string | null;
};
export type HistoryParquetEntry = {
  symbol: string;
  interval: string;
  rows: number;
  bytes: number;
  sha256: string | null;
  source_sha256: string | null;
  exported_at: string | null;
  checksum_ok: boolean;
  stale: boolean;
  rows_behind?: number;
};
export type HistoryParquetStatus = {
  entries: HistoryParquetEntry[];
  total_rows: number;
  total_bytes: number;
  files: number;
  stale_files: number;
  stale_rows_behind?: number;
  all_checksums_ok: boolean;
  last_error: string | null;
  auto_refresh?: { last_export_at_ms: number | null; last_files: number; last_error: string | null } | null;
};
export type HistoryParquetExportResult = {
  interval: string;
  results: HistoryParquetEntry[];
  failed: {symbol:string; detail:string}[];
  skipped: {symbol:string; detail:string}[];
  source: string;
};
export type DatasetSeriesResult = {
  symbol: string;
  interval: string;
  status: string;
  rows: number;
  sha256: string | null;
  source_sha256: string | null;
  first_open_time_ms: number | null;
  last_open_time_ms: number | null;
  expected_rows: number;
  missing_steps: number;
  coverage_pct: number;
  issue_counts: Record<string, number>;
  issues: string[];
  excluded_after_as_of: number;
  labels?: TripleBarrierSummary;
};
export type DatasetReport = {
  dataset_id: string;
  format: string;
  interval: string;
  as_of_ms: number | null;
  built_at: string;
  status: string;
  series_count: number;
  ok_count: number;
  degraded_count: number;
  invalid_count: number;
  error_count: number;
  skipped_count: number;
  total_rows: number;
  total_missing_steps: number;
  total_excluded_after_as_of: number;
  total_feature_rows: number;
  label_version?: string;
  label_params?: {tp_mult: number; sl_mult: number; vertical_bars: number};
  total_labeled_rows?: number;
  label_counts?: Record<string, number>;
  label_counts_pct?: Record<string, number>;
  label_excluded?: Record<string, number>;
  first_errors?: {symbol: string; issue: string}[];
  first_skipped?: {symbol: string; issue: string}[];
  // DIAG-001r (0.2.88): серії з прогалинами на ймення.
  first_degraded?: {symbol: string; interval: string; missing_steps: number; rows: number}[];
  degraded_series?: {symbol: string; interval: string; missing_steps: number; rows: number}[];
  series: DatasetSeriesResult[];
};
export type DatasetStatusEntry = {
  dataset_id: string;
  interval: string;
  as_of_ms: number | null;
  built_at: string;
  status: string;
  series_count: number;
  ok_count: number;
  degraded_count: number;
  invalid_count: number;
  error_count: number;
  skipped_count: number;
  total_rows: number;
  total_missing_steps: number;
  total_feature_rows: number | null;
  label_version?: string | null;
  label_params?: {tp_mult: number; sl_mult: number; vertical_bars: number} | null;
  total_labeled_rows?: number | null;
  label_counts?: Record<string, number> | null;
  label_counts_pct?: Record<string, number> | null;
  label_excluded?: Record<string, number> | null;
  first_errors?: {symbol: string; issue: string}[];
  first_skipped?: {symbol: string; issue: string}[];
  // DIAG-001r (0.2.88): серії з прогалинами на ймення.
  first_degraded?: {symbol: string; interval: string; missing_steps: number; rows: number}[];
  degraded_series?: {symbol: string; interval: string; missing_steps: number; rows: number}[];
};
export type HistoryDatasetStatus = {
  datasets: DatasetStatusEntry[];
  count: number;
};
export type BaselineStrategyResult = {
  scored: number;
  correct: number;
  accuracy_pct: number;
  balanced_accuracy_pct: number | null;
  confusion: { tp: number; tn: number; fp: number; fn: number };
  brier_score?: number | null;
  advantage_verdict?: string;
  advantage_margin_pct?: number | null;
  // RA-04 (0.2.49): CONFIRMED now requires statistical significance —
  // the Bonferroni-adjusted accuracy interval clears the majority rate.
  advantage_significant?: boolean;
  accuracy_ci95_adjusted?: [number, number] | null;
  calibration?: {
    bins_count: number;
    expected_calibration_error: number;
    bins: {bin_low: number; bin_high: number; count: number; mean_prob: number; empirical_rate: number}[];
  } | null;
  calibration_correction?: CalibrationCorrection | null; // CAL-001 (0.2.11)
};
export type BaselineFold = {
  fold: number;
  train_rows: number;
  embargo_rows: number;
  test_rows: number;
  test_up_rows: number;
  test_down_rows: number;
  train_majority: string;
  strategies: Record<string, {accuracy_pct: number; balanced_accuracy_pct: number | null; scored: number}>;
};
export type BaselineRegimeBreakdown = {
  definitions?: Record<string, string>;
  trend?: Record<string, Record<string, BaselineStrategyResult>>;
  volatility?: Record<string, Record<string, BaselineStrategyResult>>;
  excluded_missing_trend_rows?: number;
  excluded_missing_volatility_rows?: number;
};
export type BaselineHorizonComparisonEntry = {
  horizon_bars: number;
  mode?: string;
  test_rows?: number;
  labeled_rows?: number;
  strategies?: Record<string, {
    scored: number;
    correct: number;
    accuracy_pct: number;
    balanced_accuracy_pct: number | null;
    brier_score?: number | null;
    expected_calibration_error?: number | null;
  }>;
  best_by_balanced_accuracy?: string | null;
  logistic_vs_naive_balanced_delta_pp?: number | null;
  error?: string;
};
export type BaselineHorizonComparisonReport = {
  symbol: string;
  interval: string;
  mode: string;
  folds_count: number;
  horizons: number[];
  comparisons: BaselineHorizonComparisonEntry[];
  journal?: {seq: number; record_id: string};
  journal_error?: string;
};
export type TripleBarrierSummary = {
  version: string;
  tp_mult: number;
  sl_mult: number;
  vertical_bars: number;
  rows_total: number;
  labeled_rows: number;
  excluded: Record<string, number>;
  counts: Record<string, number>;
  counts_pct: Record<string, number>;
};
export type TripleBarrierReport = TripleBarrierSummary & {
  symbol: string;
  interval: string;
  journal?: {seq: number; record_id: string};
  journal_error?: string;
};
export type PredictionJournalRecord = {
  seq: number;
  record_id: string;
  kind: string;
  symbol?: string;
  interval?: string;
  recorded_at?: string;
  [key: string]: unknown;
};
export type PredictionJournalStatus = {
  count: number;
  invalid_lines: number;
  records: PredictionJournalRecord[];
  prediction_log?: {count: number; pending: number; invalid_lines: number};
};
export type PerBarPredictionsReport = {
  symbol: string;
  interval: string;
  mode: string;
  strategy: string;
  horizon_bars: number;
  rows_total: number;
  labeled_rows: number;
  train_rows: number;
  test_rows: number;
  scored: number;
  skipped_unusable: number;
  correct: number;
  accuracy_pct: number | null;
  brier_score: number | null;
  expected_calibration_error: number | null;
  predictions_recorded?: number;
  models?: string[];
  recorded_by_model?: Record<string, number>;
  regression?: {scored: number; correct: number; accuracy_pct: number | null;
               mae_return_pct: number | null; bias_pct: number | null; correlation: number | null};
  multi?: {scored: number; correct: number; accuracy_pct: number | null;
          mae_return_pct: number | null; bias_pct: number | null; correlation: number | null;
          brier_score: number | null} | null;
  prediction_log_error?: string;
  journal?: {seq: number; record_id: string};
  journal_error?: string;
};
export type PerBarBulkStatus = {
  running: boolean;
  interval: string | null;
  horizon: number;
  total: number;
  done: number;
  recorded: number;
  skipped_done: number;
  failed: string[];
  failed_details?: {symbol: string; error: string}[];
  current: string | null;
  started_at: string | null;
  finished_at: string | null;
  cancelled: boolean;
  cancel_requested: boolean;
  error: string | null;
};
export type ConfidenceLevel = { key: string; label: string; rank: number; scored: number };
export type ModelArenaRow = {
  strategy: string;
  model_version?: string | null;
  predictions: number; resolved: number; scored: number; correct: number;
  pending: number; coins: number;
  accuracy_pct: number | null;
  accuracy_ci95?: [number, number] | null;
  brier: number | null;
  log_loss?: number | null;
  mae_return_pct?: number | null;
  return_scored?: number;
  // DIAG-001k (0.2.82)
  wrong?: number;
  pred_up?: number | null; pred_down?: number | null; flat_actual?: number | null;
  mean_confidence?: number | null;
  return_mean_pct?: number | null; return_net_pct?: number | null;
  return_profit_factor?: number | null;
  confidence_level?: ConfidenceLevel | null;
  by_interval?: Record<string, { scored: number; accuracy_pct: number | null }>;
  // DIAG-001q (0.2.87): глобальне лідерство за монетами + загальний чемпіон.
  global_score?: number | null; global_rank?: number | null;
  global_first_places?: number | null; global_top3?: number | null;
  global_top5?: number | null; global_top10?: number | null;
  global_coins?: number | null; global_avg_rank?: number | null;
  global_mean_accuracy_pct?: number | null;
  global_stability?: number | null; global_stability_cv?: number | null;
  champion_score?: number | null; champion_rank?: number | null;
  first_place_coins?: {symbol: string; interval: string | null; horizon_bars: number; accuracy_pct: number; lower95: number}[];
};
export type ModelArenaReport = {
  models: ModelArenaRow[];
  leaders?: string[];
  joint_ready?: boolean;
  // DIAG-001q (0.2.87): підсумок глобального порівняння за монетами.
  global_summary?: {
    ready: boolean; common_coins: number; insufficient_coins: string[];
    min_scored: number; leaders: string[]; champion_leaders: string[];
  };
  generated_at?: string;
};
// DIAG-001k (0.2.82): матриця «модель × монета».
export type JointCell = {
  symbol: string; strategy: string; interval: string | null; horizon_bars: number;
  predictions: number; resolved: number; scored: number; correct: number;
  wrong: number; pending: number;
  accuracy_pct: number | null; accuracy_ci95?: [number, number] | null;
  brier: number | null; log_loss?: number | null; mae_return_pct?: number | null;
  return_scored?: number; return_mean_pct?: number | null; return_net_pct?: number | null;
  return_profit_factor?: number | null; mean_confidence?: number | null;
  pred_up?: number | null; pred_down?: number | null; flat_actual?: number | null;
  confidence_level?: ConfidenceLevel | null;
};
export type JointReport = { ready: boolean; cells: JointCell[]; generated_at?: string };
// STAT-002 (0.2.12): experiment registry over the whole run journal.
export type ExperimentRow = {
  kind: string; symbol: string; interval: string;
  strategy: string; variant: string;
  runs: number; negative_runs: number;
  metric_label: string;
  best_pct: number | null; worst_pct: number | null;
  first_seq: number | null; last_seq: number | null;
};
export type ExperimentRegistryReport = {
  experiments: ExperimentRow[];
  totals: {
    experiments: number; journal_records: number; experiment_runs: number;
    negative_runs: number; experiments_with_negatives: number;
    invalid_lines: number;
  };
  invalid_lines: number;
  generated_at?: string;
};
export type LivePredictionsReport = {
  symbol: string;
  interval: string;
  mode: string;
  strategy: string;
  horizon_bars: number;
  rows_total: number;
  labeled_rows: number;
  train_rows: number;
  live_bars: number;
  skipped_unusable: number;
  predicted_new?: number;
  predictions_recorded?: number;
  resolved?: number;
  pending_total?: number | null;
  prediction_log_error?: string;
  resolution_error?: string;
  latest_explanation?: {
    bar_index: number;
    probability_up: number;
    direction: string;
    bias: number;
    top: { feature: string; value: number; standardized: number; contribution: number }[];
  } | null;
  source?: string;
  journal?: {seq: number; record_id: string};
  journal_error?: string;
};
export type TripleBarrierModelReport = {
  symbol: string;
  interval: string;
  mode: string;
  strategy: string;
  target: string;
  labels_version: string;
  tp_mult: number;
  sl_mult: number;
  vertical_bars: number;
  rows_total: number;
  labeled_rows: number;
  counts: Record<string, number>;
  model_rows: number;
  // RA-22 (0.2.51): частка «вирішальних» барів, на яких порахована точність.
  decisive_rows?: number;
  decisive_share_pct?: number | null;
  accuracy_scope_note?: string;
  excluded_timeout_rows: number;
  excluded_ambiguous_rows: number;
  train_rows: number;
  embargo_rows: number;
  test_rows: number;
  scored: number;
  correct: number;
  accuracy_pct: number | null;
  majority_accuracy_pct: number | null;
  brier_score: number | null;
  forest_scored?: number;
  forest_correct?: number;
  forest_accuracy_pct?: number | null;
  forest_brier_score?: number | null;
  expected_calibration_error: number | null;
  journal?: {seq: number; record_id: string};
  journal_error?: string;
};
export type BacktestReport = {
  symbol: string;
  interval: string;
  mode: string;
  strategy: string;
  backtest_version: string;
  fee_rate_each_side: number;
  initial_cash: number;
  final_equity: number;
  total_return_pct: number;
  buy_hold_return_pct: number;
  trades: number;
  wins: number;
  losses: number;
  win_rate_pct: number | null;
  fees_paid: number;
  max_drawdown_pct: number;
  exposure_pct?: number;
  data_sha256?: string | null;
  source_sha256?: string | null;
  // BACKTEST-003 (0.1.111): необов'язкові бар'єри стоп/тейк у % від входу.
  stop_loss_pct?: number | null;
  take_profit_pct?: number | null;
  barrier_exits?: number | null;
  ambiguous_exits?: number | null;
  bars: number;
  model?: string;
  horizon_bars?: number;
  retrains?: number;
  test_bars?: number;
  journal?: {seq: number; record_id: string};
  journal_error?: string;
};
// LAB-001 (0.2.64): лабораторія змагань режимів на віртуальних грошах.
export type LabModeResult = {
  name: string;
  final_equity: number;
  net_pct: number;
  fees_paid: number;
  trades: number;
  wins: number;
  losses: number;
  win_rate_pct: number | null;
  max_drawdown_pct: number;
  exposure_pct: number;
  best_day_usdt: number;
  best_week_usdt: number;
  best_month_usdt: number;
};
export type LabComboVotes = {
  trend: number;
  momentum: number;
  rsi_rule: number;
  sr_bounce: number;
  candle_pattern: number;
  volume_breakout: number;
  whale_flow: number;
  logistic: number;
  forest: number;
  boosting: number;
  book_agent?: number;
  combo: number;
  bar_index: number;
  open_time_ms: number | null;
};
export type LabRaceReport = {
  symbol: string;
  interval: string;
  mode: string;
  lab_version?: string;
  budget_usdt: number;
  horizon_bars: number;
  fee_rate_each_side: number;
  bars: number;
  labeled_rows: number;
  excluded_flat: number;
  excluded_gap_rows: number;
  start_bar: number;
  modes: LabModeResult[];
  leaders: { total: string | null; day: string | null; week: string | null; month: string | null };
  combo_votes: LabComboVotes | null;
};
// SIG-001 (0.2.66): обʼєднаний сигнал по монетах (шанс угору зараз).
export type TopSignalModel = {
  strategy: string;
  prob_up: number | null;
  weight: number;
  direction: string | null;
};
export type TopSignalCoin = {
  symbol: string;
  combined_prob_up: number | null;
  agreement_up_pct: number | null;
  signal_label: string;
  direction: string;
  score: number;
  models: TopSignalModel[];
  regression: { predicted_return_pct: number; direction: string; weight: number } | null;
  bar_index: number;
  bar_open_time_ms: number | null;
  horizon_bars: number;
  train_rows: number;
  bars: number;
};
export type TopSignalsReport = {
  mode: string;
  signals_version?: string;
  interval: string;
  horizon_bars: number;
  weights_basis: string;
  weights: Record<string, number>;
  coins: TopSignalCoin[];
  skipped: { symbol: string; reason: string }[];
  considered: number;
  candidates_total: number;
  note?: string;
};
export type BaselineReport = {
  mode?: string;
  folds_count?: number;
  folds?: BaselineFold[];
  regime_breakdown?: BaselineRegimeBreakdown;
  symbol: string;
  interval: string;
  horizon_bars: number;
  rows_total: number;
  labeled_rows: number;
  excluded_flat_rows: number;
  excluded_gap_rows?: number;
  train_rows: number;
  embargo_rows: number;
  test_rows: number;
  test_up_rows: number;
  test_down_rows: number;
  train_majority: string;
  strategies: Record<string, BaselineStrategyResult>;
  journal?: {seq: number; record_id: string};
  journal_error?: string;
};
export type HistoryBackfillResult = {
  interval: string;
  results: {
    symbol: string; added: number; duplicates: number; conflicts: number;
    skipped_forming: number; reached_latest: boolean; last_open_time_ms: number | null;
  }[];
  failed: { symbol: string; detail: string }[];
  // 0.2.41: пари без спот-історії на Binance (позначені unavailable на бекенді,
  // повторно не пробуються протягом 7 днів) — не помилка, а чесний пропуск.
  skipped_unavailable?: { symbol: string; detail: string }[];
  source: string;
};
export type ProtectiveEvaluateResult = {
  executed: { symbol: string; trigger: string; trade: PaperTradeResult }[];
  failed: { symbol: string; detail: string }[];
  cleaned: { symbol: string; reason: string }[];
  mode: string;
};
declare global { interface Window { marketApi?: { request: (path: string) => Promise<unknown>; post?: (path: string, body: unknown) => Promise<unknown>; setKeepAwake?: (enabled: boolean) => Promise<unknown>; getDataDir?: () => Promise<{ current: string; source: string; defaultDir: string; pointerPath: string; programDir: string; programDataDir: string }>; migrateDataDir?: (mode: 'program' | 'custom' | 'default') => Promise<{ ok?: boolean; already?: boolean; cancelled?: boolean; target?: string; files?: number; bytes?: number; restarted?: boolean; current?: string }> } } }

export function friendlyIpcError(error: unknown): Error {
  const message = error instanceof Error ? error.message : String(error ?? '');
  if (/Час очікування локального backend|локального backend вичерпано/i.test(message)) {
    return new Error('Локальний сервер довго виконував операцію і не встиг відповісти вчасно. Зачекайте хвилину і спробуйте ще раз — готові кроки автоматика пропустить, а не почне спочатку.');
  }
  if (/Error invoking remote method/i.test(message)) {
    const cleaned = message.replace(/^(Error invoking remote method '[^']+':\s*Error:\s*)+/i, '').trim();
    return new Error(cleaned || 'Локальна помилка обміну з сервером програми.');
  }
  return error instanceof Error ? error : new Error(message || 'Невідома помилка локального сервера.');
}

export function formatApiError(status: number, body: unknown): string {
  const detail = typeof body === 'object' && body !== null && 'detail' in body
    ? (body as { detail?: unknown }).detail
    : undefined;
  if (typeof detail === 'string' && detail.trim()) return detail;
  if (status === 422) return 'Параметри запиту не пройшли перевірку. Перевірте пару та період свічок.';
  return `Помилка сервера (${status})`;
}

async function get<T>(path: string): Promise<T> {
  if (window.marketApi) { try { return await window.marketApi.request(path) as T; } catch (error) { throw friendlyIpcError(error); } }
  const response = await fetch(path);
  const contentType = response.headers.get('content-type') || '';
  if (!response.ok) {
    const body = contentType.includes('application/json') ? await response.json().catch(() => ({})) : {};
    throw new Error(formatApiError(response.status, body));
  }
  if (!contentType.includes('application/json')) throw new Error('Локальний сервер даних недоступний. Запустіть програму через START.bat.');
  return await response.json() as T;
}
async function post<T>(path: string, body: unknown): Promise<T> {
  if (window.marketApi?.post) { try { return await window.marketApi.post(path, body) as T; } catch (error) { throw friendlyIpcError(error); } }
  if (window.marketApi) throw new Error('Локальний сервер даних недоступний. Запустіть програму через START.bat.');
  const response = await fetch(path, {
    method: 'POST',
    headers: {'content-type': 'application/json'},
    body: JSON.stringify(body),
  });
  const contentType = response.headers.get('content-type') || '';
  if (!response.ok) {
    const responseBody = contentType.includes('application/json') ? await response.json().catch(() => ({})) : {};
    throw new Error(formatApiError(response.status, responseBody));
  }
  if (!contentType.includes('application/json')) throw new Error('Локальний сервер даних недоступний. Запустіть програму через START.bat.');
  return await response.json() as T;
}
// NOTIFY-001 (0.6.0): сповіщення програми (тосты + звук на фронтенді).
export type NotificationItem = {
  id: number; ts: string; level: string; category: string; title: string; detail: string;
};
export type NotificationsReport = { items: NotificationItem[]; latest_id: number };
// MY SIGNALS (0.2.89): сигнали, право голосу моделей, налаштування сповіщень.
export type MySignalVote = {
  direction: string; probability_up: number | null; bar_open_time_ms: number;
  horizon_bars: number | null; accuracy_pct: number | null; scored: number;
};
export type MySignal = {
  id: string; symbol: string; interval: string; direction: string; status: string;
  created_at_ms: number; ended_at_ms?: number | null;
  entry_price: number; sl_price: number; tp1_price: number; tp2_price: number; atr: number;
  risk_reward_tp1: number; risk_reward_tp2: number; tp1_hit: boolean;
  one_model: boolean; strong: boolean; admitted_count: number;
  votes_for: number; votes_against: number; votes: Record<string, MySignalVote>;
  current_price?: number | null; result_gross_pct?: number | null; result_net_pct?: number | null;
  result_updated_ms?: number | null;
  events?: {at_ms: number; status: string}[];
};
export type MySignalsReport = {
  signals: MySignal[]; history: MySignal[]; active_count: number; history_total: number;
  updated_at_ms: number | null; gate_ready: boolean;
  min_accuracy_pct: number; gate_min_scored: number;
  assumptions: {
    sl_atr_mult: number; tp1_atr_mult: number; tp2_atr_mult: number;
    expiry_bars: number; fee_roundtrip_pct: number; slippage_per_side_pct: number;
  };
};
export type SignalNotifyType = 'new' | 'strong' | 'strengthened' | 'weakened' | 'invalidated' | 'tp' | 'sl' | 'completed';
export type SignalSettings = {
  min_accuracy_pct: number;
  notifications: {enabled: boolean; sound: boolean; types: Record<SignalNotifyType, boolean>};
  gate_min_scored: number; intervals: string[];
};
export type SignalVotingVote = {
  direction: string; probability_up: number | null; bar_open_time_ms: number;
  horizon_bars: number | null; fresh: boolean; counts: boolean;
};
export type SignalVotingRow = {
  strategy: string; accuracy_pct: number | null; scored: number; correct: number;
  admitted: boolean; reason: string; vote: SignalVotingVote | null;
};
export type SignalVotingReport = {
  symbol: string; interval: string; rows: SignalVotingRow[]; gate_ready: boolean;
  admitted_count: number; min_accuracy_pct: number; gate_min_scored: number;
};
// 0.5.0: лімітні ордери гаманця (стояння → maker-виконання за лімітною ціною).
export type LimitOrder = {
  id: string; symbol: string; side: string; limit_price: string;
  amount_usdt: string | null; quantity: string | null;
  status: string; created_at: string; updated_at: string;
  fill_price: string | null; fill_quantity: string | null;
  fill_key: string | null; reason: string; mode: string;
};
export type LimitOrdersReport = { orders: LimitOrder[]; mode: string };
export type LimitOrderEvaluation = {
  executed: { order: LimitOrder; trade: PaperTradeResult }[];
  failed: { id: string; symbol: string; detail: string }[];
  rejected: { order: LimitOrder; detail: string }[];
  mode: string;
};
export const api = {
  health: () => get<{status:string;version:string;trading_mode:string}>('/api/health'),
  systemSelfcheck: (force = false) => get<SelfCheckReport>(`/api/system/selfcheck${force ? '?force=1' : ''}`),
  systemStorage: () => get<StorageReport>('/api/system/storage'),
  systemStorageCleanup: (body: {apply?: boolean; include_unpinned_parquet?: boolean}) =>
    post<StorageReport>('/api/system/storage/cleanup', body),
  system: () => get<SystemStatus>('/api/system/status'),
  systemResources: () => get<ResourceProfileInfo>('/api/system/resources'),
  systemResourcesSettings: (profile: string) =>
    post<ResourceProfileInfo>('/api/system/resources/settings', {profile}),
  instrumentsStatus: () => get<InstrumentRegistryStatus>('/api/system/instruments/status'),
  instrumentsSync: () => post<InstrumentSyncResult>('/api/system/instruments/sync', {}),
  instrumentInfo: (symbol: string) =>
    get<InstrumentInfo>(`/api/system/instruments/${encodeURIComponent(symbol)}`),
  symbols: () => get<{symbols:string[]}>('/api/market/symbols'),
  prices: () => get<PriceSnapshot>('/api/market/prices'),
  marketUniverseTickers: () => get<UniverseTickers>('/api/market/universe-tickers'),
  marketScanner: (period: ScannerPeriod, refresh = false) =>
    get<ScannerReport>(`/api/market/scanner?period=${period}${refresh ? '&refresh=true' : ''}`),
  candles: (symbol:string, interval:string) => get<CandleSnapshot>(`/api/market/candles/${symbol}?interval=${interval}&limit=90`),
  walletStatus: () => get<WalletStatus>('/api/wallet/status'),
  walletTopup: (amountUsdt: string, idempotencyKey: string) =>
    post<WalletStatus>('/api/wallet/topup', {amount_usdt: amountUsdt, idempotency_key: idempotencyKey}),
  walletReset: (confirm: boolean, idempotencyKey: string) =>
    post<WalletStatus>('/api/wallet/reset', {confirm, idempotency_key: idempotencyKey}),
  feeSettings: () => get<FeeSettings>('/api/wallet/fee-settings'),
  setFeeSettings: (mode: string) => post<FeeSettings>('/api/wallet/fee-settings', {mode}),
  walletSnapshots: () => get<WalletSnapshots>('/api/wallet/snapshots'),
  walletEnvironments: () => get<EnvironmentsReport>('/api/wallet/environments'),
  walletOrders: () => get<WalletOrdersReport>('/api/wallet/orders'),
  walletEnvironmentInitialize: (env: string, amount: string) =>
    post<EnvironmentsReport>(`/api/wallet/environments/${env}/initialize`, {amount}),
  walletRestore: (snapshot:string) => post<WalletRestoreResult>('/api/wallet/restore', {snapshot}),
  walletTrades: () => get<TradeHistory>('/api/wallet/trades'),
  walletInitialize: (amountUsdt:string) => post<WalletStatus>('/api/wallet/initialize', {amount_usdt: amountUsdt}),
  walletBuy: (symbol:string, amountUsdt:string, idempotencyKey:string, stopLossPrice?:string, takeProfitPrice?:string) =>
    post<PaperTradeResult>('/api/wallet/trades/buy', {
      symbol, amount_usdt: amountUsdt, idempotency_key: idempotencyKey,
      ...(stopLossPrice ? {stop_loss_price: stopLossPrice} : {}),
      ...(takeProfitPrice ? {take_profit_price: takeProfitPrice} : {}),
    }),
  walletSell: (symbol:string, quantity:string, idempotencyKey:string) =>
    post<PaperTradeResult>('/api/wallet/trades/sell', {symbol, quantity, idempotency_key: idempotencyKey}),
  walletLimitOrders: () => get<LimitOrdersReport>('/api/wallet/limit-orders'),
  walletLimitOrderCreate: (body: {symbol: string; side: string; limit_price: string; amount_usdt?: string; quantity?: string}) =>
    post<LimitOrder>('/api/wallet/limit-orders', body),
  walletLimitOrderCancel: (orderId: string) =>
    post<LimitOrder>(`/api/wallet/limit-orders/${orderId}/cancel`, {}),
  walletLimitOrdersEvaluate: () => post<LimitOrderEvaluation>('/api/wallet/limit-orders/evaluate', {}),
  notifications: (afterId: number, limit?: number) =>
    get<NotificationsReport>(`/api/notifications?after_id=${afterId}${limit ? `&limit=${limit}` : ''}`),
  notificationsTest: () => post<NotificationItem>('/api/notifications/test', {}),
  riskStatus: () => get<RiskStatus>('/api/risk/status'),
  riskSettings: (riskPerTradePct:string, dailyLossLimitPct:string, maxDrawdownPct:string, maxPositions:number, minQuoteVolume24h:string, correlationThreshold:string, maxCorrelatedPositions:number) =>
    post<RiskStatus>('/api/risk/settings', {risk_per_trade_pct: riskPerTradePct, daily_loss_limit_pct: dailyLossLimitPct, max_drawdown_pct: maxDrawdownPct, max_positions: maxPositions, min_quote_volume_24h: minQuoteVolume24h, correlation_threshold: correlationThreshold, max_correlated_positions: maxCorrelatedPositions}),
  riskEmergency: async <T>(action:string) => post<T>('/api/risk/emergency', {action}),
  protectiveStatus: () => get<ProtectiveStatus>('/api/protective/status'),
  protectivePlace: (symbol:string, stopLossPrice:string|null, takeProfitPrice:string|null) =>
    post<ProtectiveStatus>('/api/protective/orders', {
      symbol,
      ...(stopLossPrice ? {stop_loss_price: stopLossPrice} : {}),
      ...(takeProfitPrice ? {take_profit_price: takeProfitPrice} : {}),
    }),
  protectiveCancel: (symbol:string) => post<{symbol:string;removed:boolean;mode:string}>('/api/protective/cancel', {symbol}),
  protectiveEvaluate: () => post<ProtectiveEvaluateResult>('/api/protective/evaluate', {}),
  universe: () => get<Universe>('/api/market/universe'),
  price: (symbol:string) => get<Price>(`/api/market/prices/${encodeURIComponent(symbol)}`),
  historyStatus: () => get<HistoryStatus>('/api/history/status'),
  historyBackfill: (symbol:string, interval:string) =>
    post<HistoryBackfillResult>('/api/history/backfill', {symbol, interval}),
  historyParquetStatus: () => get<HistoryParquetStatus>('/api/history/parquet/status'),
  historyDatasetStatus: () => get<HistoryDatasetStatus>('/api/history/dataset/status'),
  predictionJournalStatus: () => get<PredictionJournalStatus>('/api/predictions/status'),
  coinStatistics: () => get<CoinStatistics>('/api/statistics/coins'),
  predictionsList: (limit=100) => get<PredictionListReport>(`/api/predictions/list?limit=${limit}`),
  predictionsArena: () => get<ModelArenaReport>('/api/predictions/arena'),
  predictionsJoint: () => get<JointReport>('/api/predictions/joint'),
  predictionsExperiments: () => get<ExperimentRegistryReport>('/api/predictions/experiments'),
  paperCycleStatus: () => get<PaperCycleStatus>('/api/paper-cycle/status'),
  paperCycleSettings: (settings: PaperCycleSettings) =>
    post<{ settings: PaperCycleSettings; mode: string }>('/api/paper-cycle/settings', settings),
  paperCycleRunOnce: () =>
    post<{ summary: { enabled: boolean; decisions: number; skipped: number; skipped_stale?: number; error?: string }; state: PaperCycleState; mode: string }>(
      '/api/paper-cycle/run-once', {}),
  recoveryStatus: () => get<RecoveryStatus>('/api/recovery/status'),
  recoveryReconcile: () => post<RecoveryStatus>('/api/recovery/reconcile', {}),
  historyDatasetBuild: (symbol:string, interval:string) =>
    post<DatasetReport>('/api/history/dataset', {symbol, interval, as_of: null}),
  historyBaselines: (symbol:string, interval:string, horizon=5, folds=0) =>
    post<BaselineReport>('/api/history/baselines',
      folds > 0 ? {symbol, interval, horizon, folds} : {symbol, interval, horizon}),
  historyHorizonComparison: (symbol:string, interval:string, folds=5) =>
    post<BaselineHorizonComparisonReport>('/api/history/baselines',
      {symbol, interval, horizon: 5, folds, compare_horizons: true}),
  historyTripleBarrier: (symbol:string, interval:string) =>
    post<TripleBarrierReport>('/api/history/baselines',
      {symbol, interval, horizon: 5, triple_barrier: true}),
  historyPerBarPredictions: (symbol:string, interval:string, horizon=5) =>
    post<PerBarPredictionsReport>('/api/history/baselines',
      {symbol, interval, horizon, per_bar_predictions: true}),
  historyPerBarAll: (interval:string, horizon=5) =>
    post<PerBarBulkStatus>('/api/history/per-bar-all', {interval, horizon}),
  historyPerBarAllStatus: () => get<PerBarBulkStatus>('/api/history/per-bar-all/status'),
  historyPerBarAllCancel: () => post<PerBarBulkStatus>('/api/history/per-bar-all/cancel', {}),
  historyLivePredictions: (symbol:string, interval:string, horizon=5) =>
    post<LivePredictionsReport>('/api/history/baselines',
      {symbol, interval, horizon, live_predictions: true}),
  historyLiveFromHistory: (symbol:string, interval:string, horizon=5) =>
    post<LivePredictionsReport>('/api/history/baselines',
      {symbol, interval, horizon, live_history: true}),
  historyTripleBarrierModel: (symbol:string, interval:string) =>
    post<TripleBarrierModelReport>('/api/history/baselines',
      {symbol, interval, horizon: 5, triple_barrier_model: true}),
  historyBacktest: (symbol:string, interval:string, strategy='momentum', barriers?: {stopLossPct?: number; takeProfitPct?: number}) =>
    post<BacktestReport>('/api/history/baselines',
      {symbol, interval, horizon: 5, backtest: true, backtest_strategy: strategy,
        ...(barriers?.stopLossPct !== undefined ? {backtest_stop_loss_pct: barriers.stopLossPct} : {}),
        ...(barriers?.takeProfitPct !== undefined ? {backtest_take_profit_pct: barriers.takeProfitPct} : {})}),
  historyBacktestModel: (symbol:string, interval:string, modelKind='logistic', horizon=5, barriers?: {stopLossPct?: number; takeProfitPct?: number}) =>
    post<BacktestReport>('/api/history/baselines',
      {symbol, interval, horizon, backtest_model: true, backtest_model_kind: modelKind,
        ...(barriers?.stopLossPct !== undefined ? {backtest_stop_loss_pct: barriers.stopLossPct} : {}),
        ...(barriers?.takeProfitPct !== undefined ? {backtest_take_profit_pct: barriers.takeProfitPct} : {})}),
  labRace: (symbol:string, interval:string, budgetUsdt=10000, horizon=5) =>
    post<LabRaceReport>('/api/lab/race', {symbol, interval, budget_usdt: budgetUsdt, horizon}),
  topSignals: (interval:string, limit=8) =>
    post<TopSignalsReport>('/api/signals/top', {interval, limit}),
  mySignals: () => get<MySignalsReport>('/api/signals'),
  signalSettings: () => get<SignalSettings>('/api/signals/settings'),
  saveSignalSettings: (body: {
    min_accuracy_pct?: number;
    notifications?: {enabled?: boolean; sound?: boolean; types?: Partial<Record<SignalNotifyType, boolean>>};
  }) => post<SignalSettings>('/api/signals/settings', body),
  signalVoting: (symbol: string, interval: string) =>
    get<SignalVotingReport>(`/api/signals/voting?symbol=${symbol}&interval=${interval}`),
  historyParquetExport: (symbol:string, interval:string) =>
    post<HistoryParquetExportResult>('/api/history/parquet', {symbol, interval}),
};
export function fmt(value: string | number | null | undefined, digits=2) {
  if (value === null || value === undefined || value === '') return '—';
  const n = Number(value);
  return Number.isFinite(n) ? n.toLocaleString('en-US', {maximumFractionDigits: digits, minimumFractionDigits: digits}) : '—';
}
