<template>
  <details ref="panel" class="snapshot-panel" @toggle="openPanel" @keydown.esc="closePanel">
    <summary>截图对账</summary>
    <p>用券商持仓页核对台账。截图在当前浏览器识别，保存时只提交确认过的持仓字段。</p>
    <div class="source" tabindex="0" aria-label="粘贴或选择持仓截图" @paste="pasteImage" @dragover.prevent @drop.prevent="dropImage">
      <label for="holdings-image">选择持仓截图</label>
      <input id="holdings-image" type="file" accept="image/png,image/jpeg,image/webp,image/bmp" :disabled="busy"
        @change="chooseFile" />
      <small>电脑也可点击这里后粘贴截图，或将图片拖进来。</small>
    </div>
    <div v-if="preview" class="crop-workspace">
      <div class="crop-preview">
        <img :src="preview" alt="待裁剪的持仓截图" />
        <template v-if="readAccount">
          <span v-for="band in accountBands" :key="band.key" class="amount-outline"
            :style="{ top: band.top * 100 + '%', left: band.start * 100 + '%', width: (band.end - band.start) * 100 + '%', height: (band.bottom - band.top) * 100 + '%' }"></span>
        </template>
        <div class="crop-outline" :class="{ combined: readAccount }" :style="{ top: top + '%', bottom: 100 - bottom + '%' }" aria-hidden="true"></div>
      </div>
      <div class="crop-controls">
        <p>保留持仓表格，框内应包含左侧股票和市值，以及右侧成本／现价。蓝框以外的持仓不会识别。</p>
        <label>裁剪上沿 <input :value="top" type="range" min="0" :max="bottom - 4" :disabled="busy" @input="setTop" /></label>
        <label>裁剪下沿 <input :value="bottom" type="range" :min="top + 4" max="100" :disabled="busy" @input="setBottom" /></label>
        <label class="opt"><input type="checkbox" :checked="readAccount" :disabled="busy" @change="toggleAccount" /> 同时读取账户金额</label>
        <small v-if="readAccount">适用于同花顺全屏持仓页。请检查橙框依次对准总资产、当日盈亏、总市值和可用资金。未对准时请关闭并手填。</small>
        <p v-if="editing" class="warning">换图、调整识别范围或重新识别将清空本次草稿。</p>
        <div class="actions">
          <button type="button" :disabled="busy" @click="useFullImage">使用整张图</button>
          <button type="button" class="primary" :disabled="busy" @click="recognize">{{ reading ? '识别中…' : '识别框内持仓' }}</button>
        </div>
        <progress v-if="reading" :value="progress" max="1" aria-label="截图识别进度"></progress>
      </div>
    </div>
    <p v-if="error && !editing" class="error" role="alert">{{ error }}</p>
    <p v-if="notice" role="status">{{ notice }}</p>
    <form v-if="editing" class="confirm" @submit.prevent="save">
      <div class="actions">
        <label for="holding-snapshot-date">截图日期</label>
        <input id="holding-snapshot-date" v-model="snapshotDate" type="date" :max="today" :disabled="busy" required />
        <button type="button" :disabled="busy" @click="snapshotDate = today">今天</button>
        <label for="snapshot-clock">截图时间（北京）</label>
        <input id="snapshot-clock" type="time" v-model="snapshotClock" :disabled="busy" step="1" />
      </div>
      <small>建议按原图填写时间。只填时分时包含该分钟全部成交，留空按当日全部已录入成交核对。</small>
      <fieldset class="draft-row amounts" :disabled="busy">
        <legend>账户快照 · 元（选填）</legend>
        <div class="row-fields">
          <label v-for="field in accountLabels" :key="field.key">{{ field.name }}
            <input v-model.trim="amounts[field.key]" inputmode="text" placeholder="未填写" @input="accountChecked = false" />
          </label>
        </div>
        <small>净转入手填，转出填负数。未填的金额将保留为空。请核对盈亏正负号和小数点。</small>
        <label v-if="accountPrefilled" class="opt"><input v-model="accountChecked" type="checkbox" required /> 已核对识别的账户金额</label>
      </fieldset>
      <p>核对股票代码和股数。市值 ÷ 现价可推算股数。两次识别不一致的价格会留空。请核对持仓盈亏的正负号，勿填当日盈亏。零市值行默认跳过，如需确认已清仓，请填 0 股并勾选。</p>
      <fieldset v-for="(row, index) in draft" :key="row.id" :disabled="busy" class="draft-row">
        <legend>{{ label(row) || `第 ${index + 1} 行` }}</legend>
        <div class="row-fields">
          <label>代码 <input v-model.trim="row.code" maxlength="6" inputmode="numeric" autocomplete="off" /></label>
          <label>市值（元） <input v-model="row.market" inputmode="decimal" @input="updateEstimate(row)" /></label>
          <label>成本（元） <input v-model="row.cost" inputmode="decimal" /></label>
          <label>现价（元） <input v-model="row.quote" inputmode="decimal" @input="updateEstimate(row)" /></label>
          <label>持仓盈亏（含正负号）<input v-model="row.pnl" inputmode="text" placeholder="可留空" /></label>
          <label>股数 <input v-model="row.quantity" inputmode="numeric" @input="row.source = 'confirmed'" /></label>
        </div>
        <div class="actions row-actions">
          <label><input v-model="row.include" type="checkbox" /> 保存此行</label>
          <small v-if="row.include && mismatch(row)" class="error">股数与市值不符，请核对现价和市值。</small>
          <small v-else-if="row.quantity && row.source === 'estimated'">股数由市值和现价推算</small>
          <small v-else-if="row.market === '0' && !row.quantity">零市值，股数待核对</small>
          <small v-else-if="!row.code">股票代码待核对</small>
        </div>
      </fieldset>
      <label class="opt"><input v-model="complete" type="checkbox" :disabled="busy" />
        已包含本账户全部持仓，未列出的股票按 0 股核对
      </label>
      <small>滚动截图、漏识别或仅选部分股票时请保持未勾选。确认空仓请填总市值 0，取消所有持仓行并勾选全部持仓。</small>
      <p v-if="error" class="error" role="alert">{{ error }}</p>
      <div class="actions">
        <button type="button" :disabled="busy || draft.length >= 100" @click="addRow">补一行</button>
        <button type="submit" class="primary" :disabled="busy || !canSubmit">{{ saving ? '保存中…' : '确认保存并对账' }}</button>
        <button type="button" :disabled="busy" @click="discard">清空草稿</button>
      </div>
    </form>
    <button v-else type="button" class="manual" :disabled="busy" @click="addRow">手工录入快照</button>
    <div class="history">
      <div class="actions">
        <label for="holding-snapshot-history">已存持仓快照</label>
        <select id="holding-snapshot-history" :value="selectedId ?? ''" :disabled="saving" @change="selectSnapshot">
          <option value="">{{ summaries.length ? '选择一份快照' : '暂无快照' }}</option>
          <option v-for="entry in summaries" :key="entry.id" :value="entry.id">{{ entry.date }} {{ entry.captured_time || '按日' }} · {{ stamp(entry.saved_at) }}保存 · {{ entry.count }} 只</option>
        </select>
        <button type="button" :disabled="historyPending || saving" @click="refreshHistory()">刷新对账</button>
      </div>
      <p v-if="historyError" class="error" role="alert">{{ historyError }}</p>
      <p v-if="historyPending" role="status">正在读取快照和台账…</p>
      <HoldingSnapshotReport v-else-if="saved" :snapshot="saved" :summaries="summaries" @select="refreshHistory" @correct="correct" />
    </div>
  </details>
