<template>
  <div class="returns">
    <div v-if="loading" role="status">正在核对收盘数据…</div>
    <p v-if="error" role="alert" class="warn">{{ error }} <button @click="load">刷新</button></p>
    <template v-if="data">
      <p v-if="data.missing_years.length" class="warn">{{ data.missing_years.join('、') }} 年交易日历缺失，相关日期暂停计算。<RouterLink to="/system?tab=data">查看数据任务</RouterLink></p>
      <p v-if="data.unverified_dates.length" class="warn">{{ data.unverified_dates.length }} 个快照或记录日期无法匹配交易日，未计入收益。</p>
      <section>
        <header class="returns-head">
          <h2>账户收益</h2>
          <select v-if="periods.length" v-model="start" aria-label="连续收益区间">
            <option v-for="p in periods" :key="p.start" :value="p.start">{{ p.start }} 至 {{ p.end }}</option>
          </select>
          <button class="primary" :disabled="saving" @click="showEditor">补录收盘</button>
        </header>
        <template v-if="period">
          <div class="metrics">
            <div>区间盈亏 · 元<b :class="tone(period.pnl)">{{ signed(period.pnl) }}</b></div>
            <div>累计收益率<b :class="tone(period.change)">{{ pct(period.change) }}</b></div>
            <div>最大回撤<b>{{ period.drawdown.toFixed(2) }}%</b></div>
            <div>谷底至回本<b>{{ !period.drawdown ? '无回撤' : period.recovered ? period.recovery_days+' 个交易日' : '区间内未恢复' }}</b></div>
          </div>
          <p v-if="period.drawdown">净值高点 {{ period.peak }} · 低点 {{ period.trough }} {{ period.recovered ? ' · 恢复 '+period.recovered : '' }}</p>
          <div ref="chartElement" class="chart" aria-label="账户和指数的累计收益率曲线"></div>
          <div class="compare">
            <span>期末净值 {{ tail?.nav?.toFixed(4) }}</span>
            <span>上证指数 {{ pct(tail?.sh) }}</span>
            <span>沪深 300 {{ pct(tail?.csi) }}</span>
          </div>
          <p v-if="period.end!==data.mark_day" class="warn">此区间止于 {{ period.end }}。其他日期的记录见下方日历。</p>
        </template>
        <div v-else class="guide">
          <strong>{{ baseline ? baseline.day+' 已有收盘基准' : '还需要一个收盘基准' }}</strong>
          <p>连续两个交易日都有收盘总资产，且后一天的净转入已确认，就能计算第一天收益。只有日期或盘中时间的截图需另行确认收盘数。</p>
        </div>
        <p v-if="pendingClose" class="warn">{{ pendingClose.day }} 的完整截图{{!pendingClose.clock?'缺少截图时间':pendingClose.clock<'15:00'?'来自收盘前':'缺少总资产'}}，未用作收盘记录。
          <button type="button" @click="edit(pendingClose.day)">核对这一天</button>
        </p>
        <details class="method">
          <summary>收益怎么算？</summary>
          <p>当日盈亏 = 收盘总资产 − 上一交易日收盘总资产 − 当日净转入。按资金在日末进出计算收益率，盘中大额转账会影响精度。</p>
          <p>每段从净值 1 开始，按日复合。仅连接连续可核对的交易日，指数缺少同日起点或收盘价时留空。</p>
        </details>
      </section>
      <section class="calendar">
        <header>
          <h2>盈亏日历</h2>
          <div class="months">
            <button aria-label="上个月" @click="shift(-1)" :disabled="!data.days.length || month<=data.days[0].day.slice(0,7)">‹</button>
            <b>{{ month }}</b>
            <button aria-label="下个月" @click="shift(1)" :disabled="month>=data.through.slice(0,7)">›</button>
          </div>
          <span>{{ subtotal(monthRows,'月内') }}</span>
        </header>
        <p>点选交易日核对或补录。周小计只含当月交易日，缺少收益的日期不计入小计。</p>
        <div class="week headings"><span v-for="w in ['一','二','三','四','五','周小计']" :key="w">{{w}}</span></div>
        <div v-for="week in weeks" :key="week[0]" class="week">
          <template v-for="day in week" :key="day">
            <button v-if="day.startsWith(month) && dates.has(day)" :class="[tone(dates.get(day)?.pnl),{chosen:selectedDay===day}]"
              :aria-label="day+' '+cell(day)" :disabled="saving" @click="edit(day)">
              <small>{{ Number(day.slice(-2)) }}</small>
              <b :class="{long:cell(day).length>7}">{{ cell(day) }}</b>
            </button>
            <span v-else class="blank">{{ day.startsWith(month) ? Number(day.slice(-2)) : '' }}</span>
          </template>
          <span class="subtotal">{{ subtotal(monthRows.filter(r=>week.includes(r.day)),'周内') }}</span>
        </div>
        <form ref="editor" @submit.prevent="save(false)">
          <header>
            <h3>核对收盘</h3>
            <span>{{ sourceLabel }} {{ chosen?.clock || '' }}</span>
            <span v-if="chosen?.pnl!=null" :class="tone(chosen.pnl)">{{ signed(chosen.pnl) }} 元 · {{ pct(chosen.change) }}</span>
          </header>
          <div class="inputs">
            <label>交易日<input type="date" required min="1990-01-01" :max="data.through" :value="selectedDay" :disabled="saving" @change="edit(($event.target as HTMLInputElement).value,false)" /></label>
            <label>收盘总资产（元）<input v-model="assets" required type="number" inputmode="decimal" min="0.01" step="0.01" placeholder="按券商收盘记录填写" :disabled="saving" /></label>
            <label>当日净转入（元）<input v-model="flow" type="number" required step="0.01" placeholder="无转账填 0，转出填负数" :disabled="saving" /></label>
            <button type="submit" class="primary" :disabled="saving">{{ saving?'保存中…':'确认收盘' }}</button>
            <button v-if="chosen?.revision" type="button" @click="save(true)" :disabled="saving">撤销补录</button>
          </div>
          <p v-if="chosen?.break_reason==='unusable'" class="warn">扣除净转入后资产非正，无法按日末转账计算收益，请核对。</p>
          <p>只填外部转入减转出，买卖成交和分红不填入。可直接选更早日期补录。手工确认优先于快照，仅用于账户收益，撤销后恢复快照口径。</p>
          <p v-if="message" role="status" :class="{warn:failed}">{{ message }}</p>
        </form>
      </section>
      <section>
        <header><h2>个股盈亏贡献</h2><span>全部台账 · 持仓按 {{ data.mark_day || '待核对' }} 收盘价估算</span></header>
        <p>累计卖出净盈亏加剩余持仓浮盈亏，按先进先出分摊费用。未计分红和股本变动，统计周期独立于上方净值区间。</p>
        <div v-if="data.contributions.length" class="groups">
          <div v-for="g in groups" :key="g.label">
            <h3>{{g.label}} · {{g.rows.length}}</h3>
            <RouterLink v-for="r in g.rows" :key="r.code" :to="'/stock/'+r.code" class="contribution">
              <span>{{r.name || r.code}} <small>{{r.quantity ? r.quantity+' 股' : '已清仓'}} {{ r.estimated?'含估费':r.legacy?'原费用':'' }}</small></span>
              <b :class="tone(r.pnl)">{{ r.reason || signed(r.pnl) }}</b>
            </RouterLink>
          </div>
        </div>
        <p v-else>录入成交后可逐股查看盈亏。</p>
      </section>
    </template>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onUnmounted, ref, watch } from 'vue'
