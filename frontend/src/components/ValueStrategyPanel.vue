<template>
  <section class="value-strategy">
    <header class="heading">
      <div>
        <h1>{{ combined ? '价值＋量价' : '价值观察' }}</h1>
        <p>{{ combined ? '价值候选中的正式转强、临界观察、近期守位及高位延续' : '先核对盈利和现金流，再看相对同行的价格' }}</p>
      </div>
      <div class="controls">
        <label for="value-date">收盘快照</label>
        <select id="value-date" :value="selectedDate ?? ''" @change="changeDate">
          <option value="">最新</option>
          <option v-for="date in data?.dates" :key="date" :value="date">{{ date }}</option>
        </select>
        <button :disabled="loading" @click="load(current?.page ?? 1)">刷新</button>
      </div>
    </header>
    <p v-if="data?.update_failed && !selectedDate && !loading" class="panel error" role="status">
      最近一次生成未完成，页面显示已有的完整快照。
    </p>
    <p v-if="error" class="panel error" role="alert">{{ error }}</p>
    <p v-else-if="loading" class="panel" role="status">正在读取收盘快照…</p>
    <p v-else-if="data?.status === 'snapshot_missing'" class="panel" role="status">
      {{ data.date ? `${data.date} 暂无完整快照。` : '暂无完整快照。财报和收盘数据齐备后，由晚间任务生成。' }}
      <button v-if="selectedDate" @click="setDate(undefined)">查看最新</button>
    </p>
    <template v-else-if="current">
      <div class="overview panel">
        <div><strong>{{ current.total }}</strong><span>{{ combined ? '只价值候选有短线状态' : '只价值候选' }}</span></div>
        <div><strong>{{ current.date }}</strong><span>收盘行情</span></div>
        <div><strong>{{ current.report_period }}</strong><span>财务报告期</span></div>
        <div v-if="combined"><strong>{{ current.coverage.signal_covered }}/{{ current.coverage.qualified }}</strong><span>可核对短线条件</span></div>
        <div v-else><strong>{{ current.coverage.quoted }}/{{ current.coverage.universe }}</strong><span>有成交且滚动市盈率为正</span></div>
      </div>
      <section class="panel results">
        <div v-if="combined" class="controls signal-summary">
          <span v-for="state in signalStates" :key="state">{{ signalLabels[state] }} <b>{{ current.counts[state] ?? 0 }}</b></span>
          <label for="value-order">排序</label>
          <select id="value-order" v-model="order">
            <option value="signal">信号优先</option>
            <option value="value">估值优先</option>
          </select>
        </div>
        <p v-if="!current.items.length" role="status">{{ combined ? '这期暂无带短线信号的价值候选。' : '这期暂无通过财务和估值筛选的股票。' }}</p>
        <div v-else class="table-wrap">
          <table>
            <thead>
              <tr><th scope="col">股票</th><th scope="col">正常化市盈率</th><th scope="col">现金流与风险</th>
                <th v-if="combined" scope="col">短线信号</th><th scope="col">依据</th></tr>
            </thead>
            <tbody>
              <template v-for="item in current.items" :key="item.code">
                <tr>
                  <td><router-link :to="{ name: 'stock-detail', params: { code: item.code } }">{{ item.name }}</router-link>
                    <small>{{ item.code }} · {{ item.industry }} · {{ item.close.toFixed(2) }} 元</small></td>
                  <td><strong>{{ item.normalized_pe.toFixed(2) }} 倍</strong>
                    <small>同行 {{ item.peer_pe.toFixed(2) }} 倍 · 低 {{ percentage(item.discount) }}</small></td>
                  <td><strong>覆盖 {{ item.cash_coverage.toFixed(2) }} 倍</strong><small>{{ riskText(item) }}</small></td>
                  <td v-if="combined && item.momentum">
                    <strong :class="{ formal: item.momentum.state === 'candidate' }">{{ signalLabels[item.momentum.state] }}</strong>
                    <small>{{ item.momentum.date }} 触发 · 收盘 {{ signed(item.momentum.day_change, '%') }} · {{ item.momentum.amount_multiple.toFixed(2) }} 倍</small>
                    <small v-if="item.momentum.index_status === 'aligned'" class="formal">指数共振</small>
                  </td>
                  <td><button :aria-expanded="expanded === item.code" @click="expanded = expanded === item.code ? '' : item.code">
                    {{ expanded === item.code ? '收起' : '展开' }}</button></td>
                </tr>
                <tr v-if="expanded === item.code" class="evidence">
                  <td :colspan="combined ? 5 : 4">
                    <div class="evidence-grid">
                      <div><strong>盈利基准</strong><p v-for="(profit, index) in item.annual_adjusted" :key="index">
                        {{ current.annual_periods[index].slice(0, 4) }} 年扣非 {{ yuan(profit) }}元</p>
                        <p>近 12 个月扣非 {{ yuan(item.adjusted_ttm) }}元</p>
                        <p>估值采用 {{ yuan(item.normalized_profit) }}元，取三年中位数与近 12 月扣非的较低值。</p>
                      </div>
                      <div><strong>估值与财务</strong><p>滚动市盈率 {{ item.pe_ttm.toFixed(2) }} 倍 · 同行业有效样本 {{ item.peer_count }} 只</p>
                        <p>近 12 个月经营现金流 {{ yuan(item.operating_cash_ttm) }}元</p>
                        <p v-if="item.capex_ttm != null">同期资本开支 {{ yuan(item.capex_ttm) }}元</p>
                        <p>报告期资产负债率 {{ percentage(item.debt_ratio) }} · 最新数据公告 {{ item.announced_on }}</p>
                        <p>投资、估值变动与处置正收益占税前利润 {{ percentage(item.other_profit_ratio) }}</p>
                      </div>
                      <div v-if="item.momentum"><strong>量价依据</strong>
                        <p>{{ item.momentum.date }} · {{ signalLabels[item.momentum.state] }}</p>
                        <p>参考突破位 {{ item.momentum.breakout_level.toFixed(2) }} 元 · 距前 20 日均价 {{ signed(item.momentum.distance, '%') }}</p>
                        <p>当日成交额为前 10 日中位数的 {{ item.momentum.amount_multiple.toFixed(2) }} 倍</p>
                      </div>
                    </div>
                    <router-link :to="{ path: '/financial', query: { codes: item.code, basis: 'cumulative' } }">查看财务分析</router-link>
                  </td>
                </tr>
              </template>
            </tbody>
          </table>
        </div>
        <nav v-if="current.pages > 1" class="controls paging" aria-label="价值候选分页">
          <button :disabled="current.page === 1" @click="load(current.page - 1)">上一页</button>
          <span>{{ current.page }} / {{ current.pages }} 页</span>
          <button :disabled="current.page === current.pages" @click="load(current.page + 1)">下一页</button>
        </nav>
      </section>
      <details class="panel">
        <summary>筛选与样本口径</summary>
        <ul>
          <li>沪深主板非金融股。有实际成交、滚动市盈率为正，上市满一年，排除 ST 和退市股票。</li>
          <li>三个完整年报的扣非利润、经营现金流均为正。近 12 个月经营现金流覆盖扣非至少 {{ percentage(current.rules.min_cash_coverage) }}，资产负债率至多 {{ percentage(current.rules.max_debt_ratio) }}。</li>
          <li>近 12 个月扣非利润至少为归母净利润的 {{ percentage(current.rules.min_adjusted_profit_ratio) }}。投资、估值变动和资产处置正收益合计至多为税前利润的 {{ percentage(current.rules.max_investment_ratio) }}。</li>
          <li>正常化市盈率＝当日总市值 ÷ 盈利基准。同行至少 {{ current.rules.min_peer_count }} 家，按同口径计算，相对同行中位数至少低 {{ percentage(current.rules.min_discount) }}。</li>
          <li>近 {{ current.signal_days.length }} 个交易日按各日生效的短线规则核对。近期守位要求收盘仍在原突破位上方，且处于当日规则的均价范围内。</li>
        </ul>
        <p>可估值 {{ current.coverage.normalized }} 只 · 价值规则 v{{ current.rules.version }} · 收盘短线规则 v{{ current.signal_rule_version }}</p>
        <p>生成于 {{ formatTime(current.generated_at) }}，财报和行情以该日快照记录为准。</p>
      </details>
    </template>
  </section>
