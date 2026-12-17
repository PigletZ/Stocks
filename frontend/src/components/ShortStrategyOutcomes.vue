<template>
  <details class="archive-outcomes" :open="showStatus || undefined" @toggle="opened">
    <summary>榜单跟踪效果</summary>
    <p v-if="loading" role="status">正在核对已冻结的榜单…</p>
    <p v-else-if="error" role="alert">{{ error }} <button @click="load">重试</button></p>
    <template v-else-if="report">
      <details class="archive-calendar" :open="showStatus || undefined">
        <summary>归档状态 <span v-if="missing">· {{ missing }} 天缺档</span></summary>
        <ul><li v-for="day in report.calendar" :key="day.date">
          <strong>{{ day.date }} · {{ statuses[day.state] }}</strong> {{ day.note }}
        </li></ul>
      </details>
      <p v-if="!report.archive_days">完整收盘数据到齐后，自动保存当天榜单。到期后可查看前排和全榜表现。</p>
      <template v-else>
      <p>{{ report.from }} 至 {{ report.through }} · {{ report.archive_days }} 期榜单。次日开盘至第 {{ report.horizon }} 个交易日收盘，扣除 {{ report.cost_pct }}% 双边费用。</p>
      <p v-if="(report.groups.top5?.days||0)<20" class="pending">前 5 仅 {{report.groups.top5?.days||0}} 个可模拟信号日，样本不足，持有期可能重叠。</p>
      <p v-if="report.rolling?.length===2 && report.rolling.every(w=>w.state==='ready' && (w.excess??0)<0)" class="pending">表现预警 · 20 日和 60 日观察组合均落后基准，建议复核。未改变策略参数。</p>
      <details>
        <summary>策略稳定性 · 滚动表现与版本</summary>
        <p>前 5 观察组合对比现有沪深基准，按连续日结计算，缺口不跨越。仅作模拟观察。</p>
        <p v-for="w in report.rolling" :key="w.window">{{w.window}} 日 ·
          <template v-if="w.state==='ready'">超额 {{signed(w.excess??null,' 个百分点')}} · 窗口回撤 {{signed(w.drawdown??null,'%')}} · 最长连亏 {{w.streak}} 日</template>
          <template v-else>{{w.state==='short'?'仅积累 '+w.available+' 日':'日结待核对'}}</template>
        </p>
        <p>前 5 信号分组 · 上涨占比按信号日上涨与下跌家数计算，各版本所处市场不同。</p>
        <p v-for="(g,k) in report.partitions" :key="k">{{k}} · {{g.days}} 个可比日 · 净超额 {{signed(g.net_excess_pct,' 个百分点')}} · 平均回撤 {{signed(g.drawdown_pct,'%')}}</p>
      </details>
      <div class="controls" aria-label="效果分组">
        <button :aria-pressed="!byEvidence" @click="byEvidence = false">榜单排名</button>
        <button :aria-pressed="byEvidence" @click="byEvidence = true">指数与同行</button>
      </div>
      <div class="table-wrap">
        <table>
          <thead><tr><th scope="col">组别</th><th scope="col">模拟覆盖</th><th scope="col">净超额</th><th scope="col">平均最大回撤</th></tr></thead>
          <tbody><tr v-for="row in rows" :key="row.key">
            <th scope="row">{{ labels[row.key] }}</th>
            <td>{{ row.data.simulated }}/{{ row.data.total }} 条 · {{ row.data.days }} 日
              <small>待到期 {{ row.data.pending }} · 买入受限 {{ row.data.locked }} · 卖出受限 {{ row.data.exit_locked }} · 资料不足 {{ row.data.unavailable }}</small>
            </td>
            <td>{{ signed(row.data.net_excess_pct, ' 个百分点') }}
              <small v-if="row.data.days">{{ row.data.better_days }}/{{ row.data.days }} 日跑赢指数</small>
            </td>
            <td>{{ signed(row.data.drawdown_pct, '%') }}</td>
          </tr></tbody>
        </table>
      </div>
      <p v-if="byEvidence">同行对照使用当日创业板、科创板和北交所已保存的行业佐证。</p>
      <p v-if="byEvidence && (report.rechecked?.aligned || report.rechecked?.inactive)">原榜指数待核对中，事后补核共振 {{report.rechecked?.aligned?.total || 0}} 条，未共振 {{report.rechecked?.inactive?.total || 0}} 条。上表仍保留冻结时的分组。</p>
      <template v-if="byEvidence">
        <p v-for="(g,k) in report.rechecked" :key="k">事后补核 · {{k==='aligned'?'共振':'未共振'}} · {{g?.days}} 个可比日 · {{g?.simulated}} 个可模拟样本 · 净超额 {{signed(g?.net_excess_pct??null,' 个百分点')}}</p>
      </template>
      <p v-for="row in byEvidence ? [] : report.comparisons" :key="row.against">
        同日对照 前 5 对 {{ labels[row.against] }} · {{ row.days }} 个可比日
        <template v-if="row.difference_pct != null"> · 净超额差 {{ signed(row.difference_pct, ' 个百分点') }}</template>
      </p>
      <details v-if="report.portfolio" class="portfolio" @toggle="portfolioOpen = ($event.currentTarget as HTMLDetailsElement).open">
        <summary>观察组合净值对照</summary>
        <p>模拟 {{ report.portfolio.slots }} 个等权仓位，下一交易日开盘买入，信号后第 {{ report.horizon }} 个交易日收盘退出。卖出受限继续占用仓位。</p>
        <p>{{ report.portfolio.started_on }} 至 {{ report.portfolio.through }} · 图表和流水显示最近 30 个交易日。</p>
        <p v-if="report.portfolio.first_pending" class="pending" role="status">从 {{ report.portfolio.first_pending }} 起含待核验资料，后续净值可能随补齐更新。</p>
        <ShortPortfolioComparison v-if="portfolioOpen && report.portfolio.comparison" :portfolio="report.portfolio" />
        <div class="controls" aria-label="组合流水">
          <button :aria-pressed="portfolioGroup === 'top5'" @click="portfolioGroup = 'top5'">前 5 流水</button>
          <button v-if="report.portfolio.comparison" :aria-pressed="portfolioGroup === 'rank6_10'" @click="portfolioGroup = 'rank6_10'">第 6–10 名流水</button>
        </div>
        <section class="delayed-positions" aria-label="滞留持仓">
          <h3>滞留持仓</h3>
          <p v-if="!delayed.length">截至 {{ report.portfolio.through }}，该组合暂无到期未退出的持仓。</p>
          <template v-else>
            <p>截至 {{ report.portfolio.through }}，{{ delayed.length }} 只占组合净值 {{ delayedWeight.toFixed(1) }}%。</p>
            <div class="table-wrap">
              <table>
                <thead><tr><th scope="col">股票</th><th scope="col">退出受阻</th><th scope="col">滞留交易日</th><th scope="col">净值占用</th><th scope="col">最近有效复权估值</th></tr></thead>
                <tbody><tr v-for="row in delayed" :key="row.code">
                  <th scope="row"><RouterLink :to="{ name: 'stock-detail', params: { code: row.code } }">{{ row.name }} {{ row.code }}</RouterLink></th>
                  <td>{{ row.reason === 'exit_locked' && row.official ? '跌停受限' : delayedLabels[row.reason] }}</td>
                  <td>{{ row.sessions }} 日</td><td>{{ row.weight_pct.toFixed(1) }}%</td>
                  <td>{{ row.mark_price.toFixed(2) }}<small>{{ row.mark_on ?? '旧日结未记录估值日' }}<template v-if="row.mark_source"> · {{ row.mark_source === 'close' ? '收盘' : '开盘' }}</template></small></td>
                </tr></tbody>
              </table>
            </div>
          </template>
        </section>
        <div class="table-wrap">
          <table><thead><tr><th scope="col">日期</th><th scope="col">净值</th><th scope="col">持有</th><th scope="col">资金占用</th><th scope="col">模拟流水</th><th scope="col">核验</th></tr></thead>
            <tbody><tr v-for="{ day, review } in portfolioRows" :key="day.date">
              <td>{{ day.date }}</td><td>{{ day.equity.toFixed(4) }}</td><td>{{ day.positions }} 只<small v-if="day.stale">{{ day.stale }} 只沿用上次估值</small></td>
              <td>{{ day.invested_pct.toFixed(1) }}%<small>现金 {{ day.cash_pct.toFixed(1) }}%</small></td>
              <td><details v-if="day.events.length"><summary>{{ day.events.length }} 条</summary>
                <ul><li v-for="(event, index) in day.events" :key="index">
                  {{ event.code }} · {{ eventLabels[event.action] ?? event.action }}
                  <span v-if="event.price != null"> · 复权价 {{ event.price.toFixed(2) }}</span>
                  <span v-if="event.official === true"> · 涨跌停价已核对</span>
                </li></ul>
              </details><span v-else>—</span></td>
              <td><details v-if="review.issues.length || review.revisions.length">
                <summary>{{ review.issues.length ? '待核验' : '已核验' }}<template v-if="review.revisions.length"> · {{ review.revisions.length }} 次修订</template></summary>
                <p v-if="review.source_revisions?.length">来源订正 {{ review.source_revisions.length }} 条 · <RouterLink to="/system?tab=revisions">查看数据修订</RouterLink></p>
                <ul v-if="review.issues.length"><li v-for="(issue, i) in review.issues" :key="i">{{ describeIssue(issue) }}</li></ul>
                <ul v-if="review.revisions.length"><li v-for="revision in review.revisions" :key="revision.number">
                  {{ displayTime(revision.replaced_at) }} · {{ revisionLabels[revision.reason] }}
                  <small v-if="revision[portfolioGroup]">原净值 {{ revision[portfolioGroup]?.equity.toFixed(4) }} · 买入 {{ revision[portfolioGroup]?.buys }} · 卖出 {{ revision[portfolioGroup]?.sells }}</small>
                  <small v-for="(issue, i) in revision.issues" :key="i">原待核验 · {{ describeIssue(issue) }}</small>
                </li></ul>
              </details><span v-else>已核验</span></td>
            </tr></tbody>
          </table>
        </div>
      </details>
      <details v-if="report.scenarios.length" class="portfolio">
        <summary>成本和滑点对照</summary>
        <p>全榜使用同一批可模拟信号。已到期尝试中 {{ report.limit_coverage.known }}/{{ report.limit_coverage.attempted }} 条入场、退出均有实际涨跌停价。</p>
        <div class="table-wrap">
          <table><thead><tr><th scope="col">情景</th><th scope="col">双边费率</th><th scope="col">单边滑点</th><th scope="col">净超额</th><th scope="col">平均最大回撤</th></tr></thead>
            <tbody><tr v-for="scenario in report.scenarios" :key="scenario.id">
              <th scope="row">{{ scenarioLabels[scenario.id] }}</th>
              <td>{{ scenario.fee_pct.toFixed(2) }}%</td><td>{{ scenario.slippage_pct.toFixed(2) }}%</td>
              <td>{{ signed(scenario.net_excess_pct, ' 个百分点') }}</td><td>{{ signed(scenario.drawdown_pct, '%') }}</td>
            </tr></tbody>
          </table>
        </div>
      </details>
      </template>
    </template>
  </details>
