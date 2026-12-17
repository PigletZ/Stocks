import axios from 'axios'

export const api = axios.create({
  baseURL: import.meta.env.VITE_API_BASE_URL || '/api',
  timeout: 30000,
})

const TOKEN_KEY = 'stocks_auth_token'

// 请求拦截器：自动附带登录 token
api.interceptors.request.use((config) => {
  const token = localStorage.getItem(TOKEN_KEY)
  if (token) {
    config.headers = config.headers || {}
    config.headers.Authorization = `Bearer ${token}`
  }
  return config
})

// 响应拦截器：401（未登录/过期）时清除登录态并跳转登录页
api.interceptors.response.use(
  (res) => {
    if (res.config.method && ['post','put','delete'].includes(res.config.method.toLowerCase()) &&
        /^\/(review|short-term|journal|watchlist|notifications\/revisions)(\/|$)/.test(res.config.url || '')) {
      window.dispatchEvent(new Event('stocks:notifications-changed'))
    }
    return res
  },
  (error) => {
    if (error.response?.status === 401) {
      localStorage.removeItem(TOKEN_KEY)
      localStorage.removeItem('stocks_auth_exp')
      localStorage.removeItem('stocks_auth_user')
      if (window.location.pathname !== '/login') {
        const redirect = encodeURIComponent(
          window.location.pathname + window.location.search
        )
        window.location.href = `/login?redirect=${redirect}`
      }
    }
    return Promise.reject(error)
  }
)

export interface Stock {
  id?: number
  code: string
  name: string
  market: string
  exchange: string
  industry?: string
  list_date?: string
}

export interface Bar {
  id?: number
  stock_code: string
  timestamp: string
  interval: string
  open: number
  high: number
  low: number
  close: number
  volume: number
  adjusted: boolean
  volume_basis?: 'shares'|'converted'|'unknown'
}

export interface StockListItem {
  code: string
  name: string
  exchange: string
  industry?: string
  list_date?: string
  quote_date?: string
  close?: number
  change_pct?: number
  amount?: number
  turnover_rate?: number
  turnover_rate_f?: number
  float_mv?: number
  total_mv?: number
  pe?: number
  pe_ttm?: number
  pb?: number
  ps?: number
  ps_ttm?: number
  dv_ratio?: number
  dv_ttm?: number
}

export interface PaginatedStockList {
  items: StockListItem[]
  total: number
  page: number
  page_size: number
}

export interface WatchlistPosition {
  quantity: number
  cost_price: number
  source: 'journal' | 'manual'
  unrealized_pnl: number | null
  unrealized_pct: number | null
  realized_pnl: number | null
}

export interface WatchlistItem {
  code: string
  name: string
  exchange: string
  group_id: number
  sort_order: number
  industry?: string
  quote_date?: string
  close?: number
  change_pct?: number
  amount?: number
  turnover_rate?: number
  float_mv?: number
  total_mv?: number
  pe?: number
  pb?: number
  position?: WatchlistPosition | null
}

export interface WatchlistGroup {
  id: number
  name: string
  sort_order: number
  stocks: WatchlistItem[]
}

export async function fetchStockList(
  search?: string,
  industry?: string,
  page = 1,
  page_size = 50,
  sort_by = 'code',
  sort_order: 'asc' | 'desc' = 'asc',
  signal?: AbortSignal,
): Promise<PaginatedStockList> {
  const { data } = await api.get('/stocks', {
    params: { search, industry, page, page_size, sort_by, sort_order },
    signal,
  })
  return data
}

export async function fetchStock(code: string): Promise<StockListItem> {
  const { data } = await api.get(`/stocks/${code}`)
  return data
}

export async function fetchIndustries(): Promise<string[]> {
  const { data } = await api.get('/stocks/industries')
  return data
}

export async function syncStockList(): Promise<{ created: number; updated: number; total: number }> {
  const { data } = await api.post('/stocks/sync')
  return data
}

export async function syncDailyQuotes(trade_date?: string): Promise<{ date: string; count: number }> {
  const { data } = await api.post('/stocks/quotes/sync', null, {
    params: trade_date ? { trade_date } : undefined,
  })
  return data
}

export async function fetchStockCount(): Promise<{ count: number }> {
  const { data } = await api.get('/stocks/meta/count')
  return data
}

export async function syncBars(code: string, interval: string, start?: string, end?: string): Promise<{ count: number }> {
  const { data } = await api.post(`/bars/${code}/sync`, null, {
    params: { interval, start, end },
  })
  return data
}

export interface IndexSpot {
  code: string
  name: string
  price: number
  change: number
  change_pct: number
}

export interface MarketSummary {
  up: number
  down: number
  flat: number
  total: number
  limit_up: number
  limit_down: number
  opened_limit: number
  total_turnover: number
}

export interface RecentViewItem {
  code: string
  name: string
  exchange: string
  viewed_at: string
}

export async function fetchIndices(): Promise<IndexSpot[]> {
  const { data } = await api.get('/overview/indices')
  return data
}

export async function fetchMarketSummary(): Promise<MarketSummary> {
  const { data } = await api.get('/overview/market-summary')
  return data
}

export interface MarketHistoryItem {
  date: string
  up: number
  down: number
  flat: number
  total: number
  limit_up: number
  limit_down: number
  opened_limit: number
  total_turnover: number
}

export async function fetchMarketHistory(start?: string, end?: string): Promise<MarketHistoryItem[]> {
  const { data } = await api.get('/overview/market-history', {
    params: { start, end },
  })
  return data
}

export interface DailyOverview {
  date: string
  indices: IndexSpot[]
  market_stats: MarketSummary
}

export interface DashboardSnapshot {
  date: string
  up: number | null
  down: number | null
  flat: number | null
  total: number | null
  up_ratio: number | null
  total_turnover: number | null
  limit_up: number
  limit_down: number
  opened_limit: number
  break_rate: number | null
}

export interface DashboardSector extends SectorDailyItem {
  rank: number
  rank_change: number | null
}

export interface OverviewDashboard {
  date: string
  latest_date: string | null
  available_dates: string[]
  status: 'ready' | 'partial' | 'missing'
  updated_at: string | null
  current: DashboardSnapshot | null
  previous: DashboardSnapshot | null
  history: DashboardSnapshot[]
  turnover_average: number | null
  turnover_average_days: number
  indices: IndexSpot[]
  short_term: {
    ready: boolean
    first_board: number | null
    second_board: number | null
    higher_board: number | null
    max_board: number | null
    leaders: { code: string; name: string; boards: number }[]
    previous_count: number | null
    promoted: number | null
    promote_rate: number | null
    avg_pct: number | null
    quote_samples: number
  }
  sectors: { industry: DashboardSector[]; concept: DashboardSector[] }
}

export async function fetchOverviewDashboard(date?: string, signal?: AbortSignal): Promise<OverviewDashboard> {
  const { data } = await api.get('/overview/dashboard', { params: { date }, signal })
  return data
}

export async function fetchDailyOverview(date?: string): Promise<DailyOverview> {
  const { data } = await api.get('/overview/daily-overview', {
    params: date ? { date } : undefined,
  })
  return data
}

export async function fetchTradeDates(start?: string, end?: string): Promise<string[]> {
  const { data } = await api.get('/overview/trade-dates', {
    params: { start, end },
  })
  return data
}

export interface RealtimeOverview {
  indices: IndexSpot[]
  market_stats: MarketSummary
  top_gainers: StockMover[]
  top_losers: StockMover[]
  industry_sectors: SectorDailyItem[]
  concept_sectors: SectorDailyItem[]
  speed_5min_up: SpeedRankingItem[]
  speed_5min_down: SpeedRankingItem[]
  speed_15min_up: SpeedRankingItem[]
  speed_15min_down: SpeedRankingItem[]
}

export interface StockMover {
  代码: string
  名称: string
  最新价: number
  涨跌幅: number
  成交额?: number
}

export interface SectorDailyItem {
  sector_code: string
  sector_name: string
  change_pct: number
  volume: number
}

export type SectorRankingDaily = {
  industry: SectorDailyItem[]
  concept: SectorDailyItem[]
}

export interface SpeedRankingItem {
  代码: string
  名称: string
  最新价: number
  涨跌幅: number
  speed_value: number
  speed_label: string
}

export interface LimitStock {
  代码: string
  名称: string
  最新价: number
  涨跌幅: number
  成交额: number
  封单比: number
  换手率: number
  流通值: number
  总市值: number
  首封时间: string | null
  封住时间: string | null
  开板次数: number
  涨停分析?: string
  跌停分析?: string
  几天几板: number
}

export interface LimitStockResponse {
  total: number
  items: LimitStock[]
}

export interface DragonTigerItem {
  代码: string
  名称: string
  上榜日: string
  收盘价: number
  涨跌幅: number
  龙虎榜净买额: number
  上榜原因: string
}

export async function fetchRealtimeOverview(): Promise<RealtimeOverview> {
  const { data } = await api.get('/overview/realtime')
  return data
}

export async function fetchLimitUpStocks(
  date?: string,
  sortBy: string = 'pct_chg',
  order: 'asc' | 'desc' = 'desc',
  offset = 0,
  limit = 20,
): Promise<LimitStockResponse> {
  const { data } = await api.get('/overview/limit-up', {
    params: { date, sort_by: sortBy, order, offset, limit },
  })
  return data
}

export async function fetchLimitDownStocks(
  date?: string,
  sortBy: string = 'pct_chg',
  order: 'asc' | 'desc' = 'asc',
  offset = 0,
  limit = 20,
): Promise<LimitStockResponse> {
  const { data } = await api.get('/overview/limit-down', {
    params: { date, sort_by: sortBy, order, offset, limit },
  })
  return data
}

export async function fetchOpenedLimitStocks(
  date?: string,
  sortBy: string = 'pct_chg',
  order: 'asc' | 'desc' = 'desc',
  offset = 0,
  limit = 20,
): Promise<LimitStockResponse> {
  const { data } = await api.get('/overview/opened-limit', {
    params: { date, sort_by: sortBy, order, offset, limit },
  })
  return data
}

export interface DragonTigerResponse {
  total: number
  items: DragonTigerItem[]
}

export async function fetchDragonTiger(
  date?: string,
  sortBy: 'change_pct' | 'net_amount' | 'trade_date' = 'net_amount',
  order: 'asc' | 'desc' = 'desc',
  offset = 0,
  limit = 20,
): Promise<DragonTigerResponse> {
  const { data } = await api.get('/overview/dragon-tiger', {
    params: { date, sort_by: sortBy, order, offset, limit },
  })
  return data
}

export interface TopGainerItem {
  rank: number
  code: string
  name: string
  close: number
  gain: number
  amount: number
  turnover_rate: number
  industry: string
}

export interface TopGainersResponse {
  target_date: string
  effective_date: string
  five_day: TopGainerItem[]
  ten_day: TopGainerItem[]
  twenty_day: TopGainerItem[]
  price_basis?: 'adjusted'; warnings?: string[]; factor_coverage?: Record<string,{valid:number;total:number}>
}

export async function fetchTopGainers(date?: string): Promise<TopGainersResponse> {
  const { data } = await api.get('/overview/top-gainers', {
    params: date ? { date } : undefined,
  })
  return data
}

export interface EtfItem {
  code: string
  name: string
  management: string
  fund_type: string
  benchmark: string
  category: string
  close: number | null
  change_pct: number | null
  amount: number | null
}

