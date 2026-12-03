<template>
  <section class="weekly">
    <header><div><span class="eyebrow">把一周留下的记录放在一起核对</span><h2>每周复盘</h2><p>选择一周中的任意日期，按周一至周日汇总；当前周仅统计到今天。</p></div><div class="tools"><button :disabled="loading" @click="shift(-7)">前一周</button><button :disabled="loading||!nextAllowed" @click="shift(7)">后一周</button><button :disabled="!data||loading||!!exporting" @click="download('markdown')">{{ exporting==='markdown'?'导出中…':'导出 Markdown' }}</button><button :disabled="!data||loading||!!exporting" @click="download('csv')">{{ exporting==='csv'?'导出中…':'导出 CSV' }}</button></div></header>
    <div class="archive-tools"><label>查看版本 <select aria-label="周报版本" :value="selectedFinal" :disabled="loading||saving" @change="selectVersion"><option :value="0">实时汇总</option><option v-for="item in finals" :key="item.id" :value="item.id">定稿第 {{ item.version }} 版 · {{ time(item.created_at) }}</option></select></label><button :disabled="!data||loading||saving||selectedFinal!==0||!data.can_finalize" @click="finalize">{{ saving?'正在保存…':finals.length?'另存新定稿':'保存本周定稿' }}</button><small>本周结束后可定稿。按保存时的资料重新汇总，新版本保留旧稿。</small></div>
    <WeeklyArchive :revision="archiveRevision + refreshToken" :disabled="loading || saving" @select="openArchivedFinal" />
    <p v-if="notice" class="note" role="status">{{ notice }}</p><p v-if="error" class="message error" role="alert">{{ error }}</p><p v-if="loading" class="empty">正在核对本周留存记录…</p>
    <template v-if="data&&!loading">
      <p class="period">{{ data.week_start }} 至 {{ data.week_end }} · 截至 {{ data.as_of }} <b>{{ data.final?`已保存定稿 · 第 ${data.final.version} 版`:data.partial?'本周阶段总结':'实时汇总，未定稿' }}</b><small>生成于 {{ time(data.generated_at) }}。{{ data.final?'正在查看保存时的内容；导出使用当时保存的文件。':'导出会重新汇总并标明生成时间。' }}</small></p>
      <div class="metrics"><article><span>本周新录入关注</span><b>{{ data.summary.new_observations }}</b><small>其中 {{ data.summary.late_observations }} 条为事后补录</small></article><article><span>人工验证更新</span><b>{{ data.summary.verification_updates }}</b><small>其中 {{ data.summary.completed_updates }} 条完成验证</small></article><article><span>首次记录的触发轮次</span><b>{{ data.summary.trigger_cycles }}</b><small>跨日采集 {{ data.summary.late_trigger_cycles }} 轮，升级不增加轮次</small></article><article><span>截至日期未处理事项</span><b>{{ data.summary.unread_items ?? '—' }}</b><small>{{ data.summary.unread_items==null?'历史处理版本无法完整还原，保留未知':`涵盖 ${data.summary.unread_records} 条提醒记录` }}</small></article></div>
      <section class="panel"><h3>这周值得重查什么</h3><ul><li v-for="item in data.review_points" :key="item">{{ item }}</li></ul><p class="note">以上来自你保存的标注和待办，不是 AI 新生成的结论，也不把价格上涨算作判断正确。</p></section>
      <div class="feedback-grid"><section class="panel"><h3>提醒的人工反馈</h3><div class="chips"><span>有帮助 {{ data.summary.signal_feedback.useful }}</span><span>干扰 {{ data.summary.signal_feedback.noise }}</span><span>疑似误报 {{ data.summary.signal_feedback.incorrect }}</span><span>撤回 {{ data.summary.signal_feedback.clear }}</span></div><p>按触发轮次的最后标注计数，同一轮重复标注不累加。</p><p v-for="(row,i) in data.signal_feedback.slice(0,10)" :key="i">{{ row.date }} · {{ rating(row.rating) }} · {{ row.comment || '未填写说明' }}</p><small v-if="data.signal_feedback.length>10">页面显示前10条，导出包含全部条目摘录。</small></section><section class="panel"><h3>AI 意见的人工标注</h3><div class="chips"><span>有帮助 {{ data.summary.ai_feedback.helpful }}</span><span>理解有误 {{ data.summary.ai_feedback.misunderstood }}</span><span>证据不足 {{ data.summary.ai_feedback.insufficient }}</span></div><p>按意见项最后标注计数，不是模型准确率。</p><p v-for="(row,i) in data.ai_feedback.slice(0,10)" :key="i">{{ row.date }} · {{ rating(row.rating) }} · {{ row.comment || '未填写说明' }}</p><small v-if="data.ai_feedback.length>10">页面显示前10条，导出包含全部条目摘录。</small></section></div>
      <section v-for="section in sections" :key="section.key" class="panel"><h3>{{ section.title }} <span>{{ list(section.key).length }}</span></h3><p v-if="!list(section.key).length" class="empty">此范围暂无记录。</p><div v-else class="table-wrap"><table><thead><tr><th>关注与条件</th><th>所属日 / 录入</th><th>期限 / 人工状态</th></tr></thead><tbody><tr v-for="row in list(section.key).slice(0,20)" :key="row.id"><td><router-link :to="row.link">{{ row.code }} · {{ row.reason }}</router-link><small>待验证：{{ row.criterion }}</small><small v-if="row.explanation">说明：{{ row.explanation }}</small></td><td>{{ row.date }}<small>{{ time(row.recorded_at) }}</small><b v-if="row.late" class="warning">事后补录</b></td><td>{{ row.deadline }}<small>{{ row.verdict }}</small><small v-if="row.verified_on">验证所属 {{ row.verified_on }}</small></td></tr></tbody></table></div><p v-if="list(section.key).length>20" class="note">页面展示前20条，共 {{ list(section.key).length }} 条；导出包含全部条目摘录。</p></section>
      <details class="panel method"><summary>数据覆盖与统计口径</summary><p v-if="data.coverage.calendar_known">截至 {{ data.coverage.closed_through }}，日历确认 {{ data.coverage.closed_trade_days }} 个已收盘交易日，其中 {{ data.coverage.market_days }} 日有市场统计。</p><p v-else>官方日历未确认，不用工作日推算交易日覆盖。</p><p v-for="line in data.method" :key="line">{{ line }}</p></details>
    </template>
  </section>
