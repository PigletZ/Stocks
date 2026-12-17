<template>
  <main class="discovery">
    <nav class="module-tabs" aria-label="策略类型">
      <button v-for="option in tabs" :key="option.id" :aria-pressed="tab === option.id" @click="setTab(option.id)">
        {{ option.title }}
      </button>
    </nav>
    <template v-if="tab === 'short'">
    <header class="page-header">
      <div>
        <h1>策略发现</h1>
        <p>短线量价转强 · 按收盘数据找出值得进一步核对的股票</p>
      </div>
      <div class="date-tools">
        <label for="strategy-date">行情日期</label>
        <input id="strategy-date" type="date" :value="selectedDate || data?.date || ''" :max="today" @change="changeDate" />
        <button :disabled="!previousDate || loading" @click="setDate(previousDate)">前一交易日</button>
        <button @click="latest">最新</button>
        <button :disabled="loading" @click="load(page)">刷新</button>
      </div>
    </header>

    <MobileSection title="单股诊断与策略跟踪" hint="参数 · 榜单效果" :reveal="route.query.archive_status==='1'">
      <StrategyDiagnosis :date="selectedDate ?? data?.date ?? undefined" />
      <StrategyCalibration />
      <ShortStrategyOutcomes :date="selectedDate" :show-status="route.query.archive_status === '1'" />
    </MobileSection>
    <p v-if="error" class="state error" role="alert">{{ error }}</p>
    <p v-else-if="loading" class="state" role="status">正在核对日线与复权因子…</p>
    <template v-else-if="data">
      <section class="overview" aria-label="筛选概况">
        <div class="headline">
          <span>正式候选</span>
          <strong>{{ data.counts?.candidate ?? '—' }} <small v-if="data.counts">只</small></strong>
          <span>行情 {{ data.date || '待确认' }} · 规则 v{{ data.rule_version }}<template v-if="data.snapshot_at"> · 已冻结榜单</template></span>
        </div>
        <div v-if="data.coverage" class="coverage">
          <div>
            <b>{{ data.coverage.quoted }} / {{ data.coverage.universe }}</b>
            <span>股票池有有效当日报价</span>
          </div>
          <div>
            <b>{{ data.coverage.evaluated }} / {{ data.coverage.liquid }}</b>
            <span>达到成交额门槛且具备所需历史数据</span>
          </div>
        </div>
        <div v-if="data.latest_available && data.latest_closed && data.latest_available < data.latest_closed" class="state warning">
          已确认收盘至 {{ data.latest_closed }}，最新可用日线为 {{ data.latest_available }}。
        </div>
      </section>

      <div v-if="data.status !== 'ready'" class="state warning" role="status">
        {{ statusText[data.status] }}
        <button v-if="data.latest_available && data.latest_available !== data.date" @click="setDate(data.latest_available)">
          查看 {{ data.latest_available }}
        </button>
      </div>

      <section v-if="data.status === 'ready'" class="results" aria-labelledby="candidate-heading">
        <header>
          <h2 id="candidate-heading">{{ strategyViewLabels[data.view] }}</h2>
          <span v-if="data.total">按放量倍数排序</span>
        </header>
        <nav class="strategy-views" aria-label="查看策略结果">
          <button v-for="mode in views" :key="mode" :aria-pressed="mode === data.view" @click="setView(mode)">
            {{ strategyViewLabels[mode] }} <b>{{ data.counts?.[mode] ?? '—' }}</b>
          </button>
        </nav>
        <p v-if="data.view === 'near'" class="view-note">
          复权日涨幅达到 {{ data.rules.near_min_change_pct }}% 且不足 {{ data.rules.min_change_pct }}%，其余条件均达标。
        </p>
        <p v-if="data.view === 'extended'" class="view-note">
          距前 {{ data.rules.history_days }} 日均价高于 {{ data.rules.max_average_distance_pct }}%，其余条件均达标。
        </p>
        <p v-if="watchMessage" class="notice" role="status">{{ watchMessage }}</p>
        <p v-if="data.total === 0" class="state">所选交易日暂无符合条件的股票。</p>
        <div v-if="data.items.length" class="table-wrap">
          <table class="candidate-list">
            <thead>
              <tr><th scope="col">股票</th><th scope="col">收盘与涨幅</th><th scope="col">成交额</th><th scope="col">突破与位置</th><th scope="col">操作</th></tr>
            </thead>
            <tbody>
              <template v-for="item in data.items" :key="item.code">
                <tr>
                  <td>
                    <router-link :to="{ name: 'stock-detail', params: { code: item.code } }">{{ item.name }}</router-link>
                    <small>{{ item.code }}<template v-if="item.industry"> · {{ item.industry }}</template></small>
                    <div class="evidence-actions">
                      <button class="index-trigger" :class="{ aligned: item.index_confirmation.status === 'aligned' }"
                        :aria-expanded="isExpanded(item.code, 'index')" :aria-controls="'index-' + item.code"
                        @click="toggleEvidence(item.code, 'index')">
                        {{ indexLabels[item.index_confirmation.status] }}{{ item.index_confirmation.rechecked?' · 事后核对':'' }}
                      </button>
                      <button v-if="item.peer_evidence?.some(board => board.pool)" class="peer-trigger"
                        :aria-expanded="isExpanded(item.code, 'peer')" :aria-controls="'peer-' + item.code"
                        @click="toggleEvidence(item.code, 'peer')">
                        {{ peerSummary(item.peer_evidence) }}
                      </button>
                    </div>
                    <small v-if="!item.peer_evidence?.some(board => board.pool)">{{ item.peer_evidence ? '三板暂无同业样本' : '缺行业分类，暂无佐证' }}</small>
                  </td>
                  <td data-label="收盘与涨幅">
                    <strong>{{ item.close.toFixed(2) }} 元</strong>
                    <small class="up">+{{ item.daily_change_pct.toFixed(2) }}% · 复权</small>
                  </td>
                  <td data-label="成交额">
                    <strong class="signal">{{ item.amount_multiple.toFixed(2) }} 倍</strong>
                    <small>{{ yuan(item.amount) }} · 基准 {{ yuan(item.typical_amount) }}</small>
                  </td>
                  <td>
                    <strong>高出前 {{ data.rules.breakout_days }} 日最高收盘 {{ item.breakout_pct.toFixed(2) }}%</strong>
                    <small>突破位 {{ item.breakout_level.toFixed(2) }} 元 · 距前 {{ data.rules.history_days }} 日均价 +{{ item.average_distance_pct.toFixed(2) }}%</small>
                  </td>
                  <td class="review-actions"><button :disabled="item.watched || saved[item.code] || saving[item.code]" @click="add(item)">
                    {{ item.watched || saved[item.code] ? '已在自选' : saving[item.code] ? '添加中…' : '加自选' }}
                  </button><router-link v-if="data.date && data.snapshot_at && view === 'candidate'"
                    :to="strategyReviewLink('short', item.code, data.date)">加入复盘观察</router-link></td>
                </tr>
                <tr v-if="isExpanded(item.code, 'index')" class="index-row">
                  <td colspan="5">
                    <section :id="'index-' + item.code" :aria-label="item.name + '指数背景'">
                      <h3>{{ item.index_confirmation.name }} · {{ item.index_confirmation.date }}</h3>
                      <p v-if="item.index_confirmation.rechecked" class="notice">冻结时指数资料不足。按现有缓存补核当日共振，未变更原榜及当时证据。</p>
                      <div class="index-metrics">
                        <div><strong>{{ signed(item.index_confirmation.change_pct, '%') }}</strong><small>指数日涨幅</small></div>
                        <div><strong>{{ signed(item.index_confirmation.average_distance_pct, '%') }}</strong><small>指数距前 {{ data.index_rules.baseline_days }} 日均价</small></div>
                        <div><strong>{{ signed(item.index_confirmation.excess_pct, ' 个百分点') }}</strong><small>个股涨幅较指数</small></div>
                      </div>
                      <p v-if="item.index_confirmation.status === 'unknown'" class="notice">
                        指数行情覆盖 {{ item.index_confirmation.valid_days }}/{{ item.index_confirmation.required_days }} 日，暂无法确认共振。
                      </p>
                      <p class="index-rule">指数日涨幅至少 {{ data.index_rules.min_index_change_pct }}%，站上前 {{ data.index_rules.baseline_days }} 日均价，个股涨幅高出指数至少 {{ data.index_rules.min_excess_pct }} 个百分点。</p>
                    </section>
                  </td>
                </tr>
                <tr v-if="isExpanded(item.code, 'peer') && item.peer_evidence" class="peer-row">
                  <td colspan="5">
                    <section :id="'peer-' + item.code" :aria-label="item.name + '同业佐证'">
                      <h3>{{ item.industry }} · {{ data.date }} 同业佐证</h3>
                      <div class="peer-grid">
                        <article v-for="board in item.peer_evidence" :key="board.board">
                          <strong>{{ boardLabels[board.board] }}</strong>
                          <small v-if="board.pool">放量突破 {{ board.matches }} 只 · 可核对 {{ board.evaluated }}/{{ board.pool }} 只</small>
                          <small v-else>当前行业没有同板样本</small>
                          <small v-if="board.pool && !board.evaluated">日线或复权因子不足</small>
                          <ul v-if="board.examples.length">
                            <li v-for="example in board.examples" :key="example.code">
                              <router-link :to="{ name: 'stock-detail', params: { code: example.code } }">{{ example.name }} {{ example.code }}</router-link>
                              <small>+{{ example.daily_change_pct.toFixed(2) }}% · {{ example.amount_multiple.toFixed(2) }} 倍 · {{ yuan(example.amount) }}</small>
                              <small v-if="example.index_confirmation.status === 'aligned'" class="peer-index">与{{ example.index_confirmation.name }}共振{{example.index_confirmation.rechecked?' · 事后核对':''}}</small>
                            </li>
                          </ul>
                          <small v-if="board.matches > board.examples.length">展示放量倍数最高的 {{ board.examples.length }} 只</small>
                        </article>
                      </div>
                    </section>
                  </td>
                </tr>
              </template>
            </tbody>
          </table>
        </div>
        <nav v-if="data.pages > 1" class="paging" aria-label="候选分页">
          <button :disabled="data.page <= 1" @click="load(data.page - 1)">上一页</button>
          <span>{{ data.page }} / {{ data.pages }} 页 · {{ data.total }} 只</span>
          <button :disabled="data.page >= data.pages" @click="load(data.page + 1)">下一页</button>
        </nav>
      </section>

      <details class="rules">
        <summary>筛选条件与数据口径</summary>
        <ul>
          <li>沪深主板。排除 ST、退市、上市未满一年及上市日期未知的股票。</li>
          <li>复权日涨幅 {{ data.rules.min_change_pct }}% 至 {{ data.rules.max_change_pct }}%，收盘突破此前 {{ data.rules.breakout_days }} 个交易日最高收盘。</li>
          <li>当日成交额至少 {{ yuan(data.rules.min_amount) }}，且达到此前 {{ data.rules.amount_days }} 日成交额中位数的 {{ data.rules.min_amount_multiple }} 倍。</li>
          <li>收盘不低于此前 {{ data.rules.history_days }} 日平均收盘价，距离不超过 {{ data.rules.max_average_distance_pct }}%。</li>
          <li>同业佐证核对创业板、科创板和北交所。同日复权涨幅至少 2%，突破同样的收盘区间，成交额至少 {{ yuan(data.peer_min_amount) }} 且达到基准的 1.5 倍。</li>
          <li>指数共振参考同日收盘。沪市主板看上证指数，深市主板看深证成指，三板佐证分别看创业板指、科创50、北证50。</li>
        </ul>
        <p v-if="data.coverage">行情窗口 {{ data.coverage.window_start }} 至 {{ data.coverage.window_end }}。</p>
        <p>基准窗口排除所选日。价格使用当日因子换算，缺行情或因子时不纳入筛选。历史日期按当前缓存及股票名单重新计算。</p>
      </details>
    </template>
    </template>
    <ValueStrategyPanel v-else />
  </main>