export interface EtfObservation {
  code: string; name: string; category: string; benchmark: string; management: string
  close: number; amount: number; change_pct: number | null
  gain_2: number | null; gain_5: number | null; gain_10: number | null; gain_20: number | null
  raw_gain_2: number | null; raw_gain_5: number | null; raw_gain_10: number | null; raw_gain_20: number | null
  state: string
}
export interface EtfDirection {
  category: string; count: number; samples_5: number; positive_5: number
  median_5: number | null; median_20: number | null; representative: string; amount: number
}
export interface EtfDashboard {
  target_date: string; effective_date: string; base_dates: Record<string, string | null>
  min_amount: number; quoted_count: number; items: EtfObservation[]; directions: EtfDirection[]; missing_windows: number[]
  cache_fallbacks: { resource: string; fetched_at: string }[]
  price_basis:'adjusted'; basis_label:string; factor_coverage:Record<string,{valid:number;total:number}>
}
export async function fetchEtfDashboard(date: string, minAmount: number, signal?: AbortSignal): Promise<EtfDashboard> {
  const { data } = await api.get('/etfs/dashboard', { params: { date, min_amount: minAmount }, signal, timeout: 120000 })
  return data
}

export interface EtfListResponse {
  total: number
  items: EtfItem[]
  effective_date: string | null
}

export async function fetchEtfList(
  sortBy: string = 'change_pct',
  order: 'asc' | 'desc' = 'desc',
  offset = 0,
  limit = 50,
  category = '',
): Promise<EtfListResponse> {
  const { data } = await api.get('/etfs/list', {
    params: { sort_by: sortBy, order, offset, limit, category },
  })
  return data
}

export async function fetchEtfCategories(): Promise<string[]> {
  const { data } = await api.get('/etfs/categories')
  return data
}

export interface EtfGainerItem {
  rank: number
  code: string
  name: string
  close: number
  gain: number
}

export interface EtfGainersResponse {
  target_date: string
  effective_date: string
  two_day: EtfGainerItem[]
  five_day: EtfGainerItem[]
  ten_day: EtfGainerItem[]
  twenty_day: EtfGainerItem[]
}

export async function fetchEtfGainers(date?: string, category = ''): Promise<EtfGainersResponse> {
  const { data } = await api.get('/etfs/gainers', {
    params: { date, category },
  })
  return data
}

export async function fetchSectorRanking(
  type: 'industry' | 'concept' = 'industry',
  limit = 20,
): Promise<SectorDailyItem[]> {
  const { data } = await api.get('/overview/sectors', {
    params: { type, limit },
  })
  return data
}

export async function fetchSectorRankingDaily(
  date?: string,
  type: 'all' | 'industry' | 'concept' = 'all',
  sortBy: 'change_pct' | 'volume' = 'change_pct',
  limit = 50,
): Promise<SectorRankingDaily> {
  const { data } = await api.get('/overview/sectors-daily', {
    params: { date, type, sort_by: sortBy, limit },
  })
  return data
}

export async function syncSectorRankingDaily(
  date?: string,
  type: 'all' | 'industry' | 'concept' = 'all',
): Promise<{ date: string; counts: Record<string, number> }> {
  const { data } = await api.post('/overview/sync-sectors', null, {
    params: { date, type },
  })
  return data
}

export async function fetchSpeedRanking(
  interval: string = '5min',
  direction: string = 'up',
  limit = 20,
): Promise<SpeedRankingItem[]> {
  const { data } = await api.get('/overview/speed-ranking', {
    params: { interval, direction, limit },
  })
  return data
}

export async function fetchRecentViews(limit = 10): Promise<RecentViewItem[]> {
  const { data } = await api.get('/overview/recent-views', {
    params: { limit },
  })
  return data
}

export async function recordRecentView(code: string): Promise<{ message: string }> {
  const { data } = await api.post(`/overview/recent-views/${code}`)
  return data
}

export async function fetchWatchlistPreview(limit = 6): Promise<Omit<WatchlistItem, 'sort_order'>[]> {
  const { data } = await api.get('/overview/watchlist-preview', {
    params: { limit },
  })
  return data
}

export async function fetchIndexBars(code: string, start?: string, end?: string): Promise<Bar[]> {
  const { data } = await api.get(`/overview/index-bars/${code}`, {
    params: { start, end },
  })
  return data
}

export async function syncDailyOverview(date?: string): Promise<{ date: string; indices_count: number; market_stats: MarketSummary }> {
  const { data } = await api.post('/overview/sync-daily', null, {
    params: date ? { date } : undefined,
  })
  return data
}

export async function fetchWatchlistGroups(): Promise<WatchlistGroup[]> {
  const { data } = await api.get('/watchlist/groups')
  return data
}

export async function createWatchlistGroup(name: string, sort_order = 0): Promise<WatchlistGroup> {
  const { data } = await api.post('/watchlist/groups', null, {
    params: { name, sort_order },
  })
  return data
}

export async function renameWatchlistGroup(id: number, name: string): Promise<WatchlistGroup> {
  const { data } = await api.put(`/watchlist/groups/${id}`, null, {
    params: { name },
  })
  return data
}

export async function deleteWatchlistGroup(id: number): Promise<{ message: string }> {
  const { data } = await api.delete(`/watchlist/groups/${id}`)
  return data
}

export interface StrategyIndexConfirmation {
  rechecked?: boolean
  code: string
  name: string
  date: string
  status: 'aligned' | 'inactive' | 'unknown'
  valid_days: number
  required_days: number
  change_pct: number | null
  average_distance_pct: number | null
  excess_pct: number | null
}

export interface StrategyPeerBoard {
  board: 'chinext' | 'star' | 'beijing'
  pool: number
  evaluated: number
  matches: number
  examples: {
    code: string; name: string; daily_change_pct: number; amount_multiple: number; amount: number
    index_confirmation: StrategyIndexConfirmation
  }[]
}

export interface StrategyMetrics {
  close: number
  daily_change_pct: number
  breakout_pct: number
  breakout_level: number
  average_distance_pct: number
  amount: number
  typical_amount: number
  amount_multiple: number
}

export interface StrategyCandidate extends StrategyMetrics {
  rank: number
  code: string
  name: string
  industry: string | null
  watched: boolean
  peer_evidence: StrategyPeerBoard[] | null
  index_confirmation: StrategyIndexConfirmation
}

export interface StrategyDiscovery {
  snapshot_at?: string
  strategy: string
  rule_version: number
  status: 'ready' | 'calendar_missing' | 'window_missing' | 'session_open' | 'non_trading_day' | 'quotes_missing' | 'history_missing'
  date: string | null
  latest_closed: string | null
  latest_available: string | null
  dates: string[]
  page: number
  pages: number
  total: number | null
  view: StrategyView
  counts: Record<StrategyView, number> | null
  peer_min_amount: number
  index_rules: { baseline_days: number; min_index_change_pct: number; min_excess_pct: number }
  coverage: { universe: number; quoted: number; liquid: number; evaluated: number; window_start: string; window_end: string } | null
  rules: {
    history_days: number; breakout_days: number; amount_days: number; min_change_pct: number; max_change_pct: number; near_min_change_pct: number
    min_amount: number; min_amount_multiple: number; max_average_distance_pct: number
  }
  items: StrategyCandidate[]
}

export type StrategyView = 'candidate' | 'near' | 'extended'
export type StrategyCheck = 'daily_change' | 'breakout' | 'amount' | 'relative_amount' | 'average_distance'
export interface StrategyDiagnosisDay {
  date: string
  rule_version: number
  rules: StrategyDiscovery['rules']
  state: StrategyView | 'not_matched' | 'data_missing' | 'out_of_universe'
  scope_issue: string | null
  metrics: StrategyMetrics | null
  checks: Record<StrategyCheck, boolean> | null
}

export interface StrategyDiagnosis {
  status: 'ready' | 'calendar_missing' | 'window_missing' | 'session_open' | 'non_trading_day'
  date: string | null
  stock: { code: string; name: string; industry: string | null }
  rules: StrategyDiscovery['rules']
  history: StrategyDiagnosisDay[]
  index_confirmation: StrategyIndexConfirmation | null
}

export async function fetchStrategyDiscovery(date: string | undefined, page: number, signal?: AbortSignal, view: StrategyView = 'candidate'): Promise<StrategyDiscovery> {
  return (await api.get('/strategies/volume-price-strength', { params: { date, page, view }, signal })).data
}

export type ShortArchiveCohort = 'top5' | 'top10' | 'rank6_10' | 'after10' | 'all' | 'index_aligned' | 'index_inactive'
  | 'index_unknown' | 'peer_confirmed' | 'peer_unconfirmed' | 'peer_unknown'
export interface ShortArchiveMetrics {
  total: number; days: number; simulated: number; pending: number; locked: number; exit_locked: number
  unavailable: number; net_excess_pct: number | null; drawdown_pct: number | null; better_days: number
}
export interface PortfolioIssue {
  group: 'top5' | 'rank6_10' | 'benchmark'
  code: string | null
  phase: 'entry' | 'exit' | 'mark'
  fields: ('fill' | 'limit' | 'close' | 'indices')[]
}
interface PortfolioRevision {
  number: number
  recorded_at: string
  replaced_at: string
  reason: 'comparison_added' | 'data_rechecked' | 'earlier_day_rechecked' | 'source_corrected'
  top5: Pick<PortfolioDay, 'equity' | 'buys' | 'sells'>
  rank6_10: Pick<PortfolioDay, 'equity' | 'buys' | 'sells'> | null
  issues: PortfolioIssue[]
}
export interface PortfolioDay {
  date: string; equity: number; invested_pct: number; drawdown_pct: number; positions: number
  stale: number; cash_pct: number; buys: number; sells: number
  events: { code: string; action: string; price?: number; cash_change?: number; official?: boolean; phase?: string }[]
}
interface PortfolioSummary {
  slots: number; started_on: string | null; net_return_pct: number | null; max_drawdown_pct: number | null
  totals: Record<'buys' | 'sells' | 'buy_locked' | 'exit_delayed' | 'unavailable' | 'repeated' | 'full', number>
}
export interface ShortPortfolio extends PortfolioSummary {
  through: string
  first_pending: string | null
  delayed_positions: Partial<Record<'top5' | 'rank6_10', {
    code: string; name: string; reason: 'exit_locked' | 'exit_suspended' | 'unavailable'; official: boolean
    sessions: number; weight_pct: number; mark_price: number; mark_on: string | null; mark_source: 'open' | 'close' | null
  }[]>>
  days: (PortfolioDay & { issues: PortfolioIssue[]; source_revisions: number[]; revisions: PortfolioRevision[] })[]
  comparison: {
    rank6_10: PortfolioSummary & { days: PortfolioDay[] }
    benchmark: Pick<PortfolioSummary, 'net_return_pct' | 'max_drawdown_pct'> & { days: { date: string; equity: number | null }[] }
  } | null
}
export interface ShortArchiveReport {
  partitions?: Record<string,ShortArchiveMetrics>
  rolling?: {window:number;state:string;available?:number;excess?:number;drawdown?:number;streak?:number}[]
  rechecked?: Partial<Record<'aligned' | 'inactive', ShortArchiveMetrics>>
  archive_days: number; from: string | null; through: string | null; as_of: string
  horizon: number; cost_pct: number; groups: Partial<Record<ShortArchiveCohort, ShortArchiveMetrics>>
  calendar: { date: string; state: 'frozen' | 'closed' | 'unknown' | 'pending' | 'retry' | 'missing'; note: string; checked_at: string | null }[]
  comparisons: { against: 'rank6_10' | 'after10'; days: number; difference_pct: number | null }[]
  scenarios: (ShortArchiveMetrics & { id: 'low' | 'base' | 'stress'; fee_pct: number; slippage_pct: number })[]
  limit_coverage: { known: number; attempted: number }
  portfolio: ShortPortfolio | null
}
export async function fetchShortArchiveOutcomes(date?: string, signal?: AbortSignal): Promise<ShortArchiveReport> {
  return (await api.get('/strategies/volume-price-strength/archived-outcomes', { params: { date }, timeout: 30000, signal })).data
}

