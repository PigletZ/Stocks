<template>
  <details class="snapshot-panel" @toggle="openPanel" @keydown.esc="closePanel">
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
        <div class="crop-outline" :style="{ top: top + '%', bottom: 100 - bottom + '%' }" aria-hidden="true"></div>
      </div>
      <div class="crop-controls">
        <p>保留持仓表格，框内应包含左侧股票和市值，以及右侧成本／现价。账号和资产区可以裁掉。</p>
        <label>裁剪上沿 <input :value="top" type="range" min="0" :max="bottom - 4" :disabled="busy" @input="setTop" /></label>
        <label>裁剪下沿 <input :value="bottom" type="range" :min="top + 4" max="100" :disabled="busy" @input="setBottom" /></label>
        <div class="actions">
          <button type="button" :disabled="busy" @click="useFullImage">使用整张图</button>
          <button type="button" class="primary" :disabled="busy" @click="recognize">{{ reading ? '识别中…' : '识别框内持仓' }}</button>
        </div>
        <progress v-if="reading" :value="progress" max="1" aria-label="截图识别进度"></progress>
      </div>
    </div>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <p v-if="notice" role="status">{{ notice }}</p>
    <form v-if="draft.length" class="confirm" @submit.prevent="save">
      <div class="actions">
        <label for="holding-snapshot-date">截图日期</label>
        <input id="holding-snapshot-date" v-model="snapshotDate" type="date" :max="today" :disabled="busy" required />
        <button type="button" :disabled="busy" @click="snapshotDate = today">今天</button>
      </div>
      <p>核对股票代码和股数。通过市值 ÷ 现价得到的股数会标记为推算。零市值行默认跳过。</p>
      <fieldset v-for="(row, index) in draft" :key="row.id" :disabled="busy" class="draft-row">
        <legend>{{ label(row) || `第 ${index + 1} 行` }}</legend>
        <div class="row-fields">
          <label>代码 <input v-model.trim="row.code" maxlength="6" inputmode="numeric" autocomplete="off" /></label>
          <label>市值（元） <input v-model="row.market" inputmode="decimal" @input="updateEstimate(row)" /></label>
          <label>成本（元） <input v-model="row.cost" inputmode="decimal" /></label>
          <label>现价（元） <input v-model="row.quote" inputmode="decimal" @input="updateEstimate(row)" /></label>
          <label>股数 <input v-model="row.quantity" inputmode="numeric" @input="row.source = 'confirmed'" /></label>
        </div>
        <div class="actions row-actions">
          <label><input v-model="row.include" type="checkbox" /> 保存此行</label>
          <small v-if="row.quantity && row.source === 'estimated'">股数由市值和现价推算</small>
          <small v-else-if="row.market === '0' && !row.quantity">零市值，股数待核对</small>
          <small v-else-if="!row.code">股票代码待核对</small>
        </div>
      </fieldset>
      <div class="actions">
        <button type="button" :disabled="busy || draft.length >= 100" @click="addRow">补一行</button>
        <button type="submit" class="primary" :disabled="busy || !draft.some(row => row.include)">{{ saving ? '保存中…' : '确认保存并对账' }}</button>
      </div>
    </form>
    <button v-else type="button" class="manual" :disabled="busy" @click="addRow">手工填写一行</button>
    <div class="history">
      <div class="actions">
        <label for="holding-snapshot-history">已存持仓快照</label>
        <select id="holding-snapshot-history" :value="selectedId ?? ''" :disabled="saving" @change="selectSnapshot">
          <option value="">{{ summaries.length ? '选择一份快照' : '暂无快照' }}</option>
          <option v-for="entry in summaries" :key="entry.id" :value="entry.id">{{ entry.date }} · {{ stamp(entry.saved_at) }}保存 · {{ entry.count }} 只</option>
        </select>
        <button type="button" :disabled="historyPending || saving" @click="refreshHistory()">刷新对账</button>
      </div>
      <p v-if="historyError" class="error" role="alert">{{ historyError }}</p>
      <p v-if="historyPending" role="status">正在读取快照和台账…</p>
      <template v-else-if="saved">
        <p>{{ saved.date }} · 台账按截图日期回算已录入的成交。差异仅比较本次确认的股票。</p>
        <div class="table-wrap">
          <table aria-label="券商与台账股数对比">
            <thead><tr><th scope="col">股票</th><th scope="col">券商股数</th><th scope="col">台账股数</th>
              <th scope="col">股数差</th><th scope="col">券商成本</th><th scope="col">截图现价</th></tr></thead>
            <tbody><tr v-for="item in saved.items" :key="item.code">
              <th scope="row">{{ item.name }} <small>{{ item.code }}</small></th>
              <td>{{ item.quantity.toLocaleString() }}<small v-if="item.quantity_source === 'estimated'">推算</small></td>
              <td>{{ item.ledger_quantity?.toLocaleString() ?? '待核对' }}</td>
              <td :class="{ warning: item.difference !== 0 }">{{ difference(item.difference) }}</td>
              <td>{{ item.cost_price ?? '—' }}</td><td>{{ item.quote_price ?? '—' }}</td>
            </tr></tbody>
          </table>
        </div>
      </template>
    </div>
  </details>
</template>

<script setup lang="ts">
import { computed, onUnmounted, ref } from 'vue'
import { fetchHoldingSnapshot, fetchHoldingSnapshots, fetchHoldingStockCatalog, saveHoldingSnapshot,
  type HoldingSnapshot, type HoldingSnapshotEntry, type HoldingSnapshotSummary } from '../api/client'
import { createLatestLoader } from '../utils/latestLoader'
import { estimateHoldingQuantity } from '../utils/holdingScreenshotQuantity'

