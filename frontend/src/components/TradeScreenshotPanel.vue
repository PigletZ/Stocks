<template>
  <details class="fills">
    <summary>成交截图导入 <small>同花顺 · 历史成交</small></summary>
    <p>选择一张保留原宽度的国信证券「历史成交」截图，或点击下方后粘贴。使用左侧名称和时间、中间成交价和成交量、右侧方向和成交额。图片只在浏览器识别。</p>
    <div class="drop" tabindex="0" @paste="paste" @dragover.prevent @drop.prevent="read($event.dataTransfer?.files[0])">
      <input aria-label="选择历史成交截图" type="file" accept="image/jpeg,image/png,image/webp,image/bmp" :disabled="busy" @change="choose" />
      <button v-if="src" type="button" :disabled="busy" @click="clear">清空</button>
    </div>
    <div v-if="src" class="image"><img :src="src" alt="待核对历史成交截图" /></div>
    <p v-if="reading">正在本地识别… <progress max="1" :value="progress"></progress></p>
    <p v-if="notice" role="status">{{ notice }}</p>
    <form v-if="rows.length" @submit.prevent="submit" @input="verified = false">
      <p>已读到 {{ rows.length }} 行。请逐笔核对北京时间、买卖方向和股数。未识别字段请手填。重选图片会清空草稿。</p>
      <fieldset v-for="(row, index) in rows" :key="index" :disabled="busy">
        <legend><label><input v-model="row.include" type="checkbox" /> {{ index+1 }} · {{ names.get(row.code) || row.label || '待确认' }}</label></legend>
        <div v-if="row.include" class="fields">
          <label>股票代码<input v-model.trim="row.code" maxlength="6" pattern="[0-9]{6}" inputmode="numeric" required /></label>
          <label>方向<select v-model="row.direction" required>
            <option disabled value="">待核对</option><option value="buy">买入</option><option value="sell">卖出</option>
          </select></label>
          <label class="time">成交时间<input v-model="row.time" type="datetime-local" step="1" required /></label>
          <label>成交价<input v-model.trim="row.price" inputmode="decimal" required /></label>
          <label>股数<input v-model.trim="row.quantity" inputmode="numeric" required /></label>
          <label>成交额<input v-model.trim="row.amount" inputmode="decimal" required /></label>
          <label>费用<input v-model.trim="row.fee" inputmode="decimal" :placeholder="preview(row)?.total.toFixed(2) || '待补'" :required="!pendingFees && !rates" /></label>
        </div>
        <small v-if="row.include && !row.fee && preview(row)">预估 · {{ feeText(preview(row)!) }}</small>
        <p v-if="row.include && !valid(row)" class="warn">核对代码、时间和方向，成交价 × 股数须与成交额相符。</p>
      </fieldset>
      <label class="opt"><input v-model="pendingFees" type="checkbox" /> 空白费用留待补录（暂计 0 元）</label>
      <p>{{ rates ? "默认按费率逐笔预估。手填金额视为已确认。拆单收费请核对交割单。" : "费率未加载，请手填或勾选待补。" }}</p>
      <small>同一秒、同股、同方向、同价同量的成交会跳过。若确有相同的多笔成交，请核对后手工补录。</small>
      <p>若卖出超过台账可用股数，或该股已有待补记录，该股本批成交将一起暂存到待补箱。其他已核对股票正常入账。</p>
      <label class="opt"><input v-model="verified" type="checkbox" @input.stop required /> 已核对勾选的 {{ selected.length }} 笔真实成交</label>
      <button type="submit" class="primary" :disabled="busy || !selected.length || !verified">{{ saving ? '正在导入…' : '确认导入台账' }}</button>
    </form>
    <p v-if="error" class="warn" role="alert">{{ error }}</p>
  </details>
</template>
<script setup lang="ts">
import { computed, onUnmounted, ref } from 'vue'
import { fetchHoldingStockCatalog, importJournalFills, type ImportedFill } from '../api/client'
import { amountMatches, type FillDraft } from '../utils/tradeScreenshot'
import { parseAmount } from '../utils/holdingScreenshotQuantity'