</template>

<script setup lang="ts">
import { computed, onUnmounted, ref, watch } from 'vue'
import { fetchHoldingSnapshot, fetchHoldingSnapshots, fetchHoldingStockCatalog, saveHoldingSnapshot,
  type HoldingAccount, type HoldingSnapshot, type HoldingSnapshotEntry, type HoldingSnapshotSummary } from '../api/client'
import { createLatestLoader } from '../utils/latestLoader'
import { estimateHoldingQuantity, holdingMismatch, parseAmount } from '../utils/holdingScreenshotQuantity'
import { accountBands } from '../utils/holdingScreenshotBands'
import HoldingSnapshotReport from './HoldingSnapshotReport.vue'

const props = defineProps<{ journalVersion: number }>()
const panel = ref<HTMLDetailsElement>()
const emit = defineEmits<{ correct: [code: string, day: string, difference: number | null]; saved:[] }>()
function correct(code: string, day: string, difference: number | null) {
  if (panel.value) panel.value.open = false
  emit('correct', code, day, difference)
}
defineExpose({ show: (id?:number) => {
  if (panel.value) {
    if (id && !saving.value) { activated=true; refreshHistory(id) }
    panel.value.open = true
    panel.value.scrollIntoView({block: 'start'})
  }
} })
watch(() => props.journalVersion, () => {
  if (activated && !saving.value) refreshHistory()
})

