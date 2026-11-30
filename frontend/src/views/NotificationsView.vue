<template>
  <div class="notifications-page">
    <header class="page-heading"><div><span class="eyebrow">与你有关的变化</span><h1>提醒中心</h1><p>先处理重要变化，再打开原始依据核对。</p></div><div class="tools"><label>截至日期<input type="date" :value="date" :max="today" @change="change({date:input($event)})" /></label><button :disabled="loading" @click="refresh">{{ loading?'更新中…':'刷新提醒' }}</button></div></header>
    <p v-if="error" class="message error" role="alert">{{ error }}</p><p v-if="notice" class="message success" role="status">{{ notice }}</p>
    <template v-if="data">
      <section class="metrics" aria-label="提醒概况">
        <button :class="{selected:state==='unread'&&!heldOnly}" @click="change({state:'unread',source:'all',held:'0'})"><span>未处理</span><b>{{ data.counts.unread }}</b><small>复盘待办与行情提醒</small></button>
        <button :class="{selected:heldOnly}" @click="change({state:'unread',source:'all',held:'1'})"><span>关联持仓</span><b>{{ data.counts.holdings_unread }}</b><small>按截至日期的持仓关联</small></button>
        <div><span>持仓股票</span><b>{{ data.holdings.count }}</b><small>台账优先，手工持仓仅当日</small></div>
        <div><span>复盘核对范围</span><b>{{ data.coverage.review_scope_count }}</b><small>条关注记录</small></div>
      </section>
      <section class="panel monitor"><div><h2>持仓联动</h2><p>开启后，持仓优先进入短线与席位监测范围，其次是待验证关注、自选。</p><small>{{ data.monitor.settings.enabled?'后台监测已启用':'后台监测当前关闭' }} · 全池 {{ data.monitor.pool }} 只 · 当前纳入持仓 {{ data.monitor.holdings_monitored }} 只</small></div><div class="tools"><label class="check"><input type="checkbox" v-model="includeHoldings" :disabled="saving" />纳入持仓</label><button :disabled="saving||includeHoldings===data.monitor.settings.include_holdings" @click="saveScope">{{ saving?'保存中…':'保存范围' }}</button><router-link :to="{path:'/',query:{tab:'short-term',mode:'intraday'}}">采样能力与完整配置 →</router-link></div><p v-if="data.monitor.holdings_outside_limit" class="warning">{{ data.monitor.holdings_outside_limit }} 只持仓尚未进入实际监测范围，请核对监测开关与个股上限。</p><details><summary>持仓依据与覆盖</summary><p>{{ data.holdings.note }}</p><p v-if="data.holdings.invalid_codes.length" class="warning">台账数量无法确认，暂未作为持仓纳入：{{ data.holdings.invalid_codes.join('、') }}</p><p v-if="data.holdings.excluded_manual">{{ data.holdings.excluded_manual }} 条手工持仓缺少可用的当日依据，未用于本次关联。</p><p v-if="data.holdings.late_entries">截至日期之后补录了 {{ data.holdings.late_entries }} 笔历史交易，本次按现有记录回算。</p></details></section>
      <section class="panel inbox"><div class="filters"><nav aria-label="提醒来源"><button v-for="option in sources" :key="option.value" :class="{active:source===option.value}" @click="change({source:option.value})">{{ option.label }}<span v-if="option.value!=='all'"> {{ data.counts.sources[option.value as NotificationSource] }}</span></button></nav><div class="tools"><select aria-label="处理状态" :value="state" @change="change({state:input($event)})"><option value="unread">未处理</option><option value="processed">已读／忽略／解除</option><option value="all">全部状态</option></select><select aria-label="行情记录窗口" :value="days" @change="change({days:input($event)})"><option :value="7">近7个自然日</option><option :value="30">近30个自然日</option><option :value="90">近90个自然日</option></select><label class="check"><input type="checkbox" :checked="heldOnly" @change="change({held:($event.target as HTMLInputElement).checked?'1':'0'})" />只看持仓关联</label></div></div>
        <p class="range">行情记录 {{ data.window_start }} 至 {{ data.date }} · {{ data.coverage.event_dates.length }} 个日期有已保存触发 · 复盘待办截至 {{ data.date }}</p>
        <p v-if="!data.items.length" class="empty">当前筛选下没有提醒。{{ data.note }}</p>
        <div class="items"><article v-for="item in data.items" :key="item.key" class="notification" :class="{important:item.priority===2,read:!item.unread}">
          <div class="item-heading"><div class="chips"><span>{{ sourceLabel(item.source) }}</span><span v-if="item.holding" class="holding">关联持仓 · {{ item.holding.quantity.toLocaleString() }} 股</span><span>{{ stateLabel(item.state) }}</span></div><time>{{ item.date }}</time></div>
          <h3><span v-if="item.review">{{ item.name || item.code }} · </span>{{ item.title }}<small v-if="item.code"> {{ item.code }}</small></h3><p>{{ item.message }}</p>
          <p v-if="item.event" class="values">触发值 <b>{{ value(item.event.snapshot.actual) }}{{ item.event.snapshot.unit }}</b><span>比较基准 {{ value(item.event.snapshot.baseline) }}{{ item.event.snapshot.unit }}</span></p>
          <p v-if="item.review" class="meta">原定验证期限 {{ item.review.deadline }}<span v-if="item.review.snooze_until"> · 暂缓至 {{ item.review.snooze_until }}</span></p>
          <p v-if="item.event" class="meta">依据 {{ time(item.event.snapshot.observed_at) }} · 实际记录 {{ time(item.recorded_at) }}</p>
          <div class="tools actions"><button v-if="item.unread" :disabled="!!working||loading" @click="mark(item,'read')">标为已读</button><button v-if="item.event?.active&&!item.event.ignored" :disabled="!!working||loading" @click="mark(item,'ignore')">忽略本轮</button><button v-if="item.review&&item.unread" :disabled="!!working||loading" @click="mark(item,'snooze')">次日再提醒</button><button v-if="['read','ignored','snoozed'].includes(item.state)" :disabled="!!working||loading" @click="mark(item,'reset')">恢复提醒</button><router-link :to="item.link">{{ item.review?'打开关注记录':'打开触发记录' }} →</router-link><router-link v-if="item.source==='seat'||item.source==='etf'" :to="item.evidence_link">核对原始快照 →</router-link></div>
          <details v-if="item.event"><summary>触发依据与当时范围</summary><p>{{ item.event.snapshot.source }}</p><p>{{ item.event.snapshot.scope_note }}</p><p v-if="item.event.snapshot.holding">触发时关联 {{ item.event.snapshot.holding.source==='journal'?'台账':'手工' }}持仓 {{ item.event.snapshot.holding.quantity }} 股，依据日 {{ item.event.snapshot.holding.as_of }}。</p><p v-for="observation in item.event.snapshot.observations" :key="observation.id"><router-link :to="{path:'/review',query:{date:item.date,observation:observation.id}}">{{ observation.date }} 的关注</router-link> · {{ observation.reason }}</p></details>
        </article></div>
        <div v-if="data.pages>1" class="pager tools"><button :disabled="data.page<=1||loading" @click="change({page:String(data.page-1)},false)">上一页</button><span>{{ data.page }} / {{ data.pages }} · {{ data.total }} 条</span><button :disabled="data.page>=data.pages||loading" @click="change({page:String(data.page+1)},false)">下一页</button></div>
      </section><p class="footnote">{{ data.note }} 处理状态与原模块同步；按重要程度优先，同级持仓关联在前。</p>
    </template><p v-else-if="loading" class="empty">正在整理提醒与持仓关联…</p>
  </div>