import { quoteFee, feeText } from '../utils/tradeFees'
import type { Rates } from '../api/client'
const props=defineProps<{rates:Rates|null}>()
function preview(row:FillDraft) {
  return pendingFees.value ? null : quoteFee(props.rates, parseAmount(row.price), parseAmount(row.quantity), row.direction)
}
const emit = defineEmits<{ imported: [] }>()
const src = ref(''), error = ref(''), notice = ref('')
const rows = ref<FillDraft[]>([]), names = ref(new Map<string, string>())
const reading = ref(false), saving = ref(false), progress = ref(0)
const pendingFees = ref(false), verified = ref(false)
const busy = computed(() => reading.value || saving.value)
const selected = computed(() => rows.value.filter(row => row.include))
const controller = new AbortController()
function clear() {
  if (src.value) URL.revokeObjectURL(src.value)
  src.value = error.value = notice.value = ''
  rows.value = []
  progress.value = 0
  verified.value = pendingFees.value = false
}
function choose(event: Event) {
  const input = event.target as HTMLInputElement
  void read(input.files?.[0])
  input.value = ''
}
function paste(event: ClipboardEvent) {
  if (!event.clipboardData?.files.length) return
  event.preventDefault()
  void read(event.clipboardData.files[0])
}
async function read(file?: File) {
  if (!file || busy.value) return
  clear()
  if (!/^image\/(jpeg|png|webp|bmp)$/.test(file.type) || file.size > 12 * 1024 ** 2) {
    error.value = '请选择 12 MB 以内的 JPG、PNG、WebP 或 BMP 截图。'
    return
  }
  reading.value = true
  try {
    const img = new Image()
    img.src = src.value = URL.createObjectURL(file)
    const [ocr, stocks] = await Promise.all([import('../utils/holdingScreenshotOcr'), fetchHoldingStockCatalog(controller.signal), img.decode()])
    names.value = new Map(stocks.map(s => [s.code,s.name]))
    rows.value = await ocr.recognizeTradeScreenshot(img, stocks, controller.signal, n => progress.value = n)
    if (!rows.value.length) error.value = '未识别到历史成交明细，请保留四列和完整行，或在下方手工录入。'
  } catch {
    error.value = '未完成识别，请重新选择截图或手工录入。'
  } finally { reading.value = false }
}
function valid(row: FillDraft) {
  return names.value.has(row.code) && row.direction && row.time && Date.parse(row.time + '+08:00') <= Date.now() &&
    amountMatches(parseAmount(row.price) ?? 0, parseAmount(row.quantity) ?? 0, parseAmount(row.amount) ?? 0)
}
async function submit() {
  if (busy.value || !verified.value || !selected.value.length) return
  error.value = ''
  const items: ImportedFill[] = []
  const indices: number[] = []
  for (const [index, row] of rows.value.entries()) {
    if (!row.include) continue
    const fee = row.fee ? parseAmount(row.fee) : preview(row)?.total ?? null
    if (!valid(row) || !row.direction || (fee == null && (row.fee || !pendingFees.value))) {
      error.value = `请核对第 ${index+1} 行及费用，或取消勾选该行。`
      return
    }
    indices.push(index + 1)
    items.push({stock_code:row.code, direction:row.direction, price:parseAmount(row.price)!,
      quantity:parseAmount(row.quantity)!, amount:parseAmount(row.amount)!, fee,
      fee_mode: row.fee ? 'confirmed' : pendingFees.value ? 'pending' : 'estimated',
      traded_at:new Date(row.time + '+08:00').toISOString()})
  }
  saving.value = true
  try {
    const result = await importJournalFills(items, pendingFees.value)
    clear()
    notice.value = `已导入 ${result.inserted} 笔。` + (result.deferred ?
      `${result.deferred} 笔已暂存，请收起本面板，在下方待补箱核对。` : '') + (result.skipped.length ?
      `第 ${result.skipped.map(n => indices[n-1]).join('、')} 行疑似重复，已跳过，请核对。` : '')
    emit('imported')
  } catch (e: any) {
    const detail = e.response?.data?.detail
    error.value = typeof detail === 'string' ? detail + '。可取消勾选相关行后重试。' :
      '导入结果未确认，请刷新核对台账，再检查成交字段。'
  } finally { saving.value = false }
}
onUnmounted(() => { controller.abort(); clear() })
</script>
<style scoped>
.fills { padding: 16px 20px; border: 1px solid #30425b; background: #111b2b; border-radius: 9px; color: #e0ecff; margin-bottom: 16px; font-size: 13px; }
summary { font-size: 15px; font-weight: 650; cursor: pointer; }
p, small { color: #aec2dd; line-height: 1.65; font-weight: 400; }
summary small { margin-left: 8px; }
.drop { padding: 12px; border: 1px dashed #4f709c; border-radius: 7px; }
.image { margin: 12px 0; max-height: 330px; overflow: auto; }
.image img { width: min(100%, 520px); display: block; }
fieldset { margin: 10px 0; border: 1px solid #39506c; border-radius: 8px; min-width: 0; }
.fields { display: grid; grid-template-columns: repeat(auto-fit, minmax(104px,1fr)); gap: 9px; }
.fields label { display: grid; gap: 5px; min-width: 0; }
.time { grid-column: span 2; }
input, select, button { color-scheme: dark; font: inherit; max-width: 100%; min-width: 0; padding: 7px; border-radius: 5px; background: #17263a; border: 1px solid #425e80; color: #dfecff; }
button { cursor: pointer; }
.opt { display: block; margin: 12px 0; line-height: 1.7; }
.primary { background: #245eb4; padding: 9px 15px; }
button:disabled { opacity: .5; }
.warn { color: #ffd190; }
@media (max-width:680px) {
  .fills[open] { position: fixed; inset: 0; margin: 0; padding: 12px; z-index: 101; overflow-y: auto; overscroll-behavior: contain; }
  .fills[open] summary { position: sticky; top: 0; background: #111b2b; padding: 10px 0; }
  .fills[open] summary::after { content: '收起'; float: right; color: #a8ccff; }
  .fields { grid-template-columns: repeat(2,minmax(0,1fr)); }
}
</style>