const accountLabels = [
  { key: 'total_assets', name: '总资产' }, { key: 'market_value', name: '总市值' },
  { key: 'available_cash', name: '可用资金' }, { key: 'daily_pnl', name: '当日盈亏' },
  { key: 'net_transfer', name: '当日净转入' },
] as const
const amounts = ref<Partial<Record<keyof HoldingAccount, string>>>({})
const complete = ref(false), editing = ref(false), readAccount = ref(false)
const accountPrefilled = ref(false), accountChecked = ref(false)

interface DraftRow {
  id: number
  name: string
  code: string
  market: string
  quote: string
  pnl: string
  cost: string
  quantity: string
  source: HoldingSnapshotEntry['quantity_source']
  include: boolean
}

const shanghai = new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Shanghai' })
const today = ref(shanghai.format(new Date()))
const preview = ref(''), top = ref(38), bottom = ref(63), progress = ref(0)
const reading = ref(false), saving = ref(false), loadingImage = ref(false)
const snapshotDate = ref(''), draft = ref<DraftRow[]>([]), error = ref(''), notice = ref('')
const snapshotClock = ref('')
const summaries = ref<HoldingSnapshotSummary[]>([]), saved = ref<HoldingSnapshot | null>(null)
const selectedId = ref<number | null>(null), historyPending = ref(false), historyError = ref('')
const canSubmit = computed(() => draft.value.some(row => row.include) ||
  (complete.value && parseAmount(amounts.value.market_value ?? '') === 0))
const busy = computed(() => reading.value || saving.value || loadingImage.value)
let sequence = 0, imageVersion = 0, activated = false, disposed = false
let image: HTMLImageElement | undefined
let controller: AbortController | undefined
let stockNames = new Map<string, string>()

const history = createLatestLoader<{ entries: HoldingSnapshotSummary[]; snapshot: HoldingSnapshot | null }>({
  pending: value => historyPending.value = value,
  resolve: ({ entries, snapshot }) => {
    summaries.value = entries
    saved.value = snapshot
    selectedId.value = snapshot?.id ?? null
  },
  reject: () => { historyError.value = '快照对账读取失败，请重新刷新。' },
})

function openPanel(event: Event) {
  today.value = shanghai.format(new Date())
  if ((event.currentTarget as HTMLDetailsElement).open && !activated) {
    activated = true
    refreshHistory()
  }
}

function closePanel(event: KeyboardEvent) {
  const panel = event.currentTarget as HTMLDetailsElement
  panel.open = false
  panel.querySelector('summary')?.focus()
}

function refreshHistory(id = selectedId.value) {
  historyError.value = ''
  return history.load(async signal => {
    const entries = await fetchHoldingSnapshots(signal)
    const target = id ?? entries[0]?.id
    return { entries, snapshot: target ? await fetchHoldingSnapshot(target, signal) : null }
  })
}