export async function fetchStrategyDiagnosis(code: string, date?: string, signal?: AbortSignal): Promise<StrategyDiagnosis> {
  return (await api.get('/strategies/volume-price-strength/diagnose', { params: { code, date }, signal })).data
}

export interface ValueStrategyRow {
  rank: number
  value_rank: number
  code: string
  name: string
  industry: string
  close: number
  market_cap: number
  pe_ttm: number
  normalized_pe: number
  peer_pe: number
  peer_count: number
  discount: number
  annual_adjusted: number[]
  adjusted_ttm: number
  normalized_profit: number
  operating_cash_ttm: number
  cash_coverage: number
  capex_ttm: number | null
  debt_ratio: number
  other_profit_ratio: number
  adjusted_yoy: number | null
  announced_on: string
}
export interface ValueRepairRow {
  code: string
  name: string
  industry: string
  status: 'started' | 'confirmed' | 'tracking' | 'risk' | 'insufficient'
  first_signal: string | null
  confirmed_on: string | null
  notify_eligible?: boolean
  risk_on?: string | null
  financial_failure?: 'profit' | 'cash' | 'debt' | 'earnings_quality' | null
  entered_on: string | null
  entry_basis?: { date: string; discount: number } | null
  discount?: number | null
  ended_on?: string
  end_reason?: 'completed' | 'interrupted' | 'financial' | 'expired'
  fixed_peers?: {
    start_discount: number; current_discount: number; price_effect: number; profit_effect: number
    peer_effect: number; peer_pe_before: number; peer_pe_now: number; matched: number; total: number
  } | null
  in_value_list: boolean
  risk: 'fundamentals' | 'peer_decline' | null
  evidence: {
    from: string
    relative_return: number
    stock_return: number
    peer_return: number
    stronger_days: number
    peer_count: number
    peer_pe_before?: number
    peer_pe_now?: number
    discount_before: number
    discount_now: number
    discount_narrowing: number
    price_contribution: number
    peer_pe_change: number
    profit_change: number
  } | null
}
export interface ValueOutcomeMetrics {
  samples: number
  days: number
  pending: number
  unavailable: number
  average_excess: number | null
  underperformed: number
  average_drawdown: number | null
}
export interface ValueExecutionMetrics {
  days: number; filled: number; ready: number; pending: number; locked: number; exit_locked: number
  unavailable: number; limit_missing: number; peer_missing: number; cost_pct: number
  average_net_return: number | null; average_matched_return: number | null
  average_peer_return: number | null; average_excess: number | null
}
export interface ValueRepairOutcome extends ValueOutcomeMetrics {
  horizon: number
  confirmed: ValueOutcomeMetrics
  execution: { started: ValueExecutionMetrics; confirmed: ValueExecutionMetrics }
  study: (ValueOutcomeMetrics & { verdict: 'support' | 'caution' | 'uncertain' | 'unreviewed'; model: string | null })[]
}
export interface ValueRepairPolicy {
  threshold: number
  effective_on: string | null
  validation_date: string | null
}
export interface ValueStrategyAdvice {
  configured: boolean
  model: string | null
  selected_model: string | null
  created_at: string | null
  version: number
  priority: 'risk' | 'review' | 'watch' | null
  result: ({
    verdict: 'support' | 'caution' | 'uncertain'
  } & Record<'supporting_evidence' | 'counter_evidence' | 'uncertainties' | 'next_checks',
    { text: string; evidence_ids: string[] }[]>) | null
}
export interface ValueSnapshotVersion {
  version: number; generated_at: string; total: number | null; report_period: string | null
}
export type ValueStrategySnapshot = {
  date: string | null
  dates: string[]
  update_failed: boolean
  missing_dates: string[] | null
  gap_notes: string[]
  versions: ValueSnapshotVersion[]
} & ({ status: 'snapshot_missing' } | {
  status: 'ready'
  version: number
  report_period: string
  annual_periods: string[]
  generated_at: string
  recovered: boolean
  rules: { version: number; min_peer_count: number; min_discount: number; min_cash_coverage: number; max_debt_ratio: number; min_adjusted_profit_ratio: number; max_investment_ratio: number }
  coverage: { universe: number; market_quoted: number; quoted: number; normalized: number; qualified: number }
  total: number
  page: number
  pages: number
  items: ValueStrategyRow[]
  repair: { ready: boolean; evaluated: number; pool: number; items: ValueRepairRow[]; closed: ValueRepairRow[]; policy: ValueRepairPolicy }
})

export async function fetchValueStrategy(date: string | undefined, page: number, signal?: AbortSignal, version?: number): Promise<ValueStrategySnapshot> {
  const { data } = await api.get('/strategies/value-watch', { params: { date, page, version }, signal })
  return data
}

export type ValueDiagnosis = { stock: { code: string; name: string }; date: string | null } & (
  { status: 'snapshot_missing' } | {
    status: 'ready'; report_period: string; generated_at: string; listed: boolean; rank: number | null; version: number
    exact: boolean; reason: string
    metrics: Record<'close' | 'pe_ttm' | 'normalized_pe' | 'normalized_profit' | 'peer_pe' | 'discount' | 'operating_cash_ttm', number | null>
    checks: { label: string; actual: number | null; limit: number | null; unit: 'yuan' | 'ratio' | 'count'
      operation: 'gt' | 'min' | 'max'; passed: boolean | null }[]
  }
)
export async function fetchValueDiagnosis(code: string, date: string | undefined, signal?: AbortSignal, version?: number): Promise<ValueDiagnosis> {
  return (await api.get('/strategies/value-watch/diagnose', { params: { code, date, version }, signal })).data
}

interface ValueComparedCompany {
  rank: number | null; reason: string
  repair: { status: ValueRepairRow['status'] | null; first_signal: string | null; confirmed_on: string | null
    end_reason: NonNullable<ValueRepairRow['end_reason']> | null; risk: ValueRepairRow['risk'] }
}
export interface ValueVersionComparison {
  date: string; from_version: number; to_version: number
  before: { total: number; report_period: string }
  after: { total: number; report_period: string }
  entered: number; left: number; rank_changed: number
  entered_examples: { code: string; name: string; rank: number }[]
  left_examples: { code: string; name: string; rank: number }[]
  company: { code: string; before: ValueComparedCompany; after: ValueComparedCompany
    fields: { label: string; unit: 'price' | 'money' | 'percent' | 'multiple' | 'count' | 'text'
      before: number | string | null; after: number | string | null }[] } | null
}
export async function compareValueVersions(date: string, from: number, to: number, code?: string, signal?: AbortSignal): Promise<ValueVersionComparison> {
  return (await api.get('/strategies/value-watch/compare', { params: { date, from_version: from, to_version: to, code }, signal })).data
}

export async function fetchValueRepairOutcomes(date: string, signal?: AbortSignal): Promise<ValueRepairOutcome[]> {
  return (await api.get('/strategies/value-watch/repair/outcomes', { params: { date }, signal })).data
}

export async function fetchValueStrategyAdvice(code: string, date: string, signal?: AbortSignal, version?: number): Promise<ValueStrategyAdvice> {
  return (await api.get('/strategies/value-watch/advice', { params: { code, date, version }, signal })).data
}

export async function generateValueStrategyAdvice(code: string, date: string, signal?: AbortSignal, version?: number): Promise<ValueStrategyAdvice> {
  return (await api.post('/strategies/value-watch/advice', null, { params: { code, date, version }, timeout: 150000, signal })).data
}

export type StrategyParameter = 'min_change_pct' | 'min_amount_multiple' | 'max_average_distance_pct'
export type StrategyParameters = Record<StrategyParameter, number>
export interface StrategyRuleVersion {
  id: number
  version: number
  effective_on: string | null
  parameters: StrategyParameters
  action: 'baseline' | 'adopt' | 'rollback'
  evidence: Partial<CalibrationReport> & { restored_version?: number } | null
}
export interface CalibrationComparison {
  baseline_drawdown_pct?: number
  challenger_drawdown_pct?: number
  days: number
  baseline_samples: number
  challenger_samples: number
  baseline_excess_pct: number
  challenger_excess_pct: number
  improvement_pct: number
  better_days: number
}
export interface CalibrationTrial {
  parameters: StrategyParameters
  training: CalibrationComparison | null
  training_top5?: CalibrationComparison | null
}
export interface CalibrationReport {
  basis?: 'next_open_net'
  execution?: { days: number; picked: number; simulated: number; locked: number; unavailable: number;
    gross_close_excess_pct: number | null; net_open_excess_pct: number | null; cost_pct: number; exit_locked?: number; drawdown_pct?: number | null } | null
  id: string
  base_parameters: StrategyParameters
  status: 'coverage_missing' | 'index_missing' | 'stale_data' | 'waiting_new_samples' | 'training_weak'
    | 'validation_missing' | 'validation_weak' | 'observing_negative' | 'top5_weak' | 'recommended'
  generated_at: string
  analysis_date: string | null
  horizon: number
  training: { start: string; end: string; days: number; covered_days: number | null; index_days: number } | null
  holdout: CalibrationReport['training']
  selected: (CalibrationTrial & { validation: CalibrationComparison | null; validation_top5?: CalibrationComparison | null }) | null
  history_coverage?: { pool_days: number; required_pool_days: number; limit_days: number; required_limit_days: number
    attempted: number; verified_limits: number }
  trials: CalibrationTrial[]
  used_until?: string
  scheduled_version?: number
  effective_on?: string
  schedule_issue?: string
}
export interface StrategyCalibration {
  active: StrategyRuleVersion
  latest: StrategyRuleVersion
  versions: StrategyRuleVersion[]
  report: CalibrationReport | null
  effective_on: string | null
}
const calibrationPath = '/strategies/volume-price-strength/calibration'
export async function fetchStrategyCalibration(): Promise<StrategyCalibration> {
  return (await api.get(calibrationPath)).data
}
export async function runStrategyCalibration(): Promise<StrategyCalibration> {
  return (await api.post(calibrationPath + '/run', undefined, { timeout: 140000 })).data
}
export async function restoreStrategyCalibration(expected_id: number): Promise<StrategyRuleVersion> {
  return (await api.post(calibrationPath + '/rollback', { expected_id })).data
}

export async function addToWatchlist(code: string, groupId?: number): Promise<{ code: string; group_id: number }> {
  const { data } = await api.post(`/watchlist/${code}`, null, {
    params: { group_id: groupId },
  })
  return data
}

export async function removeFromWatchlist(code: string): Promise<{ message: string }> {
  const { data } = await api.delete(`/watchlist/${code}`)
  return data
}

export async function moveWatchlistGroup(code: string, groupId: number): Promise<{ code: string; group_id: number }> {
  const { data } = await api.put(`/watchlist/${code}/group`, null, {
    params: { group_id: groupId },
  })
  return data
}

