<template>
  <div class="stock-detail" :class="{expanded}">
    <dialog ref="dialog" aria-label="放大查看日 K 线" @close="expanded=false"></dialog>
    <Teleport v-if="dialog" :to="dialog" :disabled="!expanded">
      <section ref="chart" class="chart-frame" aria-label="个股日线">
        <header class="detail-header">
          <div class="identity">
            <h1>{{ stock.name || code }}</h1>
            <div class="metadata">
              <span v-if="stock.name" class="code">{{ code }}</span>
              <span v-if="stock.exchange">{{ exchange }}</span>
              <span v-if="stock.industry" class="industry">{{ stock.industry }}</span>
            </div>
          </div>
          <div class="quote" v-if="currentBar" :class="{rise:change!=null && change>0,fall:change!=null && change<0}">
            <strong>{{ priceText(currentBar.close) }}</strong>
            <div class="quote-day">
              <b v-if="change!=null" :title="officialChange==null?'相对前一根日线收盘价，未复权':'当日涨跌幅'">{{ changeText(change) }}</b>
              <span>{{ historical?'回放':'收盘' }} {{ currentDay }}</span>
            </div>
          </div>
          <button v-if="journal && !auth.isGuest && !expanded" type="button" class="jump" @click="jumpToJournal">
            <svg viewBox="0 0 24 24"><path d="M6 4h12v16H6zM3 8h5M3 12h5M3 16h5M11 9h4M11 13h4"/></svg>
            <span>交易档案</span><span>档案</span>
          </button>
        </header>

        <div class="toolbar">
          <div class="period">
            <svg viewBox="0 0 24 24"><path d="M6 8V3m0 14v4m6-16V2m0 11v6m6-9V6m0 12v4M4 8h4v9H4zm6-3h4v8h-4zm6 5h4v8h-4z"/></svg>
            日 K <span>未复权</span>
          </div>
          <nav class="mobile-tools" aria-label="K 线显示范围">
            <button v-for="n in [30,60,120,0]" :key="n" type="button" :aria-pressed="windowSize===n"
              @click="setRange(n)">{{ n?n+'日':'全部' }}</button>
          </nav>
          <div class="utilities">
            <button type="button" aria-label="日期" :aria-expanded="custom" @click="custom=!custom">
              <svg viewBox="0 0 24 24"><rect x="3" y="5" width="18" height="16" rx="3"/><path d="M3 10h18M8 3v5M16 3v5M8 15h2M14 15h2"/></svg>
              <span>日期</span>
            </button>
            <button v-if="markers.length" type="button" aria-label="交易与风险标记" :aria-pressed="showMarkers"
              @click="showMarkers=!showMarkers" title="显示或隐藏交易与风险标记">
              <svg viewBox="0 0 24 24"><path d="M5 21V4m0 1c5-5 9 5 15 0v10c-6 5-10-5-15 0"/></svg>
              <span>标记</span>
            </button>
            <button type="button" :aria-label="expanded?'退出放大':'放大图表'" :title="expanded?'退出放大':'放大图表'" @click="toggleExpand">
              <svg viewBox="0 0 24 24"><path :d="expanded?'M9 3v6H3M15 3v6h6M9 21v-6H3M15 21v-6h6':'M3 9V3h6M15 3h6v6M3 15v6h6M15 21h6v-6'"/></svg>
            </button>
          </div>
        </div>

        <form v-if="custom" class="controls" @submit.prevent="loadBars()">
          <label>开始日期<input aria-label="K 线开始日期" type="date" :disabled="loading" v-model="startDate" required :max="endDate || today" /></label>
          <label>结束日期<input aria-label="K 线结束日期" type="date" :disabled="loading" v-model="endDate" required :min="startDate" :max="today" /></label>
          <button class="action" :disabled="loading || !validDates">加载</button>
          <button v-if="!auth.isGuest" type="button" :disabled="loading || !validDates" @click="loadBars(true)">同步</button>
          <span v-if="!validDates" class="bad-date">请检查日期范围，结束日期不能晚于今天。</span>
        </form>
        <div v-if="error" class="error" role="alert">{{ error }} <button v-if="!custom" @click="custom=true">调整日期</button></div>

        <div class="chart-wrapper" :aria-busy="loading">
          <ChartPanel v-if="currentBar" ref="plot" :bars="bars" :current-index="currentIndex" :extra-data="extras"
            :markers="showMarkers?markers:noMarkers" :display-start-index="displayStart" detailed />
          <div v-if="loading || !currentBar" class="placeholder" role="status">
            <svg viewBox="0 0 44 32"><path d="M6 30V19m0-9V6m11 20v-6m0-8V3m11 20v-6m0-8V5m10 14v-5m0-7V1M3 10h6v9H3zm11 2h6v8h-6zm11-3h6v8h-6zm10-2h6v7h-6z"/></svg>
            <strong>{{loading?'正在加载日线…':error?'日线加载失败':'所选日期暂无日线'}}</strong>
            <button v-if="!loading" type="button" @click="custom=true">选择其他日期</button>
          </div>
        </div>

        <div v-if="currentBar" class="replay-panel" aria-label="日线回放">
          <div class="replay-buttons">
            <button type="button" aria-label="上一根 K 线" title="上一根 K 线" @click="seek(currentIndex-1)" :disabled="currentIndex<=0||loading">
              <svg viewBox="0 0 24 24"><path d="M6 5v14m12-13-9 6 9 6z"/></svg>
            </button>
            <button type="button" class="play" :aria-label="isPlaying?'暂停':'播放'" @click="togglePlay" :disabled="bars.length<2||loading">
              <svg viewBox="0 0 24 24"><path :d="isPlaying?'M6 5h4v14H6zm8 0h4v14h-4z':'M7 4v16l13-8z'"/></svg>
              {{ isPlaying?'暂停':'回放' }}
            </button>
            <button type="button" aria-label="下一根 K 线" title="下一根 K 线" @click="seek(currentIndex+1)" :disabled="!historical||loading">
              <svg viewBox="0 0 24 24"><path d="M18 5v14M6 6l9 6-9 6z"/></svg>
            </button>
          </div>
          <div class="timeline">
            <span class="start-day">{{ bars[0].timestamp.slice(0,10) }}</span>
            <input type="range" aria-label="回放进度" :aria-valuetext="currentDay" min="0" :max="bars.length-1"
              :value="currentIndex" :disabled="loading || bars.length<2" :style="{'--progress':progress}"
              @input="seek(Number(($event.target as HTMLInputElement).value))" />
            <span class="current-bar">{{currentDay}}</span>
          </div>
          <div class="speed-control">
            <select v-model.number="speed" aria-label="回放倍速">
              <option v-for="n in 16" :key="n" :value="n">{{n}}×</option>
            </select>
            <button type="button" :disabled="!historical||loading" @click="seek(bars.length-1)">
              <svg viewBox="0 0 24 24"><path d="M5 12h14m-6-6 6 6-6 6M21 5v14"/></svg>末尾
            </button>
          </div>
        </div>
        <div v-if="currentBar" class="chart-caption">
          <span>{{bars[displayStart].timestamp.slice(0,10)}} 至 {{currentDay}} · {{currentIndex-displayStart+1}} 根日线</span>
          <span>未复权 · {{compact?'长按':'移动光标'}}查看单日数据</span>
          <button type="button" @click="plot?.resetView()">还原缩放</button>
        </div>
      </section>
    </Teleport>
    <section class="info-panel" v-if="stock.code" aria-label="最新行情资料">
      <div class="info-title">
        最新资料<small>{{stock.quote_date || '日期待核对'}}</small>
        <small v-if="compact && stock.industry" class="sector">{{stock.industry}}</small>
      </div>
      <div v-for="item in facts" :key="item.label" class="info-item">
        <span>{{item.label}}</span><strong>{{item.text}}</strong>
      </div>
    </section>
    <template v-if="!auth.isGuest">
      <StockResearch :key="code" :code="code" />
      <p v-if="journalError" class="error">交易档案加载失败 <button @click="loadJournal">重试</button></p>
      <div v-if="journal" ref="journalSection" class="journal-section">
        <StockJournal :key="code" :data="journal" :bars="bars" @locate="locate" @chart="jumpToChart" />
      </div>
    </template>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, watch, onMounted, onUnmounted, nextTick } from 'vue'
