<template>
  <section class="risk-panel" aria-label="持仓风险监控">
    <header>
      <div>
        <h2>持仓风险监控</h2>
        <p v-if="board">{{ board.date }} · {{ board.count }} 只持仓 · {{ board.items.filter(i => i.selected).length }} 只在盘中监控池</p>
      </div>
      <button :disabled="loading" @click="refresh">{{ loading ? '核对中…' : '刷新' }}</button>
    </header>
    <p v-if="error" class="warn" role="alert">{{ error }}</p>
    <template v-if="board">
      <p v-if="!board.enabled || !board.include_holdings" class="warn">
        {{ !board.enabled ? '后台监控已关闭。' : '持仓优先监控已关闭。' }}
        <router-link to="/notifications">查看持仓联动设置</router-link>
      </p>
      <p v-else-if="!board.count">暂无有效持仓。<router-link to="/review/journal?tab=trades">录入成交</router-link> 或在自选中登记持仓。截图对账本身不会新增交易。</p>
      <p v-else class="timing">
        {{ board.period ? board.period + ' 分钟采样' : '采样周期待核对' }}
        {{ board.next_at ? ' · 下次计划 ' + clock(board.next_at) : '' }} · 此处刷新只读取缓存
      </p>
      <p v-if="board.invalid.length" class="warn">台账缺少有效买入记录，未纳入 {{ board.invalid.join('、') }}</p>
      <p v-if="board.unmatched.length" class="warn">快照股数与持仓不符，请核对 {{ board.unmatched.join('、') }}</p>
      <div class="reminder" v-if="noticeDay===board.date && board.remind_snapshot" role="status">
        <span>今日仓位待核对，请检查成交后的完整快照、总资产和各股市值或现价。<router-link to="/review/journal?tab=trades">去截图对账</router-link></span>
        <button @click="noticeDay=''">知道了</button>
      </div>
      <p v-if="board.last_complete">最近完整快照 · {{ board.last_complete }} {{ board.captured_time || '按日' }}</p>
      <p v-if="board.estimate_note">暂不估算仓位 · {{ board.estimate_note }}</p>
      <p v-else-if="board.items.some(i=>i.estimate)">估算按全仓同一时点采样价重新计算，假设快照后没有出入金或其他资产变化。仅供参考，集中度提醒仍按当日快照判断。</p>
      <div v-for="item in board.items" :key="item.code" class="risk-card">
        <div class="stock-head">
          <router-link :to="'/stock/' + item.code">{{ item.name }} <small>{{ item.code }}</small></router-link>
          <span :class="{warn: item.state !== '已取得样本'}">{{ item.state }}</span>
        </div>
        <div class="figures">
          <div><small>{{ item.source === 'journal' ? '台账' : '手工' }}持仓</small><strong>{{ item.quantity }} 股</strong></div>
          <div><small>{{ item.estimate ? '采样估算仓位' : '今日快照仓位' }}</small>
            <strong :class="{warn: (item.estimate?.weight ?? item.weight ?? 0) >= 40}">{{ item.estimate ? item.estimate.weight.toFixed(2)+'%' : item.weight == null ? '待对账' : item.weight.toFixed(2) + '%' }}</strong>
            <small v-if="item.estimate && item.weight != null">快照 {{ item.weight.toFixed(2) }}%</small>
          </div>
          <div><small>{{ item.sample_time ? clock(item.sample_time) : '今日采样' }}</small><strong>{{ item.price?.toFixed(2) ?? '待取数' }}</strong></div>
          <div><small>{{ item.closed?.slice(5) }} 收盘</small><strong>{{ item.close?.toFixed(2) ?? '待同步' }}</strong></div>
        </div>
        <p v-if="item.broker_price != null || item.broker_cost != null">今日券商快照 · 现价 {{ item.broker_price?.toFixed(3) ?? '—' }} 元 · 成本 {{ item.broker_cost?.toFixed(3) ?? '—' }} 元</p>
        <HoldingScenarios :name="item.name" :items="item.scenarios" />
        <HoldingScenarios v-if="item.estimate" :name="item.name" :items="item.estimate.scenarios" estimated />
        <p v-if="item.prior_low != null">
          前日低点 {{ item.prior_low.toFixed(2) }} 元（{{ item.prior_date }}）
          <template v-if="item.broker_price != null">
            · 快照价较该低点
            <strong :class="{warn:item.broker_price < item.prior_low}">{{ ((item.broker_price/item.prior_low-1)*100).toFixed(2) }}%</strong>
            · 原价参考，未代替行情采样
          </template>
        </p>
        <p v-if="item.weight == null">集中度待核对 · 需当天股数一致的完整快照和总资产。<router-link to="/review/journal?tab=trades">截图对账</router-link></p>
        <p v-if="!item.expected_close || item.closed !== item.expected_close" class="warn">最新收盘资料待核对，历史收盘价仅供对照。</p>
        <ul v-if="item.checks.some(c => c.active)">
          <li v-for="c in item.checks.filter(c => c.active)" :key="c.id" :class="{high: c.level === 2}">
            <b>{{ c.name }} {{ c.value }}{{ c.unit }}</b>
            <small>{{ type(c.id) }} · {{ c.id.endsWith('weight') ? board.snapshot_date : clock(c.time) }}</small>
            <p>{{ c.rule }}</p>
          </li>
        </ul>
        <p v-else>已取得的证据中暂无触发。缺失的检查不作判断。</p>
        <div v-if="item.changes?.length" class="evolution">
          <p v-for="entry in item.changes" :key="entry.mode+entry.name">
            <b :class="entry.change==='已解除'||entry.change==='缓解' ? 'better' : 'warn'">{{ entry.change }} · {{ entry.name }}</b>
            {{ entry.mode==='intraday'?'采样':'收盘' }} {{ clock(entry.previous) }} → {{ clock(entry.current) }}
          </p>
        </div>
        <p v-if="board.period===30">每 30 分钟比较一次采样点，期间触发又恢复的变化可能漏掉。</p>
        <details>
          <summary>可判断 {{ item.checks.length }} / {{ checklist.length }} 项 · 查看规则与缺口</summary>
          <div v-for="entry in checklist" :key="entry.id" class="check-line">
            <span>{{ type(entry.id) }} · {{ entry.name }}</span>
            <span>{{ outcome(item,entry.id) }}</span>
          </div>
          <p>盘中只比较已闭合的采样点，可能错过区间内的极值。高开需首个 30 分钟开盘价，收盘后再用日线和复权因子核对。提醒中心保留触发时证据。</p>
        </details>
        <details class="audit">
          <summary>用 Kimi 复核买入理由</summary>
          <p>核对原始理由，避免把后来的判断当作当时的依据。</p>
          <textarea :aria-label="item.name+'买入理由'" v-model="drafts[item.code]" rows="3" maxlength="500"
            placeholder="写下当时的买入依据，以及什么情况会证明它不成立" />
          <label><input type="checkbox" v-model="includePatterns[item.code]" /> 附加历史行为汇总（至少 10 笔有效样本的行为类别、笔数、5 日平均涨跌和上涨笔数）</label>
          <p>复核记录保存在服务器，可在台账的交易分析中查看。点按后发送上方文字、证券代码与名称、行情及规则证据。不会附加余额、股数、成本和仓位。请先移除文字中的隐私信息。</p>
          <button :disabled="!!running || !drafts[item.code]?.trim()" @click="review(item)">
            {{ running === item.code ? '核对中…' : '发送并复核' }}
          </button>
          <p class="warn" v-if="failures[item.code]">{{ failures[item.code] }}</p>
          <template v-if="reviews[item.code]">
            <p>{{ reviews[item.code].model }} · {{ clock(reviews[item.code].created_at) }} · {{ reviews[item.code].cached ? '复用相同证据' : '已复核' }}</p>
            <p v-if="reviews[item.code].source !== signature(item)" class="warn">理由或证据已变更，下方为此前意见。</p>
            <section v-for="(label,key) in labels" :key="key">
              <h3>{{ label }}</h3>
              <p v-if="!reviews[item.code].result[key].length">暂无</p>
              <p v-for="(point,i) in reviews[item.code].result[key]" :key="i">{{ point.text }}
                <small>依据 {{ point.evidence_ids.map(id => reviews[item.code].labels[id]).join('、') }}</small>
              </p>
            </section>
          </template>
        </details>
      </div>
      <router-link v-if="board.count" to="/notifications">打开提醒中心 →</router-link>
    </template>
  </section>