export async function fetchBars(code: string, interval: string, start?: string, end?: string): Promise<Bar[]> {
  const { data } = await api.get(`/bars/${code}`, {
    params: { interval, start, end },
  })
  return data
}

export interface StockDailyHistoryItem {
  trade_date: string
  timestamp: string
  open: number
  high: number
  low: number
  close: number
  volume: number
  amount?: number
  change_pct?: number
  turnover_rate?: number
  turnover_rate_f?: number
  float_mv?: number
  total_mv?: number
  pe?: number
  pe_ttm?: number
  pb?: number
  ps?: number
  ps_ttm?: number
  dv_ratio?: number
  dv_ttm?: number
}

export async function fetchStockDailyHistory(
  code: string,
  start?: string,
  end?: string,
): Promise<StockDailyHistoryItem[]> {
  const { data } = await api.get(`/stocks/${code}/daily-history`, {
    params: { start, end },
  })
  return data
}

// ==================== 财务分析 ====================

export interface FinMetrics {
  net_profit_state?: string
  net_profit_qoq_state?: string
  revenue_qoq?: number | null
  net_profit_qoq?: number | null
  data_notes?: string[]
  revenue?: number | null
  revenue_yoy?: number | null
  net_profit?: number | null
  net_profit_yoy?: number | null
  gross_margin?: number | null
  net_margin?: number | null
  roe?: number | null
  roe_annualized?: number | null
  debt_ratio?: number | null
  current_ratio?: number | null
  ncf?: number | null
  ncf_ratio?: number | null
  inv_turnover?: number | null
  ar_turnover?: number | null
  asset_turnover?: number | null
  goodwill_ratio?: number | null
}

export interface FinTag {
  type: 'good' | 'risk'
  label: string
}

export interface FinStockCompare {
  tags_by_period?: Record<string, FinTag[]>
  quarter_metrics?: Record<string, FinMetrics>
  quarter_tags_by_period?: Record<string, FinTag[]>
  peers_by_period?: Record<string, FinPeers>
  quarter_peers_by_period?: Record<string, FinPeers>
  code: string
  name: string
  industry?: string | null
  periods: string[]
  metrics: Record<string, FinMetrics>
  card: FinMetrics & { period?: string | null }
  tags: FinTag[]
}

export interface FinPeers {
  industry: string
  pool: number
  cached: number
  metrics: Record<string, { samples: number; median: number | null }>
}

export interface FinRadarSeries {
  name: string
  values: (number | null)[]
}

export interface FinCompareResult {
  warnings?: string[]
  stocks: FinStockCompare[]
  radar: { dims: string[]; series: FinRadarSeries[] }
}

export interface FinStatementItem {
  field: string
  name: string
  values: (number | null)[]
  yoy: (number | null)[]
}

export interface FinStatementResult {
  warnings?: string[]
  periods: string[]
  items: FinStatementItem[]
}

export async function fetchFinancialCompare(codes: string[], signal?: AbortSignal): Promise<FinCompareResult> {
  const { data } = await api.post('/financial/compare', { codes }, { signal, timeout: 120000 })
  return data
}

export async function fetchFinancialStatements(
  code: string,
  type: 'income' | 'balance' | 'cashflow',
  signal?: AbortSignal,
): Promise<FinStatementResult> {
  const { data } = await api.get('/financial/statements', { params: { code, type }, signal, timeout: 120000 })
  return data
}

export interface FinHighlightItem {
  rank: number
  code: string
  name: string
  industry?: string | null
  good_count: number
  risk_count: number
  tags: FinTag[]
  metrics: FinMetrics & { period?: string }
}

export interface FinHighlightRank {
  date: string | null
  items: FinHighlightItem[]
}

export async function fetchFinancialHighlightRank(
  limit = 100,
  date?: string
): Promise<FinHighlightRank> {
  const { data } = await api.get('/financial/highlight-rank', {
    params: { limit, ...(date ? { date } : {}) },
  })
  return data
}

// ==================== 涨停复盘 ====================

export interface LimitLadderStock {
  code: string
  name: string
  boards: number
  up_stat?: string | null
  pct_chg?: number | null
  amount?: number | null
  fd_amount?: number | null
  first_time?: string | null
  open_times?: number | null
  float_mv?: number | null
}

export interface LimitLadderGroup {
  boards: number
  count: number
  stocks: LimitLadderStock[]
}

export interface LimitLadderResponse {
  trade_date: string | null
  ladder: LimitLadderGroup[]
  total: number
}

export async function fetchLimitLadder(date?: string, signal?: AbortSignal): Promise<LimitLadderResponse> {
  const { data } = await api.get('/review/limit-ladder', { params: { date }, signal })
  return data
}

export interface LimitPerfItem {
  code: string
  name: string
  prev_boards: number
  today_pct: number | null
  today_boards: number | null
  status: '晋级' | '炸板' | '红盘' | '绿盘' | '跌停' | '平盘' | '未知'
}

export interface LimitPerfStats {
  total: number
  promoted: number | null
  promote_rate: number | null
  opened: number | null
  limit_down: number | null
  avg_pct: number | null
}

export interface LimitPerfResponse {
  ready?: boolean
  trade_date: string | null
  prev_date: string | null
  stats: LimitPerfStats
  items: LimitPerfItem[]
}

export async function fetchLimitPerformance(date?: string, signal?: AbortSignal): Promise<LimitPerfResponse> {
  const { data } = await api.get('/review/limit-performance', { params: { date }, signal })
  return data
}

export interface ReviewObservation {
  id: number; code: string; name: string; observation_date: string; deadline: string
  reason: string; criterion: string; created_at: string; base_close: number | null; close: number | null
  price_change: number | null; verdict: string; explanation: string; verified_on: string | null; verified_at: string | null
  verification_late: boolean
  adjusted_price_change: number | null; price_basis: 'adjusted'; price_basis_label: string
}
export interface ReviewWorkbenchData {
  date: string; previous_date: string | null; available_dates: string[]; snapshot: DashboardSnapshot | null
  performance: LimitPerfResponse & {
    ready: boolean
    groups: { label: string; total: number; continued: number | null; rate: number | null }[]
    leaders: LimitPerfItem[]
    stats: LimitPerfStats & { median_pct: number | null; quote_samples: number; unknown: number }
  }
  structure: { ready: boolean; first: number | null; second: number | null; higher: number | null; highest: number | null }
  observations: ReviewObservation[]
}
export async function fetchReviewWorkbench(date?: string, signal?: AbortSignal): Promise<ReviewWorkbenchData> {
  const { data } = await api.get('/review/workbench', { params: { date, include_observations: false }, signal })
  return data
}
export interface ReviewConditionSpec { kind: 'end_change' | 'hold_change'; operator: 'ge' | 'le'; threshold_pct: string; note: string; price_basis: 'raw' | 'adjusted' }
export type StrategySourceKind = 'short' | 'value' | 'repair'
export interface ReviewStrategySource {
  kind: StrategySourceKind; code: string; name: string; date: string; recorded_at: string
  rule_version: number; rank: number | null; metrics: Record<string, number | null>
  first_signal?: string; confirmed_on?: string | null; status?: ValueRepairRow['status']
  snapshot_version?: number
}
export interface ReviewStrategyDraft {
  source: ReviewStrategySource; fingerprint: string; reason: string; criterion: string
  deadline_days: 3 | 20; existing_id: number | null
}
export async function fetchStrategyObservationDraft(kind: StrategySourceKind, code: string, date: string, signal?: AbortSignal, version?: number): Promise<ReviewStrategyDraft> {
  return (await api.get('/review/strategy-observation-draft', { params: { kind, code, date, version }, signal })).data
}
export async function createReviewObservation(body: { code: string; observation_date: string; reason: string; criterion: string; deadline: string; condition?: ReviewConditionSpec; strategy?: { kind: StrategySourceKind; fingerprint: string; version?: number } }): Promise<{id:number}> {
  const { data } = await api.post('/review/observations', body)
  return data
}
export async function verifyReviewObservation(id: number, date: string, verdict: string, explanation: string) {
  const { data } = await api.put(`/review/observations/${id}/verification`, { verdict, explanation }, { params: { date } })
  return data
}

