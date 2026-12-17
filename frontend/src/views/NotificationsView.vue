<template>
  <div class="notifications-page">
    <header class="page-heading"><div><span class="eyebrow">与你有关的变化</span><h1>提醒中心</h1><p>先处理重要变化，再打开原始依据核对。</p></div><div class="tools"><label>截至日期<input type="date" :value="date" :max="today" @change="change({date:input($event)})" /></label><button :disabled="loading" @click="refreshActive">{{ loading?'更新中…':'刷新' }}</button></div></header>
    <PushSettings />
    <p v-if="error" class="message error" role="alert">{{ error }}</p><p v-if="notice" class="message success" role="status">{{ notice }}</p>
    <nav class="view-tabs" aria-label="提醒中心视图"><button :class="{active:!outcomeView&&!weeklyView}" @click="change({view:'inbox'})">待处理提醒</button><button :class="{active:outcomeView}" @click="change({view:'outcomes'})">效果回看</button><button :class="{active:weeklyView}" @click="change({view:'weekly'})">每周复盘</button></nav>
    <WeeklyReviewPanel v-if="weeklyView" :week="date" :refresh-token="weeklyRefresh" @week-change="change({date:$event})" />
    <OutcomeReviewPanel v-if="outcomeView" :date="date" :days="days" :refresh-token="outcomeRefresh" @days-change="change({days:String($event)})" />
    <template v-else-if="!weeklyView&&data">
      <section class="metrics" aria-label="提醒概况">
        <button :class="{selected:state==='unread'&&!heldOnly}" @click="change({state:'unread',source:'all',held:'0'})"><span>{{ grouped?'未处理事项':'未处理记录' }}</span><b>{{ grouped?data.counts.groups_unread:data.counts.unread }}</b><small>涵盖 {{ data.counts.unread }} 条原始记录</small></button>
        <button :class="{selected:heldOnly}" @click="change({state:'unread',source:'all',held:'1'})"><span>关联持仓</span><b>{{ grouped?data.counts.holdings_groups_unread:data.counts.holdings_unread }}</b><small>按截至日期的持仓关联</small></button>
        <div><span>持仓股票</span><b>{{ data.holdings.count }}</b><small>台账优先，手工持仓仅当日</small></div>
        <div><span>复盘核对范围</span><b>{{ data.coverage.review_scope_count }}</b><small>条关注记录</small></div>
      </section>
      <section class="panel monitor"><div><h2>持仓联动</h2><p>开启后，持仓优先进入短线与席位监测范围，其次是待验证关注、自选。</p><small>{{ data.monitor.settings.enabled?'后台监测已启用':'后台监测当前关闭' }} · 全池 {{ data.monitor.pool }} 只 · 当前纳入持仓 {{ data.monitor.holdings_monitored }} 只</small></div><div class="tools"><label class="check"><input type="checkbox" v-model="includeHoldings" :disabled="saving" />纳入持仓</label><button :disabled="saving||includeHoldings===data.monitor.settings.include_holdings" @click="saveScope">{{ saving?'保存中…':'保存范围' }}</button><router-link :to="{path:'/',query:{tab:'short-term',mode:'intraday'}}">持仓风险与采样配置 →</router-link></div><p v-if="data.monitor.holdings_outside_limit" class="warning">{{ data.monitor.holdings_outside_limit }} 只持仓尚未进入实际监测范围，请核对监测开关与个股上限。</p><details><summary>持仓依据与覆盖</summary><p>{{ data.holdings.note }}</p><p v-if="data.holdings.invalid_codes.length" class="warning">台账数量无法确认，暂未作为持仓纳入：{{ data.holdings.invalid_codes.join('、') }}</p><p v-if="data.holdings.excluded_manual">{{ data.holdings.excluded_manual }} 条手工持仓缺少可用的当日依据，未用于本次关联。</p><p v-if="data.holdings.late_entries">截至日期之后补录了 {{ data.holdings.late_entries }} 笔历史交易，本次按现有记录回算。</p></details></section>
      <section class="panel inbox"><div class="filters"><nav aria-label="提醒来源"><button v-for="option in sources" :key="option.value" :class="{active:source===option.value}" @click="change({source:option.value})">{{ option.label }}<span v-if="option.value!=='all'"> {{ (grouped?data.counts.sources_groups:data.counts.sources)[option.value as NotificationSource] }}</span></button></nav><div class="tools"><select aria-label="处理状态" :value="state" @change="change({state:input($event)})"><option value="unread">未处理</option><option value="processed">已读／忽略／解除</option><option value="all">全部状态</option></select><select aria-label="行情记录窗口" :value="days" @change="change({days:input($event)})"><option :value="7">近7个自然日</option><option :value="30">近30个自然日</option><option :value="90">近90个自然日</option></select><label class="check"><input type="checkbox" :checked="heldOnly" @change="change({held:($event.target as HTMLInputElement).checked?'1':'0'})" />只看持仓关联</label></div></div>
        <div class="tools display-mode"><select aria-label="提醒优先范围" :value="focus" @change="change({focus:input($event)})"><option value="recent">近期行情与全部复盘待办</option><option value="all">完整窗口</option></select><select aria-label="提醒展示方式" :value="grouped?'1':'0'" @change="change({grouped:input($event)})"><option value="1">同类跨日分组</option><option value="0">逐条查看原始记录</option></select><small>重要级别、相反方向及同日再次触发分开列示。处理操作只作用于选中的本条记录。</small></div>
        <p v-if="data.focus.applied" class="range">优先行情日期 {{ data.focus.dates.join('、') }} · 完整窗口另有 {{ data.focus.older_unread }} 条旧未处理记录。<button v-if="data.focus.older_unread" @click="change({focus:'all'})">查看旧记录</button></p><p v-else-if="focus==='recent'" class="range warning">日历不足以确认最近三个交易日，当前展示完整窗口。</p>
        <p class="range">行情记录 {{ data.window_start }} 至 {{ data.date }} · {{ data.coverage.event_dates.length }} 个日期有已保存触发 · 复盘待办截至 {{ data.date }} · 当前筛选 {{ data.record_total }} 条记录</p>
        <p v-if="!displayedGroups.length" class="empty">当前筛选下没有提醒。{{ data.note }}</p>
        <div class="items"><section v-for="group in displayedGroups" :key="group.key" class="notification-group">
          <div v-if="data.grouped&&(group.records>1||group.retriggered)" class="group-heading"><b>{{ group.records }} 条同类记录 · {{ group.unread }} 条未处理</b><span>{{ group.first_date }} 至 {{ group.last_date }}</span><span v-if="group.retriggered" class="warning">同日再次触发，单独列示</span><small>以最近未处理记录为入口，每条状态独立。</small></div>
          <NotificationCard :item="group.preview" :date="date" :busy="!!working||loading" @mark="mark" @feedback="refresh" />
          <details v-if="data.grouped&&group.records>1" class="group-history"><summary>展开其他 {{ group.records-1 }} 条记录，逐条核对与处理</summary><NotificationCard v-for="item in group.items.filter(row=>row.key!==group.preview.key)" :key="item.key" :item="item" :date="date" :busy="!!working||loading" @mark="mark" @feedback="refresh" /></details>
        </section></div>
        <div v-if="data.pages>1" class="pager tools"><button :disabled="data.page<=1||loading" @click="change({page:String(data.page-1)},false)">上一页</button><span>{{ data.page }} / {{ data.pages }} · {{ data.total }} {{ data.grouped?'项':'条' }}</span><button :disabled="data.page>=data.pages||loading" @click="change({page:String(data.page+1)},false)">下一页</button></div>
      </section><p class="footnote">{{ data.note }} 处理状态与原模块同步；按重要程度优先，同级持仓关联在前。</p>
    </template><p v-else-if="loading" class="empty">正在整理提醒与持仓关联…</p>
  </div>