</template>

<script setup lang="ts">
import { computed, onUnmounted, ref, watch } from 'vue'
import { fetchShortArchiveOutcomes, type PortfolioIssue, type ShortArchiveCohort, type ShortArchiveMetrics, type ShortArchiveReport } from '../api/client'
import { createLatestLoader } from '../utils/latestLoader'
import { signed } from '../utils/strategyDisplay'
import ShortPortfolioComparison from './ShortPortfolioComparison.vue'

const props = defineProps<{ date?: string; showStatus?: boolean }>()
const report = ref<ShortArchiveReport | null>(null)
const loading = ref(false)
const error = ref('')
const byEvidence = ref(false)
const open = ref(false)
const portfolioOpen = ref(false)
const portfolioGroup = ref<'top5' | 'rank6_10'>('top5')
const ranks: ShortArchiveCohort[] = ['top5', 'rank6_10', 'after10', 'top10', 'all']
const evidence: ShortArchiveCohort[] = ['index_aligned', 'index_inactive', 'index_unknown', 'peer_confirmed', 'peer_unconfirmed', 'peer_unknown']
const labels: Record<ShortArchiveCohort, string> = {
  top5: '前 5', top10: '前 10', rank6_10: '第 6–10 名', after10: '第 11 名以后', all: '全榜', index_aligned: '指数共振', index_inactive: '指数未共振',
  index_unknown: '指数资料不足', peer_confirmed: '有三板同行佐证', peer_unconfirmed: '未见三板同行佐证', peer_unknown: '同行资料不足',
}
const statuses = { frozen: '已冻结', closed: '休市', unknown: '日历待核对', pending: '待归档', retry: '待重试', missing: '缺档' }
const scenarioLabels = { low: '低费用', base: '基准', stress: '费用与滑点压力' }
const eventLabels: Record<string, string> = {
  buy: '模拟买入', sell: '模拟卖出', buy_locked: '买入受限', buy_unavailable: '买入资料不足',
  exit_locked: '卖出受限，继续持有', unavailable: '退出资料不足，继续持有',
  repeated: '已有持仓', full: '仓位已满', buy_suspended: '全天停牌，未买入', exit_suspended: '全天停牌，继续持有',
}
const delayedLabels = { exit_locked: '卖出受限', exit_suspended: '全天停牌', unavailable: '退出资料不足' }
const delayed = computed(() => report.value?.portfolio?.delayed_positions?.[portfolioGroup.value] ?? [])
const delayedWeight = computed(() => delayed.value.reduce((sum, row) => sum + row.weight_pct, 0))
const revisionLabels = { comparison_added: '补齐对照账本', data_rechecked: '重新核对资料', earlier_day_rechecked: '随前序日结更新', source_corrected: '行情或指数订正' }
const issueFields = { fill: '日线或复权', limit: '涨跌停价', close: '收盘估值', indices: '指数收盘' }
const issuePhases = { entry: '买入', exit: '卖出', mark: '估值' }
const portfolioRows = computed(() => {
  const portfolio = report.value?.portfolio
  if (!portfolio) return []
  const peerDays = new Map(portfolio.comparison?.rank6_10.days.map(day => [day.date, day]))
  return [...portfolio.days].reverse().flatMap(review => {
    const day = portfolioGroup.value === 'rank6_10' ? peerDays.get(review.date) : review
    return day ? [{ day, review }] : []
  })
})
function describeIssue(issue: PortfolioIssue) {
  const name = issue.group === 'benchmark' ? '沪深指数' : labels[issue.group]
  return `${name}${issue.code ? ' · ' + issue.code : ''} · ${issuePhases[issue.phase]} · ${issue.fields.map(field => issueFields[field]).join('、')}`
}
function displayTime(value: string) {
  return new Intl.DateTimeFormat('zh-CN', { dateStyle: 'short', timeStyle: 'short', timeZone: 'Asia/Shanghai' }).format(new Date(value))
}
const missing = computed(() => report.value?.calendar.filter(day => day.state === 'missing').length ?? 0)
const rows = computed(() => (byEvidence.value ? evidence : ranks)
  .map(key => ({ key, data: report.value?.groups[key] }))
  .filter((row): row is { key: ShortArchiveCohort; data: ShortArchiveMetrics } => !!row.data))
