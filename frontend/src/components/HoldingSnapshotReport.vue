<template>
  <section class="report">
    <header>
      <h3>{{ snapshot.date }} {{ snapshot.captured_time ? snapshot.captured_time + ' 截图' : '按日对账' }} <span>{{ snapshot.complete ? '全部持仓' : '部分持仓' }}</span></h3>
      <small>{{ snapshot.previous_date ? '对比 ' + snapshot.previous_date : '暂无更早快照' }}</small>
    </header>
    <div v-if="Object.keys(snapshot.account).length" class="metrics">
      <div v-for="metric in metrics" :key="metric.key">
        <span>{{ metric.name }}</span>
        <strong :class="metric.signed ? tone(metric.read(snapshot.account)) : ''">{{ display(metric, snapshot.account) }}</strong>
      </div>
    </div>
    <div v-if="alerts.length" class="alerts" role="status">
      <div v-for="alert in alerts" :key="alert">{{ alert }}</div>
    </div>
    <p v-else-if="snapshot.account.total_assets == null">填写总资产和持仓市值后可查看仓位与集中度。</p>
    <div v-if="history.length > 1" class="trend">
      <div class="trend-tools">
        <label>账户趋势
          <select v-model="metricKey" aria-label="账户趋势指标">
            <option v-for="m in metrics" :key="m.key" :value="m.key">{{ m.name }}</option>
          </select>
        </label>
        <small>{{ focus.date }} · {{ display(selectedMetric, focus.account) }}</small>
      </div>
      <svg v-if="hasData" viewBox="0 0 600 85" preserveAspectRatio="none" role="img"
        :aria-label="selectedMetric.name + '，按快照日期排列，缺失金额留空'">
        <path d="M10 12H590 M10 43H590 M10 74H590" stroke="#2b425c" fill="none" />
        <template v-for="(point, i) in points" :key="i">
          <line v-if="i && point.y != null && points[i-1].y != null"
            :x1="points[i-1].x" :y1="points[i-1].y!" :x2="point.x" :y2="point.y" stroke="#79b7ff" stroke-width="2" />
          <circle v-if="point.y != null" :cx="point.x" :cy="point.y" :r="point.id === focus.id ? 5 : 3"
            :fill="point.id === focus.id ? '#ffd080' : '#b1d2fc'" />
        </template>
      </svg>
      <p v-else>所选日期范围内未记录这项金额。</p>
      <input v-model.number="cursor" type="range" min="0" :max="history.length - 1" aria-label="查看各日期金额" />
      <div class="trend-tools">
        <small>{{ history[0].date }}</small>
        <button v-if="focus.id !== snapshot.id" type="button" @click="$emit('select', focus.id)">查看这天快照</button>
        <small>{{ snapshot.date }}</small>
      </div>
      <small>按快照日排列，最多 30 天。往日取每日最后保存的一份。资产变化含出入金，盈亏仅用券商当日数据。</small>
    </div>
    <header>
      <h4>持仓变化与对账</h4>
      <label v-if="differences.length"><input v-model="onlyIssues" type="checkbox" /> 仅看待核对 {{ differences.length }} 项</label>
    </header>
    <div v-if="snapshot.items.length" class="scroll">
      <table aria-label="券商与台账股数对比">
        <thead><tr><th>股票</th><th>持仓变化</th><th>券商股数</th><th>台账股数</th>
          <th>股数差</th><th>资产占比</th><th>成本 · 券商 / 台账</th><th>截图现价</th><th>市值差</th><th>盈亏 · 券商 / 台账</th><th>待核对</th></tr></thead>
        <tbody><tr v-for="item in onlyIssues && differences.length ? differences : snapshot.items" :key="item.code">
          <th scope="row">{{ item.name }}<small>{{ item.code }}</small>
            <button v-if="needsCheck(item)" type="button"
              @click="$emit('correct', item.code, snapshot.date, item.difference)">查账 / 补录</button>
          </th>
          <td data-label="持仓变化">{{ change(item) }}<small v-if="item.previous_quantity != null">前次 {{ shares(item.previous_quantity) }} 股</small></td>
          <td data-label="券商股数">{{ item.quantity === null ? '未覆盖' : shares(item.quantity) }}
            <small v-if="item.quantity_source === 'estimated'">推算</small>
            <small v-else-if="item.quantity_source == null && item.quantity === 0">全仓未列</small>
          </td>
          <td data-label="台账股数">{{ shares(item.ledger_quantity) }}</td>
          <td data-label="股数差" :class="{ warning: item.quantity != null && item.difference !== 0 }">{{ difference(item) }}</td>
          <td data-label="资产占比">{{ percent(item.weight_pct) }}</td>
          <td data-label="券商 / 台账成本">{{ item.cost_price ?? '—' }} / {{ item.ledger_cost ?? '—' }}<small v-if="item.cost_gap">差 {{ item.cost_gap.toFixed(3) }} 元</small></td>
          <td data-label="截图现价">{{ item.quote_price ?? '—' }}</td>
          <td data-label="市值差（元）">{{ amount(item.market_gap) }}</td>
          <td data-label="券商 / 台账盈亏">{{ amount(item.broker_pnl) }} / {{ amount(item.ledger_pnl) }}<small v-if="item.pnl_gap!=null">差 {{ amount(item.pnl_gap) }} 元</small></td>
          <td data-label="待核对"><span v-if="item.difference">核对漏记或重复成交</span>
            <small class="warning" v-for="issue in item.issues" :key="issue">{{ issue }}</small>
            <small v-if="item.possible_fee_gap">可能的费用差 {{ amount(item.possible_fee_gap) }} 元</small>
            <span v-if="!needsCheck(item)">—</span>
          </td>
        </tr></tbody>
      </table>
    </div>
    <p v-else>已确认空仓，台账无剩余持仓。</p>
    <p>{{ snapshot.captured_time ? '只核对截至截图时点的成交。' : '未填截图时间，同日后续成交会影响结果。' }}差额为券商减台账，市值与盈亏均按截图价。仅股数相符且本轮持仓没有卖出时推算可能的费用差。分红和成本口径也会影响结果。</p>
    <HoldingScenarios v-for="item in held" :key="item.code" :name="item.name" :items="item.scenarios" />
    <p>台账按截图日期回算已录入成交。部分截图缺行标为未覆盖，持仓变化不写入成交。</p>
    <template v-if="held.length">
      <header><h4>当日策略对照</h4><small>按截图日期分别查榜</small></header>
      <div class="comparisons">
        <article v-for="row in held" :key="row.code">
          <strong>{{ row.name }} <small>{{ row.code }}</small></strong>
          <div>
            <RouterLink :to="{path:'/strategies', query:{date:snapshot.date}}">短线量价转强 ↗</RouterLink>
            {{ membership(row, 'short') }}
            <small v-if="row.signals?.short?.multiple != null">成交额 {{ row.signals.short.multiple.toFixed(2) }} 倍</small>
            <small v-if="row.signals?.short?.breakout != null">突破位 {{ row.signals.short.breakout }} 元</small>
          </div>
          <div>
            <RouterLink :to="{path:'/strategies', query:{tab:'value', date:snapshot.date}}">价值观察 ↗</RouterLink>
            {{ membership(row, 'value') }}
            <small v-if="row.signals?.value?.discount != null">同行折价 {{ percent(row.signals.value.discount * 100) }}</small>
            <small v-if="row.signals?.value?.repair">{{ repairLabel[row.signals.value.repair] }}</small>
          </div>
        </article>
      </div>
      <p>短线取当日正式榜，价值取当日最新归档{{ snapshot.value_version ? ' v' + snapshot.value_version : '' }}。进出榜相对前次快照日期。缺少归档时可稍后刷新。</p>
    </template>
  </section>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { HoldingAccount, HoldingSnapshot, HoldingSnapshotSummary } from '../api/client'