function selectSnapshot(event: Event) {
  const id = Number((event.target as HTMLSelectElement).value)
  if (id) refreshHistory(id)
  else {
    history.cancel()
    selectedId.value = null
    saved.value = null
  }
}

function chooseFile(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (file) loadImage(file)
}

function dropImage(event: DragEvent) {
  const file = event.dataTransfer?.files[0]
  if (file) loadImage(file)
}

function pasteImage(event: ClipboardEvent) {
  const file = [...(event.clipboardData?.files ?? [])].find(item => item.type.startsWith('image/'))
  if (file) {
    event.preventDefault()
    loadImage(file)
  }
}

function discard() {
  draft.value = []
  editing.value = false
  snapshotDate.value = ''
  snapshotClock.value = ''
  complete.value = false
  amounts.value = {}
  accountChecked.value = accountPrefilled.value = false
  notice.value = error.value = ''
}

function forgetImage() {
  if (preview.value) URL.revokeObjectURL(preview.value)
  preview.value = ''
  image = undefined
  readAccount.value = false
}

async function loadImage(file: File) {
  if (busy.value) return
  discard()
  forgetImage()
  if (!/^image\/(png|jpeg|webp|bmp)$/.test(file.type) || file.size > 12 * 1024 ** 2) {
    error.value = '请选择 12 MB 以内的 PNG、JPG、WebP 或 BMP 截图。'
    return
  }
  const version = ++imageVersion
  const url = URL.createObjectURL(file)
  const next = new Image()
  next.src = url
  loadingImage.value = true
  try {
    await next.decode()
    if (disposed || version !== imageVersion) return
    image = next
    preview.value = url
    top.value = 38
    bottom.value = 63
  } catch {
    if (!disposed) error.value = '无法打开截图，请重新选择图片。'
  } finally {
    if (image !== next) URL.revokeObjectURL(url)
    if (version === imageVersion) loadingImage.value = false
  }
}

function setTop(event: Event) { discard(); top.value = Number((event.target as HTMLInputElement).value) }
function setBottom(event: Event) { discard(); bottom.value = Number((event.target as HTMLInputElement).value) }
function useFullImage() { discard(); top.value = 0; bottom.value = 100 }
function toggleAccount() { discard(); readAccount.value = !readAccount.value }

function addRow() {
  editing.value = true
  draft.value.push({ id: ++sequence, name: '', code: '', market: '', quote: '', cost: '', pnl:'', quantity: '', source: 'confirmed', include: true })
}

async function recognize() {
  const input = image
  if (!input || busy.value) return
  discard()
  const request = new AbortController()
  controller = request
  reading.value = true
  progress.value = 0
  notice.value = ''
  error.value = ''
  try {
    const [ocr, catalog] = await Promise.all([import('../utils/holdingScreenshotOcr'), fetchHoldingStockCatalog(request.signal)])
    stockNames = new Map(catalog.map(item => [item.code, item.name]))
    const { rows, account } = await ocr.recognizeHoldingScreenshot(input, top.value / 100, bottom.value / 100, catalog,
      request.signal, value => { if (!request.signal.aborted) progress.value = value }, readAccount.value)
    if (request.signal.aborted) return
    if (!rows.length && !Object.keys(account).length) {
      error.value = '没有读到持仓行。请调整裁剪范围，或手工补录可确认的字段。'
      return
    }
    if (rows.length > 100) {
      error.value = '识别结果超过 100 行，请缩小裁剪范围后重试。'
      return
    }
    editing.value = true
    for (const field of accountLabels) {
      const amount = account[field.key]
      if (amount != null) amounts.value[field.key] = amount.toFixed(2)
    }
    accountPrefilled.value = Object.keys(account).length > 0
    draft.value = rows.map(row => ({ id: ++sequence, name: row.name, code: row.code,
      pnl:String(row.brokerPnl ?? ''), market: String(row.marketValue ?? ''), cost: String(row.costPrice ?? ''), quote: String(row.quotePrice ?? ''),
      quantity: String(row.quantity ?? ''), source: row.quantity === null ? 'confirmed' : 'estimated', include: row.marketValue !== 0 }))
    notice.value = `已预填 ${rows.length} 行持仓。` + (readAccount.value
      ? `账户金额识别 ${Object.keys(account).length}/4 项，未识别项请手填。` : '') + '请核对后保存。'
  } catch {
    if (!request.signal.aborted) error.value = '截图识别未完成。可重新识别，或手工补录。'
  } finally {
    if (controller === request) {
      reading.value = false
      controller = undefined
    }
  }
}