</template>

<script setup lang="ts">
import { computed, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { fetchValueStrategy, type ValueSignal, type ValueStrategyMode, type ValueStrategyRow, type ValueStrategySnapshot } from '../api/client'
import { createLatestLoader } from '../utils/latestLoader'
import { signed, yuan } from '../utils/strategyDisplay'

const props = defineProps<{ mode: ValueStrategyMode }>()
const route = useRoute()
const router = useRouter()
const combined = computed(() => props.mode === 'combined')
const selectedDate = computed(() => typeof route.query.value_date === 'string' ? route.query.value_date : undefined)
const data = ref<ValueStrategySnapshot | null>(null)
const current = computed(() => data.value?.status === 'ready' ? data.value : null)
const order = ref<'value' | 'signal'>('signal')
const loading = ref(false)
const error = ref('')
const expanded = ref('')
const signalLabels = { candidate: '当日正式', near: '临界观察', recent_holding: '近期守位', extended: '高位延续' }
const signalStates = Object.keys(signalLabels) as ValueSignal[]

function percentage(value: number) {
  return `${(value * 100).toFixed(0)}%`
}

function riskText(row: ValueStrategyRow) {
  if (row.capex_ttm != null && row.capex_ttm > row.operating_cash_ttm) return '资本开支超过经营现金流'
  if (row.adjusted_yoy != null && row.adjusted_yoy < 0) return `报告期扣非同比 ${signed(row.adjusted_yoy * 100, '%')}`
  if (row.debt_ratio >= .6) return `资产负债率 ${percentage(row.debt_ratio)}`
  return row.adjusted_yoy == null ? '扣非同比待核对' : `报告期扣非同比 ${signed(row.adjusted_yoy * 100, '%')}`
}

function formatTime(value: string) {
  return new Date(value).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false })
}

