export const strategyViewLabels = { candidate: '正式候选', near: '临界观察', extended: '高位延续' }

export function yuan(value: number) {
  return value >= 100_000_000 ? `${(value / 100_000_000).toFixed(2)} 亿` : `${(value / 10_000).toFixed(2)} 万`
}

export function signed(value: number | null, unit: string) {
  return value === null ? '—' : `${value > 0 ? '+' : ''}${value.toFixed(2)}${unit}`
}
