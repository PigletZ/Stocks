<template>
  <section class="value-strategy">
    <header class="heading">
      <div>
        <h1>价值观察</h1>
        <p>先核对盈利和现金流，再看相对同行的价格</p>
      </div>
      <div class="controls">
        <label for="value-date">收盘快照</label>
        <select id="value-date" :value="selectedDate ?? ''" @change="changeDate">
          <option value="">最新</option>
          <option v-for="date in data?.dates" :key="date" :value="date">{{ date }}</option>
        </select>
        <template v-if="data?.versions.length && (data.versions.length > 1 || selectedVersion)">
          <label for="value-version">版本</label>
          <select id="value-version" :value="selectedVersion ?? ''" @change="changeVersion">
            <option value="">最新 v{{ data.versions[0].version }}</option>
            <option v-for="item in data.versions" :key="item.version" :value="item.version">v{{ item.version }} · {{ formatTime(item.generated_at) }}</option>
          </select>
        </template>
        <button :disabled="loading" @click="load(current?.page ?? 1)">刷新</button>
      </div>
    </header>
    <MobileSection title="个股估值诊断" hint="估值依据与风险" :reveal="diagnosisCode">
      <ValueDiagnosis :date="selectedDate ?? current?.date ?? undefined" :code="diagnosisCode"
        :version="selectedVersion ?? (current?.date === selectedDate || !selectedDate ? current?.version : undefined)" />
    </MobileSection>
    <p v-if="data?.update_failed && !selectedDate && !loading" class="panel error" role="status">
      最近一次生成未完成，页面显示已有的完整快照。
    </p>
    <div v-if="data?.missing_dates?.length && !loading" class="panel error" role="status">
      <p>待补价值快照 {{ data.missing_dates.join('、') }}。任务会自动重试。</p>
      <p v-for="note in data.gap_notes" :key="note">{{ note }}</p>
    </div>
    <p v-if="error" class="panel error" role="alert">{{ error }}</p>
    <p v-else-if="loading" class="panel" role="status">正在读取收盘快照…</p>
    <p v-else-if="data?.status === 'snapshot_missing'" class="panel" role="status">
      {{ data.versions.length ? '该日没有所选版本。' : data.date ? `${data.date} 暂无完整快照。` : '暂无完整快照。财报和收盘数据齐备后，由晚间任务生成。' }}
      <button v-if="selectedDate" @click="setDate(undefined)">查看最新</button>
    </p>
    <template v-else-if="current">
      <div class="overview panel">
        <div><strong>{{ current.total }}</strong><span>只价值候选</span></div>
        <div><strong>{{ current.date }}</strong><span>收盘行情</span></div>
        <div><strong>{{ current.report_period }}</strong><span>财务报告期</span></div>
        <div><strong>{{ current.coverage.quoted }}/{{ current.coverage.universe }}</strong><span>有成交且滚动市盈率为正</span></div>
      </div>
      <p v-if="current.recovered" class="panel" role="status">这期估值快照于 {{ formatTime(current.generated_at) }} 补齐。</p>
      <ValueVersionComparison v-if="current.date && current.versions.length > 1" :key="current.date + '-' + current.versions[0].version"
        :date="current.date" :versions="current.versions" :initial-code="diagnosisCode" />
      <MobileSection title="估值修复跟踪" :reveal="selectedCode"
        :hint="current.repair?.ready ? current.repair.items.length+' 只跟踪中' : '证据待补'">
        <ValueRepairPanel :key="current.date + '-' + current.version" :date="current.date ?? ''" :version="current.version"
          :selected-code="selectedCode" v-bind="current.repair" />
      </MobileSection>
      <section class="panel results">
        <p v-if="!current.items.length" role="status">这期暂无通过财务和估值筛选的股票。</p>
        <div v-else class="table-wrap">
          <table class="candidate-list">
            <thead>
              <tr><th scope="col">股票</th><th scope="col">正常化市盈率</th><th scope="col">现金流与风险</th><th scope="col">依据</th></tr>
            </thead>
            <tbody>
              <template v-for="item in current.items" :key="item.code">
                <tr>
                  <td><router-link :to="{ name: 'stock-detail', params: { code: item.code } }">{{ item.name }}</router-link>
                    <small>{{ item.code }} · {{ item.industry }} · {{ item.close.toFixed(2) }} 元</small></td>
                  <td data-label="正常化市盈率"><strong>{{ item.normalized_pe.toFixed(2) }} 倍</strong>
                    <small>同行 {{ item.peer_pe.toFixed(2) }} 倍 · 低 {{ percentage(item.discount) }}</small></td>
                  <td data-label="现金流与风险"><strong>覆盖 {{ item.cash_coverage.toFixed(2) }} 倍</strong><small>{{ riskText(item) }}</small></td>
                  <td><button :aria-expanded="expanded === item.code" @click="expanded = expanded === item.code ? '' : item.code">
                    {{ expanded === item.code ? '收起' : '展开' }}</button>
                    <router-link v-if="current.date" class="review-link"
                      :to="strategyReviewLink('value', item.code, current.date, current.version)">加入复盘观察</router-link></td>
                </tr>
                <tr v-if="expanded === item.code" class="evidence">
                  <td colspan="4">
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
                    </div>
                    <router-link :to="{ path: '/financial', query: { codes: item.code, basis: 'cumulative' } }">查看财务分析</router-link>
                    <ValueEvidenceReview :key="item.code + current.date + current.version" :code="item.code"
                      :date="current.date ?? ''" :version="current.version" />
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
        </ul>
        <p>可估值 {{ current.coverage.normalized }} 只 · 价值规则 v{{ current.rules.version }}</p>
        <p>快照 v{{ current.version }} · 生成于 {{ formatTime(current.generated_at) }}。</p>
      </details>
    </template>
  </section>
