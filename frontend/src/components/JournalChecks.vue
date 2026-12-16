<template>
  <section class="health" aria-label="台账完整度">
    <header>
      <h2>台账完整度 <span v-if="report">{{ report.trades }} 笔成交 · {{ report.held }} 只持仓</span></h2>
      <button type="button" :disabled="loading" @click="load">{{ loading?'检查中…':'重新检查' }}</button>
    </header>
    <p v-if="error" role="alert">{{ error }}</p>
    <template v-else-if="report">
      <div class="tabs">
        <button v-for="key in keys" :key="key" :aria-pressed="key===active" type="button"
          :class="{open:active===key}" @click="active=active===key?null:key">
          {{ labels[key] }}
          <b :class="{warn:report.issues[key].length}">{{ key==='quotes' ? quoteLabel[report.quote_state] : report.issues[key].length ? report.issues[key].length+' 项待查' : '暂无异常' }}</b>
        </button>
      </div>
      <p v-if="!active"><span class="hint">点选上方项目查看明细。</span>{{ summary }}</p>
      <template v-else>
        <p>{{ notes[active] }}</p>
        <p v-if="!report.issues[active].length">此范围内未发现异常。{{ summary }}</p>
        <div v-for="(row,i) in report.issues[active].slice(0,limit)" :key="i" class="issue">
          <div><strong v-if="row.code">{{ row.name }} {{ row.code }}</strong>{{ row.text }}</div>
          <RouterLink v-if="row.action==='sync'" to="/system?tab=data">数据与任务</RouterLink>
          <button v-else type="button" @click="emit('resolve',row)">{{ actions[row.action] }}</button>
        </div>
        <button v-if="report.issues[active].length>limit" type="button" @click="limit+=8">再看 8 条</button>
      </template>
    </template>
  </section>
</template>
<script setup lang="ts">
import { computed, onUnmounted, ref, watch } from 'vue'
import { fetchJournalChecks, type JournalChecks, type LedgerIssue } from '../api/client'
import { createLatestLoader } from '../utils/latestLoader'
const props=defineProps<{journalVersion:number}>()
const emit=defineEmits<{resolve:[issue:LedgerIssue]}>()
type Key=keyof JournalChecks['issues']
const labels={fills:'成交',fees:'费用',snapshot:'账户快照',quotes:'收盘行情'}
const notes={
  fills:'核对待补箱、交易时间、历史超卖、最近完整快照和更新的局部截图。未录入且无快照佐证的交易无法自动识别。',
  fees:'按交割单补录或确认。历史未标记费用沿用原记录。',
  snapshot:'检查总资产、完整持仓和快照后成交。非交易日参照最近交易日。',
  quotes:'只检查在持股票最近已收盘交易日的收盘价和复权因子。停牌和数据尚未同步也可能造成缺口。'
}
const actions={edit:'修改交易',ledger:'查账',snapshot:'截图对账',drafts:'看待补箱'}
const keys=Object.keys(labels) as Key[]
const report=ref<JournalChecks|null>(null), active=ref<Key|null>(null)
const error=ref(''), loading=ref(false), limit=ref(8)
const quoteLabel={empty:'暂无持仓',waiting:'等待同步',ready:'已同步',missing:'行情待补',failed:'同步异常'}
const summary=computed(()=> '最近快照 '+(report.value?.snapshot_date ?? '暂无')+' · 核对收盘日 '+(report.value?.expected_close ?? '待核对')+
  (report.value?.quote_state==='waiting' ? ' · 今日收盘数据等待同步，'+report.value.ready_hour+':00 后仍缺失再提醒。':''))
const loader=createLatestLoader<JournalChecks>({
  pending:v=>loading.value=v,
  resolve:data=>{ report.value=data; limit.value=8 },
  reject:()=>{report.value=null; error.value='检查未完成，请稍后重试。'}
})
function load(){error.value='';return loader.load(fetchJournalChecks)}
watch(()=>props.journalVersion,load,{immediate:true})
watch(active,()=>limit.value=8)
onUnmounted(()=>loader.dispose())
</script>
<style scoped>
.health { background:#111c2d; border:1px solid #31455f; border-radius:10px; padding:16px; margin-bottom:14px; color:#e5efff; font-size:13px; }
header,.issue { display:flex; align-items:center; justify-content:space-between; gap:10px; }
h2 { font-size:16px; margin:0; }
h2 span,p { font-size:12px; color:#aabfd9; line-height:1.7; font-weight:400; }
h2 span { margin-left:10px; }
p { margin:9px 0 0; }
button,a { background:#17273b; border:1px solid #35516e; border-radius:7px; color:#abd4ff; cursor:pointer; padding:8px 10px; font:inherit; flex-shrink:0; text-decoration:none; }
.tabs { display:grid; grid-template-columns:repeat(4,minmax(0,1fr)); gap:8px; margin-top:10px; }
.tabs button { text-align:left; color:#bbcee9; }
b { margin-top:4px; display:block; color:#80dbc0; font-size:14px; }
.warn { color:#ffcd8a; }
.open { background:#1c3654; border-color:#5594da; }
.issue { border-top:1px solid #31455f; padding:9px 0; margin-top:8px; line-height:1.6; color:#b8cce4; }
.issue strong { display:block; color:#e0ecfc; }
@media(max-width:680px){
  .health{padding:12px}
  h2 span{display:block;margin:3px 0}
  .hint{display:none}
  .tabs{grid-template-columns:repeat(4,minmax(0,1fr));gap:5px}
  .tabs button{padding:7px 2px;text-align:center;font-size:12px}
  .tabs b{font-size:12px;margin:2px 0 0}
  .tabs .open{border-color:#77b4ef}
  button,a{min-height:44px}
}
</style>