import { useRoute } from 'vue-router'
import type { SeriesMarker } from 'lightweight-charts'
import ChartPanel, {type ChartTooltipExtra} from '../components/ChartPanel.vue'
import StockJournal from '../components/StockJournal.vue'
import StockResearch from '../components/StockResearch.vue'
import { createLatestLoader } from '../utils/latestLoader'
import { changeText, closeChange, compactNumber, priceText } from '../utils/candleSeries'
import { fetchStockDossier, fetchBars, syncBars, fetchStock, recordRecentView } from '../api/client'
import type { Bar, StockListItem, StockDossier } from '../api/client'
import { useReplayStore } from '../stores/replay'
import { useAuthStore } from '../stores/auth'

const route=useRoute()
const auth=useAuthStore()
const store=useReplayStore()
const code=computed(()=>route.params.code as string)
const stock=ref<StockListItem>({} as StockListItem)
const exchange=computed(()=>({SH:'沪市',SZ:'深市',BJ:'北交所'} as Record<string,string>)[stock.value.exchange] || stock.value.exchange)
const facts=computed(()=>{
  const s=stock.value
  return [
    {label:'成交额',text:compactNumber(s.amount)},
    {label:'换手率',text:s.turnover_rate==null?'—':priceText(s.turnover_rate)+'%'},
    {label:'总市值',text:compactNumber(s.total_mv)},
    {label:'市盈率',text:priceText(s.pe)},
    {label:'市净率',text:priceText(s.pb)},
    {label:'上市日期',text:s.list_date || '—'}
  ]
})

