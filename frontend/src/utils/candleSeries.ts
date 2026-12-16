import type { Bar } from '../api/client'

export const overlays = [
  { id: 'ma5',  label: 'MA5',   color: '#f6bb62', period: 5 },
  { id: 'ma10', label: 'MA10',  color: '#72baff', period: 10 },
  { id: 'ma20', label: 'MA20',  color: '#c79bff', period: 20 },
  { id: 'open', label: '开盘线', color: '#58d5d9', period: 0 },
] as const
export type OverlayId = typeof overlays[number]['id']

export function closeChange(bar:Bar, previous?:Bar, quoted?:number | null) {
  if (quoted != null && Number.isFinite(quoted)) return quoted
  if (!previous || previous.close <= 0) return null
  return (bar.close / previous.close - 1) * 100
}

export function priceText(value?:number | null) {
  return value == null ? '—' : value.toFixed(2)
}

export function changeText(value?:number | null) {
  if (value == null) return '—'
  return (value > 0 ? '+' : '') + value.toFixed(2) + '%'
}

export function compactNumber(value?:number | null) {
  if (value == null) return '—'
  const divisor = Math.abs(value) >= 1e12 ? 1e12 : Math.abs(value) >= 1e8 ? 1e8 : Math.abs(value) >= 1e4 ? 1e4 : 1
  const suffix = divisor === 1e12 ? '万亿' : divisor === 1e8 ? '亿' : divisor === 1e4 ? '万' : ''
  return (value / divisor).toFixed(divisor === 1 ? 0 : 2) + suffix
}

// Rolling values are built once per dataset. A visible slice may need earlier
// closes for its first MA, but the close of a later bar never enters the sum.
export function candleRows(bars: Bar[]) {
  const sums = new Map<number,number>()
  return bars.map((bar, index) => {
    const lines:Partial<Record<OverlayId, number>> = {open:bar.open}
    for (const {id, period} of overlays) {
      if (!period) continue
      const total = (sums.get(period) || 0) + bar.close - (index >= period ? bars[index-period].close : 0)
      sums.set(period, total)
      if (index >= period - 1) lines[id] = total / period
    }
    return {time:bar.timestamp.slice(0,10), bar, previous:bars[index-1], lines}
  })
}

export function visibleRows(rows: ReturnType<typeof candleRows>, current:number, start=0, end=current) {
  const last = Math.min(current, end, rows.length-1)
  return last < 0 ? [] : rows.slice(Math.max(0,start),last+1)
}