</template>

<script setup lang="ts">
import { onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import HoldingScenarios from './HoldingScenarios.vue'
import { fetchHoldingRisk, reviewHoldingRisk } from '../api/client'
import type { HoldingRiskBoard, HoldingRiskRow, HoldingRiskReview } from '../api/client'
import { createLatestLoader } from '../utils/latestLoader'

const props = defineProps<{ refreshKey?: string }>()
const board = ref<HoldingRiskBoard>()
const noticeDay = ref('')
let lastNotice = ''
function remindOnce(data:HoldingRiskBoard) {
  if (!data.remind_snapshot) { noticeDay.value=''; return }
  if (lastNotice===data.date) return
  lastNotice=data.date
  const key='stocks_snapshot_reminder_day'
  try {
    if(localStorage.getItem(key)===data.date) return
    localStorage.setItem(key,data.date)
  } catch { /* Storage is optional in private browsing. */ }
  noticeDay.value=data.date
}
const loading = ref(false)
const error = ref('')
const includePatterns=reactive<Record<string,boolean>>({})
const drafts = reactive<Record<string,string>>({})
const running = ref('')
const failures = reactive<Record<string,string>>({})
const reviews = reactive<Record<string,HoldingRiskReview & {source:string}>>({})
const labels = { counter_evidence:'可能推翻理由的证据', supporting_evidence:'仍支持的部分', uncertainties:'待确认', next_checks:'下一步核对' }
const checklist = [
  ['intraday-risk_support','跌破前日低点'], ['intraday-risk_gap','高开低走'], ['intraday-risk_reversal','冲高回落'],
  ['close-risk_support','跌破前日低点'], ['close-risk_gap','高开低走'], ['close-risk_reversal','冲高回落'],
  ['close-risk_stall','高位放量滞涨'], ['close-risk_churn','连续高换手走弱'], ['close-risk_lag','显著弱于指数'],
  ['close-risk_weight','单票仓位集中'],
].map(([id,name]) => ({id,name}))
const type = (id:string) => id.endsWith('weight') ? '快照' : id.startsWith('intraday') ? '盘中' : '收盘'
const clock = (t:string) => new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Shanghai',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false}).format(new Date(t))
function outcome(item:HoldingRiskRow, id:string) {
  const signal = item.checks.find(c => c.id === id)
  return signal ? (signal.active ? '触发' : '未触发') + ' · ' + signal.value + signal.unit : '资料不足'
}
const loader = createLatestLoader<HoldingRiskBoard>({
  resolve: data => {
    error.value = ''
    board.value = data
    remindOnce(data)
    for (const item of data.items) drafts[item.code] ??= item.reason
  },
  reject: () => { error.value = '持仓监控读取失败，请稍后刷新。'; board.value = undefined },
  pending: value => { loading.value = value },
})
function refresh() {
  return loader.load(fetchHoldingRisk)
}
function signature(item:HoldingRiskRow) {
  return JSON.stringify([drafts[item.code],includePatterns[item.code],item.sample_time,item.closed,item.checks])
}
async function review(item:HoldingRiskRow) {
  const code = item.code
  if (running.value || !drafts[code]?.trim()) return
  running.value = code
  failures[code] = ''
  const source = signature(item)
  try {
    reviews[code] = { ...await reviewHoldingRisk(code,drafts[code].trim(),!!includePatterns[code]), source }
  } catch (e:any) {
    const message = e.response?.data?.detail
    failures[code] = typeof message === 'string' ? message : '复核未完成，规则提醒仍可使用。'
  } finally { running.value = '' }
}
let timer:ReturnType<typeof setInterval>
watch(() => props.refreshKey, refresh)
onMounted(() => {
  refresh()
  timer = setInterval(() => { if (!document.hidden && !loading.value) refresh() }, 60000)
})
onUnmounted(() => { clearInterval(timer); loader.dispose() })
</script>

<style scoped>
.risk-panel { border:1px solid #2c405a; border-radius:12px; background:#101c2c; padding:18px; margin-bottom:14px; color:#dae6f5; font-size:14px; min-width:0; }
header,.stock-head,.check-line { display:flex; gap:8px; justify-content:space-between; align-items:center; flex-wrap:wrap; }
h2 { font-size:18px; margin:0; }
h3 { margin-top:12px; font-size:14px; }
p,small { font-size:12px; color:#acbfd6; line-height:1.7; margin:5px 0; }
.timing { color:#9ecaff; }
.reminder { display:flex; align-items:center; gap:10px; flex-wrap:wrap; justify-content:space-between; padding:10px; border:1px solid #675335; border-radius:8px; background:#30291e; color:#ffda9e; font-size:13px; line-height:1.8; }
.reminder button { color:inherit; border:1px solid #806741; padding:8px; border-radius:6px; background:transparent; cursor:pointer; }
.evolution { border-top:1px solid #30435e; padding-top:6px; }
.evolution b { display:inline-block; margin-right:6px; }
.better { color:#76d6c2; }
.risk-card { padding:14px; border-radius:9px; background:#16253a; border:1px solid #30435e; margin:12px 0; }
.stock-head>a { font-size:17px; text-decoration:none; font-weight:600; }
.stock-head span { color:#74d6bb; font-size:13px; }
.figures { display:grid; grid-template-columns:repeat(4,minmax(0,1fr)); gap:8px; margin:10px 0; }
.figures strong { display:block; font-size:17px; font-variant-numeric:tabular-nums; }
.warn,.stock-head .warn { color:#ffd08a; }
ul { list-style:none; padding:0; margin:8px 0; }
li { border-left:3px solid #e8ad55; padding:5px 10px; margin:7px 0; background:#111e30; }
li small,.audit small { display:block; }
li.high { border-color:#fc807e; color:#ffaaa6; }
summary { cursor:pointer; padding:11px 0; color:#a6cdff; }
.check-line { padding:7px 0; font-size:12px; border-top:1px solid #2b4059; }
textarea { width:100%; background:#101c2c; color:#e1edfa; border:1px solid #3f5877; padding:10px; line-height:1.6; border-radius:6px; }
.audit button { background:#2257a9; padding:9px 15px; }
@media(max-width:680px) {
  .risk-panel,.risk-card { padding:12px; }
  .figures { grid-template-columns:repeat(2,minmax(0,1fr)); }
  .risk-panel { overflow-wrap:anywhere; }
}
</style>