export interface ReviewCondition {
  id: number; effective_date: string; kind: 'end_change' | 'hold_change'; operator: 'ge' | 'le'
  threshold_pct: string; note: string; created_at: string; description: string
  price_basis: 'raw' | 'adjusted'; basis_label: string
}
export interface ReviewEvaluation {
  status: 'not_configured' | 'pending' | 'met' | 'not_met' | 'unknown'; label: string; message: string
  expected_samples: number | null; valid_samples: number | null; missing_dates: string[]
  first_violation: string | null; end_date: string | null; end_change_pct: number | null
  price_basis: 'raw' | 'adjusted'; basis_label: string; missing_factor_dates: string[]
}
export interface ReviewFact { id: string; label: string; value: unknown }
export interface ReviewAuditItem { text: string; evidence_ids: string[] }
export interface ReviewAudit {
  id: number; date: string; created_at: string; model: string; stale: boolean; cached?: boolean
  historical: boolean; changes: string[]
  result: { supporting_evidence: ReviewAuditItem[]; counter_evidence: ReviewAuditItem[]; uncertainties: ReviewAuditItem[]; next_checks: ReviewAuditItem[] }
  facts: ReviewFact[]
  feedback: ReviewAuditFeedback[]
}
export interface ReviewAuditFeedback {
  id: number; audit_id: number; section: keyof ReviewAudit['result']; item_index: number
  reuse_for_audit:boolean;reused_note:string|null;correction_id:number|null;context_changed?:boolean
  rating: 'helpful' | 'misunderstood' | 'insufficient'; comment: string; date: string; created_at: string; revisions: number
}
export interface ReviewFeedbackSummary { rated_count: number; helpful: number; misunderstood: number; insufficient: number; note: string }
export interface ReviewFeedbackHistory {items:ReviewAuditFeedback[]; total:number; page:number; pages:number}
export interface ReviewAssistantEntry {
  observation_id: number; code: string; rule: ReviewCondition | null; evaluation: ReviewEvaluation; audit: ReviewAudit | null
}
export interface ReviewReminder {
  key: string; kind: string; level: 'warning' | 'attention' | 'info'; title: string; message: string
  observation_id: number; code: string; name: string; deadline: string; hidden: boolean; snooze_until: string | null
}
export interface ReviewAssistantData {
  date: string; ai: { configured: boolean; model: string | null; message: string }; entries: ReviewAssistantEntry[]
  reminders: ReviewReminder[]; active_count: number; scope_count: number; pending_count: number
  page: number; page_size: number; pages: number; total: number
  feedback_summary: ReviewFeedbackSummary
}
export async function fetchReviewAssistant(date: string, signal?: AbortSignal, options?: {page:number;include_hidden:boolean}): Promise<ReviewAssistantData> {
  const { data } = await api.get('/review/assistant', { params: { date, include_entries: false, ...options }, signal })
  return data
}
export type ReviewAuditSummary = Pick<ReviewAudit,'id'|'date'|'created_at'|'model'|'stale'|'historical'|'changes'>
export interface ReviewObservationSummary extends ReviewObservation {
  evaluation: ReviewEvaluation; rule_description: string | null; last_audit: ReviewAuditSummary | null
}
export interface ReviewObservationPage {
  date: string; items: ReviewObservationSummary[]; total: number; page: number; page_size: number; pages: number
}
export interface ReviewObservationDetail {
  observation: ReviewObservation; entry: ReviewAssistantEntry; ai: ReviewAssistantData['ai']
  strategy_source: ReviewStrategySource | null
}
export interface ReviewAuditHistory {
  items: Pick<ReviewAudit,'id'|'date'|'created_at'|'model'>[]; total: number; page: number; page_size: number; pages: number
}
export async function fetchReviewObservations(date: string, status: string, search: string, page: number, signal?: AbortSignal): Promise<ReviewObservationPage> {
  const { data } = await api.get('/review/observations', { params: { date, status, search, page, page_size: 20 }, signal })
  return data
}
export async function fetchReviewObservation(id: number, date: string, signal?: AbortSignal): Promise<ReviewObservationDetail> {
  const { data } = await api.get(`/review/observations/${id}`, { params: { date }, signal })
  return data
}
export async function fetchReviewAuditHistory(id: number, date: string, page: number, signal?: AbortSignal): Promise<ReviewAuditHistory> {
  const { data } = await api.get(`/review/observations/${id}/audits`, { params: { date, page }, signal })
  return data
}
export async function fetchSavedReviewAudit(id: number, auditId: number, date: string, signal?: AbortSignal): Promise<ReviewAudit> {
  const { data } = await api.get(`/review/observations/${id}/audits/${auditId}`, { params: { date }, signal })
  return data
}
export async function fetchReviewDeadlines(date: string, signal?: AbortSignal, horizon?: 20): Promise<{date:string;options:{days:number;date:string}[]}> {
  const { data } = await api.get('/review/deadlines', { params: { date, horizon }, signal })
  return data
}
export async function confirmReviewCondition(id: number, body: { effective_date: string; kind: string; operator: string; threshold_pct: string; note: string; price_basis: string }): Promise<ReviewCondition> {
  const { data } = await api.post(`/review/observations/${id}/conditions`, body)
  return data
}
export async function fetchReviewConditions(id: number, date: string, signal?: AbortSignal): Promise<ReviewCondition[]> {
  const { data } = await api.get(`/review/observations/${id}/conditions`, { params: { date }, signal })
  return data
}
export async function auditReviewObservation(id: number, date: string, force = false, signal?: AbortSignal): Promise<ReviewAudit> {
  const { data } = await api.post(`/review/observations/${id}/audit`, { date, force }, { timeout: 150000, signal })
  return data
}
export async function updateReviewReminder(key: string, date: string, action: 'read' | 'snooze' | 'reset', snooze_until?: string) {
  const { data } = await api.put(`/review/reminders/${key}`, { date, action, snooze_until })
  return data
}
export async function syncReviewFactors(id:number,date:string):Promise<{written_rows:number}> {
  const {data}=await api.post(`/review/observations/${id}/factors`,null,{params:{date},timeout:90000})
  return data
}
export async function saveReviewAuditFeedback(id:number,auditId:number,body:Pick<ReviewAuditFeedback,'date'|'section'|'item_index'|'rating'|'comment'>&{reuse_for_audit?:boolean}):Promise<ReviewAuditFeedback> {
  const {data}=await api.post(`/review/observations/${id}/audits/${auditId}/feedback`,body)
  return data
}
export interface ReviewCorrectionHistory {items:{id:number;active:boolean;note:string;date:string;feedback_id:number;created_at:string}[];total:number;page:number;pages:number}
export async function fetchReviewCorrectionHistory(id:number,auditId:number,date:string,section:keyof ReviewAudit['result'],item_index:number,page:number,signal?:AbortSignal):Promise<ReviewCorrectionHistory>{
  return (await api.get(`/review/observations/${id}/audits/${auditId}/corrections`,{params:{date,section,item_index,page},signal})).data
}
export async function fetchReviewAuditFeedbackHistory(id:number,auditId:number,date:string,section:keyof ReviewAudit['result'],item_index:number,page:number,signal?:AbortSignal):Promise<ReviewFeedbackHistory> {
  const {data}=await api.get(`/review/observations/${id}/audits/${auditId}/feedback`,{params:{date,section,item_index,page},signal})
  return data
}

export interface EmotionItem {
  date: string
  limit_up: number
  limit_down: number
  opened_limit: number
  break_rate: number | null
  promote_rate: number | null
  max_board: number | null
  up: number
  down: number
  total_turnover: number
}

export async function fetchEmotionSeries(start?: string, end?: string): Promise<EmotionItem[]> {
  const { data } = await api.get('/review/emotion', { params: { start, end } })
  return data
}

export async function syncReviewData(date?: string): Promise<{ trade_date: string; limit_count: number; dragon_count: number }> {
  const { data } = await api.post('/review/sync', null, { params: { date } })
  return data
}

// ==================== 复盘日志 / 交易台账 ====================

export interface ReviewNoteData {
  note_date: string
  content: string
  codes: string[]
  updated_at?: string
}

export async function fetchNote(date: string): Promise<ReviewNoteData> {
  const { data } = await api.get('/journal/note', { params: { date } })
  return data
}

export async function saveNote(date: string, content: string, codes: string[] = []): Promise<ReviewNoteData> {
  const { data } = await api.put('/journal/note', { content, codes }, { params: { date } })
  return data
}

export async function deleteNote(date: string): Promise<{ message: string }> {
  const { data } = await api.delete('/journal/note', { params: { date } })
  return data
}

export async function fetchNoteDates(year: number, month: number): Promise<{ note_dates: string[]; trade_dates: string[] }> {
  const { data } = await api.get('/journal/note-dates', { params: { year, month } })
  return data
}

export type FeeMode = 'estimated' | 'confirmed' | 'pending' | 'legacy'
export interface Rates { buy:number; sell:number; minimum:number; transfer:number; stamp:number }
export interface FeeDetails { commission:number; transfer:number; stamp:number; total:number; rates:Rates }
export async function fetchRates():Promise<Rates> { return (await api.get('/journal/fee-rates')).data }
export async function saveRates(rates:Rates):Promise<Rates> { return (await api.put('/journal/fee-rates',rates)).data }
export interface Scenario {shock:number; pnl:number; impact:number}

export interface JournalTrade {
  fee_mode: FeeMode
  fee_details: FeeDetails|null
  id: number
  code: string
  name: string
  direction: 'buy' | 'sell'
  price: number
  quantity: number
  amount: number
  fee: number
  traded_at: string
  note?: string | null
}

export async function fetchJournalTrades(code?: string, start?: string, end?: string): Promise<JournalTrade[]> {
  const { data } = await api.get('/journal/trades', { params: { code, start, end } })
  return data
}

export interface JournalTradeInput {
  fee_mode?: Exclude<FeeMode,'legacy'>
  stock_code: string
  direction: 'buy' | 'sell'
  price: number
  quantity: number
  fee: number
  traded_at: string
  note?: string | null
}

export async function createJournalTrade(trade: JournalTradeInput): Promise<JournalTrade> {
  const { data } = await api.post('/journal/trades', trade)
  return data
}

export async function editJournalTrade(id: number, trade: JournalTradeInput): Promise<JournalTrade> {
  return (await api.put('/journal/trades/' + id, trade)).data
}

export type ImportedFill = Omit<JournalTradeInput,'fee'|'note'> & { amount: number; fee: number | null }
export type LedgerIssue = {code?:string; name?:string; trade_id?:number; snapshot_id?:number;
  action:'edit'|'ledger'|'snapshot'|'drafts'|'sync'; text:string}
export interface JournalChecks {
  quote_state:'waiting'|'ready'|'empty'|'failed'|'missing'; ready_hour:number
  issues:Record<'fills'|'fees'|'snapshot'|'quotes',LedgerIssue[]>
  trades:number; held:number; date:string; expected_close:string|null; snapshot_date:string|null
}
export async function fetchJournalChecks(signal:AbortSignal):Promise<JournalChecks> {
  return (await api.get('/journal/checks',{signal})).data
}
type Inventory = {quantity:number; cost_price:number|null; provisional:boolean}
export interface FillImpact {
  before:Inventory|null; after:Inventory|null; fee:number; pending:number; estimated:number
}
export interface FillPlan {
  revision:string; inserted:number; deferred:number; skipped:number[]
  groups:{code:string; name:string; count:number; reason:string|null; impact:FillImpact}[]
}
export async function previewJournalFills(items: ImportedFill[], allow_pending_fees: boolean): Promise<FillPlan> {
  return (await api.post('/journal/trade-import/preview',{items,allow_pending_fees,defer_oversells:true})).data
}
export async function importJournalFills(items: ImportedFill[], allow_pending_fees: boolean, revision:string): Promise<{ inserted: number; skipped: number[]; deferred:number }> {
  return (await api.post('/journal/trade-import', { items, allow_pending_fees, defer_oversells:true, revision })).data
}
export interface DraftGroup {
  code:string; name:string|null; problem:string; count:number; revision:string; impact?:FillImpact
  items: (Pick<JournalTrade,'price'|'quantity'|'direction'|'traded_at'|'fee'|'fee_mode'> & {id:string; duplicate:boolean})[]
}
export async function fetchTradeDrafts(signal: AbortSignal):Promise<DraftGroup[]> {
  return (await api.get('/journal/trade-drafts',{signal})).data
}
export async function confirmTradeDrafts(group:DraftGroup):Promise<{inserted:number; duplicates:number}> {
  return (await api.post('/journal/trade-drafts/confirm',{code:group.code,ids:group.items.map(i=>i.id),revision:group.revision})).data
}
export async function deleteTradeDraft(id:string) {
  await api.delete('/journal/trade-drafts/'+id)
}

export interface TradeSample {
  total: number; count: number; positive: number; mean: number | null
}
export interface TradeAnalysis {
  audits?: {id:number;code:string;name:string|null;model:string;reason:string;created_at:string;result:ReviewAudit['result'];base:string|null;target:string|null;after:number|null}[]
  total: number
  missing_years: number[]
  wins: number; losses: number; closed: number; flat:number; unsettled:number
  payoff: number | null; max_drawdown: number | null; max_giveback: number | null
  horizons: { days: number; buy: TradeSample; sell: TradeSample }[]
  holding_groups: { key: 'short' | 'medium' | 'long'; count: number; pnl: number; return_pct: number | null }[]
  groups: (TradeSample & { key: 'entry_move' | 'short' | 'value' | 'after_loss' | 'average_down' | 'early' | 'heavy' | 'weak'; flag: boolean | null; max_drawdown:number|null; net:TradeSample })[]
  items: {
    id: number; code: string; name: string; day: string; direction: 'buy' | 'sell'; traded_at: string
    price: number; quantity: number; after: (number | null)[]; days: number | null; pnl: number | null
    settlement?:'confirmed'|'estimated'|'pending'; progress?:'ready'|'waiting'|'missing'|'calendar'; sessions?:number|null
    net_return?:number|null; breadth?:number|null; weight?:number|null; peak?:number|null; trough?:number|null; drawdown?:number|null
    average_down?:boolean|null; after_loss?:boolean|null; early?:boolean; weak?:boolean|null; heavy?:boolean|null; repair?:string|null
    giveback: number | null; entry_move: number | null; short: boolean | null; value: boolean | null; signal_day: string | null
  }[]
}