</template>

<script setup lang="ts">
import { computed, onUnmounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { addToWatchlist, fetchStrategyDiscovery, type StrategyCandidate, type StrategyDiscovery, type StrategyPeerBoard, type StrategyView } from '../api/client'
import StrategyDiagnosis from '../components/StrategyDiagnosis.vue'
import StrategyCalibration from '../components/StrategyCalibration.vue'
import ShortStrategyOutcomes from '../components/ShortStrategyOutcomes.vue'
import ValueStrategyPanel from '../components/ValueStrategyPanel.vue'
import MobileSection from '../components/layout/MobileSection.vue'
import { createLatestLoader } from '../utils/latestLoader'
import { signed, strategyReviewLink, strategyViewLabels, yuan } from '../utils/strategyDisplay'

const route = useRoute()
const router = useRouter()
const tabs = [
  { id: 'short', title: '短线量价转强' }, { id: 'value', title: '价值观察' },
] as const
type StrategyTab = typeof tabs[number]['id']
const tab = computed<StrategyTab>(() => route.query.tab === 'value' || route.query.tab === 'combined' ? 'value' : 'short')
const selectedDate = computed(() => typeof route.query.date === 'string' ? route.query.date : undefined)
const views: StrategyView[] = ['candidate', 'near', 'extended']
const view = computed<StrategyView>(() => route.query.view === 'near' || route.query.view === 'extended' ? route.query.view : 'candidate')
const today = new Date().toLocaleDateString('sv-SE', { timeZone: 'Asia/Shanghai' })
const data = ref<StrategyDiscovery | null>(null)
const previousDate = computed(() => {
  const current = selectedDate.value || data.value?.date
  return current ? data.value?.dates.find(day => day < current) : undefined
})
const loading = ref(false)
const page = ref(1)
const error = ref('')
const watchMessage = ref('')
type EvidenceKind = 'index' | 'peer'
const expandedEvidence = ref<{ code: string; kind: EvidenceKind } | null>(null)
const saved = reactive<Record<string, boolean>>({})
const saving = reactive<Record<string, boolean>>({})
let disposed = false

const statusText = {
  calendar_missing: '本地交易日历尚未确认，暂时无法选择真实交易日。',
  window_missing: '已确认的交易日不足以覆盖筛选窗口。',
  session_open: '所选交易日尚未收盘，收盘日线入库后可以查看。',
  non_trading_day: '所选日期为休市日，请选择有行情的交易日。',
  quotes_missing: '所选日期暂无股票池内的有效行情。',
  history_missing: '达到成交额门槛的股票尚缺足够的历史日线或复权因子。',
}
const boardLabels = { chinext: '创业板', star: '科创板', beijing: '北交所' }
const indexLabels = { aligned: '指数共振', inactive: '指数未达共振', unknown: '指数待核对' }

function isExpanded(code: string, kind: EvidenceKind) {
  return expandedEvidence.value?.code === code && expandedEvidence.value.kind === kind
}

function toggleEvidence(code: string, kind: EvidenceKind) {
  expandedEvidence.value = isExpanded(code, kind) ? null : { code, kind }
}

function peerSummary(boards: StrategyPeerBoard[]) {
  const matches = boards.reduce((total, board) => total + board.matches, 0)
  if (matches) return `同业佐证 ${matches} 只 · ${boards.filter(board => board.matches).length} 板`
  const evaluated = boards.reduce((total, board) => total + board.evaluated, 0)
  const pool = boards.reduce((total, board) => total + board.pool, 0)
  if (!evaluated) return '同业资料待核对'
  return evaluated < pool ? '已核对样本未见佐证' : '未见同业放量突破'
}

function errorText(value: unknown, fallback: string) {
  const detail = (value as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail
  return typeof detail === 'string' ? detail : fallback
}

const loader = createLatestLoader<StrategyDiscovery>({
  pending: value => loading.value = value,
  resolve: value => { data.value = value; page.value = value.page },
  reject: value => { data.value = null; error.value = errorText(value, '筛选读取失败，请刷新重试。') },
})

function load(next = 1) {
  error.value = ''
  watchMessage.value = ''
  expandedEvidence.value = null
  return loader.load(signal => fetchStrategyDiscovery(selectedDate.value, next, signal, view.value))
}

function setView(next: StrategyView) {
  if (next !== view.value) router.replace({ query: { ...route.query, view: next === 'candidate' ? undefined : next } })
}

function setTab(next: StrategyTab) {
  if (next !== tab.value) router.replace({ query: { ...route.query, tab: next === 'short' ? undefined : next } })
}

function setDate(date?: string) {
  if (date === selectedDate.value) {
    load()
  } else {
    router.replace({ query: { ...route.query, date } })
  }
}

function changeDate(event: Event) {
  setDate((event.target as HTMLInputElement).value || undefined)
}

function latest() {
  setDate()
}

async function add(item: StrategyCandidate) {
  if (item.watched || saved[item.code] || saving[item.code]) return
  saving[item.code] = true
  watchMessage.value = ''
  try {
    await addToWatchlist(item.code)
    if (disposed) return
    saved[item.code] = true
    watchMessage.value = `${item.name}已加入默认自选分组。`
  } catch (reason) {
    if (disposed) return
    const status = (reason as { response?: { status?: number } })?.response?.status
    if (status === 409) saved[item.code] = true
    watchMessage.value = errorText(reason, '自选添加未确认，请在自选页核对。')
  } finally {
    delete saving[item.code]
  }
}

watch([tab, selectedDate, view], () => tab.value === 'short' ? load() : loader.cancel(), { immediate: true })
watch(() => route.query.tab, current => {
  if (current === 'combined') router.replace({ query: { ...route.query, tab: 'value' } })
}, { immediate: true })
onUnmounted(() => { disposed = true; loader.dispose() })
</script>

<style scoped>
.discovery { max-width: 1400px; margin: auto; padding: 26px; min-width: 0; color: #d7dfec; font-variant-numeric: tabular-nums; }
.module-tabs { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 20px; }
.module-tabs button[aria-pressed=true] { background: #24446a; border-color: #78a5d1; }
.page-header, .date-tools, .results header, .paging { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
.page-header, .results header { justify-content: space-between; }
h1 { margin: 0 0 8px; color: #f2f6fc; font-size: 27px; }
h2 { font-size: 17px; margin: 0; }
p, li, .date-tools, .results header span { line-height: 1.7; font-size: 13px; }
.page-header p, .results header span { color: #a9bad1; margin: 0; }
button, input { background: #132036; border: 1px solid #405471; border-radius: 6px; padding: 8px 10px; color: #e4ebf6; font: inherit; font-size: 12px; }
button { cursor: pointer; white-space: nowrap; }
button:disabled { opacity: .48; cursor: default; }
button:focus-visible, a:focus-visible, input:focus-visible { outline: 2px solid #93c5fd; outline-offset: 2px; }
input[type=date] { color-scheme: dark; }
.overview, .results, .rules { padding: 18px; margin: 18px 0; background: #111c2c; border: 1px solid #2d405a; border-radius: 10px; }
.overview { display: grid; grid-template-columns: minmax(125px, .6fr) minmax(0, 2fr); gap: 16px; align-items: center; }
.headline { display: grid; gap: 6px; color: #a9bad1; font-size: 12px; }
.headline strong { color: #e5f0ff; font-size: 34px; }
.headline small { display: inline; font-weight: 400; }
.coverage { display: grid; grid-template-columns: repeat(2,minmax(0,1fr)); gap: 12px; }
.coverage div { min-width: 0; padding: 12px; background: #15263c; border-radius: 7px; }
.coverage b, .coverage span { display: block; }
.coverage b { font-size: 17px; margin-bottom: 6px; }
.coverage span, small { color: #a9bad1; font-size: 12px; line-height: 1.6; }
.state { padding: 10px; color: #b2c1d6; font-size: 13px; line-height: 1.7; }
.warning { grid-column: 1 / -1; background: #2c2318; border: 1px solid #58422a; border-radius: 7px; color: #f4cf8b; }
.warning button { margin-left: 8px; }
.error { color: #fecaca; }
.notice { color: #a9c9f6; }
.strategy-views { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 12px; }
.strategy-views button[aria-pressed=true] { background: #24446a; border-color: #78a5d1; }
.strategy-views b { margin-left: 5px; color: #b0d5ff; }
.view-note { color: #f4cf8b; margin: 8px 0 0; }
.table-wrap { overflow-x: auto; margin-top: 10px; }
table { width: 100%; border-collapse: collapse; font-size: 13px; }
td, th { padding: 12px 9px; text-align: left; white-space: nowrap; border-bottom: 1px solid #2d405a; }
.evidence-actions { display: flex; flex-wrap: wrap; gap: 5px; max-width: 225px; margin-top: 5px; }
.peer-trigger, .index-trigger { padding: 3px 7px; font-size: 11px; }
.peer-trigger { color: #acd3ff; }
.index-trigger { color: #b9c8dc; }
.index-trigger.aligned { background: #193833; border-color: #3e7467; color: #b2eadb; }
.peer-index { color: #b2eadb; }
.peer-row > td, .index-row > td { padding: 14px 10px; white-space: normal; background: #101a2a; }
.peer-row h3, .index-row h3 { margin: 0 0 10px; font-size: 14px; }
.peer-grid, .index-metrics { display: grid; grid-template-columns: repeat(auto-fit,minmax(188px,1fr)); gap: 9px; }
.peer-grid article, .index-metrics div { min-width: 0; padding: 10px; background: #15263c; border-radius: 6px; }
.index-rule { color: #a9bad1; margin: 10px 0 0; }
.peer-grid ul { margin: 8px 0 0; padding: 0; list-style: none; }
.peer-grid li + li { margin-top: 6px; }
th { color: #a9bad1; font-weight: 500; }
small { display: block; margin-top: 3px; }
a, .signal { color: #9ac9fc; text-decoration: none; }
.review-actions a { display: block; margin-top: 6px; }
.up { color: #ff9a9c; }
.paging { justify-content: flex-end; margin-top: 14px; font-size: 12px; }
.rules summary { cursor: pointer; font-size: 14px; }
.rules ul { padding-left: 20px; }
.rules p, .rules li { color: #a9bad1; }
@media (max-width: 870px) {
  .discovery { padding: 18px; }
  .overview { grid-template-columns: 1fr; }
}
@media (min-width:681px) and (max-width:960px) and (max-height:500px) {
  .discovery { padding:8px 12px; }
  .module-tabs { margin:0 0 6px; }
  .page-header>div:first-child { display:none; }
  .date-tools { width:100%; gap:6px; }
  .date-tools input { flex:1; }
  .overview,.results { padding:10px; margin:8px 0; }
  .overview { grid-template-columns:minmax(140px,1fr) 2fr; gap:8px; }
  .headline { gap:2px; }
  .headline strong { font-size:19px; }
  .coverage div { padding:6px 8px; }
  .coverage b { font-size:14px; margin-bottom:2px; }
}
@media (max-width:680px) {
  .discovery { padding:12px; }
  .module-tabs { position:sticky; top:0; z-index:4; padding:5px 0 8px; background:#0b0f19; margin-bottom:2px; }
  .module-tabs button { flex:1; font-size:14px; }
  h1 { font-size:22px; }
  .page-header>div:first-child { display:none; }
  .date-tools { display:grid; width:100%; grid-template-columns:minmax(135px,1fr) auto auto auto; gap:5px; text-align:center; }
  .date-tools label { position:absolute; width:1px; height:1px; overflow:hidden; clip-path:inset(50%); }
  .date-tools input { width:100%; padding:5px 2px; }
  .date-tools button { font-size:13px; padding:5px 7px; }
  .overview,.results,.rules { padding:12px; margin:12px 0; }
  .overview { gap:8px; padding:10px; }
  .headline { grid-template-columns:auto auto 1fr; align-items:center; gap:4px 8px; }
  .headline strong { font-size:20px; }
  .headline span:last-child { text-align:right; }
  .coverage { gap:6px; }
  .coverage div { padding:6px 8px; }
  .coverage b { font-size:14px; margin-bottom:1px; }
  .coverage span { line-height:1.4; }
  .strategy-views { gap:4px; }
  .strategy-views button { padding:5px 2px; font-size:13px; flex:1; }
  .strategy-views b { margin-left:2px; }
  .evidence-actions { max-width:none; }
  .index-metrics { grid-template-columns:1fr; }
  .index-metrics div { display:flex; flex-wrap:wrap; gap:6px; justify-content:space-between; }
}
</style>