function mismatch(row: DraftRow) {
  return holdingMismatch(parseAmount(row.market), parseAmount(row.quote), parseAmount(row.quantity))
}

function updateEstimate(row: DraftRow) {
  if (row.source === 'estimated' || !row.quantity) {
    row.quantity = String(estimateHoldingQuantity(parseAmount(row.market), parseAmount(row.quote)) ?? '')
    row.source = row.quantity ? 'estimated' : 'confirmed'
  }
}

function label(row: DraftRow) { return stockNames.get(row.code) || row.name || row.code }
function stamp(value: string) {
  return new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false }).format(new Date(value))
}

async function save() {
  if (busy.value) return
  error.value = ''
  notice.value = ''
  const account: HoldingAccount = {}
  if (accountPrefilled.value && !accountChecked.value) {
    error.value = '请先核对账户金额。'
    return
  }
  for (const field of accountLabels) {
    const value = amounts.value[field.key]
    if (!value) continue
    const amount = parseAmount(value, field.key === 'daily_pnl' || field.key === 'net_transfer')
    if (amount === null || (field.key === 'total_assets' && !amount) || !Number.isSafeInteger(Math.round(amount * 100))
      || Math.round(amount * 100) / 100 !== amount || Math.abs(amount) >= 1e13) {
      error.value = `请核对${field.name}，金额最多保留两位小数。`
      return
    }
    account[field.key] = amount
  }
  const items: HoldingSnapshotEntry[] = []
  for (const row of draft.value.filter(row => row.include)) {
    const quantity = parseAmount(row.quantity)
    const broker_pnl = parseAmount(row.pnl,true)
    const market_value = parseAmount(row.market), cost_price = parseAmount(row.cost), quote_price = parseAmount(row.quote)
    if (mismatch(row)) {
      error.value = `${label(row)}的股数和市值不一致，请核对原图，或清空不确定的金额。`
      return
    }
    if (!/^[0-9]{6}$/.test(row.code) || quantity === null || !Number.isSafeInteger(quantity) || quantity > 2_000_000_000
        || (row.pnl.trim() && broker_pnl === null)
        || (row.market.trim() && market_value === null) || (row.cost.trim() && cost_price === null)
        || (row.quote.trim() && (quote_price === null || quote_price <= 0))) {
      error.value = `请核对${label(row) || '待保存行'}的股票代码、股数及金额。`
      return
    }
    items.push({ code: row.code, quantity, quantity_source: row.source, market_value, cost_price, quote_price, broker_pnl })
  }
  if (!canSubmit.value || !snapshotDate.value) return
  saving.value = true
  history.cancel()
  try {
    const snapshot = await saveHoldingSnapshot(snapshotDate.value, items, complete.value, account, snapshotClock.value || undefined)
    if (disposed) return
    saved.value = snapshot
    selectedId.value = snapshot.id
    discard()
    forgetImage()
    summaries.value = [{ id: snapshot.id, date: snapshot.date, saved_at: snapshot.saved_at, count: snapshot.count,
      account: snapshot.account, complete: snapshot.complete, captured_time: snapshot.captured_time },
      ...summaries.value.filter(row => row.id !== snapshot.id)].sort((a, b) => b.date.localeCompare(a.date) ||
        through(b).localeCompare(through(a)) || b.id - a.id)
    notice.value = '持仓快照已保存。'
    emit('saved')
  } catch (failure) {
    if (disposed) return
    const detail = (failure as { response?: { data?: { detail?: unknown } } }).response?.data?.detail
    error.value = typeof detail === 'string' ? detail : '快照保存未确认，可以重试。'
  } finally { saving.value = false }
}

