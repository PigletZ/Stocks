import type { HoldingRiskRow } from '../api/client'

export const limits = [
  ['ceiling','买入上限','元'], ['floor','失效价','元'],
  ['max_shares','最多持有','股'], ['max_weight','最高仓位','%']
] as const

export type Plan = {
  id:number; saved:string; retired:boolean; code:string; name:string
  thesis:string; trigger:string; invalidation:string; until:string
} & Record<typeof limits[number][0], number | null>

export type Evidence = {
  close_hit: {day:string; price:number} | null
  sample_hit: {time:string; price:number; recorded:string} | null
}

export type Position = HoldingRiskRow & Evidence & {
  age?:number; plan:number|null; deviations:string[]; gaps:string[]
  quote:{price:number; time:string; source:string}|null; plan_weight:number|null
}

export const pct = (v?:number|null) => v == null ? '—' : v.toFixed(2)+'%'
export const clock = (v:string) => new Date(v).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false})
export const timeOfDay = (v:string) => new Date(v).toLocaleTimeString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false})
export function planStatus(p:Plan, day:string) {
  if (p.retired) return '已结束'
  if (p.until < day) return '已到期 · '+p.until
  return p.until === day ? '今天复核' : '复核 '+p.until
}