</template>

<script setup lang="ts">
import { computed, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { fetchValueStrategy, type ValueStrategyRow, type ValueStrategySnapshot } from '../api/client'
import { createLatestLoader } from '../utils/latestLoader'
import { signed, strategyReviewLink, yuan } from '../utils/strategyDisplay'
import ValueEvidenceReview from './ValueEvidenceReview.vue'
import ValueRepairPanel from './ValueRepairPanel.vue'
import ValueDiagnosis from './ValueDiagnosis.vue'
import MobileSection from './layout/MobileSection.vue'
import ValueVersionComparison from './ValueVersionComparison.vue'

const route = useRoute()
const router = useRouter()
const selectedDate = computed(() => typeof route.query.value_date === 'string' ? route.query.value_date : undefined)
const selectedVersion = computed(() => {
  const version = Number(route.query.value_version)
  return Number.isSafeInteger(version) && version > 0 && typeof route.query.value_version === 'string' ? version : undefined
})
const selectedCode = computed(() => typeof route.query.value_code === 'string' ? route.query.value_code : undefined)
const diagnosisCode = computed(() => typeof route.query.value_diagnose === 'string' ? route.query.value_diagnose : undefined)
const data = ref<ValueStrategySnapshot | null>(null)
const current = computed(() => data.value?.status === 'ready' ? data.value : null)
const loading = ref(false)
const error = ref('')
const expanded = ref('')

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
  return loader.load(signal => fetchValueStrategy(selectedDate.value, page, signal, selectedVersion.value))
}

function setDate(date: string | undefined) {
  router.replace({ query: { ...route.query, value_date: date, value_code: undefined, value_version: undefined } })
}

function changeDate(event: Event) {
  setDate((event.target as HTMLSelectElement).value || undefined)
}

function changeVersion(event: Event) {
  const version = (event.target as HTMLSelectElement).value || undefined
  router.replace({ query: { ...route.query, value_date: current.value?.date ?? selectedDate.value, value_version: version } })
}

watch([selectedDate, selectedVersion], () => load(), { immediate: true })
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
button { white-space: nowrap; }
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
.review-link { display: block; margin-top: 6px; color: #9ac9fc; white-space: nowrap; }
.evidence td { background: #101a2a; }
.evidence-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(185px, 1fr)); gap: 12px; margin-bottom: 10px; }
.evidence p { margin: 3px 0; }
.paging { justify-content: center; margin-top: 14px; }
.error { color: #fecaca; }
summary { cursor: pointer; }
@media (min-width:681px) and (max-width:960px) and (max-height:500px) {
  .heading>div:first-child { display:none; }
  .heading .controls { gap:6px; width:100%; }
  .controls select { flex:1; }
  .overview { padding:6px; margin:8px 0; }
}
@media (max-width:680px) {
  .panel { padding:12px; margin:12px 0; }
  h1 { font-size:22px; }
  .heading>div:first-child { display:none; }
  .controls { min-width:0; gap:6px; display:grid; grid-template-columns:auto minmax(0,1fr) auto; width:100%; }
  .controls select { width:100%; }
  .controls button { grid-area:1/3; }
  #value-version { grid-column:2/-1; }
  .overview { grid-template-columns:repeat(2,minmax(0,1fr)); gap:6px; padding:8px; }
  .overview div { padding:6px 8px; }
  .overview strong { font-size:15px; }
  .overview span { line-height:1.4; }
  .panel.results { padding:0; border:0; background:none; }
}
</style>