const props = defineProps<{ snapshot: HoldingSnapshot; summaries: HoldingSnapshotSummary[] }>()
defineEmits<{ select: [id: number]; correct: [code: string, day: string, difference: number | null] }>()
type Row = HoldingSnapshot['items'][number]
const repairLabel: Record<string, string> = {
  started: '估值修复启动', confirmed: '估值修复确认', risk: '修复依据转弱', tracking: '修复跟踪中', insufficient: '修复资料不足',
}
import HoldingScenarios from './HoldingScenarios.vue'
const amount=(n?:number|null)=>n==null?'—':n.toFixed(2)
const needsCheck=(row:Row)=>row.quantity!==null && (row.difference!==0 || !!row.issues?.length)
const onlyIssues = ref(false)
const held = computed(() => props.snapshot.items.filter(item => item.quantity && item.quantity > 0))
const differences = computed(() => props.snapshot.items.filter(needsCheck))
function position(account: HoldingAccount) {
  return account.total_assets && account.market_value != null ? account.market_value / account.total_assets * 100 : undefined
}
function percent(n: number | null | undefined) { return n == null ? '—' : n.toFixed(1) + '%' }
function shares(n: number | null) { return n == null ? '待核对' : n.toLocaleString('zh-CN') }
function tone(n: number | undefined) { return !n ? '' : n > 0 ? 'gain' : 'loss' }
function change(item: Row) {
  if (item.quantity === null) return '未覆盖'
  if (item.change === null) return props.snapshot.previous_date ? '前次未覆盖' : '首次记录'
  if (item.change === 0) return '不变'
  const text = !item.quantity ? '清仓' : !item.previous_quantity ? '新建仓' : item.change > 0 ? '加仓' : '减仓'
  return text + ' ' + shares(Math.abs(item.change)) + ' 股'
}
function difference(row: Row) {
  if (row.quantity === null) return '—'
  const n = row.difference
  return n === null ? '待核对' : n === 0 ? '一致' : (n > 0 ? '+' : '') + shares(n) + ' 股'
}
function membership(row: Row, key: 'short' | 'value') {
  const now = row.signals?.[key], prior = row.previous_signals?.[key]
  if (!now) return '待归档'
  if (!now.listed) return prior?.listed ? '已出榜' : '未入榜'
  return (prior && !prior.listed ? '新入榜' : '在榜') + (now.rank ? ' · 第 ' + now.rank + ' 名' : '')
}
const alerts = computed(() => {
  const messages: string[] = []
  const weight = position(props.snapshot.account)
  if (weight != null && weight >= 90) messages.push('总仓位 ' + percent(weight) + '，达到 90% 提醒线。')
  for (const row of held.value) {
    if (row.weight_pct != null && row.weight_pct >= 50) {
      messages.push(row.name + ' 占总资产 ' + percent(row.weight_pct) + '，达到单股 50% 提醒线。')
    }
  }
  if (differences.value.length) messages.push('有 ' + differences.value.length + ' 只股票的股数、费用或盈亏需核对。')
  return messages
})