</template>
<script setup lang="ts">
import {computed,onMounted,onUnmounted,ref,watch} from 'vue'
import {useRoute,useRouter} from 'vue-router'
import {fetchNotifications,saveHoldingMonitor,setShortTermState,updateReviewReminder} from '../api/client'
import type {NotificationItem,NotificationPage,NotificationSource} from '../api/client'
import {createLatestLoader} from '../utils/latestLoader'
import {useNotificationsStore} from '../stores/notifications'
const route=useRoute(),router=useRouter(),notifications=useNotificationsStore()
const today=new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Shanghai'}).format(new Date())
const date=computed(()=>typeof route.query.date==='string'?route.query.date:today)
const source=computed(()=>typeof route.query.source==='string'?route.query.source:'all')
const state=computed(()=>typeof route.query.state==='string'?route.query.state:'unread')
const days=computed(()=>Number(route.query.days)||30),heldOnly=computed(()=>route.query.held==='1')
const sources=[{value:'all',label:'全部'},{value:'review',label:'复盘待办'},{value:'short_term',label:'短线异动'},{value:'seat',label:'游资／席位'},{value:'etf',label:'宽基 ETF'}]
const data=ref<NotificationPage|null>(null),loading=ref(false),error=ref(''),notice=ref(''),working=ref(''),saving=ref(false),includeHoldings=ref(false)
let disposed=false,timer:ReturnType<typeof setInterval>|undefined
const loader=createLatestLoader<NotificationPage>({pending:value=>loading.value=value,reject:()=>error.value='提醒读取失败，请刷新重试；未确认的数量不作为零条。',resolve:value=>{const dirty=data.value&&includeHoldings.value!==data.value.monitor.settings.include_holdings;data.value=value;if(!dirty)includeHoldings.value=value.monitor.settings.include_holdings}})
function input(event:Event){return (event.target as HTMLInputElement).value}
function change(values:Record<string,string>,reset=true){router.replace({query:{...route.query,...(reset?{page:'1'}:{}),...values}})}
function refresh(){error.value='';return loader.load(signal=>fetchNotifications({date:date.value,days:days.value,source:source.value,state:state.value,holdings_only:heldOnly.value,page:Number(route.query.page)||1},signal))}
function message(e:any,fallback:string){return typeof e?.response?.data?.detail==='string'?e.response.data.detail:fallback}
function tomorrow(value:string){const next=new Date(value+'T00:00:00Z');next.setUTCDate(next.getUTCDate()+1);return next.toISOString().slice(0,10)}
async function mark(item:NotificationItem,action:'read'|'ignore'|'snooze'|'reset'){
  if(working.value)return
  const scope=route.fullPath;working.value=item.key;error.value='';notice.value=''
  try{
    if(item.event&&action!=='snooze')await setShortTermState(item.event.id,item.event.date,action)
    else if(item.review&&action!=='ignore')await updateReviewReminder(item.review.key,date.value,action,action==='snooze'?tomorrow(date.value):undefined)
    else return
    if(disposed||scope!==route.fullPath)return
    notice.value='处理状态已保存，并与原模块同步。';await refresh()
  }catch(e){if(!disposed&&scope===route.fullPath)error.value=message(e,'处理结果尚未确认，请刷新核对。')}finally{if(!disposed)working.value=''}
}
async function saveScope(){if(!data.value||saving.value)return;saving.value=true;error.value='';notice.value='';try{const result=await saveHoldingMonitor(includeHoldings.value);if(disposed||!data.value)return;includeHoldings.value=result.include_holdings;data.value.monitor.settings=result;notice.value='持仓联动范围已保存，下次后台扫描生效。';await refresh()}catch(e){if(!disposed)error.value=message(e,'范围保存结果未确认，请刷新核对。')}finally{if(!disposed)saving.value=false}}
function sourceLabel(value:string){return sources.find(row=>row.value===value)?.label||value}
function stateLabel(value:string){return ({unread:'未处理',read:'已读',ignored:'本轮忽略',snoozed:'已暂缓',resolved:'条件解除',cooling:'冷却中'} as Record<string,string>)[value]||value}
function value(text:string){const number=Number(text);return text&&Number.isFinite(number)?number.toLocaleString('zh-CN',{maximumFractionDigits:2}):text||'—'}
function time(text:string|null){if(!text)return '—';return new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Shanghai',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'}).format(new Date(text))}
watch(()=>route.fullPath,()=>{loader.cancel();data.value=null;notice.value='';refresh()})
function poll(){if(!document.hidden&&!loading.value&&!working.value&&!saving.value)refresh()}
onMounted(()=>{refresh();timer=setInterval(poll,60000);document.addEventListener('visibilitychange',poll)})
onUnmounted(()=>{disposed=true;loader.dispose();if(timer)clearInterval(timer);document.removeEventListener('visibilitychange',poll)})
</script>
<style scoped>
.notifications-page{max-width:1400px;margin:auto;padding:30px;color:#d7dfec;font-variant-numeric:tabular-nums}.page-heading,.tools,.item-heading{display:flex;align-items:center;gap:12px;flex-wrap:wrap}.page-heading,.item-heading{justify-content:space-between}.eyebrow{color:#96bde8;font-size:12px}h1{font-size:29px;margin:8px 0}h2{font-size:17px;margin:0}h3{font-size:16px;margin:14px 0 8px;color:#edf2fa}h3 small{font-weight:400}p{font-size:13px;line-height:1.85;overflow-wrap:anywhere}small,.meta,.range,.footnote,time{font-size:12px;color:#95a5bc;line-height:1.8}.page-heading>div>p{color:#95a5bc;margin-bottom:24px}.tools label{display:grid;gap:6px;font-size:12px}.check{display:flex!important;align-items:center;gap:7px!important}button,input,select{font:inherit;font-size:12px;color:#d5dfed;background:#172338;border:1px solid #384c68;border-radius:6px;padding:8px 11px}button{cursor:pointer}button:disabled{opacity:.45;cursor:default}a{color:#8dbbff;text-decoration:none;font-size:12px}.metrics{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:14px;margin:18px 0}.metrics>div,.metrics>button,.panel{border:1px solid #2b3b53;border-radius:10px;background:#111d2d;padding:21px}.metrics>button{text-align:left}.metrics span{font-size:12px;color:#b0bed1}.metrics b{display:block;font-size:32px;margin:8px 0;font-weight:600;color:#edf2fa}.metrics small{display:block}.metrics .selected{border-color:#7197cf;background:#152740}.panel{margin-top:18px}.monitor{display:flex;align-items:center;justify-content:space-between;gap:16px;flex-wrap:wrap}.monitor>p,.monitor>details{width:100%;margin:0}.monitor p{margin:9px 0}.monitor .tools{justify-content:flex-end}.filters{display:grid;gap:16px}.filters nav{display:flex;gap:7px;flex-wrap:wrap}.filters nav button{border-color:transparent;background:transparent;color:#9eb0c9}.filters nav .active{background:#234a7b;color:#fff;border-color:#4e76a8}.filters nav span{color:#a6c3e9}.range{margin:18px 0}.notification{padding:20px;margin-top:12px;border:1px solid #30425d;border-left:3px solid #7898c4;border-radius:8px;background:#0d1726}.notification.important{border-left-color:#f2b65f}.notification.read{border-left-color:#52627b}.chips{display:flex;gap:7px;flex-wrap:wrap}.chips>span{font-size:11px;color:#a6b9d2;border:1px solid #344861;padding:2px 7px;border-radius:4px}.chips .holding{color:#accfff;background:#173353;border-color:#456a93}.values{display:flex;align-items:baseline;gap:12px;flex-wrap:wrap}.values b{font-size:21px;color:#edf2fa}.values>span{color:#95a5bc;font-size:12px}.actions{margin-top:15px}.actions a{margin-left:4px}details{margin-top:16px;font-size:12px;color:#a3b2c8}summary{cursor:pointer;color:#a6c7ee}.message{padding:13px;border:1px solid #3d506c;border-radius:7px}.error{color:#f7aaa9}.success{color:#a4d8bb}.warning{color:#f1ca87}.empty{padding:25px 0;color:#9eacc1;font-size:13px;line-height:1.9}.pager{justify-content:center;margin-top:24px}.footnote{margin:18px 4px}@media(max-width:1050px){.metrics{grid-template-columns:repeat(2,minmax(0,1fr))}.notifications-page{padding:20px}.monitor .tools{justify-content:flex-start}}@media(max-width:650px){.notifications-page{padding:14px}.metrics{gap:9px}.metrics>div,.metrics>button,.panel{padding:15px}.metrics b{font-size:27px}.notification{padding:15px}.page-heading{align-items:flex-start}.item-heading{align-items:flex-start}h1{font-size:25px}}
</style>