</template>
<script setup lang="ts">
import PushSettings from '../components/PushSettings.vue'
import {computed,defineAsyncComponent,onMounted,onUnmounted,ref,watch} from 'vue'
import {useRoute,useRouter} from 'vue-router'
import {fetchNotifications,saveHoldingMonitor,setShortTermState,updateReviewReminder,markRevisionReminder} from '../api/client'
import type {NotificationItem,NotificationPage,NotificationSource} from '../api/client'
import {createLatestLoader} from '../utils/latestLoader'
import NotificationCard from '../components/NotificationCard.vue'
const OutcomeReviewPanel=defineAsyncComponent(()=>import('../components/OutcomeReviewPanel.vue'))
const WeeklyReviewPanel=defineAsyncComponent(()=>import('../components/WeeklyReviewPanel.vue'))
const route=useRoute(),router=useRouter()
const today=new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Shanghai'}).format(new Date())
const date=computed(()=>typeof route.query.date==='string'?route.query.date:today)
const source=computed(()=>typeof route.query.source==='string'?route.query.source:'all')
const state=computed(()=>typeof route.query.state==='string'?route.query.state:'unread')
const days=computed(()=>Number(route.query.days)||30),heldOnly=computed(()=>route.query.held==='1')
const focus=computed(()=>route.query.focus==='all'?'all':'recent')
const sources=[{value:'all',label:'全部'},{value:'review',label:'复盘待办'},{value:'short_term',label:'短线异动'},{value:'monitor',label:'监测状态'},{value:'value',label:'估值修复'},{value:'strategy',label:'策略归档'},{value:'seat',label:'游资／席位'},{value:'etf',label:'宽基 ETF'},{value:'revision',label:'关联数据修订'}]
const outcomeView=computed(()=>route.query.view==='outcomes'),grouped=computed(()=>route.query.grouped!=='0'),outcomeRefresh=ref(0)
const weeklyView=computed(()=>route.query.view==='weekly'),weeklyRefresh=ref(0)
const data=ref<NotificationPage|null>(null),loading=ref(false),error=ref(''),notice=ref(''),working=ref(''),saving=ref(false),includeHoldings=ref(false)
let disposed=false,timer:ReturnType<typeof setInterval>|undefined
const loader=createLatestLoader<NotificationPage>({pending:value=>loading.value=value,reject:()=>error.value='提醒读取失败，请刷新重试；未确认的数量不作为零条。',resolve:value=>{const dirty=data.value&&includeHoldings.value!==data.value.monitor.settings.include_holdings;data.value=value;if(!dirty)includeHoldings.value=value.monitor.settings.include_holdings}})
function input(event:Event){return (event.target as HTMLInputElement).value}
function change(values:Record<string,string>,reset=true){router.replace({query:{...route.query,...(reset?{page:'1'}:{}),...values}})}
const displayedGroups=computed(()=>data.value?.grouped?data.value.groups:(data.value?.items||[]).map(item=>({key:item.key,preview:item,items:[item],records:1,unread:Number(item.unread),first_date:item.date,last_date:item.date,priority:item.priority,retriggered:item.source!=='monitor'&&!!item.event&&item.event.cycle>1})))
function refreshActive(){if(weeklyView.value)weeklyRefresh.value++;else if(outcomeView.value)outcomeRefresh.value++;else refresh()}
function refresh(){error.value='';return loader.load(signal=>fetchNotifications({date:date.value,days:days.value,source:source.value,state:state.value,holdings_only:heldOnly.value,page:Number(route.query.page)||1,grouped:grouped.value,focus:focus.value},signal))}
function message(e:any,fallback:string){return typeof e?.response?.data?.detail==='string'?e.response.data.detail:fallback}
function tomorrow(value:string){const next=new Date(value+'T00:00:00Z');next.setUTCDate(next.getUTCDate()+1);return next.toISOString().slice(0,10)}
async function mark(item:NotificationItem,action:'read'|'ignore'|'snooze'|'reset'){
  if(working.value)return
  const scope=route.fullPath;working.value=item.key;error.value='';notice.value=''
  try{
    if(item.revision&&action!=='snooze')await markRevisionReminder(item.revision.latest_revision_id,date.value,action)
    else if(item.event&&action!=='snooze')await setShortTermState(item.event.id,item.event.date,action)
    else if(item.review&&action!=='ignore')await updateReviewReminder(item.review.key,date.value,action,action==='snooze'?tomorrow(date.value):undefined)
    else return
    if(disposed||scope!==route.fullPath)return
    notice.value='处理状态已保存，并与原模块同步。';await refresh()
  }catch(e){if(!disposed&&scope===route.fullPath)error.value=message(e,'处理结果尚未确认，请刷新核对。')}finally{if(!disposed)working.value=''}
}
async function saveScope(){if(!data.value||saving.value)return;saving.value=true;error.value='';notice.value='';try{const result=await saveHoldingMonitor(includeHoldings.value);if(disposed||!data.value)return;includeHoldings.value=result.include_holdings;data.value.monitor.settings=result;notice.value='持仓联动范围已保存，下次后台扫描生效。';await refresh()}catch(e){if(!disposed)error.value=message(e,'范围保存结果未确认，请刷新核对。')}finally{if(!disposed)saving.value=false}}
watch(()=>route.fullPath,()=>{loader.cancel();data.value=null;notice.value='';if(!outcomeView.value&&!weeklyView.value)refresh()})
function poll(){if(!outcomeView.value&&!weeklyView.value&&!document.hidden&&!loading.value&&!working.value&&!saving.value)refresh()}
onMounted(()=>{if(!outcomeView.value&&!weeklyView.value)refresh();timer=setInterval(poll,60000);document.addEventListener('visibilitychange',poll)})
onUnmounted(()=>{disposed=true;loader.dispose();if(timer)clearInterval(timer);document.removeEventListener('visibilitychange',poll)})
</script>
<style scoped>
.view-tabs{display:flex;gap:10px;margin-bottom:18px}.view-tabs .active{background:#234a7b;border-color:#4e76a8;color:#fff}.display-mode{margin-top:16px}.notification-group{margin-top:16px}.group-heading{display:flex;gap:10px;flex-wrap:wrap;align-items:center;background:#17283e;padding:12px 15px;border:1px solid #3b5273;border-radius:8px 8px 0 0;font-size:12px;color:#adc8ec}.group-heading small{width:100%}.group-history{padding:10px 0 5px 15px;border-left:1px solid #3b5273}.group-history :deep(.notification){margin-top:12px}
.notifications-page{max-width:1400px;margin:auto;padding:30px;color:#d7dfec;font-variant-numeric:tabular-nums}.page-heading,.tools,.item-heading{display:flex;align-items:center;gap:12px;flex-wrap:wrap}.page-heading,.item-heading{justify-content:space-between}.eyebrow{color:#96bde8;font-size:12px}h1{font-size:29px;margin:8px 0}h2{font-size:17px;margin:0}h3{font-size:16px;margin:14px 0 8px;color:#edf2fa}h3 small{font-weight:400}p{font-size:13px;line-height:1.85;overflow-wrap:anywhere}small,.meta,.range,.footnote,time{font-size:12px;color:#95a5bc;line-height:1.8}.page-heading>div>p{color:#95a5bc;margin-bottom:24px}.tools label{display:grid;gap:6px;font-size:12px}.check{display:flex!important;align-items:center;gap:7px!important}button,input,select{font:inherit;font-size:12px;color:#d5dfed;background:#172338;border:1px solid #384c68;border-radius:6px;padding:8px 11px}button{cursor:pointer}button:disabled{opacity:.45;cursor:default}a{color:#8dbbff;text-decoration:none;font-size:12px}.metrics{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:14px;margin:18px 0}.metrics>div,.metrics>button,.panel{border:1px solid #2b3b53;border-radius:10px;background:#111d2d;padding:21px}.metrics>button{text-align:left}.metrics span{font-size:12px;color:#b0bed1}.metrics b{display:block;font-size:32px;margin:8px 0;font-weight:600;color:#edf2fa}.metrics small{display:block}.metrics .selected{border-color:#7197cf;background:#152740}.panel{margin-top:18px}.monitor{display:flex;align-items:center;justify-content:space-between;gap:16px;flex-wrap:wrap}.monitor>p,.monitor>details{width:100%;margin:0}.monitor p{margin:9px 0}.monitor .tools{justify-content:flex-end}.filters{display:grid;gap:16px}.filters nav{display:flex;gap:7px;flex-wrap:wrap}.filters nav button{border-color:transparent;background:transparent;color:#9eb0c9}.filters nav .active{background:#234a7b;color:#fff;border-color:#4e76a8}.filters nav span{color:#a6c3e9}.range{margin:18px 0}.notification{padding:20px;margin-top:12px;border:1px solid #30425d;border-left:3px solid #7898c4;border-radius:8px;background:#0d1726}.notification.important{border-left-color:#f2b65f}.notification.read{border-left-color:#52627b}.chips{display:flex;gap:7px;flex-wrap:wrap}.chips>span{font-size:11px;color:#a6b9d2;border:1px solid #344861;padding:2px 7px;border-radius:4px}.chips .holding{color:#accfff;background:#173353;border-color:#456a93}.values{display:flex;align-items:baseline;gap:12px;flex-wrap:wrap}.values b{font-size:21px;color:#edf2fa}.values>span{color:#95a5bc;font-size:12px}.actions{margin-top:15px}.actions a{margin-left:4px}details{margin-top:16px;font-size:12px;color:#a3b2c8}summary{cursor:pointer;color:#a6c7ee}.message{padding:13px;border:1px solid #3d506c;border-radius:7px}.error{color:#f7aaa9}.success{color:#a4d8bb}.warning{color:#f1ca87}.empty{padding:25px 0;color:#9eacc1;font-size:13px;line-height:1.9}.pager{justify-content:center;margin-top:24px}.footnote{margin:18px 4px}@media(max-width:1050px){.metrics{grid-template-columns:repeat(2,minmax(0,1fr))}.notifications-page{padding:20px}.monitor .tools{justify-content:flex-start}}@media(max-width:650px){.notifications-page{padding:14px}.metrics{gap:9px}.metrics>div,.metrics>button,.panel{padding:15px}.metrics b{font-size:27px}.notification{padding:15px}.page-heading{align-items:flex-start}.item-heading{align-items:flex-start}h1{font-size:25px}}
</style>
