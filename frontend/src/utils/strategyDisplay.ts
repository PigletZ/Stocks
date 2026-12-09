import type { StrategySourceKind } from '../api/client'

export const strategyViewLabels = { candidate: '正式候选', near: '临界观察', extended: '高位延续' }
export const strategySourceLabels = { short: '短线正式榜', value: '价值观察榜', repair: '估值修复' }
export const valueDiagnosticReasons: Record<string, string> = {
  qualified: '已入榜', cash: '经营现金流未通过', profit: '扣非利润未通过', debt: '资产负债未通过',
  earnings_quality: '盈利质量未通过', discount: '同行折价未达到要求', peers_missing: '同行样本不足',
  adjusted_missing: '扣非利润资料不足', statements_missing: '财报资料不足',
  not_screened: '当期无有效估值筛选记录', archived_excluded: '当期未入榜',
}

export function strategyReviewLink(kind: StrategySourceKind, code: string, date: string, version?: number) {
  return { name: 'review-workbench', query: { date, strategy_source: kind, strategy_code: code, strategy_version: version } }
}

export function sourceStrategyLink(kind: StrategySourceKind, code: string, date: string, version = 1) {
  const query = kind === 'short' ? { date } : kind === 'repair'
    ? { tab: 'value', value_date: date, value_code: code, value_version: version }
    : { tab: 'value', value_date: date, value_diagnose: code, value_version: version }
  return { name: 'strategy-discovery', query }
}

export function yuan(value: number) {
  return value >= 100_000_000 ? `${(value / 100_000_000).toFixed(2)} 亿` : `${(value / 10_000).toFixed(2)} 万`
}

export function signed(value: number | null, unit: string) {
  return value === null ? '—' : `${value > 0 ? '+' : ''}${value.toFixed(2)}${unit}`
}