import { fetchAccountPerformance, revertAccountClose, saveAccountClose, type AccountDay, type AccountPerformance } from '../api/client'
import { createLatestLoader } from '../utils/latestLoader'
import * as echarts from '../utils/charts'

const data=ref<AccountPerformance>(), loading=ref(false), saving=ref(false)
const month=ref(''), selectedDay=ref(''), start=ref(''), assets=ref<number|string>(''), flow=ref<number|string>('')
const message=ref(''), failed=ref(false), error=ref('')
const dates=computed(()=>new Map(data.value?.days.map(r=>[r.day,r])))
const chosen=computed(()=>dates.value.get(selectedDay.value))
const sourceLabel=computed(()=>({missing:'待补收盘',unverified:'快照未确认收盘',manual:'手工确认',snapshot:'收盘快照'}[chosen.value?.source || 'missing']))
const periods=computed(()=>(data.value?.segments || []).filter(p=>p.count).reverse())
const period=computed(()=>periods.value.find(p=>p.start===start.value))
const baseline=computed(()=>data.value?.days.filter(d=>d.assets!=null).pop())
const pendingClose=computed(()=>data.value?.days.filter(d=>d.source==='unverified').pop())
const tail=computed(()=>dates.value.get(period.value?.end || ''))
const monthRows=computed(()=>data.value?.days.filter(r=>r.day.startsWith(month.value)) || [])
const editor=ref<HTMLElement>()
const chartElement=ref<HTMLDivElement>()
const groups=computed(()=>{
  const all=data.value?.contributions || []
  return [{label:'盈利',rows:all.filter(r=>Number(r.pnl)>0)},{label:'亏损',rows:all.filter(r=>Number(r.pnl)<0).reverse()},
    {label:'持平或待核对',rows:all.filter(r=>!r.pnl)}].filter(g=>g.rows.length)
})
function tone(n?:number|null){return !n?'':n>0?'gain':'loss'}
function signed(n?:number|null){return n==null?'—':(n>0?'+':'')+n.toFixed(2)}
function pct(n?:number|null){return n==null?'—':signed(n)+'%'}
function cell(day:string){
  const r=dates.value.get(day)!
  if(r.pnl!=null)return signed(r.pnl)
  if(r.source==='unverified')return '待确认'
  if(r.break_reason==='flow')return '缺流水'
  if(r.break_reason==='unusable')return '待核对'
  return r.assets==null?'待补':'基准'
}
function subtotal(rows:AccountDay[],label:string){
  const known=rows.filter(r=>r.pnl!=null)
  if(!rows.length)return '—'
  const sum=known.reduce((s,r)=>s+Math.round(r.pnl!*100),0)/100
  return label+(known.length===rows.length?'合计':'已知')+' '+(known.length?signed(sum):'—')+' · '+known.length+'/'+rows.length+' 日'
}
function shift(diff:number){
  const d=new Date(month.value+'-01T00:00:00Z')
  d.setUTCMonth(d.getUTCMonth()+diff)
  month.value=d.toISOString().slice(0,7)
}
const weeks=computed(()=>{
  if(!month.value)return []
  const d=new Date(month.value+'-01T00:00:00Z')
  d.setUTCDate(1-(d.getUTCDay()+6)%7)
  const out:string[][]=[]
  while(d.toISOString().slice(0,7)<=month.value){
    const week=Array.from({length:5},(_,i)=>new Date(+d+i*86400000).toISOString().slice(0,10))
    if(week.some(day=>day.startsWith(month.value)))out.push(week)
    d.setUTCDate(d.getUTCDate()+7)
  }
  return out
})
function showEditor(){
  nextTick(()=>editor.value?.scrollIntoView({block:'center',behavior:window.matchMedia('(prefers-reduced-motion: reduce)').matches?'auto':'smooth'}))
}
function edit(day:string,scroll=true,refresh=false){
  if(saving.value && !refresh)return
  selectedDay.value=day
  if(day)month.value=day.slice(0,7)
  assets.value=chosen.value?.assets??''
  flow.value=chosen.value?.flow??''
  message.value=''
  if(scroll)showEditor()
}
const loader=createLatestLoader<AccountPerformance>({
  pending:v=>loading.value=v,
  resolve:result=>{
    data.value=result
    start.value=periods.value[0]?.start || ''
    edit(selectedDay.value || result.mark_day || result.through,false,true)
  },
  reject:()=>{error.value='账户收益读取失败，请刷新重试。'}
})
function load(){error.value='';return loader.load(fetchAccountPerformance)}
async function save(remove:boolean){
  if(saving.value || !selectedDay.value)return
  const day=selectedDay.value, revision=chosen.value?.revision
  if((remove || chosen.value?.assets!=null) && !confirm(day+(remove?' 撤销手工收盘记录？':' 使用本次输入覆盖原收益计算依据？')))return
  message.value=''
  saving.value=true
  try{
    if(remove && revision)await revertAccountClose(day,revision)
    else await saveAccountClose(day,Number(assets.value),Number(flow.value),revision)
    await load()
    failed.value=false
    message.value=day+(remove?' 已撤销补录':' 收盘已确认')
  }catch(e:any){
    failed.value=true
    const detail=e.response?.data?.detail
    message.value=typeof detail==='string'?detail:'操作未确认，请刷新后核对记录。'
  }finally{saving.value=false}
}
watch([chartElement,period], ([el,p],_,onCleanup)=>{
  if(!el || !p || !data.value)return
  const rows=data.value.days.filter(r=>r.day>=p.start && r.day<=p.end)
  const chart=echarts.init(el)
  const observer=new ResizeObserver(()=>chart.resize())
  onCleanup(()=>{observer.disconnect();chart.dispose()})
  observer.observe(el)
  chart.setOption({
    color:['#55d7d0','#93a7c7','#f7bc68'],tooltip:{trigger:'axis',confine:true,valueFormatter:(n:number|null)=>pct(n)},
    grid:{left:12,right:26,top:46,bottom:12,containLabel:true},legend:{textStyle:{color:'#cbd5e1'}},
    xAxis:{type:'category',boundaryGap:false,data:rows.map(r=>r.day),axisLabel:{color:'#9bafc7',hideOverlap:true,
      formatter:(day:string)=>day.slice(5)}},
    yAxis:{type:'value',axisLabel:{color:'#9bafc7',formatter:'{value}%'},splitLine:{lineStyle:{color:'#2a3b50'}}},
    series:(['cumulative','sh','csi'] as const).map((key,i)=>({name:['账户','上证指数','沪深300'][i],type:'line',
      data:rows.map(r=>r[key]??null),showSymbol:rows.length<12,connectNulls:false,lineStyle:{width:i?1.5:3}}))
  })
},{flush:'post'})
load()
onUnmounted(()=>loader.dispose())
</script>