interface Metric { key: string; name: string; signed?: boolean; read: (a: HoldingAccount) => number | undefined }
const metrics: Metric[] = [
  { key: 'assets', name: '总资产', read: a => a.total_assets },
  { key: 'position', name: '仓位', read: position },
  { key: 'daily', name: '当日盈亏', signed: true, read: a => a.daily_pnl },
  { key: 'value', name: '总市值', read: a => a.market_value },
  { key: 'cash', name: '可用资金', read: a => a.available_cash },
  { key: 'flow', name: '当日净转入', signed: true, read: a => a.net_transfer },
]
function display(metric: Metric, account: HoldingAccount) {
  const n = metric.read(account)
  if (n == null) return '—'
  if (metric.key === 'position') return percent(n)
  return (metric.signed && n > 0 ? '+' : '') + n.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 }) + ' 元'
}
const metricKey = ref('assets')
const selectedMetric = computed(() => metrics.find(m => m.key === metricKey.value) || metrics[0])
const history = computed(() => {
  const days = new Map<string, HoldingSnapshotSummary>()
  for (const item of props.summaries) {
    if (item.date < props.snapshot.date && !days.has(item.date)) days.set(item.date, item)
    if (days.size === 29) break
  }
  return [...days.values()].reverse().concat(props.snapshot)
})
const cursor = ref(0)
watch(history, days => { cursor.value = days.length - 1; onlyIssues.value = false }, { immediate: true })
const focus = computed(() => history.value[cursor.value] ?? props.snapshot)
const points = computed(() => {
  const values = history.value.map(item => selectedMetric.value.read(item.account))
  const known = values.filter((n): n is number => n != null)
  const min = Math.min(...known), max = Math.max(...known)
  return values.map((n, i) => ({
    id: history.value[i].id, x: 10 + i * 580 / Math.max(1, values.length - 1),
    y: n == null ? null : min === max ? 43 : 74 - (n - min) * 62 / (max - min),
  }))
})
const hasData = computed(() => points.value.some(point => point.y != null))
</script>