const today=new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Shanghai'}).format(new Date())
const yearAgo=new Date(today+'T00:00:00Z')
yearAgo.setUTCFullYear(yearAgo.getUTCFullYear()-1)
const endDate=ref(today),startDate=ref(yearAgo.toISOString().slice(0,10))
const validDates=computed(()=>!!startDate.value && !!endDate.value && startDate.value<=endDate.value && endDate.value<=today)
const bars=ref<Bar[]>([])
const currentIndex=ref(0),isPlaying=ref(false),speed=ref(4)
const loading=ref(false),error=ref('')
let timer:ReturnType<typeof setInterval>|undefined
const chart=ref<HTMLElement>(),journalSection=ref<HTMLElement>()
const plot=ref<InstanceType<typeof ChartPanel>>()
const phone=window.matchMedia('(max-width:820px), (max-width:960px) and (max-height:500px)')
const compact=ref(phone.matches)
const chosenWindow=ref<number>()
const windowSize=computed(()=>chosenWindow.value ?? (compact.value?60:120))
const custom=ref(false),showMarkers=ref(true)
const noMarkers:SeriesMarker<string>[]=[]
const displayStart=computed(()=>windowSize.value ? Math.max(0,currentIndex.value-windowSize.value+1) : 0)
const currentBar=computed(()=>bars.value[currentIndex.value])
const currentDay=computed(()=>currentBar.value?.timestamp.slice(0,10) || '')
const historical=computed(()=>currentIndex.value<bars.value.length-1)
const progress=computed(()=>bars.value.length<=1?'100%':(100*currentIndex.value/(bars.value.length-1))+'%')
const extras=computed<Record<string,ChartTooltipExtra>>(()=>{
  const s=stock.value
  if(!s.quote_date || s.change_pct==null)return {}
  return {[s.quote_date]:{change_pct:s.change_pct}}
})
const officialChange=computed(()=>extras.value[currentDay.value]?.change_pct)
const change=computed(()=>currentBar.value ? closeChange(currentBar.value,bars.value[currentIndex.value-1],officialChange.value):null)
function updateLayout(){compact.value=phone.matches}
phone.addEventListener('change',updateLayout)
const dialog=ref<HTMLDialogElement>()
const expanded=ref(false)
function toggleExpand(){
  if(expanded.value){
    if(dialog.value?.open && dialog.value.close)dialog.value.close()
    else dialog.value?.removeAttribute('open')
    expanded.value=false
  }else{
    custom.value=false
    if(dialog.value?.showModal)dialog.value.showModal()
    else dialog.value?.setAttribute('open','')
    expanded.value=true
  }
  nextTick(()=>plot.value?.resetView())
}
function exitOnEscape(event:KeyboardEvent){
  if(event.key!=='Escape')return
  if(expanded.value)toggleExpand()
  else custom.value=false
}
function setRange(count:number){
  custom.value=false
  chosenWindow.value=count
  nextTick(()=>plot.value?.resetView())
}
function jumpToJournal(){
  pause()
  journalSection.value?.scrollIntoView({block:'start'})
}
function jumpToChart(){ chart.value?.scrollIntoView({block:'start'}) }

