<template>
  <section v-if="groups.length || message || error" class="draft-box" aria-label="待补成交箱">
    <header>
      <h2>待补成交箱 · {{ groups.reduce((n,g)=>n+g.items.length,0) }} 笔</h2>
      <button :disabled="busy" @click="refresh">重新核对</button>
    </header>
    <p role="status" v-if="message">{{ message }}</p>
    <p class="warn" role="alert" v-if="error">{{ error }}</p>
    <p v-if="groups.length">暂存记录不计持仓和盈亏。补充历史成交截图或手工补录后自动核对，确认后一起入账。</p>
    <article v-for="group in groups" :key="group.code">
      <b>{{ group.name || group.code }} · {{ group.code }}</b>
      <p :class="group.problem ? 'warn' : 'ready'">{{ group.problem || (group.count ? '股数已匹配，核对明细后可入账' : '已全部匹配台账，可以清理草稿') }}</p>
      <TradeImpact v-if="group.count && group.impact" :impact="group.impact" />
      <div class="fill" v-for="row in group.items" :key="row.id">
        <div>
          <small>{{ time(row.traded_at) }} · 北京时间</small>
          <div>{{ row.direction==='buy'?'买入':'卖出' }} {{ row.quantity }} 股 × {{ row.price }} 元</div>
          <small>{{ row.duplicate ? '已在台账，将跳过' : '费用' + feeLabels[row.fee_mode] + (row.fee_mode==='pending'?'':' '+row.fee.toFixed(2)+' 元') }}</small>
        </div>
        <button :disabled="busy" @click="discard(row.id)">移除</button>
      </div>
      <button v-if="!group.problem" class="primary" :disabled="busy" @click="apply(group)">
        {{ group.count ? '确认入账 '+group.count+' 笔' : '清理重复草稿' }}
      </button>
    </article>
  </section>
</template>
<script setup lang="ts">
import { onUnmounted, ref, watch } from 'vue'
import { fetchTradeDrafts, confirmTradeDrafts, deleteTradeDraft, type DraftGroup } from '../api/client'
import { createLatestLoader } from '../utils/latestLoader'
import { feeLabels } from '../utils/tradeFees'
import TradeImpact from './TradeImpact.vue'

const props = defineProps<{journalVersion:number}>()
const emit = defineEmits<{imported:[]}>()
const groups = ref<DraftGroup[]>([])
const busy = ref(false), message = ref(''), error = ref('')
const time = (s:string) => new Date(s).toLocaleString('zh-CN',{hour12:false,timeZone:'Asia/Shanghai'})
const loader = createLatestLoader<DraftGroup[]>({
  resolve: data => { groups.value = data },
  reject: () => { error.value='未能读取待补箱，请重新核对。'; groups.value=[] },
})
function refresh() { error.value=''; return loader.load(fetchTradeDrafts) }
watch(()=>props.journalVersion,refresh,{immediate:true})
onUnmounted(()=>loader.dispose())

async function apply(group:DraftGroup) {
  if (busy.value || group.problem || !confirm('已核对 '+group.code+' 的全部草稿？将入账 '+group.count+' 笔，已匹配的重复记录会跳过。')) return
  busy.value=true
  message.value=error.value=''
  try {
    const result=await confirmTradeDrafts(group)
    message.value='已导入 '+result.inserted+' 笔，跳过 '+result.duplicates+' 笔重复成交。'
    groups.value=groups.value.filter(g=>g.code!==group.code)
    emit('imported')
  } catch(e:any) {
    const reason=e.response?.data?.detail
    if (e.response?.status===400) await refresh()
    error.value=typeof reason==='string' ? reason : '入账结果未确认，请刷新核对台账和待补箱。'
  } finally { busy.value=false }
}
async function discard(id:string) {
  if (busy.value || !confirm('仅移除这一笔待补草稿？已入账的成交不受影响。')) return
  busy.value=true
  message.value=error.value=''
  try { await deleteTradeDraft(id); await refresh(); emit('imported') }
  catch { error.value='移除结果未确认，请重新核对。' }
  finally { busy.value=false }
}
</script>
<style scoped>
.draft-box { margin-bottom:16px; padding:16px; border-radius:10px; border:1px solid #435778; background:#111e30; font-size:14px; line-height:1.7; color:#e3edfa; }
h2 { margin:0; font-size:16px; }
header,.fill { display:flex; align-items:center; justify-content:space-between; gap:8px; flex-wrap:wrap; }
article { border-top:1px solid #30425b; padding-top:12px; margin-top:12px; }
.fill { padding:9px 12px; margin:6px 0; background:#192940; border-radius:7px; }
p,small { color:#b3c5dc; margin:6px 0; font-size:13px; }
.warn { color:#ffd190; } .ready { color:#7edabb; }
button { cursor:pointer; border:1px solid #405671; padding:9px 12px; border-radius:7px; color:#cbe2ff; background:#142338; }
.primary { background:#245eb4; color:white; margin-top:6px; }
button:disabled { opacity:.5; }
@media(max-width:680px) { .draft-box { padding:12px } button { min-height:44px } .primary { width:100% } }
</style>