<style scoped>
.report { margin-top: 18px; font-size: 13px; font-variant-numeric: tabular-nums; }
header, .trend-tools { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px; }
header { margin: 18px 0 10px; }
h3, h4 { margin: 0; font-size: 15px; }
h3 span { font-size: 12px; color: #a3cdf7; background: #1c3351; border-radius: 4px; padding: 3px 6px; margin-left: 5px; }
.metrics { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); border: 1px solid #30465f; border-radius: 10px; overflow: hidden; background: #152438; }
.metrics div { padding: 12px; min-width: 0; overflow-wrap: anywhere; }
.metrics strong { display: block; font-size: clamp(14px, 1.6vw, 19px); margin-top: 4px; }
.gain { color: #ff9893; }
.loss { color: #5ed5af; }
.alerts { background: #322c22; padding: 10px 12px; line-height: 1.8; border-left: 3px solid #e4b572; margin: 12px 0; }
.alerts, .warning { color: #ffd190; }
p, small, .metrics span { font-size: 12px; color: #a8bcd3; line-height: 1.6; }
.scroll { overflow: auto; }
table { width: 100%; border-collapse: collapse; }
th, td { padding: 9px 8px; border-bottom: 1px solid #2a3e58; text-align: right; white-space: nowrap; }
th:first-child { position: sticky; left: 0; background: #111b2b; text-align: left; }
th small, td small, article div small { display: block; font-weight: normal; }
.comparisons { display: grid; gap: 8px; }
article { display: grid; grid-template-columns: 1fr 1.5fr 1.5fr; gap: 10px; background: #152438; padding: 13px; border-radius: 7px; line-height: 1.7; }
a { color: #95caff; display: block; text-decoration: none; }
a:hover { text-decoration: underline; }
.trend { margin: 15px 0; }
.trend svg, .trend input { display: block; width: 100%; }
.trend input { margin: 0 0 6px; accent-color: #91c6ff; }
.trend svg { height: 90px; }
select, button { font: inherit; background: #17263a; color: #e6eefb; border: 1px solid #496383; border-radius: 5px; padding: 5px; cursor: pointer; }
@media (max-width: 680px) {
  table, tbody { display:block; width:100%; min-width:0; }
  thead { display:none; }
  tr { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); background:#142338; border-radius:10px; overflow:hidden; margin-top:10px; }
  th:first-child { grid-column:1/-1; position:static; display:flex; gap:10px; align-items:center; background:#1a3050; }
  th button { margin-left:auto; }
  td { padding:9px 12px; text-align:left; white-space:normal; overflow-wrap:anywhere; font-size:13px; }
  td::before { content:attr(data-label); display:block; color:#97afcb; font-size:12px; margin-bottom:5px; }
  td:nth-last-child(-n+2) { grid-column:1/-1; }
  .metrics, article { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  article strong { grid-column: 1 / -1; }
  .metrics div { padding: 9px; }
}
</style>