export interface AccountDay {
  day:string; source:'missing'|'unverified'|'manual'|'snapshot'; revision?:string; clock?:string
  flow:number|null; assets:number|null; pnl:number|null; change:number|null; nav?:number
  break_reason?:'flow'|'unusable'|'baseline'; cumulative?:number; sh?:number|null; csi?:number|null
}
export interface AccountPerformance {
  through:string; mark_day:string|null; missing_years:number[]; unverified_dates:string[]
  days:AccountDay[]
  segments:{start:string; end:string; count:number; pnl:number; change:number; drawdown:number
    peak:string; trough:string; recovered:string|null; recovery_days:number|null}[]
  contributions:{code:string;name:string|null;quantity:number;reason:string|null;estimated:boolean;legacy:boolean;pnl:number|null}[]
}
export async function fetchAccountPerformance(signal:AbortSignal):Promise<AccountPerformance>{
  return (await api.get('/journal/account-returns',{signal})).data
}
export async function saveAccountClose(day:string, total_assets:number, net_transfer:number, revision?:string) {
  await api.put('/journal/account-close/'+day,{total_assets,net_transfer,revision})
}
export async function revertAccountClose(day:string, revision:string) {
  await api.delete('/journal/account-close/'+day,{params:{revision}})
}
export interface StockDossier {
  code:string; invalid:boolean
  trades:(TradeAnalysis['items'][number]&{fee_mode:string;fee:number;note?:string;remaining?:number;cost?:number|null;estimated?:boolean})[]
  periods:{start:string;end:string|null;realized:number|null;high:number|null;low:number|null;high_day:string|null;low_day:string|null
    samples:number;expected:number;incomplete:boolean;estimated:boolean;pending:boolean;legacy:boolean;factor_change:boolean}[]
  audits:NonNullable<TradeAnalysis['audits']>
  risks:{id:number;day:string;detected_at:string;mode:string;title:string;active:boolean;action:string;level:number
    rule:string;actual?:string;unit?:string;observed_at?:string}[]
  snapshots:{id:number;day:string;clock:string|null;quantity:number;weight:number|null}[]
}
export async function fetchStockDossier(code:string,signal:AbortSignal):Promise<StockDossier> {
  return (await api.get('/journal/stocks/'+code,{signal})).data
}

export async function fetchTradeAnalysis(signal: AbortSignal): Promise<TradeAnalysis> {
  return (await api.get('/journal/trade-analysis', {signal})).data
}

export async function deleteJournalTrade(id: number): Promise<{ message: string }> {
  const { data } = await api.delete(`/journal/trades/${id}`)
  return data
}

export interface HoldingSnapshotEntry {
  broker_pnl?:number|null
  code: string
  quantity: number
  quantity_source: 'estimated' | 'confirmed'
  market_value: number | null
  cost_price: number | null
  quote_price: number | null
}

export interface HoldingAccount {
  total_assets?: number
  market_value?: number
  available_cash?: number
  daily_pnl?: number
  net_transfer?: number
}
export interface HoldingSnapshotSummary {
  captured_time?: string|null
  id: number; date: string; saved_at: string; count: number; complete: boolean; account: HoldingAccount
}
interface HoldingSignals {
  short: { listed: boolean; rank: number | null; multiple: number | null; breakout: number | null } | null
  value: { listed: boolean; rank: number | null; discount: number | null; repair: string | null } | null
}
export interface HoldingSnapshot extends HoldingSnapshotSummary {
  previous_date: string | null
  value_version: number | null
  items: (Omit<HoldingSnapshotEntry, 'quantity' | 'quantity_source'> & {
    issues?:string[]; scenarios?:Scenario[]; market_gap?:number; cost_gap?:number; ledger_cost?:number
    ledger_pnl?:number; pnl_gap?:number; possible_fee_gap?:number
    name: string; quantity: number | null; quantity_source: HoldingSnapshotEntry['quantity_source'] | null
    ledger_quantity: number | null; difference: number | null; previous_quantity: number | null
    change: number | null; weight_pct: number | null; signals: HoldingSignals | null; previous_signals: HoldingSignals | null
  })[]
}

export async function fetchHoldingStockCatalog(signal?: AbortSignal): Promise<{ code: string; name: string }[]> {
  return (await api.get('/journal/holding-snapshots/stocks', { signal })).data
}

export async function fetchHoldingSnapshots(signal?: AbortSignal): Promise<HoldingSnapshotSummary[]> {
  return (await api.get('/journal/holding-snapshots', { signal })).data
}

export async function fetchHoldingSnapshot(id: number, signal?: AbortSignal): Promise<HoldingSnapshot> {
  return (await api.get(`/journal/holding-snapshots/${id}`, { signal })).data
}

export async function saveHoldingSnapshot(date: string, items: HoldingSnapshotEntry[], complete: boolean, account: HoldingAccount, captured_time?:string): Promise<HoldingSnapshot> {
  return (await api.post('/journal/holding-snapshots', { date, items, complete, account, captured_time })).data
}

export interface PositionItem {
  code: string
  name: string
  quantity: number
  cost_price: number
  close: number | null
  unrealized_pnl: number | null
  unrealized_pct: number | null
  realized_pnl: number | null
}

export async function fetchPositions(): Promise<PositionItem[]> {
  const { data } = await api.get('/journal/positions')
  return data
}

export interface JournalStats {
  estimated_realized?:number|null; estimated_sells?:number; pending_sells?:number
  confirmed_sells?:number; flat_count?:number; legacy_fees?:number
  estimated_fees?: number
  pending_fees?: number
  total_realized: number | null
  incomplete_sell_count?: number
  win_count: number
  loss_count: number
  win_rate: number | null
  sell_count: number
  buy_count: number
  total_fee: number
}

export async function fetchJournalStats(): Promise<JournalStats> {
  const { data } = await api.get('/journal/stats')
  return data
}

// ==================== 手动持仓 ====================

export async function upsertHolding(code: string, costPrice: number, quantity: number, note?: string): Promise<{ code: string; cost_price: number; quantity: number }> {
  const { data } = await api.put(`/watchlist/holdings/${code}`, { cost_price: costPrice, quantity, note })
  return data
}

export async function deleteHolding(code: string): Promise<{ message: string }> {
  const { data } = await api.delete(`/watchlist/holdings/${code}`)
  return data
}

// ==================== 系统管理 ====================

export type SystemState = 'ok' | 'warning' | 'error' | 'unknown' | 'cached' | 'empty' | 'partial' | 'stale' | 'success' | 'running' | 'skipped' | 'missing' | 'unverified' | 'interrupted' | 'idle' | 'queued' | 'waiting'

export interface SystemDbInfo {
  name: string | null
  size_bytes: number | null
  size_mb: number | null
  free_bytes: number | null
  free_percent: number | null
  status: SystemState
}

export interface TableFreshness {
  label: string
  table: string
  max_date: string | null
  rows: number
  expected_date: string | null
  checked_date: string | null
  impact: string
  reference_rows: number | null
  coverage_pct: number | null
  coverage_note: string
  message: string
  status: SystemState
}

export interface JobRunRecord {
  started_at: string; finished_at: string | null; updated_at?: string; status: SystemState
  succeeded: number; failed: number; deferred?: number; waiting?:number;waiting_until?:string;skipped: number; written_rows: number; unit?: string; message: string
  errors?: string[]; deferred_items?: string[];waiting_items?:string[]; history?: JobRunRecord[]
}
export interface CronJobHealth {
  key: string
  name: string
  impact: string
  schedules: { expression: string; timezone: string; previous: string | null; next: string | null }[]
  schedule_known: boolean
  next_run: string | null
  log: string
  last_run: string | null
  log_updated_at: string | null
  log_excerpt: string[]
  status: SystemState
  message: string
  record: JobRunRecord | null
}
export interface DataSourceReport {
  status: SystemState; fresh: boolean; checked_at: string | null
  checks: { key: string; label: string; api: string; status: SystemState; kind: string | null; message: string; sample_date: string | null; duration_ms: number }[]
}
export interface SystemPreferences {
  request_timeout: number; retry_cooldown: number; data_ready_hour: number; calendar_cache_seconds: number
  etf_basic_cache_seconds: number; etf_daily_cache_seconds: number; etf_snapshot_limit: number; minute_hourly_limit: number
  minute_daily_limit: number
}

export type BackupGroup = 'manual' | 'automatic' | 'compressed' | 'other'
export type BackupStorage = { state: 'unknown' } | {
  state: 'ok' | 'warning' | 'blocked'
  groups: Record<BackupGroup, { count: number; size_bytes: number }>
  total_bytes: number
  saved_bytes: number
  free_bytes: number
  required_bytes: number | null
  eligible: number | null
  keep_count: number
  keep_days: number
  last_archive_at: string | null
}

export interface SystemStatus {
  generated_at: string
  timezone: string
  summary: { status: SystemState; alert_count: number; latest_local_date: string | null; expected_date: string | null; data_ok: number; data_total: number; data_unknown: number; jobs_ok: number; jobs_total: number }
  calendar: { status: SystemState; fetched_at: string | null; ready_hour: number; today_open: boolean | null }
  alerts: { key: string; severity: string; title: string; detail: string; action: string }[]
  database: SystemDbInfo
  tables: TableFreshness[]
  cron_jobs: CronJobHealth[]
  price_coverage: PriceCoverage[]
  diagnostics: DataSourceReport
  cache: { status: SystemState; snapshots: number; latest_date: string | null; factor_snapshots: number; latest_factor_date: string | null; size_bytes: number; basic_available: boolean; note: string }
  backup: { storage?: BackupStorage | null; status: SystemState; created_at: string | null; verified_at: string | null; size_bytes: number | null; filename: string | null; message: string; policy?:{note:string}; restore?:{restored_at:string;table_count:number;row_count:number;note:string;check:string}|null;restore_is_latest?:boolean }
  configuration: { tushare_configured: boolean; authentication_configured: boolean; public_host_configured: boolean; preferences_status: string; preferences_saved_at: string | null; note: string }
  preferences: SystemPreferences
  runtime: { status: SystemState; started_at: string; version: string | null }
}

export interface PriceCoverage {
  key: string; label: string; status: SystemState; message: string; effective_date: string | null; expected_date: string | null; note: string
  windows: { days: number; base_date: string | null; valid: number; total: number; missing_factors: number; coverage_pct: number | null }[]
}
export interface MaintenanceJob {
  action: 'daily' | 'factors' | 'backup' | 'short_term' | 'hot_money' | 'broad_funds' | 'restore_check' | 'etf_quotes'; name: string; description: string; status: SystemState; message: string
  requested_at: string | null; next_allowed_at: string | null; can_start: boolean; record: JobRunRecord | null
}
export async function fetchMaintenanceJobs(signal?: AbortSignal): Promise<MaintenanceJob[]> {
  return (await api.get('/system/maintenance', { signal, timeout: 15000 })).data
}
export async function startMaintenance(action: MaintenanceJob['action']): Promise<{accepted: boolean; job: MaintenanceJob}> {
  return (await api.post('/system/maintenance/' + action, undefined, {timeout: 15000})).data
}

export interface DataRevisionChange { field:string;label:string;before:unknown;after:unknown;kind:'added'|'removed'|'changed' }
export interface DataRevisionRecord {
  id:number;source:string;source_label:string;subject:string;business_date:string;captured_at:string;changed_fields:number;changes:DataRevisionChange[]
}
export interface DataRevisionList {
  as_of:string;days:number;total:number;page:number;page_size:number;sources:{key:string;label:string}[];items:DataRevisionRecord[]
}
export interface DataRevisionDetail extends DataRevisionRecord {
  impact:string;related:{observations:{id:number;date:string;reason:string}[];events:{id:number;date:string;title:string;mode:string}[];truncated:boolean;note:string}
}
export async function fetchDataRevisions(params:{as_of:string;days:number;source?:string;subject?:string;business_date?:string;page:number},signal?:AbortSignal):Promise<DataRevisionList> {
  return (await api.get('/data-revisions',{params,signal,timeout:20000})).data
}
export async function fetchDataRevision(id:number,as_of:string,signal?:AbortSignal):Promise<DataRevisionDetail> {
  return (await api.get('/data-revisions/'+id,{params:{as_of},signal,timeout:20000})).data
}