const journal=ref<StockDossier>(), journalError=ref(false)
const journalLoader=createLatestLoader<StockDossier>({
  resolve:result=>{journal.value=result},
  reject:()=>{journalError.value=true}
})
function loadJournal(){
  journalLoader.cancel()
  journal.value=undefined
  journalError.value=false
  if(auth.isAuthenticated && !auth.isGuest && /^\d{6}$/.test(code.value))
    journalLoader.load(signal=>fetchStockDossier(code.value,signal))
}
watch([code,()=>auth.token],loadJournal,{immediate:true})
const markers=computed<SeriesMarker<string>[]>(()=>{
  const data=journal.value
  if(!data || data.code!==code.value || auth.isGuest)return []
  const counts=new Map<string,number>()
  function add(day:string,key:string){counts.set(day+key,(counts.get(day+key)||0)+1)}
  data.trades.forEach(t=>add(t.day,t.direction==='buy'?'买':'卖'))
  data.risks.filter(r=>r.active && r.action!=='降级').forEach(r=>add(r.day,'险'))
  return [...counts].sort(([a],[b])=>a.localeCompare(b)).map(([id,count])=>{
    const label=id.slice(10)
    return {time:id.slice(0,10),text:label+(count>1?'×'+count:''),
      color:label==='险'?'#f7bf65':label==='买'?'#ff858c':'#4bdbb2',
      position:label==='买'?'belowBar':'aboveBar',shape:label==='险'?'circle':label==='买'?'arrowUp':'arrowDown'}
  })
})
function locate(day:string){
  const index=bars.value.findIndex(b=>b.timestamp.slice(0,10)===day)
  if(index<0)return
  seek(index)
  jumpToChart()
}

let request=0
async function loadStockInfo() {
  const symbol=code.value
  try {
    const data=await fetchStock(symbol)
    if(code.value===symbol)stock.value=data
  } catch {
    if(code.value===symbol)stock.value={code:symbol,name:''} as StockListItem
  }
}
async function loadBars(sync=false){
  if(!validDates.value || (sync && auth.isGuest))return
  const id=++request
  pause()
  loading.value=true
  error.value=''
  const start=startDate.value,end=endDate.value,symbol=code.value
  try {
    if(sync)await syncBars(symbol,'1d',start,end)
    if(id!==request)return
    const data=await fetchBars(symbol,'1d',start,end)
    if(id!==request)return
    bars.value=data
    if(data.length)custom.value=false
    store.setBars(data)
    currentIndex.value=Math.max(0,data.length-1)
  } catch (err:any) {
    if(id===request){
      const detail=err?.response?.data?.detail
      error.value=(typeof detail==='string'?detail:'日线加载失败，请重试')+(bars.value.length?' · 保留上次图表':'')
    }
  } finally {
    if(id===request)loading.value=false
  }
}
function togglePlay(){
  if(isPlaying.value)return pause()
  if(bars.value.length<2 || loading.value)return
  if(!historical.value)currentIndex.value=0
  isPlaying.value=true
  runTimer()
}
function runTimer(){
  clearInterval(timer)
  timer=setInterval(()=>{
    if(historical.value)currentIndex.value++
    if(!historical.value)pause()
  },1000/speed.value)
}
function pause(){
  clearInterval(timer)
  timer=undefined
  isPlaying.value=false
}
function seek(index:number){
  pause()
  currentIndex.value=Math.max(0,Math.min(index,bars.value.length-1))
}
watch(speed,()=>{if(isPlaying.value)runTimer()})
watch(code,()=>{
  if(expanded.value)toggleExpand()
  pause()
  bars.value=[]
  stock.value={} as StockListItem
  currentIndex.value=0
  if(!validDates.value){
    startDate.value=yearAgo.toISOString().slice(0,10)
    endDate.value=today
  }
  loadStockInfo()
  loadBars()
  if(!auth.isGuest)recordRecentView(code.value).catch(()=>{})
},{immediate:true})
onMounted(()=>window.addEventListener('keydown',exitOnEscape))
onUnmounted(()=>{
  pause()
  request++
  journalLoader.dispose()
  phone.removeEventListener('change',updateLayout)
  window.removeEventListener('keydown',exitOnEscape)
})
</script>