interface DraftRow {
  id: number
  name: string
  code: string
  market: string
  quote: string
  cost: string
  quantity: string
  source: HoldingSnapshotEntry['quantity_source']
  include: boolean
}

const today = new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Shanghai' }).format(new Date())
const preview = ref(''), top = ref(38), bottom = ref(63), progress = ref(0)
const reading = ref(false), saving = ref(false), loadingImage = ref(false)
const snapshotDate = ref(''), draft = ref<DraftRow[]>([]), error = ref(''), notice = ref('')
const summaries = ref<HoldingSnapshotSummary[]>([]), saved = ref<HoldingSnapshot | null>(null)
const selectedId = ref<number | null>(null), historyPending = ref(false), historyError = ref('')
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

async function loadImage(file: File) {
  if (busy.value) return
  error.value = ''
  notice.value = ''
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
    if (image) URL.revokeObjectURL(preview.value)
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

function setTop(event: Event) { top.value = Number((event.target as HTMLInputElement).value) }
function setBottom(event: Event) { bottom.value = Number((event.target as HTMLInputElement).value) }
function useFullImage() { top.value = 0; bottom.value = 100 }

function addRow() {
  draft.value.push({ id: ++sequence, name: '', code: '', market: '', quote: '', cost: '', quantity: '', source: 'confirmed', include: true })
}

async function recognize() {
  const input = image
  if (!input || busy.value) return
  const request = new AbortController()
  controller = request
  reading.value = true
  progress.value = 0
  notice.value = ''
  error.value = ''
  try {
    const [ocr, catalog] = await Promise.all([import('../utils/holdingScreenshotOcr'), fetchHoldingStockCatalog(request.signal)])
    stockNames = new Map(catalog.map(item => [item.code, item.name]))
    const rows = await ocr.recognizeHoldingScreenshot(input, top.value / 100, bottom.value / 100, catalog,
      request.signal, value => { if (!request.signal.aborted) progress.value = value })
    if (request.signal.aborted) return
    if (!rows.length) {
      error.value = '没有读到持仓行。请调整裁剪范围，或手工补录可确认的字段。'
      return
    }
    if (rows.length > 100) {
      error.value = '识别结果超过 100 行，请缩小裁剪范围后重试。'
      return
    }
    draft.value = rows.map(row => ({ id: ++sequence, name: row.name, code: row.code,
      market: String(row.marketValue ?? ''), cost: String(row.costPrice ?? ''), quote: String(row.quotePrice ?? ''),
      quantity: String(row.quantity ?? ''), source: row.quantity === null ? 'confirmed' : 'estimated', include: row.marketValue !== 0 }))
    notice.value = `已预填 ${rows.length} 行，请核对后保存。`
  } catch {
    if (!request.signal.aborted) error.value = '截图识别未完成。可重新识别，或手工补录。'
  } finally {
    if (controller === request) {
      reading.value = false
      controller = undefined
    }
  }
}

function parseNumber(value: string) {
  const normalized = value.trim().replace(/,/g, '')
  return /^\d+(?:\.\d+)?$/.test(normalized) && Number.isFinite(Number(normalized)) ? Number(normalized) : null
}

function updateEstimate(row: DraftRow) {
  if (row.source === 'estimated') {
    row.quantity = String(estimateHoldingQuantity(parseNumber(row.market), parseNumber(row.quote)) ?? '')
  }
}

function label(row: DraftRow) { return stockNames.get(row.code) || row.name || row.code }
function difference(value: number | null) { return value === null ? '待核对' : value === 0 ? '一致' : `${value > 0 ? '+' : ''}${value.toLocaleString()} 股` }
function stamp(value: string) {
  return new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false }).format(new Date(value))
}

async function save() {
  if (busy.value) return
  error.value = ''
  notice.value = ''
  const items: HoldingSnapshotEntry[] = []
  for (const row of draft.value.filter(row => row.include)) {
    const quantity = parseNumber(row.quantity)
    const market_value = parseNumber(row.market), cost_price = parseNumber(row.cost), quote_price = parseNumber(row.quote)
    if (!/^[0-9]{6}$/.test(row.code) || quantity === null || !Number.isSafeInteger(quantity) || quantity > 2_000_000_000
        || (row.market.trim() && market_value === null) || (row.cost.trim() && cost_price === null)
        || (row.quote.trim() && (quote_price === null || quote_price <= 0))) {
      error.value = `请核对${label(row) || '待保存行'}的股票代码、股数及金额。`
      return
    }
    items.push({ code: row.code, quantity, quantity_source: row.source, market_value, cost_price, quote_price })
  }
  if (!items.length || !snapshotDate.value) return
  saving.value = true
  history.cancel()
  try {
    const snapshot = await saveHoldingSnapshot(snapshotDate.value, items)
    if (disposed) return
    saved.value = snapshot
    selectedId.value = snapshot.id
    summaries.value = [{ id: snapshot.id, date: snapshot.date, saved_at: snapshot.saved_at, count: snapshot.items.length },
      ...summaries.value.filter(row => row.id !== snapshot.id)].sort((a, b) => b.date.localeCompare(a.date) || b.id - a.id)
    notice.value = '持仓快照已保存。'
  } catch (failure) {
    if (disposed) return
    const detail = (failure as { response?: { data?: { detail?: unknown } } }).response?.data?.detail
    error.value = typeof detail === 'string' ? detail : '快照保存未确认，可以重试。'
  } finally { saving.value = false }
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
.crop-controls label { display: grid; gap: 3px; margin: 10px 0; }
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
.table-wrap { overflow: auto; }
table { width: 100%; border-collapse: collapse; font-size: 13px; }
th, td { padding: 7px; border-bottom: 1px solid #2a3e58; text-align: left; white-space: nowrap; }
th small, td small { margin-left: 5px; font-size: 11px; }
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
