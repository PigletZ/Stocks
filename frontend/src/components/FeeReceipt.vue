<template>
  <details class="receipt">
    <summary>用交割单核对费用</summary>
    <p>请选择仅包含这笔成交的交割单截图。图片只在浏览器内识别，支持“费用合计”或同行排列的费用名称和金额。未读到的项目请核对后手填，无费用填 0。</p>
    <b>{{ trade.name }} {{ trade.code }} · {{ new Date(trade.traded_at).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false}) }} · {{ trade.direction==='buy'?'买':'卖' }} {{ trade.quantity }} 股 × {{ trade.price }}</b>
    <input type="file" aria-label="选择单笔交割单" accept="image/png,image/jpeg,image/webp" :disabled="busy" @change="read" />
    <p role="status">{{ message }}</p>
    <div v-if="src" class="preview"><img :src="src" alt="交割单原图" /></div>
    <template v-if="src && !busy">
      <div class="fields" @input="checked=false">
        <label v-for="(label,key) in labels" :key="key">{{ label }}
          <input v-model.trim="fields[key]" inputmode="decimal" placeholder="待核对" />
        </label>
      </div>
      <p>费用合计优先。若留空，须填全三项。其他杂费请核对后计入总额。</p>
      <p v-if="mismatch">分项之和与总额不符，请核对。若另含杂费，可清空分项后仅填总额。</p>
      <label><input type="checkbox" v-model="checked" /> 已核对股票、成交时间、方向、金额和费用</label>
      <button type="button" :disabled="!checked || amount===null || mismatch" @click="apply">填入 {{ amount?.toFixed(2) ?? '—' }} 元</button>
    </template>
  </details>
</template>
<script setup lang="ts">
import { ref,computed,onUnmounted } from 'vue'
import type { JournalTrade } from '../api/client'
import { receiptFields } from '../utils/tradeFees'
import { parseAmount } from '../utils/holdingScreenshotQuantity'
defineProps<{trade:JournalTrade}>()
const emit=defineEmits<{apply:[fee:number]}>()
const labels={commission:'佣金',transfer:'过户费',stamp:'印花税',total:'费用合计'}
const fields=ref(receiptFields('')), src=ref(''), busy=ref(false), checked=ref(false), message=ref('')
const controller=new AbortController()
const sum=computed(()=>{
  const {commission,transfer,stamp}=fields.value
  const inputs=[commission,transfer,stamp].map(v=>parseAmount(v))
  return inputs.some(v=>v===null) ? null : Number(inputs.reduce<number>((a,v)=>a+v!,0).toFixed(2))
})
const amount=computed(()=>fields.value.total ? parseAmount(fields.value.total) : sum.value)
const mismatch=computed(()=>sum.value!==null && sum.value!==amount.value)
function apply(){
  if (!checked.value || amount.value===null || mismatch.value) return
  emit('apply',amount.value)
  message.value='已填入费用。点击上方“保存修改”后生效。'
  checked.value=false
}
async function read(e:Event) {
  const input=e.target as HTMLInputElement
  const file=input.files?.[0]
  if (!file || busy.value) return
  input.value=''
  if(src.value) URL.revokeObjectURL(src.value)
  src.value=''
  checked.value=false
  fields.value=receiptFields('')
  if(file.size>12*1024*1024 || !/^image\/(png|jpeg|webp)$/.test(file.type)) {message.value='请选择 12 MB 内的 PNG、JPG 或 WebP 图片。';return}
  busy.value=true
  message.value='正在本地识别…'
  try {
    const img=new Image()
    img.src=src.value=URL.createObjectURL(file)
    await img.decode()
    const {receiptText}=await import('../utils/holdingScreenshotOcr')
    fields.value=receiptFields(await receiptText(img,controller.signal))
    message.value=Object.values(fields.value).some(Boolean)?'请逐项对照原图，识别结果不会自动保存。':'未读到唯一的费用字段，请对照原图填写。'
  } catch {message.value='识别失败，请手填或重选图片。'}
  finally {busy.value=false}
}
onUnmounted(()=>{controller.abort();if(src.value) URL.revokeObjectURL(src.value)})
</script>
<style scoped>
.receipt{font-size:13px;line-height:1.8;color:#b5c9e5;margin-top:10px}
summary{color:#8cc5ff;cursor:pointer}
input[type=file]{display:block;max-width:100%;margin:10px 0}
.preview{max-height:250px;overflow:auto;text-align:center}
img{max-width:min(100%,580px)}
.fields{display:grid;grid-template-columns:repeat(auto-fit,minmax(116px,1fr));gap:8px}
.fields input,button{box-sizing:border-box;border:1px solid #38516c;padding:10px;background:#11223a;color:#cee3ff;border-radius:6px}
.fields input{width:100%;font-size:16px}button{display:block;margin-top:10px;cursor:pointer}button:disabled{opacity:.55}
</style>
