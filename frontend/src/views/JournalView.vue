<template>
  <div class="page">
    <p v-if="dataError" class="error-message" role="alert">{{ dataError }}</p>
    <div class="page-header">
      <h1>复盘日志</h1>
      <div class="tab-nav">
        <button class="tab-btn" :class="{ active: tab === 'note' }" @click="switchTab('note')">复盘笔记</button>
        <button class="tab-btn" :class="{ active: tab === 'trades' }" @click="switchTab('trades')">交易台账</button>
        <button class="tab-btn" :class="{ active: tab === 'positions' }" @click="switchTab('positions')">当前持仓</button>
        <button class="tab-btn" :class="{ active: tab === 'plans' }" @click="switchTab('plans')">风险计划</button>
        <button class="tab-btn" :class="{ active: tab === 'analysis' }" @click="switchTab('analysis')">交易分析</button>
        <button class="tab-btn" :class="{ active: tab === 'returns' }" @click="switchTab('returns')">账户收益</button>
      </div>
    </div>

    <DecisionDesk v-if="tab==='plans'" />
    <AccountReturns v-else-if="tab==='returns'" />
    <template v-else>
    <p v-if="statsReady && (stats.estimated_fees || stats.pending_fees)" class="check">
      成交费用 · {{ stats.estimated_fees }} 笔预估，{{ stats.pending_fees }} 笔待补。持仓成本暂含预估，待补部分暂按零计。
      <template v-if="stats.estimated_sells">另有 {{ stats.estimated_sells }} 笔卖出预估盈亏 {{ fmtMoney(stats.estimated_realized ?? null) }} 元。</template>
      <template v-if="stats.pending_sells">{{ stats.pending_sells }} 笔卖出等待补费。</template>
      买卖任一端有预估或待补费用，均暂不计入已核算盈亏和胜率。
    </p>
    <p v-if="stats.incomplete_sell_count" class="error-message">有 {{ stats.incomplete_sell_count }} 笔卖出缺少买入成本，相关盈亏留空，不计入胜率。请先补齐记录。</p>
    <p v-if="noteError" class="error-message" role="alert">{{ noteError }}</p>
    <div class="stats-row">
      <div class="stat-card">
        <div class="stat-label">已核算盈亏 · {{ statsReady ? stats.confirmed_sells : '—' }} 笔卖出</div>
        <div class="stat-value" :class="statsReady ? changeClass(stats.total_realized) : ''">{{ statsReady ? fmtMoney(stats.total_realized) : '—' }}</div>
      </div>
      <div class="stat-card">
        <div class="stat-label">卖出胜率<template v-if="statsReady"> · {{ stats.win_count }}胜 {{ stats.loss_count }}负 {{ stats.flat_count }}平</template></div>
        <div class="stat-value">{{ statsReady && stats.win_rate !== null ? stats.win_rate + '%' : '—' }}</div>
      </div>
      <div class="stat-card">
        <div class="stat-label">累计买入 / 卖出次数</div>
        <div class="stat-value">{{ statsReady ? stats.buy_count+' / '+stats.sell_count : '—' }}</div>
      </div>
      <div class="stat-card">
        <div class="stat-label">已录费用{{ stats.estimated_fees ? '（含预估）' : '' }}</div>
        <div class="stat-value">{{ statsReady ? fmtMoney(stats.total_fee) : '—' }}</div>
      </div>
    </div>

    <p v-if="statsReady && (stats.legacy_fees || stats.flat_count)" class="check">
      <template v-if="stats.legacy_fees">{{ stats.legacy_fees }} 笔历史费用沿用原记录，按已录金额核算。</template>
      <template v-if="stats.flat_count">持平卖出计入胜率分母，单独列为平局。</template>
    </p>
    </template>
    <!-- 复盘笔记 -->
    <div v-show="tab === 'note'" class="note-layout">
      <div class="panel calendar-panel">
        <div class="cal-head">
          <button class="btn-link" @click="shiftMonth(-1)">‹</button>
          <span>{{ calYear }} 年 {{ calMonth }} 月</span>
          <button class="btn-link" @click="shiftMonth(1)">›</button>
        </div>
        <div class="cal-grid">
          <div v-for="w in ['一','二','三','四','五','六','日']" :key="w" class="cal-week">{{ w }}</div>
          <div
            v-for="cell in calendarCells"
            :key="cell.key"
            class="cal-cell"
            :class="{ other: !cell.inMonth, today: cell.isToday, selected: cell.date === selectedDate }"
            @click="selectDate(cell.date)"
          >
            <span>{{ cell.day }}</span>
            <span class="dots">
              <i v-if="cell.hasNote" class="dot note-dot"></i>
              <i v-if="cell.hasTrade" class="dot trade-dot"></i>
            </span>
          </div>
        </div>
        <div class="cal-legend">
          <span><i class="dot note-dot"></i> 有笔记</span>
          <span><i class="dot trade-dot"></i> 有交易</span>
        </div>
      </div>

      <div class="panel editor-panel">
        <div class="panel-title">{{ selectedDate }} 复盘笔记</div>
        <textarea
          v-model="noteContent"
          :disabled="!noteReady"
          class="note-editor"
          placeholder="今日市场总结、操作回顾、明日计划..."
          rows="12"
        ></textarea>
        <input v-model="noteCodes" class="codes-input" placeholder="关联股票代码，逗号分隔（如 000001,600519）" />
        <div class="editor-actions">
          <button class="btn-primary" @click="onSaveNote" :disabled="saving || !noteReady">{{ saving ? '保存中...' : '保存' }}</button>
          <button class="btn-link danger" @click="onDeleteNote" v-if="noteExists">删除</button>
          <span v-if="savedTip" class="saved-tip">已保存</span>
        </div>
        <div v-if="dayTrades.length" class="day-trades">
          <div class="panel-title">当日交易</div>
          <div v-for="t in dayTrades" :key="t.id" class="day-trade-item">
            <span class="status-tag" :class="t.direction === 'buy' ? 'tag-up' : 'tag-down'">
              {{ t.direction === 'buy' ? '买入' : '卖出' }}
            </span>
            <span>{{ t.name || t.code }}</span>
            <span>{{ t.price }} × {{ t.quantity }}</span>
          </div>
        </div>
      </div>
    </div>

    <!-- 交易台账 -->
    <div v-show="tab === 'trades'">
      <JournalChecks v-if="tab==='trades'" :journal-version="journalVersion" @resolve="resolveIssue" />
      <HoldingScreenshotPanel ref="snapshots" :journal-version="journalVersion" @correct="correctTrade" @saved="journalVersion++" />
      <TradeScreenshotPanel :rates="rates" @imported="afterImport" />
      <div ref="draftBox"><TradeDraftBox v-if="tab==='trades'" :journal-version="journalVersion" @imported="afterImport" /></div>
      <MobileSection ref="entrySection" :title="editingId?'修改交易':'手动录入交易'" :hint="editingId ? form.code : form.code || '买入 · 卖出'" :reveal="formError">
      <div ref="editor" class="panel trade-editor">
        <div v-if="correction" class="check">
          {{ correction }}
          <button class="btn-link" @click="snapshots?.show()">返回对账</button>
          <button class="btn-link" @click="endCorrection">结束核对</button>
        </div>
        <div class="panel-title">{{ editingId ? '修改交易' : '录入交易' }} · 北京时间</div>
        <form class="trade-form" @submit.prevent="onAddTrade">
          <input inputmode="numeric" aria-label="股票代码" v-model="form.code" placeholder="代码 000001" required maxlength="6" />
          <select aria-label="买卖方向" v-model="form.direction">
            <option value="" disabled>买卖方向</option>
            <option value="buy">买入</option>
            <option value="sell">卖出</option>
          </select>
          <input inputmode="decimal" aria-label="成交价格" v-model.number="form.price" type="number" step="0.001" min="0.001" placeholder="价格" required />
          <input inputmode="numeric" aria-label="成交数量（股）" v-model.number="form.quantity" type="number" step="1" min="1" placeholder="数量(股)" required />
          <select aria-label="费用来源" v-model="mode">
            <option v-if="editingId" value="keep">保留原费用</option>
            <option value="estimated" :disabled="!rates">自动预估</option>
            <option value="confirmed">手填确认</option>
            <option value="pending">费用待补</option>
          </select>
          <span v-if="mode==='estimated'" class="fee-preview">{{ estimate ? estimate.total.toFixed(2)+' 元' : '等待输入' }}</span>
          <label v-if="mode==='confirmed'" class="fee-field"><span>费用（元）</span><input inputmode="decimal" v-model.number="form.fee" type="number" step="0.01" min="0" required placeholder="费用(元)" /></label>
          <input aria-label="北京时间" v-model="form.traded_at" type="datetime-local" step="any" required />
          <input v-model="form.note" placeholder="备注（可选）" class="note-field" />
          <button type="submit" class="btn-primary" :disabled="adding || !form.direction">{{ adding ? '提交中...' : editingId ? '保存修改' : '添加' }}</button>
          <button v-if="editingId" type="button" class="btn-link" :disabled="adding" @click="resetForm">取消修改</button>
        </form>
        <div class="fee-hint">
          <span v-if="mode==='estimated'">{{ estimate ? feeText(estimate) : rates ? '填写成交价和股数后预估费用' : '费率未加载，请手填或选择待补' }}</span>
          <span v-else-if="mode==='keep'">原费用 {{ form.fee }} 元 · {{ original && feeLabels[original.fee_mode] }}</span>
          <span v-else-if="mode==='pending'">暂计 0 元，留待核对</span>
          <router-link to="/system?tab=settings">交易费率</router-link>
        </div>
        <FeeReceipt v-if="original" :key="original.id" :trade="original" @apply="applyReceipt" />
        <div v-if="formError" class="error-message">{{ formError }}</div>
      </div>
      </MobileSection>

      <div class="panel">
        <div class="panel-title">
          交易记录（{{ trades.length }} 条）
          <input inputmode="numeric" v-model="filterCode" class="filter-input" placeholder="按代码过滤" @input="loadTrades" />
        </div>
        <div v-if="!trades.length" class="empty">暂无交易记录</div>
        <div v-else class="trade-scroll"><table class="result-table">
          <thead>
            <tr>
              <th>时间</th><th>代码</th><th>名称</th><th>方向</th>
              <th>价格</th><th>数量</th><th>金额</th><th>费用</th><th>备注</th><th></th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="t in trades" :key="t.id">
              <td class="time">{{ formatDateTime(t.traded_at) }}</td>
              <td class="code"><RouterLink :to="'/stock/'+t.code">{{ t.code }}</RouterLink></td>
              <td><RouterLink class="stock-link" :to="'/stock/'+t.code">{{ t.name }}</RouterLink></td>
              <td>
                <span class="status-tag" :class="t.direction === 'buy' ? 'tag-up' : 'tag-down'">
                  {{ t.direction === 'buy' ? '买入' : '卖出' }}
                </span>
              </td>
              <td data-label="成交价">{{ t.price }}</td>
              <td data-label="数量（股）">{{ t.quantity }}</td>
              <td data-label="金额（元）">{{ fmtMoney(t.amount) }}</td>
              <td data-label="费用（元）"><span :title="t.fee_details ? feeText(t.fee_details) : ''">{{ t.fee.toFixed(2) }} · {{ feeLabels[t.fee_mode] }}</span></td>
              <td class="note-cell">{{ t.note || '-' }}</td>
              <td><button class="btn-link" :disabled="adding" @click="edit(t)">修改</button>
                <button class="btn-link danger" :disabled="adding" @click="onDeleteTrade(t.id)">删除</button></td>
            </tr>
          </tbody>
        </table></div>
      </div>
    </div>

    <DisciplinePanel v-if="tab==='analysis'" :key="journalVersion+'-'+route.query.trade" :focus-id="Number(route.query.trade)||undefined" />
    <TradeAnalysisPanel v-if="tab === 'analysis'" :journal-version="journalVersion" />
    <!-- 当前持仓 -->
    <div v-show="tab === 'positions'">
      <HoldingRiskPanel v-if="tab === 'positions'" />
      <div class="panel">
        <div class="panel-title">当前持仓（FIFO 成本，按最新收盘价估值）</div>
        <div v-if="!positions.length" class="empty">暂无持仓</div>
        <table v-else class="result-table positions">
          <thead>
            <tr>
              <th>代码</th><th>名称</th><th>持仓数量</th><th>成本价</th><th>最新价</th>
              <th>浮动盈亏</th><th>浮盈%</th><th>已核算卖出盈亏</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="p in positions" :key="p.code">
              <td class="code"><RouterLink :to="'/stock/'+p.code">{{ p.code }}</RouterLink></td>
              <td><RouterLink class="stock-link" :to="'/stock/'+p.code">{{ p.name }}</RouterLink></td>
              <td data-label="持仓数量">{{ p.quantity }}</td>
              <td data-label="成本价">{{ p.cost_price }}</td>
              <td data-label="最新价">{{ p.close ?? '-' }}</td>
              <td data-label="浮动盈亏" :class="changeClass(p.unrealized_pnl)">{{ p.unrealized_pnl !== null ? fmtMoney(p.unrealized_pnl) : '-' }}</td>
              <td data-label="浮盈比例" :class="changeClass(p.unrealized_pct)">{{ p.unrealized_pct !== null ? p.unrealized_pct + '%' : '-' }}</td>
              <td data-label="已核算卖出盈亏" :class="changeClass(p.realized_pnl)">{{ fmtMoney(p.realized_pnl) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import DecisionDesk from '../components/DecisionDesk.vue'
import DisciplinePanel from '../components/DisciplinePanel.vue'
import { computed, nextTick, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import MobileSection from '../components/layout/MobileSection.vue'
import { createLatestLoader } from '../utils/latestLoader'
import FeeReceipt from '../components/FeeReceipt.vue'
import { feeText, feeLabels, quoteFee } from '../utils/tradeFees'
import { fetchRates, type Rates, type FeeMode } from '../api/client'
import HoldingRiskPanel from '../components/HoldingRiskPanel.vue'
import HoldingScreenshotPanel from '../components/HoldingScreenshotPanel.vue'
import TradeScreenshotPanel from '../components/TradeScreenshotPanel.vue'
import TradeDraftBox from '../components/TradeDraftBox.vue'
import JournalChecks from '../components/JournalChecks.vue'
import type { LedgerIssue } from '../api/client'
import TradeAnalysisPanel from '../components/TradeAnalysisPanel.vue'
import AccountReturns from '../components/AccountReturns.vue'
import { useRoute, useRouter, onBeforeRouteLeave } from 'vue-router'
import {
  createJournalTrade,
  editJournalTrade,
  deleteJournalTrade,
  deleteNote,
  fetchJournalStats,
  fetchJournalTrades,
  fetchNote,
  fetchNoteDates,
  fetchPositions,
  saveNote,
  type JournalStats,
  type JournalTrade,
  type PositionItem,
} from '../api/client'

type Tab = 'note' | 'trades' | 'positions' | 'analysis' | 'returns' | 'plans'
const tab = ref<Tab>('note')
const dataError = ref('')
const statsReady = ref(false)
let statsRequest = 0
const stats = ref<JournalStats>({ total_realized: 0, win_count: 0, loss_count: 0, win_rate: null, sell_count: 0, buy_count: 0, total_fee: 0 })

// ===== 日历与笔记 =====
const today = new Date()
const calYear = ref(today.getFullYear())
const calMonth = ref(today.getMonth() + 1)
const noteDates = ref<Set<string>>(new Set())
const tradeDates = ref<Set<string>>(new Set())
const selectedDate = ref(formatDate(today))
const route = useRoute()
if (typeof route.query.date === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(route.query.date)) {
  selectedDate.value = route.query.date
  calYear.value = Number(route.query.date.slice(0,4))
  calMonth.value = Number(route.query.date.slice(5,7))
}
const noteContent = ref('')
const noteReady = ref(false), noteError = ref(''), serverContent = ref(''), serverCodes = ref(''), draftFailed = ref(false)
let noteRequest = 0
const noteCodes = ref('')
const noteExists = ref(false)
const saving = ref(false)
const savedTip = ref(false)
const dayTrades = ref<JournalTrade[]>([])
const monthLoader = createLatestLoader<Awaited<ReturnType<typeof fetchNoteDates>>>({
  resolve: data => { noteDates.value = new Set(data.note_dates); tradeDates.value = new Set(data.trade_dates) },
  reject: () => { dataError.value = '日历标记刷新失败，当前标记可能不完整，请刷新后核对。' },
})

function formatDate(d: Date) {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}

const calendarCells = computed(() => {
  const y = calYear.value
  const m = calMonth.value
  const first = new Date(y, m - 1, 1)
  // 周一为一周起点
  const startOffset = (first.getDay() + 6) % 7
  const daysInMonth = new Date(y, m, 0).getDate()
  const daysInPrev = new Date(y, m - 1, 0).getDate()
  const cells: { key: string; date: string; day: number; inMonth: boolean; isToday: boolean; hasNote: boolean; hasTrade: boolean }[] = []
  const todayStr = formatDate(new Date())

  const pushCell = (d: Date, inMonth: boolean) => {
    const ds = formatDate(d)
    cells.push({
      key: ds,
      date: ds,
      day: d.getDate(),
      inMonth,
      isToday: ds === todayStr,
      hasNote: noteDates.value.has(ds),
      hasTrade: tradeDates.value.has(ds),
    })
  }
  for (let i = startOffset - 1; i >= 0; i--) pushCell(new Date(y, m - 2, daysInPrev - i), false)
  for (let d = 1; d <= daysInMonth; d++) pushCell(new Date(y, m - 1, d), true)
  let next = 1
  while (cells.length % 7 !== 0) pushCell(new Date(y, m, next++), false)
  return cells
})

async function loadMonthMarks() {
  const year = calYear.value, month = calMonth.value
  await monthLoader.load(() => fetchNoteDates(year, month))
}

function shiftMonth(delta: number) {
  let m = calMonth.value + delta
  if (m < 1) { calYear.value--; m = 12 }
  if (m > 12) { calYear.value++; m = 1 }
  calMonth.value = m
  loadMonthMarks()
}

async function selectDate(d: string) {
  if (draftFailed.value && !confirm('浏览器草稿保存失败，确定切换日期吗？')) return
  const request = ++noteRequest
  noteReady.value = false
  selectedDate.value = d
  savedTip.value = false
  noteError.value = ''
  try {
    const [note,trades] = await Promise.all([fetchNote(d),fetchJournalTrades(undefined,d,d)])
    if (request !== noteRequest) return
    serverContent.value = note.content; serverCodes.value = note.codes.join(',')
    noteContent.value = note.content; noteCodes.value = serverCodes.value
    noteExists.value = !!note.content; dayTrades.value = trades
    try { const draft = JSON.parse(localStorage.getItem(`stocks_review_draft_v2:${d}`)||'null'); if (typeof draft?.content === 'string' && (draft.content !== note.content || (typeof draft.codes === 'string' && draft.codes !== serverCodes.value))) { noteContent.value=draft.content; if (typeof draft.codes === 'string') noteCodes.value=draft.codes; noteError.value='已恢复浏览器草稿，请检查后保存。' } } catch { noteError.value='草稿读取失败，当前为服务器版本。' }
    noteReady.value = true
  } catch { if (request === noteRequest) noteError.value='笔记加载失败，请重新选择日期重试。' }
}

async function onSaveNote() {
  saving.value = true
  const date = selectedDate.value, content = noteContent.value, codeText = noteCodes.value
  try {
    const codes = codeText.split(/[,，\s]+/).map((s) => s.trim()).filter(Boolean)
    await saveNote(date, content, codes)
    if (selectedDate.value !== date) return
    serverContent.value = content; serverCodes.value = codeText
    storeDraft()
    noteExists.value = !!noteContent.value
    savedTip.value = true
    setTimeout(() => (savedTip.value = false), 2000)
    loadMonthMarks()
  } catch { noteError.value='保存失败，请重试；草稿保留在浏览器。' } finally {
    saving.value = false
  }
}

async function onDeleteNote() {
  if (!confirm('确认删除服务器上的这一天笔记？')) return
  const date = selectedDate.value, content = noteContent.value, codes = noteCodes.value
  try {
    await deleteNote(date)
    if (date !== selectedDate.value) return
    serverContent.value = ''; serverCodes.value = ''
    if (noteContent.value === content && noteCodes.value === codes) {
      noteContent.value = ''; noteCodes.value = ''
    } else noteError.value = '服务器笔记已删除；删除期间的新编辑已保留为草稿。'
    noteExists.value = false
    storeDraft()
    await loadMonthMarks()
  } catch (error: any) {
    if (date === selectedDate.value) noteError.value = error?.response?.data?.detail || '删除结果未能确认，请刷新核对；本地草稿保留。'
  }
}

// ===== 交易台账 =====
const trades = ref<JournalTrade[]>([])
const journalVersion = ref(0)
const snapshots = ref<InstanceType<typeof HoldingScreenshotPanel>>()
const editor = ref<HTMLElement>()
const entrySection=ref<InstanceType<typeof MobileSection>>()
function revealEntry(){
  entrySection.value?.show()
  nextTick(()=>editor.value?.scrollIntoView({block:'start'}))
}
const draftBox = ref<HTMLElement>()
const editingId = ref<number | null>(null)
const correction = ref('')
const filterCode = ref('')
const adding = ref(false)
const formError = ref('')
const tradesLoader = createLatestLoader<JournalTrade[]>({
  resolve: result => {
    trades.value = result
    if (noteReady.value && !filterCode.value) {
      dayTrades.value = result.filter(t=>beijingInput(new Date(t.traded_at)).slice(0,10)===selectedDate.value)
    }
  },
  reject: () => { dataError.value = '交易列表刷新失败，请刷新核对；此提示不表示刚提交的交易失败。' },
})
const rates = ref<Rates|null>(null)
const original = ref<JournalTrade|null>(null)
const mode = ref<Exclude<FeeMode,'legacy'>|'keep'>('estimated')
const estimate = computed(() => quoteFee(rates.value,form.price,form.quantity,form.direction))
onMounted(async () => {
  try { rates.value = await fetchRates() } catch { if (mode.value==='estimated') mode.value='pending' }
})
function applyReceipt(fee:number) { form.fee=fee; mode.value='confirmed' }
const form = reactive({
  code: '',
  direction: 'buy' as 'buy' | 'sell' | '',
  price: null as number | null,
  quantity: null as number | null,
  fee: 0,
  traded_at: '',
  note: '',
})

async function loadTrades() {
  const code = filterCode.value || undefined
  trades.value = []
  await tradesLoader.load(() => fetchJournalTrades(code))
}

function beijingInput(date: Date) {
  return new Date(date.getTime() + 8 * 3600000).toISOString().slice(0, 23)
}
function resetForm() {
  original.value = null
  mode.value = 'estimated'
  editingId.value = null
  formError.value = ''
  Object.assign(form, {code: '', direction: 'buy', price: null, quantity: null, fee: 0,
    traded_at: beijingInput(new Date()).slice(0, 16), note: ''})
}
function edit(trade: JournalTrade) {
  original.value = trade
  mode.value = 'keep'
  editingId.value = trade.id
  formError.value = ''
  Object.assign(form, {code: trade.code, direction: trade.direction, price: trade.price, quantity: trade.quantity,
    fee: trade.fee, traded_at: beijingInput(new Date(trade.traded_at)), note: trade.note ?? ''})
  revealEntry()
}
async function resolveIssue(issue: LedgerIssue) {
  if (issue.action==='snapshot') { snapshots.value?.show(issue.snapshot_id); return }
  if (issue.action==='drafts') { draftBox.value?.scrollIntoView({block:'start'}); return }
  if (!issue.code || adding.value) return
  if (editingId.value && !confirm('放弃当前未保存的修改并切换交易？')) return
  if (issue.action==='ledger') { correctTrade(issue.code,'历史成交',null); return }
  filterCode.value=issue.code
  await loadTrades()
  if (filterCode.value!==issue.code || adding.value) return
  if (issue.action==='edit') {
    const trade=trades.value.find(t=>t.id===issue.trade_id)
    if (trade) { correction.value=''; edit(trade) }
    else dataError.value='记录已变化，请重新检查台账。'
  }
}
function correctTrade(code: string, day: string, diff: number | null) {
  if (adding.value) return
  resetForm()
  filterCode.value = code
  const hint = diff === 0 ? '股数一致，请核对成本、费用和截图盈亏口径' : diff == null ? '交易顺序异常，请核对历史成交' :
    `原股数差 ${diff > 0 ? '+' : ''}${diff} 股。请检查是否漏记${diff > 0 ? '买入或重复卖出' : '卖出或重复买入'}，也请核对截图和送转股`
  correction.value = `${code} · ${day} 对账时${hint}。下方显示该股全部成交，请按真实凭证修改或补录。`
  Object.assign(form, {code, direction: '', traded_at: ''})
  loadTrades()
  revealEntry()
}
function endCorrection() {
  correction.value = filterCode.value = ''
  resetForm()
  loadTrades()
}
async function afterImport() {
  filterCode.value = ''
  correction.value = ''
  journalVersion.value++
  await Promise.all([loadTrades(), loadStats(), loadMonthMarks()]).catch(() => {
    dataError.value = '导入成功，但统计刷新失败，请刷新页面核对。'
  })
}

async function onAddTrade() {
  if (adding.value || !form.direction) return
  if (Date.parse(form.traded_at + '+08:00') > Date.now()) {
    formError.value = '成交时间不能晚于当前时间，请核对北京时间。'
    return
  }
  if (mode.value==='estimated' && !estimate.value) { formError.value='无法预估，请检查输入或改为手填。'; return }
  const old = original.value
  if (mode.value==='keep' && old && (old.code!==form.code.trim() || old.price!==form.price ||
      old.direction!==form.direction || old.quantity!==form.quantity)) {
    formError.value='成交信息已变更，请重新选择费用来源。'
    return
  }
  adding.value = true
  formError.value = ''
  dataError.value = ''
  let committed = false
  try {
    const input = {
      stock_code: form.code.trim(),
      direction: form.direction,
      price: form.price!,
      quantity: form.quantity!,
      fee: mode.value==='estimated' ? estimate.value!.total : mode.value==='pending' ? 0 : form.fee,
      fee_mode: mode.value==='keep' ? undefined : mode.value,
      traded_at: new Date(form.traded_at + '+08:00').toISOString(),
      note: form.note || null,
    }
    if (editingId.value) await editJournalTrade(editingId.value, input)
    else await createJournalTrade(input)
    committed = true
    journalVersion.value++
    resetForm()
    await Promise.all([loadTrades(), loadStats(), loadMonthMarks()])
  } catch (err: any) {
    formError.value = committed ? '交易已成功保存，但页面刷新失败；请刷新核对，不要重复提交。' : err?.response?.data?.detail || '添加结果未能确认，请先刷新核对，避免重复提交。'
  } finally {
    adding.value = false
  }
}

async function onDeleteTrade(id: number) {
  if (!confirm('确认删除这条交易记录？')) return
  formError.value = ''
  dataError.value = ''
  let committed = false
  try {
    await deleteJournalTrade(id)
    if (editingId.value === id) resetForm()
    committed = true
    journalVersion.value++
    trades.value = trades.value.filter(trade => trade.id !== id)
    await Promise.all([loadTrades(), loadStats(), loadMonthMarks()])
  } catch (error: any) {
    formError.value = committed ? '记录已删除，但页面刷新失败；请刷新核对。' : error?.response?.data?.detail || '删除结果未能确认，请先刷新核对。'
  }
}

// ===== 持仓 =====
const positions = ref<PositionItem[]>([])

async function loadPositions() {
  positions.value = await fetchPositions()
}

async function loadStats() {
  const request = ++statsRequest
  statsReady.value = false
  try { const result = await fetchJournalStats(); if (request === statsRequest) { stats.value = result; statsReady.value = true } }
  catch (error) { if (request === statsRequest) { statsReady.value = false; throw error } }
}

const router = useRouter()
function switchTab(t: Tab) {
  router.replace({ query: { ...route.query, tab: t === 'note' ? undefined : t, panel:undefined, code:undefined, trade:undefined } })
}
watch(() => route.query.tab, value => {
  tab.value = value === 'trades' || value === 'positions' || value === 'analysis' || value === 'returns' || value==='plans' ? value : 'note'
  if (tab.value === 'trades') loadTrades()
  if (tab.value === 'positions') loadPositions().catch(() => { dataError.value = '持仓加载失败，请刷新重试。' })
}, { immediate: true })

watch(()=>[route.query.tab,route.query.panel], ([tabName,panel])=>{
  if(tabName==='trades' && panel==='snapshot')nextTick(()=>snapshots.value?.show())
}, {immediate:true})

function changeClass(n: number | null | undefined) {
  if (n === null || n === undefined) return ''
  return n >= 0 ? 'up' : 'down'
}

function fmtMoney(v: number | null) {
  return v == null ? '—' : v.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
}

function formatDateTime(iso: string) {
  return new Date(iso.endsWith('Z') || /[+-]\d{2}:\d{2}$/.test(iso) ? iso : iso+'Z').toLocaleString('zh-CN', {hour12:false,timeZone:'Asia/Shanghai'})
}

function storeDraft() {
  if (!noteReady.value) return
  try {
    const key = `stocks_review_draft_v2:${selectedDate.value}`
    if (noteContent.value !== serverContent.value || noteCodes.value !== serverCodes.value) localStorage.setItem(key,JSON.stringify({content:noteContent.value,codes:noteCodes.value}))
    else localStorage.removeItem(key)
    draftFailed.value = false
  } catch { draftFailed.value=true; noteError.value='浏览器无法保存草稿，请先保存到服务器再离开。' }
}
watch([noteContent,noteCodes],storeDraft,{flush:'sync'})
onBeforeRouteLeave(()=>!draftFailed.value || confirm('草稿保存失败，确定离开吗？'))

onMounted(() => {
  // 默认交易时间填当前时间
  resetForm()
  loadStats().catch(() => { dataError.value = '交易统计加载失败，请刷新重试。' })
  loadMonthMarks()
  selectDate(selectedDate.value)
})
onUnmounted(() => { noteRequest++; statsRequest++; monthLoader.dispose(); tradesLoader.dispose() })
</script>

<style scoped>
.trade-scroll { overflow-x: auto; }
.trade-scroll table { white-space: nowrap; }
.code a { color:#80c6ff; }
.stock-link { color:inherit; text-decoration:none; display:inline-block; }
.check { color: #f2ca8d; line-height: 1.8; font-size: 13px; margin-bottom: 12px; }
.page-header, .tab-nav { flex-wrap: wrap; }
.error-message { padding:10px 14px; color:#fca5a5; background:#35232c; border:1px solid #6a3547; border-radius:6px; font-size:12px; line-height:1.8; }
.page {
  padding: 20px;
  max-width: 1400px;
}

.page-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 16px;
}

.page-header h1 {
  font-size: 20px;
  color: #e5e7eb;
}

.tab-nav {
  display: flex;
  gap: 8px;
}

.tab-btn {
  padding: 7px 16px;
  border-radius: 6px;
  border: 1px solid #374151;
  background: #1f2937;
  color: #9ca3af;
  font-size: 13px;
  cursor: pointer;
  transition: all 0.2s;
}

.tab-btn.active {
  background: #2563eb;
  border-color: #2563eb;
  color: #fff;
}

.stats-row {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
  gap: 12px;
  margin-bottom: 16px;
}

.stat-card {
  background: #1f2937;
  border-radius: 10px;
  padding: 14px 18px;
}

.stat-label {
  font-size: 12px;
  color: #9ca3af;
  margin-bottom: 6px;
}

.stat-value {
  font-size: 20px;
  font-weight: 600;
  color: #e5e7eb;
}

.up { color: #ef4444; }
.down { color: #22c55e; }

.panel {
  background: #1f2937;
  border-radius: 10px;
  padding: 18px;
  margin-bottom: 16px;
}

.panel-title {
  font-size: 14px;
  font-weight: 600;
  color: #d1d5db;
  margin-bottom: 14px;
  display: flex;
  align-items: center;
  gap: 12px;
}

/* 日历 */
.note-layout {
  display: grid;
  grid-template-columns: 340px 1fr;
  gap: 16px;
}

.cal-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 14px;
  color: #e5e7eb;
  font-weight: 600;
  margin-bottom: 12px;
}

.cal-grid {
  display: grid;
  grid-template-columns: repeat(7, 1fr);
  gap: 2px;
}

.cal-week {
  text-align: center;
  font-size: 11px;
  color: #6b7280;
  padding: 4px 0;
}

.cal-cell {
  aspect-ratio: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  font-size: 13px;
  color: #d1d5db;
  border-radius: 6px;
  cursor: pointer;
  transition: background 0.15s;
}

.cal-cell:hover { background: #374151; }
.cal-cell.other { color: #4b5563; }
.cal-cell.today { border: 1px solid #60a5fa; }
.cal-cell.selected { background: #2563eb; color: #fff; }

.dots {
  display: flex;
  gap: 3px;
  height: 6px;
  margin-top: 2px;
}

.dot {
  width: 5px;
  height: 5px;
  border-radius: 50%;
  display: inline-block;
}

.note-dot { background: #60a5fa; }
.trade-dot { background: #f59e0b; }

.cal-legend {
  display: flex;
  gap: 16px;
  margin-top: 12px;
  font-size: 11px;
  color: #9ca3af;
}

.cal-legend .dot { margin-right: 4px; }

/* 笔记编辑 */
.note-editor {
  width: 100%;
  background: #111827;
  border: 1px solid #374151;
  border-radius: 8px;
  color: #e5e7eb;
  padding: 12px;
  font-size: 14px;
  line-height: 1.6;
  resize: vertical;
  box-sizing: border-box;
}

.codes-input {
  width: 100%;
  margin-top: 10px;
  background: #111827;
  border: 1px solid #374151;
  border-radius: 6px;
  color: #e5e7eb;
  padding: 8px 12px;
  font-size: 13px;
  box-sizing: border-box;
}

.editor-actions {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-top: 12px;
}

.saved-tip {
  font-size: 12px;
  color: #22c55e;
}

.day-trades {
  margin-top: 18px;
  border-top: 1px solid #374151;
  padding-top: 14px;
}

.day-trade-item {
  display: flex;
  gap: 12px;
  align-items: center;
  font-size: 13px;
  color: #d1d5db;
  padding: 6px 0;
}

/* 台账表单 */
.trade-form {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
}

.trade-form input,
.trade-form select {
  background: #111827;
  border: 1px solid #374151;
  border-radius: 6px;
  color: #e5e7eb;
  padding: 8px 10px;
  font-size: 13px;
  width: 130px;
}

.trade-form .note-field {
  flex: 1;
  min-width: 160px;
}
.trade-form input[type="datetime-local"] { width: 230px; max-width: 100%; }

.filter-input {
  background: #111827;
  border: 1px solid #374151;
  border-radius: 6px;
  color: #e5e7eb;
  padding: 5px 10px;
  font-size: 12px;
  width: 110px;
}

.result-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 13px;
}

.result-table th {
  text-align: left;
  padding: 8px 10px;
  color: #9ca3af;
  font-weight: 500;
  border-bottom: 1px solid #374151;
}

.result-table td {
  padding: 8px 10px;
  color: #e5e7eb;
  border-bottom: 1px solid #111827;
}

.result-table .code,
.result-table .time {
  color: #9ca3af;
}

.note-cell {
  max-width: 180px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: #9ca3af;
}

.status-tag {
  padding: 2px 8px;
  border-radius: 4px;
  font-size: 12px;
}

.tag-up { background: rgba(239, 68, 68, 0.15); color: #ef4444; }
.tag-down { background: rgba(34, 197, 94, 0.15); color: #22c55e; }

.btn-primary {
  padding: 8px 18px;
  border-radius: 6px;
  border: none;
  background: #2563eb;
  color: #fff;
  font-size: 13px;
  cursor: pointer;
  transition: background 0.2s;
}

.btn-primary:hover:not(:disabled) { background: #1d4ed8; }
.btn-primary:disabled { opacity: 0.5; cursor: not-allowed; }

.btn-link {
  background: none;
  border: none;
  color: #60a5fa;
  font-size: 13px;
  cursor: pointer;
  padding: 4px 8px;
}

.btn-link.danger { color: #ef4444; }

.empty {
  color: #6b7280;
  padding: 24px;
  text-align: center;
}

.error-message {
  background: rgba(239, 68, 68, 0.1);
  border: 1px solid rgba(239, 68, 68, 0.4);
  color: #ef4444;
  border-radius: 8px;
  padding: 10px 14px;
  margin-top: 12px;
}
@media (max-width: 760px) {
  .page { padding: 12px; }
  .page-header { display:contents; }
  .page-header h1 { margin:0 0 5px; }
  .tab-nav { display:grid; width:100%; grid-template-columns:repeat(3,minmax(0,1fr)); gap:4px;
    position:sticky; top:0; z-index:4; padding:5px 0 8px; background:#0b0f19; }
  .tab-btn { padding:9px 0; font-size:13px; min-height:44px; }
  .trade-editor { scroll-margin-top:6px; }
  .panel { min-width: 0; padding: 12px; overflow-x: auto; }
  .panel-title { flex-wrap: wrap; }
  .stats-row { grid-template-columns:repeat(2,minmax(0,1fr)); gap:6px; margin-bottom:10px; }
  .stat-card { padding:8px 10px; overflow-wrap:anywhere; }
  .stat-label { line-height:1.4; }
  .check { font-size:12px; line-height:1.5; margin-bottom:8px; }
  .stat-value { font-size: 17px; }
  .note-layout { grid-template-columns: minmax(0,1fr); }
}
@media (min-width:761px) and (max-width:960px) and (max-height:500px) {
  .page { padding:8px 12px; }
  .page-header { gap:6px; margin-bottom:8px; }
  .tab-nav { gap:4px; }
  .tab-btn { padding:6px 10px; }
  .stats-row { grid-template-columns:repeat(4,minmax(0,1fr)); gap:6px; margin-bottom:10px; }
  .stat-card { min-width:0; padding:8px; }
  .stat-value { font-size:16px; }
}

.fee-preview{align-self:center;color:#a5c9ed;font-size:14px}
.fee-hint{display:flex;gap:12px;align-items:center;flex-wrap:wrap;margin:12px 0 0;font-size:13px;color:#b3c4d8;line-height:1.7}
.fee-hint a{color:#8cc5ff}
.fee-field { display:contents; }
.fee-field span { display:none; }
@media (max-width:680px) {
  .trade-form { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:8px; }
  .trade-form :is(input,select),.trade-form input[type=datetime-local] { width:100%; min-width:0; }
  .trade-form :is(.fee-field,.note-field,input[type=datetime-local],button:only-of-type) { grid-column:1/-1; }
  .fee-field { display:flex; align-items:center; gap:10px; color:#b3c4d8; font-size:14px; }
  .fee-field span { display:block; }
  .fee-field input { flex:1; }
  .result-table,.result-table tbody { display:block; }
  .result-table thead { position:absolute; width:1px; height:1px; overflow:hidden; clip-path:inset(50%); }
  .result-table tr {
    display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); align-items:center; gap:10px 6px;
    padding:12px; margin-top:10px; background:#111c2c; border-radius:8px;
  }
  .trade-scroll tr { grid-template-columns:repeat(4,minmax(0,1fr)); }
  .result-table td { min-width:0; padding:0; white-space:normal; border:0; font-variant-numeric:tabular-nums; }
  .result-table td[data-label]::before { display:block; content:attr(data-label); margin-bottom:4px; color:#9fb2cc; font-size:12px; }
  .result-table .time,.result-table .note-cell { grid-column:1/-1; max-width:none; }
  .result-table .code { grid-column:1; }
  .trade-scroll .result-table td:nth-child(3) { grid-column:span 2; font-weight:600; }
  .trade-scroll .result-table td:last-child { grid-column:1/-1; display:flex; justify-content:space-between; border-top:1px solid #30435a; }
  .trade-scroll .btn-link { min-width:64px; }
  .result-table.positions td:nth-child(2) { grid-column:span 2; font-weight:600; }
  .result-table td.up { color:#f98282; }
  .result-table td.down { color:#42d493; }
}
</style>