const loader = createLatestLoader<ShortArchiveReport>({
  pending: state => loading.value = state,
  resolve: value => report.value = value,
  reject: () => error.value = '榜单效果读取失败。',
})
function load() {
  error.value = ''
  return loader.load(signal => fetchShortArchiveOutcomes(props.date, signal))
}
function opened(event: Event) {
  open.value = (event.currentTarget as HTMLDetailsElement).open
  if (open.value && !report.value) load()
}
watch(() => props.date, () => {
  loader.cancel()
  report.value = null
  portfolioGroup.value = 'top5'
  if (open.value) load()
})
watch(() => props.showStatus, value => {
  if (value && !report.value && !loading.value) load()
}, { immediate: true })
onUnmounted(loader.dispose)
</script>

<style scoped>
.archive-outcomes { margin: 14px 0; padding: 14px 16px; background: #111c2c; border: 1px solid #2d405a; border-radius: 10px; }
summary { cursor: pointer; color: #e4edf9; font-weight: 600; }
p, small { color: #a9bad1; font-size: 12px; line-height: 1.55; }
.pending { color: #f1bf73; }
.delayed-positions { margin: 10px 0 16px; }
.delayed-positions h3 { margin: 0; font-size: 14px; }
.delayed-positions a { color: #9ac9fc; white-space: nowrap; }
.archive-calendar, .portfolio { margin: 12px 0; padding: 10px; border: 1px solid #2d405a; border-radius: 6px; }
.archive-calendar ul { padding-left: 20px; max-height: 245px; overflow: auto; color: #a9bad1; font-size: 12px; line-height: 1.8; }
small { display: block; }
.controls { display: flex; flex-wrap: wrap; gap: 8px; margin: 10px 0; }
button { background: #132036; border: 1px solid #405471; color: #e4ebf6; border-radius: 6px; padding: 5px 9px; cursor: pointer; }
button[aria-pressed=true] { background: #244366; }
.table-wrap { overflow-x: auto; }
table { width: 100%; border-collapse: collapse; font-size: 13px; }
th, td { text-align: left; padding: 8px; border-bottom: 1px solid #2d405a; }
</style>