<style scoped>
.stock-detail {
  --accent:#62d9c9;
  --muted:#91a6c0;
  --border:#24354b;
  --paper:#0e1828;
  --tint:#18283d;
  color:#e5effc;
  width:100%; max-width:1800px; min-width:0; margin:auto;
  padding:22px 26px 38px;
  font-size:14px; line-height:1.4; font-variant-numeric:tabular-nums;
}
.chart-frame { background:var(--paper); border:1px solid var(--border); border-radius:16px; overflow:hidden; }
.detail-header,.identity,.metadata,.quote,.toolbar,.utilities,.period,.mobile-tools,.controls,
.replay-buttons,.timeline,.speed-control,.chart-caption,.replay-panel { display:flex; align-items:center; }
.detail-header { padding:20px 22px; gap:26px; border-bottom:1px solid var(--border); }
.identity { gap:12px; flex-wrap:wrap; }
h1 { font-size:25px; letter-spacing:.4px; color:#f4f8ff; font-weight:650; line-height:1.3; }
.metadata { flex-wrap:wrap; gap:7px; color:var(--muted); font-size:12px; }
.code { letter-spacing:.5px; font-size:14px; }
.industry { border-radius:5px; background:var(--tint); padding:3px 7px; color:#a7bfdc; }
.quote { gap:10px; padding-left:24px; border-left:1px solid #32455d; white-space:nowrap; }
.quote>strong { font-size:32px; letter-spacing:-.8px; line-height:1.15; font-weight:650; }
.rise {color:#ff7783}
.fall {color:#43d5a9}
.quote-day { display:grid; justify-items:start; gap:2px; }
.quote-day b { font-size:14px; font-weight:600; }
.quote-day span { font-size:11px; color:var(--muted); }
button,select,input { border:1px solid transparent; border-radius:8px; font:inherit; color:#aec1d8; background:transparent; }
button { display:inline-flex; align-items:center; justify-content:center; gap:6px; padding:7px 10px; min-height:34px; white-space:nowrap; }
button:hover:not(:disabled) { color:#ecf7ff; background:#243a51; }
button:disabled { opacity:.4; }
button:focus-visible,input:focus-visible,select:focus-visible { outline:2px solid #68b8ef; outline-offset:1px; }
svg { width:17px; height:17px; stroke:currentColor; stroke-width:1.65; stroke-linecap:round; stroke-linejoin:round; fill:none; flex:none; }
.jump { margin-left:auto; color:#84dacc; background:#123032; border:1px solid #215052; font-size:13px; }
.jump span:last-child { display:none; }
.toolbar { gap:16px; padding:9px 16px; border-bottom:1px solid #1e2d42; background:#111d2f; }
.period { gap:7px; color:#dee9fa; font-size:14px; font-weight:600; white-space:nowrap; }
.period svg { color:var(--accent); }
.period span { font-size:11px; font-weight:400; color:var(--muted); }
.mobile-tools { gap:3px; padding-left:16px; border-left:1px solid #314155; }
.mobile-tools button { min-width:60px; font-size:13px; padding:5px 12px; font-weight:550; }
.mobile-tools button[aria-pressed=true] { background:#193b40; color:#7ce5d9; }
.utilities { margin-left:auto; gap:4px; }
.utilities button { padding:6px 9px; font-size:13px; }
.utilities button[aria-pressed=true],.utilities button[aria-expanded=true] { color:var(--accent); }
.utilities button:last-child { border:1px solid #2e425b; }
.controls { flex-wrap:wrap; justify-content:flex-end; gap:10px; padding:12px 18px; background:#111d2f; border-bottom:1px solid var(--border); }
.controls label { display:flex; align-items:center; gap:6px; font-size:12px; color:var(--muted); }
.controls input,.controls button,.speed-control select { background:#17273a; border-color:#30435b; color:#dbeafa; color-scheme:dark; }
.controls input { font-size:14px; min-height:36px; }
.controls .action,.play { color:#09252b; background:var(--accent); border-color:transparent; font-weight:650; }
.controls .action:hover:not(:disabled),.play:hover:not(:disabled) { background:#89ebdf; color:#0c2830; }
.error,.bad-date { color:#ff9c9e; font-size:13px; padding:10px 16px; }
.chart-wrapper { display:flex; position:relative; height:clamp(425px,61vh,830px); padding:0 6px 4px; }
.placeholder { position:absolute; inset:0; background:rgba(14,24,40,.93); display:flex; flex-direction:column; align-items:center; justify-content:center; gap:12px; z-index:3; color:var(--muted); }
.placeholder svg { height:32px; width:44px; color:#60819c; }
.placeholder button { color:var(--accent); border-color:#2b555f; }
.replay-panel { gap:22px; border-top:1px solid var(--border); padding:12px 18px; background:#111d2f; }
.replay-buttons,.speed-control { gap:5px; flex:none; }
.replay-buttons button { height:36px; min-width:36px; padding:5px; }
.replay-buttons .play { min-width:82px; }
.play svg { width:14px; height:14px; fill:currentColor; }
.speed-control select { cursor:pointer; padding:6px 8px; min-height:34px; font-size:13px; }
.speed-control button { font-size:13px; }
.timeline { flex:1; min-width:0; gap:14px; color:var(--muted); font-size:12px; }
.timeline span { white-space:nowrap; }
.current-bar { color:#cbe1f4; }
.timeline input {
  flex:1; width:0; min-width:0; height:32px; background:none; cursor:pointer; appearance:none;
  -webkit-appearance:none; padding:0; border:0; touch-action:pan-y; accent-color:var(--accent);
}
.timeline input::-webkit-slider-runnable-track {
  height:4px; border-radius:6px; background:linear-gradient(to right,var(--accent) var(--progress),#35455c var(--progress));
}
.timeline input::-webkit-slider-thumb { appearance:none; -webkit-appearance:none; background:#ecfffc; width:13px; height:13px; border-radius:50%; margin-top:-4.5px; box-shadow:0 0 0 4px #54daca35; }
.timeline input::-moz-range-track { height:4px; border-radius:6px; background:#35455c; }
.timeline input::-moz-range-progress { height:4px; background:var(--accent); }
.timeline input::-moz-range-thumb { border:0; background:#ecfffc; width:13px; height:13px; border-radius:50%; }
.chart-caption { justify-content:space-between; flex-wrap:wrap; gap:4px 14px; padding:4px 20px; color:var(--muted); font-size:12px; border-top:1px solid #1b2b41; }
.chart-caption span:nth-child(2) { margin-left:auto; }
.chart-caption button { font-size:12px; color:#9ecbff; padding:4px; min-height:30px; }
.info-panel { display:grid; grid-template-columns:1.15fr repeat(6,minmax(0,1fr)); align-items:center; margin:14px 0; padding:18px 6px;
  background:var(--paper); border:1px solid var(--border); border-radius:12px; }
.info-title,.info-item { min-width:0; padding:0 14px; display:grid; gap:4px; }
.info-title { font-weight:600; }
.sector { margin-left:auto; text-align:right; }
.info-item { border-left:1px solid var(--border); }
.info-panel strong { font-weight:550; font-size:14px; }
.info-panel span,.info-panel small { color:var(--muted); font-size:12px; font-weight:400; }
.journal-section :deep(.dossier) { margin:14px 0 0; background:var(--paper); border-color:var(--border); }
dialog { background:var(--paper); color:inherit; border:none; padding:0; margin:0; position:fixed; inset:0; width:100%; max-width:none; height:100%; max-height:none; }
dialog::backdrop { background:#0b111d; }
.expanded dialog { overflow:auto; padding:var(--safe-top) var(--safe-right) var(--safe-bottom) var(--safe-left); }
.expanded .chart-frame { border:0; border-radius:0; height:100%; display:flex; flex-direction:column; overflow:visible; }
.expanded .chart-wrapper { height:auto; min-height:260px; flex:1; }
.expanded .chart-caption { display:none; }
@media(max-width:1120px) {
  .stock-detail { padding:16px; }
  .identity { display:grid; gap:3px; }
  .chart-wrapper { height:clamp(438px,60vh,720px); }
  .info-panel { grid-template-columns:repeat(3,minmax(0,1fr)); padding:10px 14px 15px; gap:14px 6px; }
  .info-title { grid-column:1/-1; display:flex; align-items:center; gap:10px; padding:0; }
  .info-item { padding:0; border:0; }
  .toolbar { gap:10px; }
  .mobile-tools { padding-left:9px; }
  .mobile-tools button { padding:6px; min-width:49px; }
  .replay-panel { gap:12px; padding:9px 12px; }
  .timeline { gap:10px; }
}
@media(max-width:820px),(max-width:960px) and (max-height:500px) {
  .stock-detail { padding:0 0 18px; }
  .chart-frame { border-radius:0; border-width:0 0 1px; }
  .detail-header { padding:14px 12px; gap:10px; justify-content:space-between; flex-wrap:wrap; }
  .identity { min-width:0; }
  h1 { font-size:20px; }
  .metadata { font-size:11px; gap:5px; }
  .code { font-size:12px; }
  .industry { background:none; padding:0; color:var(--muted); }
  .quote { border:0; padding:0; gap:6px; margin-left:auto; }
  .quote>strong { font-size:26px; }
  .jump { margin-left:0; padding:5px 9px; }
  .jump span:nth-child(2) { display:none; }
  .jump span:last-child { display:inline; }
  .toolbar { padding:4px 10px; gap:6px; }
  .mobile-tools { border:0; padding:0; gap:1px; }
  .utilities { gap:2px; }
  .utilities button { min-width:40px; padding:4px; }
  .chart-wrapper { padding:0 0 3px; }
  .replay-buttons button { min-width:42px; height:42px; }
  .controls { padding:10px 12px; }
  .controls label { flex:1; min-width:0; display:grid; }
  .controls input { width:100%; }
  .speed-control select { min-width:66px; }
  .chart-caption { padding:0 12px; gap:4px; }
  .chart-caption button { min-height:42px; }
  .info-panel,.journal-section { margin:10px; }
  .info-panel { padding:12px; }
  .journal-section :deep(.dossier) { margin:0; }
}
@media(max-width:680px) {
  .detail-header { display:grid; grid-template-columns:minmax(0,1fr) auto auto; gap:8px; padding:12px; }
  .metadata { gap:4px; }
  .industry { display:none; }
  .quote { display:grid; gap:0; justify-items:end; }
  .quote>strong { font-size:25px; }
  .quote-day { display:flex; gap:5px; align-items:center; }
  .quote-day span { font-size:10px; }
  .quote-day b { font-size:12px; }
  .jump { flex-direction:column; font-size:11px; gap:2px; min-width:44px; padding:4px; }
  .period { font-size:12px; gap:3px; }
  .period svg,.period span,.utilities span { display:none; }
  .mobile-tools { flex:auto; justify-content:space-around; }
  .mobile-tools button { padding:3px 4px; font-size:13px; min-width:42px; }
  .utilities button { min-width:38px; }
  .chart-wrapper { height:clamp(378px,50vh,540px); height:clamp(366px,50dvh,540px); }
  .controls { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:6px; }
  .controls input { padding:4px; }
  .controls button:last-child,.bad-date { grid-column:1/-1; }
  .replay-panel { display:grid; grid-template-columns:1fr auto; gap:0; padding:0 10px 7px; }
  .timeline { grid-column:1/-1; grid-row:1; font-size:11px; gap:9px; }
  .timeline input { min-height:39px; }
  .replay-buttons { gap:1px; }
  .replay-buttons .play { min-width:80px; }
  .speed-control { gap:4px; }
  .speed-control button { padding:5px; }
  .chart-caption { font-size:11px; }
  .chart-caption span:first-child { display:none; }
  .chart-caption span:nth-child(2) { margin-left:0; }
  .info-panel { gap:12px 5px; }
  .info-panel strong { font-size:13px; }
}
@media(max-width:960px) and (max-height:500px) {
  .chart-frame { display:grid; grid-template-columns:auto minmax(0,1fr); }
  .detail-header { padding:4px 0 4px 10px; gap:10px; flex-wrap:nowrap; border:0; }
  .identity { display:block; }
  h1 { font-size:15px; max-width:118px; }
  .metadata,.quote-day span,.period,.utilities span,.jump svg { display:none; }
  .quote>strong { font-size:18px; }
  .quote-day b { font-size:12px; }
  .jump { min-width:42px; padding:4px; }
  .toolbar { padding:4px 6px; justify-content:flex-end; border:0; background:transparent; }
  .utilities { margin:0; }
  .chart-wrapper,.controls,.error,.replay-panel,.chart-caption { grid-column:1/-1; }
  .chart-wrapper {
    height:calc(var(--screen-height,100vh) - 100px - var(--safe-bottom) - var(--safe-top));
    height:calc(100dvh - 100px - var(--safe-bottom) - var(--safe-top)); min-height:205px;
  }
  .expanded .chart-frame { display:grid; grid-template-rows:auto 1fr auto; }
  .expanded .chart-wrapper { height:100%; min-height:180px; }
  .expanded .replay-panel { padding:2px 8px; }
  .expanded .chart-frame:has(.controls) { grid-template-rows:auto auto minmax(180px,1fr) auto; }
}
</style>