export interface ShortTermSettings {
  enabled:boolean; include_holdings:boolean; max_stocks:number; move_5m_pct:string; critical_5m_pct:string
  minute_amount_multiple:string; minute_amount_floor:string; daily_move_pct:string; daily_amount_multiple:string
  period_move_pct:string
}
export interface HoldingRiskRow {
  estimate?:{weight:number; sample_time:string; scenarios:Scenario[]}|null
  changes:{name:string; mode:string; change:string; previous:string; current:string}[]
  scenarios?:Scenario[]
  code:string; name:string; source:'manual'|'journal'; quantity:number; weight:number|null
  broker_price:number|null; broker_cost:number|null; prior_low:number|null; prior_date:string|null
  sample_time:string|null; price:number|null; state:string; selected:boolean
  closed:string|null; expected_close:string|null; close:number|null; reason:string
  checks:{id:string; name:string; level:number; rule:string; active:boolean; time:string; value:number; unit:string}[]
}
export interface HoldingRiskBoard {
  remind_snapshot?:boolean; last_complete?:string|null; captured_time?:string|null; estimate_note?:string|null
  date:string; enabled:boolean; include_holdings:boolean; count:number; invalid:string[]; unmatched:string[]
  period:number|null; next_at:string|null; snapshot_date:string|null; items:HoldingRiskRow[]
}
export interface HoldingRiskReview {
  model:string; cached:boolean; created_at:string; result:ReviewAudit['result']; labels:Record<string,string>
}
export async function fetchHoldingRisk(signal:AbortSignal):Promise<HoldingRiskBoard> {
  return (await api.get('/short-term/holding-risk',{signal})).data
}
export async function reviewHoldingRisk(code:string, reason:string, include_patterns=false):Promise<HoldingRiskReview> {
  return (await api.post('/short-term/holding-risk/audit',{code,reason,include_patterns},{timeout:150000})).data
}

export interface ShortTermPeriodEvidence { from:string; to:string; open:string; close:string }
export interface ShortTermEvent {
  id:number; key:string; date:string; mode:'intraday'|'close'|'value'|'strategy'|'monitor'; category:string; subject:string; kind:string; title:string
  level:number; cycle:number; active:boolean; detected_at:string; unread:boolean; ignored:boolean; cooling:boolean; notify:boolean
  snapshot:{actual:string; baseline:string; unit:string; rule:string; observed_at:string; source:string; name:string|null;
    scope_note:string; batch_id?:number; holding?:HoldingReference; period?:ShortTermPeriodEvidence
    observations:{id:number;date:string;reason:string}[]}
}
export interface ShortTermEvents {
  date:string; mode:string; counts:{active:number;unread:number;total:number}; items:ShortTermEvent[]; total:number;page:number;pages:number
}
export interface SamplingCoverage {
  state:'pending'|'healthy'|'partial'|'interrupted'|'calendar_unknown'|'disabled'|'holiday'|'idle'
  reason:string|null; period_minutes:number; planned:number; complete:number; partial:number; failed:number; missed:number
  not_requested:number
  watchdog_checked_at:string|null; last_window_at:string|null
  rounds:{window_at:string;status:string;checked_at:string|null;expected:number|null;received:number|null;attempted:boolean|null}[]
}
export interface ShortTermStatus {
  date:string;mode:string;phase:string;settings:ShortTermSettings;job:MaintenanceJob;note:string
  capability:MinuteCapability
  sampling:SamplingCoverage|null
  coverage:null|{status:string;date?:string;checked_at:string;latest_bar_time?:string;pool?:number;monitored?:number;fresh?:number;
    move_ready?:number;amount_ready?:number;period_ready?:number;period_minutes?:number;limited?:number;
    market_ready?:boolean;baseline_days?:number;sector_types_ready?:number;
    stock_pool?:number;price_pairs?:number;message:string;errors?:string[]}
}
export async function fetchShortTermStatus(date:string,mode:string,signal?:AbortSignal):Promise<ShortTermStatus>{
  return (await api.get('/short-term/status',{params:{date,mode},signal})).data
}
export async function fetchShortTermEvents(params:{date:string;mode:string;category?:string;include_resolved?:boolean;unread_only?:boolean;include_ignored?:boolean;page?:number},signal?:AbortSignal):Promise<ShortTermEvents>{
  return (await api.get('/short-term/events',{params,signal})).data
}
export async function fetchShortTermUnread(date:string,mode:string,signal?:AbortSignal):Promise<{unread:number}>{
  return (await api.get('/short-term/unread',{params:{date,mode},signal})).data
}
export async function scanShortTerm():Promise<{accepted:boolean;job:MaintenanceJob}>{return (await api.post('/short-term/scan',undefined,{timeout:15000})).data}
export async function setShortTermState(id:number,date:string,action:'read'|'ignore'|'reset'):Promise<void>{await api.put(`/short-term/events/${id}/state`,{date,action})}
export async function saveShortTermSettings(body:ShortTermSettings):Promise<ShortTermSettings>{return (await api.put('/short-term/settings',body)).data}
export async function saveHoldingMonitor(include_holdings:boolean):Promise<ShortTermSettings>{return (await api.put('/short-term/holding-scope',{include_holdings})).data}
export async function fetchShortTermHistory(id:number,date:string,page:number,signal?:AbortSignal):Promise<{items:ShortTermEvent[];page:number;pages:number;total:number}>{
  return (await api.get(`/short-term/events/${id}/history`,{params:{date,page},signal})).data
}

export async function fetchSavedShortTermEvent(id:number,date:string,signal?:AbortSignal):Promise<{event:ShortTermEvent;is_latest:boolean}>{
  return (await api.get(`/short-term/events/${id}`,{params:{date},signal})).data
}

export type NotificationSource = 'review'|'short_term'|'monitor'|'seat'|'etf'|'revision'|'value'|'strategy'
export interface HoldingReference {quantity:number;source:'journal'|'manual';as_of:string;recorded_at:string;captured_at?:string}
export interface NotificationItem {
  key:string;source:NotificationSource;title:string;message:string;priority:number;date:string;code:string|null;name:string|null
  unread:boolean;state:'unread'|'read'|'ignored'|'snoozed'|'resolved'|'cooling';holding:HoldingReference|null;recorded_at:string|null
  link:{path:string;query:Record<string,string>};evidence_link:{path:string;query:Record<string,string>}
  event:ShortTermEvent|null;review:ReviewReminder|null
  feedback:SignalFeedback|null
  revision?:{group_key:string;latest_revision_id:number;records:number;source:string;source_label:string;business_date:string;changes:DataRevisionChange[];changed_fields:number;first_captured_at:string;observations:{id:number;date:string;reason:string}[];more_observations:boolean}
}
export interface NotificationCounts {unread:number;total:number;holdings_unread:number;sources:Record<NotificationSource,number>;groups_unread:number;holdings_groups_unread:number;sources_groups:Record<NotificationSource,number>}
export interface NotificationGroup {key:string;preview:NotificationItem;items:NotificationItem[];records:number;unread:number;first_date:string;last_date:string;priority:number;retriggered:boolean}
export interface NotificationPage {
  date:string;window_start:string;days:number;counts:NotificationCounts;items:NotificationItem[];total:number;page:number;pages:number
  holdings:{count:number;invalid_codes:string[];excluded_manual:number;late_entries:number;note:string;captured_at:string}
  monitor:{settings:ShortTermSettings;pool:number;holdings_monitored:number;holdings_outside_limit:number}
  coverage:{event_dates:string[];review_scope_count:number};note:string
  groups:NotificationGroup[];grouped:boolean;record_total:number
  focus:{requested:'all'|'recent';applied:boolean;dates:string[];all_unread:number;older_unread:number}
}
export async function fetchNotifications(params:{date:string;days:number;source:string;state:string;holdings_only:boolean;page:number;grouped?:boolean;focus?:string},signal?:AbortSignal):Promise<NotificationPage>{
  return (await api.get('/notifications',{params,signal})).data
}
export async function fetchNotificationSummary(signal?:AbortSignal):Promise<{date:string;window_start:string;counts:NotificationCounts;focus:NotificationPage['focus']}>{
  return (await api.get('/notifications/summary',{signal})).data
}
export async function markRevisionReminder(id:number,date:string,action:'read'|'ignore'|'reset'):Promise<{saved:boolean}>{return (await api.put(`/notifications/revisions/${id}/state`,{date,action})).data}
export interface WeeklyObservation {id:number;code:string;date:string;deadline:string;reason:string;criterion:string;recorded_at:string;late:boolean;verdict:string;explanation:string;verified_on:string|null;verified_at:string|null;link:NotificationItem['link']}
export interface WeeklyReport {
  week_start:string;week_end:string;as_of:string;partial:boolean;can_finalize:boolean;generated_at:string;next_week_start:string;next_week_end:string;final?:{version:number;created_at:string}
  summary:{new_observations:number;late_observations:number;verification_updates:number;completed_updates:number;verdicts:Record<string,number>;trigger_cycles:number;late_trigger_cycles:number;
    signal_feedback:Record<string,number>;ai_feedback:Record<string,number>;unread_items:number|null;unread_records:number|null;unread_sources:Record<string,number>|null;overdue:number;remaining:number;next_week:number}
  coverage:{calendar_known:boolean;closed_trade_days:number|null;market_days:number|null;closed_through:string}
  new_observations:WeeklyObservation[];verification_updates:WeeklyObservation[];tasks:Record<'overdue'|'remaining'|'next_week',WeeklyObservation[]>;review_points:string[]
  signal_feedback:{rating:string;comment:string;kind:string;date:string;created_at:string}[];ai_feedback:{rating:string;comment:string;date:string;created_at:string}[];method:string[]
}
export async function fetchWeeklyReport(week:string,signal?:AbortSignal):Promise<WeeklyReport>{return (await api.get('/notifications/weekly',{params:{week},signal,timeout:30000})).data}
export async function exportWeeklyReport(week:string,format:'markdown'|'csv',signal?:AbortSignal):Promise<Blob>{return (await api.get('/notifications/weekly/export',{params:{week,format},responseType:'blob',signal,timeout:30000})).data}
export interface WeeklyFinal {id:number;week_start:string;version:number;created_at:string;digest:string}
export interface WeeklyFinalResult {report:WeeklyReport;final:WeeklyFinal}
export interface WeeklyArchive {items:(WeeklyFinal & {week_end:string;versions:number})[];page:number;pages:number;total:number}
export async function fetchWeeklyArchive(page:number,signal?:AbortSignal):Promise<WeeklyArchive>{
  return (await api.get('/notifications/weekly/archive',{params:{page},signal})).data
}
export async function fetchWeeklyFinals(week:string,signal?:AbortSignal):Promise<{items:WeeklyFinal[]}>{return (await api.get('/notifications/weekly/finals',{params:{week},signal,timeout:30000})).data}
export async function fetchWeeklyFinal(id:number,signal?:AbortSignal):Promise<WeeklyFinalResult>{return (await api.get(`/notifications/weekly/finals/${id}`,{signal,timeout:30000})).data}
export async function saveWeeklyFinal(week:string,expected_version:number):Promise<WeeklyFinalResult>{return (await api.post('/notifications/weekly/finals',{week,expected_version},{timeout:30000})).data}
export async function exportWeeklyFinal(id:number,format:'markdown'|'csv',signal?:AbortSignal):Promise<Blob>{return (await api.get(`/notifications/weekly/finals/${id}/export`,{params:{format},responseType:'blob',signal,timeout:30000})).data}
export interface VerificationVersion {id:number;date:string;verdict:string;explanation:string;updated_at:string;legacy:boolean}
export async function fetchVerificationHistory(id:number,date:string,page:number,signal?:AbortSignal):Promise<{items:VerificationVersion[];page:number;pages:number;total:number}>{return (await api.get(`/review/observations/${id}/verification-history`,{params:{date,page},signal})).data}
export interface SignalFeedback {id:number;event_id:number;rating:'useful'|'noise'|'incorrect'|'clear';comment:string;date:string;created_at:string}
export async function saveSignalFeedback(id:number,date:string,rating:SignalFeedback['rating'],comment:string):Promise<SignalFeedback>{
  return (await api.post(`/notifications/events/${id}/feedback`,{date,rating,comment})).data
}
export async function fetchSignalFeedbackHistory(id:number,date:string,page:number,signal?:AbortSignal):Promise<{items:SignalFeedback[];page:number;pages:number;total:number}>{
  return (await api.get(`/notifications/events/${id}/feedback`,{params:{date,page},signal})).data
}
export interface OutcomePoint {status:'valid'|'missing'|'pending'|'unknown';target_date:string|null;change_pct:number|null;message:string;missing:string[];base_close?:string;target_close?:string;base_factor?:string;target_factor?:string}
export interface OutcomeSample {
  id:number;code:string;name:string;date:string;kind:string;title:string;recorded_at:string;late:boolean;outcomes:Record<string,OutcomePoint>
  link:{path:string;query:Record<string,string>};feedback:SignalFeedback|null
  criterion?:string;deadline?:string;verdict?:string;explanation?:string;verified_on?:string;verified_at?:string
}
export interface OutcomeReview {
  date:string;window_start:string;source:'events'|'observations';days:number;calendar_known:boolean;closed_through:string
  items:OutcomeSample[];page:number;pages:number;total:number;kinds:{kind:string;label:string;count:number}[]
  summary:{samples:number;included:number;late:number;excluded_non_stock:number;
    horizons:Record<string,{valid:number;missing:number;pending:number;unknown:number;matured:number;mean_pct:number|null;median_pct:number|null;up:number;flat:number;down:number}>;
    feedback:Record<'useful'|'noise'|'incorrect',number>;verdicts:Record<string,number>}
  method:string;note:string;scope_note:string
}
export async function fetchOutcomeReview(params:{date:string;days:number;source:string;kind:string;page:number},signal?:AbortSignal):Promise<OutcomeReview>{
  return (await api.get('/notifications/outcomes',{params,signal})).data
}