const loader = createLatestLoader<ValueStrategySnapshot>({
  pending: state => loading.value = state,
  resolve: snapshot => data.value = snapshot,
  reject: () => { error.value = '价值快照读取失败，请刷新重试。' },
})

function load(page = 1) {
  error.value = ''
  expanded.value = ''
  return loader.load(signal => fetchValueStrategy(props.mode, order.value, selectedDate.value, page, signal))
}

function setDate(date: string | undefined) {
  router.replace({ query: { ...route.query, value_date: date } })
}

function changeDate(event: Event) {
  setDate((event.target as HTMLSelectElement).value || undefined)
}

watch([() => props.mode, selectedDate, order], () => load(), { immediate: true })
onUnmounted(loader.dispose)
</script>

<style scoped>
h1 { margin: 0 0 7px; font-size: 27px; color: #f2f6fc; }
p, li { font-size: 13px; line-height: 1.6; color: #a9bad1; }
.heading, .controls { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; }
.heading { justify-content: space-between; }
.heading p { margin: 0; }
.controls { font-size: 12px; }
select, button { background: #132036; border: 1px solid #405471; border-radius: 6px; padding: 7px 9px; color: #e4ebf6; font: inherit; cursor: pointer; }
button:disabled { opacity: .5; cursor: default; }
a { color: #a9d1ff; text-decoration: none; }
a:hover { text-decoration: underline; }
select:focus-visible, button:focus-visible, a:focus-visible { outline: 2px solid #93c5fd; outline-offset: 2px; }
.panel { padding: 16px; margin: 16px 0; background: #111c2c; border: 1px solid #2d405a; border-radius: 10px; }
.overview { display: grid; grid-template-columns: repeat(auto-fit, minmax(125px, 1fr)); gap: 10px; }
.overview div { padding: 9px 11px; border-radius: 6px; background: #15263c; }
.overview strong, .overview span { display: block; }
.overview span, small { color: #a9bad1; font-size: 12px; line-height: 1.5; }
.table-wrap { overflow-x: auto; }
table { width: 100%; border-collapse: collapse; font-size: 13px; }
th, td { padding: 10px 9px; text-align: left; border-bottom: 1px solid #2d405a; }
td small { display: block; }
td strong { color: #e8f0fa; }
.formal { color: #b2eadb; }
.signal-summary { margin-bottom: 10px; }
.signal-summary span { background: #15263c; border-radius: 5px; padding: 5px 7px; }
.evidence td { background: #101a2a; }
.evidence-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(185px, 1fr)); gap: 12px; margin-bottom: 10px; }
.evidence p { margin: 3px 0; }
.paging { justify-content: center; margin-top: 14px; }
.error { color: #fecaca; }
summary { cursor: pointer; }
</style>