</template>
<script setup lang="ts">
import {computed,onUnmounted,ref,watch} from 'vue'
import {fetchWeeklyReport,exportWeeklyReport,fetchWeeklyFinals,fetchWeeklyFinal,saveWeeklyFinal,exportWeeklyFinal,type WeeklyFinal,type WeeklyReport,type WeeklyObservation} from '../api/client'
import {createLatestLoader} from '../utils/latestLoader'
import WeeklyArchive from './WeeklyArchive.vue'
const props=defineProps<{week:string;refreshToken:number}>(),emit=defineEmits<{weekChange:[date:string]}>()
const data=ref<WeeklyReport|null>(null),loading=ref(false),error=ref(''),exporting=ref(''),saving=ref(false),notice=ref('')
const finals=ref<WeeklyFinal[]>([]),selectedFinal=ref(0)
const archiveRevision=ref(0)
let archiveSelection: {week:string;id:number}|null=null
let disposed=false,exportController:AbortController|null=null
const loader=createLatestLoader<{report:WeeklyReport;items:WeeklyFinal[]}>({pending:value=>loading.value=value,resolve:value=>{data.value=value.report;finals.value=value.items},reject:(e:any)=>{data.value=null;finals.value=[];error.value=typeof e?.response?.data?.detail==='string'?e.response.data.detail:'周报读取失败，请重试。'}})
const sections=[{key:'new_observations',title:'本周新录入的关注'},{key:'verification_updates',title:'本周人工验证更新'},{key:'overdue',title:'已到期仍待验证'},{key:'remaining',title:'本周剩余待办'},{key:'next_week',title:'下周待办'}]
function list(key:string):WeeklyObservation[]{if(!data.value)return [];return key==='new_observations'||key==='verification_updates'?data.value[key]:data.value.tasks[key as keyof WeeklyReport['tasks']]}
const today=new Date().toLocaleDateString('sv-SE',{timeZone:'Asia/Shanghai'})
const nextAllowed=computed(()=>!!data.value&&data.value.next_week_start<=today)
function shift(days:number){const date=new Date((data.value?.week_start||props.week)+'T00:00:00Z');date.setUTCDate(date.getUTCDate()+days);emit('weekChange',date.toISOString().slice(0,10))}
async function load(){error.value='';exportController?.abort();const week=props.week,id=selectedFinal.value;await loader.load(async signal=>{const [report,versions]=await Promise.all([id?fetchWeeklyFinal(id,signal).then(value=>value.report):fetchWeeklyReport(week,signal),fetchWeeklyFinals(week,signal)]);return {report,items:versions.items}})}
function selectVersion(event:Event){selectedFinal.value=Number((event.target as HTMLSelectElement).value);notice.value='';load()}
function openArchivedFinal(week:string,id:number){
  notice.value=''
  if(week===props.week){
    selectedFinal.value=id
    load()
  }else{
    archiveSelection={week,id}
    emit('weekChange',week)
  }
}
async function finalize(){
  if(!data.value?.can_finalize||saving.value||selectedFinal.value)return
  const week=props.week
  error.value=''
  notice.value=''
  saving.value=true
  try{
    const result=await saveWeeklyFinal(data.value.week_start,finals.value[0]?.version||0)
    if(disposed)return
    archiveRevision.value++
    if(week!==props.week)return
    selectedFinal.value=result.final.id
    await load()
    notice.value=`已保存第 ${result.final.version} 版定稿，旧版本和原始记录继续保留。`
  }catch(e:any){
    if(!disposed&&week===props.week)error.value=typeof e?.response?.data?.detail==='string'?e.response.data.detail:'保存结果未确认，请刷新版本列表核对后再试。'
  }finally{
    if(!disposed)saving.value=false
  }
}
async function download(format:'markdown'|'csv'){if(!data.value||exporting.value)return;const week=data.value.week_start,id=selectedFinal.value,version=data.value.final?.version;exporting.value=format;const request=new AbortController();exportController=request;try{const blob=await (id?exportWeeklyFinal(id,format,request.signal):exportWeeklyReport(week,format,request.signal));if(disposed||request.signal.aborted)return;const url=URL.createObjectURL(blob),anchor=document.createElement('a');anchor.href=url;anchor.download=`stocks-weekly-${week}${version?`-v${version}`:''}.${format==='csv'?'csv':'md'}`;anchor.click();setTimeout(()=>URL.revokeObjectURL(url),1000)}catch{if(!disposed&&!request.signal.aborted)error.value='导出失败，请重试。'}finally{if(!disposed)exporting.value=''}}
function time(value:string){return new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Shanghai',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'}).format(new Date(value))}
function rating(value:string){return ({useful:'有帮助',noise:'重复／干扰',incorrect:'疑似误报',clear:'撤回',helpful:'有帮助',misunderstood:'理解有误',insufficient:'证据不足'} as Record<string,string>)[value]||value}
watch(()=>props.week,week=>{
  selectedFinal.value=archiveSelection?.week===week?archiveSelection.id:0
  archiveSelection=null
  finals.value=[]
  notice.value=''
  load()
},{immediate:true})
watch(()=>props.refreshToken,()=>load())
onUnmounted(()=>{disposed=true;loader.dispose();exportController?.abort()})
</script>
<style scoped>
.archive-tools{display:flex;flex-wrap:wrap;gap:12px;align-items:center;margin:18px 0}.archive-tools label{font-size:13px}.archive-tools select{max-width:100%;padding:9px;background:#172338;color:#d5dfed;border:1px solid #384c68;border-radius:6px}.archive-tools small{flex-basis:100%}
.weekly{min-width:0;color:#d7dfec}header,.tools,.chips{display:flex;gap:10px;align-items:center;flex-wrap:wrap}header{justify-content:space-between}.eyebrow,small,.note{color:#95a5bc;font-size:12px;line-height:1.8}h2{font-size:23px;margin:10px 0}h3{font-size:16px;margin:0 0 12px}h3 span{font-weight:400;color:#8eb7eb;margin-left:8px}p,li{font-size:13px;line-height:1.9}small{display:block}.period{padding:14px;background:#16243b;border:1px solid #344c6b;border-radius:8px}.period b{margin-left:12px;color:#93c5fd}.metrics{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px}.metrics article,.panel{padding:20px;background:#111d2d;border:1px solid #2b3b53;border-radius:10px;min-width:0}.metrics span{font-size:12px;color:#a8b7cd}.metrics b{display:block;font-size:30px;margin:10px 0}.panel{margin-top:16px}.feedback-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:14px}.chips span{padding:5px 8px;background:#19304c;border-radius:5px;font-size:12px}.table-wrap{overflow-x:auto}table{width:100%;border-collapse:collapse;font-size:12px}td,th{text-align:left;padding:12px 8px;border-bottom:1px solid #2b3b53;vertical-align:top}td:first-child{min-width:220px}td:not(:first-child){min-width:130px}a{color:#93c5fd;line-height:1.8;text-decoration:none}button{padding:8px 11px;background:#172338;color:#d5dfed;border:1px solid #384c68;border-radius:6px;font-size:12px;cursor:pointer}button:disabled{opacity:.45}.error{color:#fca5a5}.warning{color:#f1ca87;font-weight:400;font-size:12px}.empty{color:#95a5bc}.method summary{cursor:pointer}@media(max-width:1050px){.metrics{grid-template-columns:repeat(2,minmax(0,1fr))}.feedback-grid{grid-template-columns:1fr}}
</style>