<style scoped>
.returns{display:grid;gap:14px;color:#dce7f5;line-height:1.6;font-size:14px;font-variant-numeric:tabular-nums;grid-template-columns:minmax(0,1fr)}
section{padding:18px;background:#121e30;border:1px solid #2a3c54;border-radius:12px;min-width:0}
header,.months,.compare,.inputs,.contribution{display:flex;align-items:center;gap:12px;flex-wrap:wrap}
header{margin-bottom:10px;color:#adc1d9}
h2,h3{margin:0 auto 0 0;color:#e5edf8;font-size:17px}h3{font-size:14px}
p,small{color:#a2b6d0;font-size:13px}p{margin:8px 0 0}
button,input,select{border:1px solid #39506b;border-radius:7px;padding:8px 12px;color:#dce7f5;background:#1c2c42;max-width:100%;min-width:0;box-sizing:border-box;min-height:40px}
button,select{cursor:pointer}select{appearance:none;color-scheme:dark;background:#1c2c42 url("data:image/svg+xml,%3Csvg width='12' height='7' xmlns='http://www.w3.org/2000/svg'%3E%3Cpath d='M1 1l5 5 5-5' fill='none' stroke='%239fb6d1'/%3E%3C/svg%3E") no-repeat right 10px center;padding-right:30px}
button:disabled{opacity:.5}button:hover,.week .chosen{border-color:#60c9ee;background:#223c53}
.primary{color:#091c29;background:#72d6df;font-weight:600}.primary:hover{background:#a0e8ea}
.metrics,.groups{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:12px;margin-top:14px}
.metrics div,.guide{padding:12px;border-radius:8px;background:#192a40;color:#a6bdd6;font-size:13px}
.metrics b,.guide strong{display:block;font-size:20px;color:#eef6ff;overflow-wrap:anywhere}
.guide strong{font-size:16px}
.chart{height:245px;margin-top:12px}.compare{justify-content:center;font-size:13px}
.method{color:#9ccfff;font-size:13px;margin-top:8px}
.method summary{cursor:pointer}
.week{display:grid;grid-template-columns:repeat(5,minmax(0,1fr)) minmax(120px,1.4fr);gap:6px;margin-top:6px}
.week>*{text-align:center;align-self:stretch;min-width:0;padding:6px 2px;overflow-wrap:anywhere}
.headings,.blank,.subtotal{font-size:12px;color:#9bb1cd}.blank{opacity:.6}.subtotal{align-self:center}
.week button{display:grid;background:#192a3e;font-size:13px;border-color:#283c54}
form{border-top:1px solid #30465e;margin-top:16px;padding-top:14px}
.inputs{align-items:end}.inputs label{display:grid;gap:6px;flex:1 1 160px;font-size:13px;color:#a6bdd6;min-width:0}
input{width:100%;color-scheme:dark}
a{color:#88ceff;text-decoration:none}.contribution{justify-content:space-between;padding:9px 0;border-bottom:1px solid #293b52}
.returns .gain{color:#ff9195}.returns .loss{color:#51dfab}.returns .warn{color:#ffce87}
@media(max-width:700px){
  .returns-head { display:grid; grid-template-columns:1fr auto; }
  .returns-head select { grid-column:1/-1; grid-row:2; width:100%; }
  .method { margin-top:2px; }
  .method summary { padding:12px 0; min-height:44px; }
  form { scroll-margin-top:58px; }
  .week button b.long { font-size:10px; letter-spacing:-.3px; }
  section{padding:12px}header{gap:8px}.months{gap:6px}.months button{font-size:20px;padding:3px 14px}
  .metrics{grid-template-columns:repeat(2,minmax(0,1fr));gap:6px}.metrics div{padding:9px}.metrics b{font-size:16px}
  .week{grid-template-columns:repeat(5,minmax(0,1fr));gap:3px}.subtotal{grid-column:1/-1;text-align:right;padding:2px}
  .headings span:last-child{display:none}.week button{font-size:11px;min-height:50px}.chart{height:210px}
  input,select{font-size:16px}.inputs label{flex-basis:100%}.inputs button{flex:1}
  .compare{justify-content:flex-start;gap:6px 12px}.groups{grid-template-columns:1fr}
}
</style>