export async function fetchSystemStatus(signal?: AbortSignal): Promise<SystemStatus> {
  const { data } = await api.get('/system/status', { signal, timeout: 30000 })
  return data
}

export async function checkSystemDataSource(signal?: AbortSignal): Promise<DataSourceReport> {
  const { data } = await api.post('/system/diagnostics', undefined, { signal, timeout: 120000 })
  return data
}

export interface SeatFollow { kind:'person'|'seat'; subject:string; created_at:string }
export interface DisclosureSeat {
  seat:string;buy:string|null;sell:string|null;net:string|null;amount_issue:string|null;ordinal:number;sides:string[];type:string
  names:string[];association:'catalog'|'ambiguous'|'unmapped'|'anonymous'|'collective';conflict:boolean
}
export interface SeatReport {
  code:string;ts_code:string;name:string;period:'day'|'multi';reason:string;buy:string|null;sell:string|null;net:string|null
  close:string|null;change_pct:string|null;warnings:string[];selected:boolean;seats:DisclosureSeat[]
}
export interface SeatStock extends Omit<SeatReport,'seats'> {
  date:string;batch_id:number;fetched_at:string;watched:boolean;followed:boolean;height:number|null
  observations:{id:number;date:string;reason:string}[];names:string[];institution_net:string|null;tags:string[]
}
export interface SeatCoverage { calendar_known:boolean;expected_dates:string[];cached_dates:string[];complete:boolean }
export interface HotMoneyDashboard {
  date:string;batch_id:number|null;fetched_at:string|null;catalog_id:number|null;catalog_at:string|null
  quality:null|{reports:number;stocks:number;warnings:number;mapped_records:number;seat_records:number}
  coverage:SeatCoverage;counts:{stocks:number;mine:number;followed:number;large_sell:number};focus:SeatStock[]
  items:SeatStock[];total:number;page:number;pages:number;method:string;limitation:string;scope_note:string
  follows:SeatFollow[];job:MaintenanceJob;check:null|{status:string;checked_at:string;message:string}
}
export interface SeatStockDetail {
  date:string;code:string;batch_id:number;fetched_at:string;catalog_id:number;catalog_at:string;reports:SeatReport[]
  versions:{id:number;fetched_at:string}[];raw:Record<string,unknown[]>;method:string;limitation:string
}
export interface SeatHistory {
  kind:'person'|'seat';subject:string;days:number;coverage:SeatCoverage;method:string;limitation:string
  items:{date:string;code:string;name:string;period:'day'|'multi';reason:string;batch_id:number;catalog_id:number
    fetched_at:string;buy:string;sell:string;net:string;seats:string[]}[]
}
export async function fetchHotMoney(params:{date:string;scope:string;period:string;search:string;page:number},signal?:AbortSignal):Promise<HotMoneyDashboard>{
  return (await api.get('/hot-money/dashboard',{params,signal})).data
}
export async function fetchSeatStock(code:string,date:string,batch_id?:number,signal?:AbortSignal):Promise<SeatStockDetail>{
  return (await api.get('/hot-money/stocks/'+code,{params:{date,batch_id},signal})).data
}
export async function fetchSeatHistory(date:string,kind:'person'|'seat',subject:string,days:number,signal?:AbortSignal):Promise<SeatHistory>{
  return (await api.get('/hot-money/history',{params:{date,kind,subject,days},signal})).data
}
export async function fetchHotMoneyCatalog(signal?:AbortSignal):Promise<{id:number|null;created_at:string|null;items:{name:string;orgs:string[]}[];follows:SeatFollow[]}>{
  return (await api.get('/hot-money/catalog',{signal})).data
}
export async function saveSeatFollow(kind:'person'|'seat',subject:string,active:boolean):Promise<{items:SeatFollow[]}>{
  return (await api.put('/hot-money/follow',{kind,subject,active})).data
}
export async function syncHotMoney():Promise<{accepted:boolean;job:MaintenanceJob}>{
  return (await api.post('/hot-money/sync',undefined,{timeout:15000})).data
}

export async function saveSystemPreferences(preferences: SystemPreferences): Promise<SystemPreferences> {
  const { data } = await api.put('/system/preferences', preferences)
  return data
}

export interface BroadFundPoint {
  date:string;close:string|null;amount:string|null;change_pct:string|null;amount_baseline:string|null
  amount_multiple:string|null;amount_spike:boolean;shares:string|null;share_delta:string|null;nav:string|null
  nav_ann_date:string|null;estimate:string|null;missing:string[];prior_date:string|null;prior_shares:string|null
  factor:string|null;prior_factor:string|null
}
export interface BroadFundMember {
  ts_code:string;code:string;name:string;group:string;benchmark:string;listed:string
  market:BroadFundPoint|null;flow:BroadFundPoint|null;buyer:string
}
export interface BroadFundGroup {name:string;funds:number;flow_valid:number;estimate:string|null;positive_days:number;streak_ready:boolean;spikes:number}
export interface BroadFundData {
  requested_date:string;calendar_end:string;market_date:string|null;flow_date:string|null;batch_id:number;fetched_at:string
  basket_version:string;members:BroadFundMember[];groups:BroadFundGroup[];market_valid:number;flow_valid:number;total:number
  estimate:string|null;spikes:number;spike_groups:number;source_ready:boolean;issues:string[];method:string;limitation:string;note:string
}
export interface BroadFundDashboard {
  data:BroadFundData|null;requested_date:string;job:MaintenanceJob;evidence_count:number
  check:null|{status:string;date:string;checked_at:string;waiting_until:string|null;message:string;flow_valid:number}
  basket:{ts_code:string;group:string}[]
}
export interface FundEvidence {
  id:number;key:string;subject:string;kind:'bought'|'plan'|'holding';publication_date:string;report_date:string|null;codes:string[]
  source_url:string;title:string;summary:string;active:boolean;withdraw_reason:string;created_at:string;verification:string
}
export interface FundEvidenceInput {
  subject:string;kind:'bought'|'plan'|'holding';publication_date:string;report_date:string|null;codes:string[]
  source_url:string;title:string;summary:string;confirmed:boolean
}
export interface FundEvidencePage {items:FundEvidence[];total:number;page:number;pages:number;note?:string}
export async function fetchBroadFunds(date:string,batch_id:number|undefined,signal?:AbortSignal):Promise<BroadFundDashboard>{
  return (await api.get('/etfs/funds',{params:{date,batch_id},signal})).data
}
export async function fetchBroadFundHistory(code:string,date:string,batch_id:number,signal?:AbortSignal):Promise<{code:string;batch_id:number;fetched_at:string;items:BroadFundPoint[];method:string;limitation:string}>{
  return (await api.get('/etfs/funds/history/'+code,{params:{date,batch_id},signal})).data
}
export async function syncBroadFunds():Promise<{accepted:boolean;job:MaintenanceJob}>{return (await api.post('/etfs/funds/sync',undefined,{timeout:15000})).data}
export async function fetchFundEvidence(date:string,page:number,include_withdrawn:boolean,scope:string,signal?:AbortSignal):Promise<FundEvidencePage>{
  return (await api.get('/etfs/funds/evidence',{params:{date,page,include_withdrawn,scope},signal})).data
}
export async function saveFundEvidence(body:FundEvidenceInput):Promise<FundEvidence>{return (await api.post('/etfs/funds/evidence',body)).data}
export async function withdrawFundEvidence(id:number,reason:string):Promise<FundEvidence>{return (await api.post(`/etfs/funds/evidence/${id}/withdraw`,{reason})).data}
export async function fetchFundEvidenceHistory(id:number,page:number,signal?:AbortSignal):Promise<FundEvidencePage>{
  return (await api.get(`/etfs/funds/evidence/${id}/history`,{params:{page},signal})).data
}
export interface MinuteCapability {
  mode:'idle'|'continuous'|'low_frequency'|'unknown';enabled?:boolean;pool?:number;continuous_rules_available:boolean
  hourly_limit?:number;configured_hourly_limit?:number;observed_hourly_limit?:number|null;required_hourly_calls?:number
  sampling_interval_seconds?:number;reserved_last_hour?:number;next_request_at?:string|null;allowed:boolean
  daily_limit?:number|null; reserved_today?:number; remaining_today?:number|null; planned_times?:string[]
  observed_daily_limit?:number|null; provider_daily_exhausted?:boolean
  calendar_pending?:boolean
  last_success?:{checked_at:string;bar_time:string;fresh:number;period_minutes:number}|null
  last_error?:string;message:string
}
