import type { StrategySourceKind } from '../api/client'

export const strategyViewLabels = { candidate: '正式候选', near: '临界观察', extended: '高位延续' }
export const strategySourceLabels = { short: '短线正式榜', value: '价值观察榜', repair: '估值修复' }

export function strategyReviewLink(kind: StrategySourceKind, code: string, date: string) {
  return { name: 'review-workbench', query: { date, strategy_source: kind, strategy_code: code } }
}

export function sourceStrategyLink(kind: StrategySourceKind, code: string, date: string) {
  const query = kind === 'short' ? { date } : kind === 'repair'
    ? { tab: 'value', value_date: date, value_code: code }
    : { tab: 'value', value_date: date, value_diagnose: code }
  return { name: 'strategy-discovery', query }
}

export function yuan(value: number) {
  return value >= 100_000_000 ? `${(value / 100_000_000).toFixed(2)} 亿` : `${(value / 10_000).toFixed(2)} 万`
}

export function signed(value: number | null, unit: string) {
  return value === null ? '—' : `${value > 0 ? '+' : ''}${value.toFixed(2)}${unit}`
}