function through(row:HoldingSnapshotSummary) {
  const clock=row.captured_time || ''
  return clock.length===5?clock+':59':clock
}
onUnmounted(() => {
  disposed = true
  imageVersion++
  controller?.abort()
  history.dispose()
  if (preview.value) URL.revokeObjectURL(preview.value)
})
</script>

<style scoped>
.snapshot-panel { margin: 0 0 16px; padding: 17px 20px; background: #111b2b; border: 1px solid #30425b; border-radius: 9px; color: #dce7f5; }
summary { cursor: pointer; font-size: 15px; font-weight: 650; }
p, small { color: #aebfd5; font-size: 13px; line-height: 1.55; }
.source { display: grid; gap: 7px; padding: 13px; border: 1px dashed #557093; border-radius: 8px; }
.source:focus-visible { outline: 2px solid #91bfff; }
.crop-workspace { display: grid; grid-template-columns: minmax(120px, 245px) minmax(0, 1fr); gap: 14px; align-items: start; margin-top: 12px; }
.crop-preview { position: relative; overflow: hidden; border-radius: 8px; background: #0b121d; }
.crop-preview img { width: 100%; display: block; }
.crop-outline { position: absolute; left: 0; right: 0; border: 2px solid #9acaff; box-shadow: 0 0 0 1000px #07101cab; pointer-events: none; }
.crop-outline.combined { box-shadow: 0 0 0 1000px #07101c52; }
.amount-outline { position: absolute; border: 1px solid #ffb35d; z-index: 1; pointer-events: none; }
.crop-controls label:not(.opt) { display: grid; gap: 3px; margin: 10px 0; }
progress { width: 100%; margin-top: 12px; }
.confirm, .history { border-top: 1px solid #334761; margin-top: 15px; padding-top: 14px; }
.actions, .row-actions, .row-fields { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
.draft-row { margin: 0 0 9px; padding: 8px 11px 10px; border: 1px solid #344862; border-radius: 8px; min-width: 0; }
legend { padding: 0 4px; font-size: 14px; }
.row-fields { display: grid; grid-template-columns: repeat(auto-fit, minmax(105px, 1fr)); }
.row-fields label { display: grid; gap: 4px; }
.row-actions { margin-top: 9px; }
input, select, button { background: #17263a; color: #e6eefb; border: 1px solid #496383; border-radius: 5px; padding: 6px 9px; font: inherit; max-width: 100%; min-width: 0; color-scheme: dark; }
label, input, select, button { font-size: 13px; }
button { cursor: pointer; }
button:disabled { opacity: .5; cursor: default; }
.primary { background: #245eb4; border-color: #467bcb; }
.manual { margin-top: 10px; }
.amounts { margin-top: 14px; }
.opt { display: flex; align-items: center; gap: 6px; margin: 10px 0 5px; }
.opt input { flex: none; }
small + .actions, .amounts small { margin-top: 10px; }
.amounts small { display: block; }
.error { color: #f6a9a7; }
.warning { color: #ffd18b; }
@media (max-width: 680px) {
  .snapshot-panel { padding: 13px; }
  .snapshot-panel[open] { position: fixed; inset: 0; z-index: 100; overflow: auto; overscroll-behavior: contain; margin: 0; border: 0; border-radius: 0; }
  .snapshot-panel[open] summary { position: sticky; top: 0; z-index: 1; padding: 10px 0; background: #111b2b; }
  .snapshot-panel[open] summary::after { content: '收起'; float: right; color: #a8ccff; font-size: 13px; }
  .crop-workspace { grid-template-columns: minmax(0, 2fr) minmax(0, 3fr); }
}
</style>
