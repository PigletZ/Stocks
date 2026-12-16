<template>
  <div class="stock-detail">
    <div class="detail-header">
      <div class="title">
        <h1>{{ code }}</h1>
        <span v-if="stock.name" class="stock-name">{{ stock.name }}</span>
        <span v-if="stock.change_pct != null" class="change-pct" :class="{ up: stock.change_pct > 0, down: stock.change_pct < 0 }">
          {{ stock.close?.toFixed(2) }} {{ formatChange(stock.change_pct) }}
        </span>
      </div>
      <nav class="mobile-tools" aria-label="K 线显示范围">
        <button v-for="n in [30,60,120,0]" :key="n" type="button" :aria-pressed="windowSize===n" @click="windowSize=n; custom=false">{{ n?n+'日':'全部' }}</button>
        <button :aria-expanded="custom" type="button" @click="custom=!custom">日期</button>
        <button v-if="!auth.isGuest && journal" class="jump" type="button" @click="jumpToJournal">档案 ↓</button>
      </nav>
      <div class="controls" :class="{custom}">
        <input aria-label="K 线开始日期" type="date" v-model="startDate" />
        <input aria-label="K 线结束日期" type="date" v-model="endDate" />
        <button class="btn-primary" @click="loadBars" :disabled="loading">
          {{ loading ? '加载中...' : '加载' }}
        </button>
        <button v-if="!auth.isGuest" class="btn-secondary" @click="forceSync" :disabled="loading">同步</button>
      </div>
    </div>

    <div v-if="error" class="error">{{ error }}</div>
    <p class="chart-note">K 线和回放显示原始未复权价格。跨日比较使用概览或复盘中的复权指标。</p>
    <div class="range-note">
      <span v-if="currentBar">{{ bars[displayStart ?? 0]?.timestamp.slice(0,10) }} 至 {{ currentBar.timestamp.slice(0,10) }}</span>
      <span v-else>{{loading?'正在加载…':'所选范围暂无日线'}}</span>
      <span>日线 · 未复权</span>
    </div>

    <div class="info-panel" v-if="stock.code">
      <div class="info-item">
        <span class="label">行业</span>
        <span class="value">{{ stock.industry || '-' }}</span>
      </div>
      <div class="info-item">
        <span class="label">交易所</span>
        <span class="value">{{ stock.exchange }}</span>
      </div>
      <div class="info-item">
        <span class="label">上市日期</span>
        <span class="value">{{ stock.list_date || '-' }}</span>
      </div>
      <div class="info-item">
        <span class="label">成交额</span>
        <span class="value">{{ stock.amount != null ? formatAmount(stock.amount) : '-' }}</span>
      </div>
      <div class="info-item">
        <span class="label">换手率</span>
        <span class="value">{{ stock.turnover_rate != null ? stock.turnover_rate.toFixed(2) + '%' : '-' }}</span>
      </div>
      <div class="info-item">
        <span class="label">总市值</span>
        <span class="value">{{ stock.total_mv != null ? formatAmount(stock.total_mv) : '-' }}</span>
      </div>
      <div class="info-item">
        <span class="label">PE</span>
        <span class="value">{{ stock.pe != null ? stock.pe.toFixed(2) : '-' }}</span>
      </div>
      <div class="info-item">
        <span class="label">PB</span>
        <span class="value">{{ stock.pb != null ? stock.pb.toFixed(2) : '-' }}</span>
      </div>
    </div>

    <div class="detail-body">
      <aside class="replay-panel">
        <h3>回放控制</h3>
        <div class="replay-buttons">
          <button @click="togglePlay">{{ isPlaying ? '暂停' : '播放' }}</button>
          <button aria-label="上一根 K 线" @click="stepBack">←</button>
          <button aria-label="下一根 K 线" @click="stepForward">→</button>
        </div>
        <div class="speed-control">
          <label>速度: {{ speed }}x</label>
          <input aria-label="回放倍速" type="range" min="1" max="16" step="1" v-model.number="speed" />
        </div>

        <div v-if="currentBar" class="current-bar">
          <h4>当前 K 线</h4>
          <div class="info-row"><span>日期: {{ currentBar.timestamp.split('T')[0] }}</span></div>
          <div class="info-row"><span>开盘: {{ currentBar.open.toFixed(2) }}</span></div>
          <div class="info-row"><span>收盘: {{ currentBar.close.toFixed(2) }}</span></div>
          <div class="info-row"><span>最高: {{ currentBar.high.toFixed(2) }}</span></div>
          <div class="info-row"><span>最低: {{ currentBar.low.toFixed(2) }}</span></div>
          <div class="info-row"><span>成交量: {{ currentBar.volume.toFixed(0) }}</span></div>
        </div>
      </aside>

      <section ref="chart" class="chart-wrapper">
        <ChartPanel :bars="bars" :current-index="currentIndex" :markers="markers" :display-start-index="displayStart" />
      </section>
    </div>
    <template v-if="!auth.isGuest">
      <p v-if="journalError" class="error">交易档案加载失败 <button @click="loadJournal">重试</button></p>
      <div v-if="journal" ref="journalSection" class="journal-section">
        <StockJournal :key="code" :data="journal" :bars="bars" @locate="locate" @chart="jumpToChart" />
      </div>
    </template>
  </div>
</template>

<script setup lang="ts">
import {useAuthStore} from "../stores/auth"
const auth=useAuthStore()

import { ref, computed, watch, onMounted, onUnmounted } from 'vue'
import { useRoute } from 'vue-router'
import ChartPanel from '../components/ChartPanel.vue'
import StockJournal from '../components/StockJournal.vue'
import { createLatestLoader } from '../utils/latestLoader'
import { fetchStockDossier, type StockDossier } from '../api/client'
import type { SeriesMarker } from 'lightweight-charts'
import { fetchBars, syncBars, fetchStock, recordRecentView } from '../api/client'
import { useReplayStore } from '../stores/replay'
import type { Bar, StockListItem } from '../api/client'

const route = useRoute()
const store = useReplayStore()

const code = computed(() => route.params.code as string)
const stock = ref<StockListItem>({} as StockListItem)

const today = new Date()
const oneYearAgo = new Date(today.getFullYear() - 1, today.getMonth(), today.getDate())
const endDate = ref(today.toISOString().split('T')[0])
const startDate = ref(oneYearAgo.toISOString().split('T')[0])

const bars = ref<Bar[]>([])
const currentIndex = ref(0)
const isPlaying = ref(false)
const speed = ref(4)
const loading = ref(false)
const error = ref('')
const timer = ref<ReturnType<typeof setInterval> | null>(null)
const chart=ref<HTMLElement>()
const journalSection=ref<HTMLElement>()
const phone=window.matchMedia('(max-width:820px), (max-width:960px) and (max-height:500px)')
const compact=ref(phone.matches)
const windowSize=ref(60), custom=ref(false)
const displayStart=computed(()=>compact.value && windowSize.value ? Math.max(0,currentIndex.value-windowSize.value+1) : undefined)
function updateLayout(){compact.value=phone.matches}
phone.addEventListener('change',updateLayout)
onUnmounted(()=>phone.removeEventListener('change',updateLayout))
function jumpToJournal(){
  pause()
  journalSection.value?.scrollIntoView({block:'start'})
}
function jumpToChart(){ chart.value?.scrollIntoView({block:'center'}) }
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
  pause()
  currentIndex.value=index
  jumpToChart()
}

const currentBar = computed(() => {
  if (currentIndex.value < 0 || currentIndex.value >= bars.value.length) return null
  return bars.value[currentIndex.value]
})

async function loadStockInfo() {
  const symbol=code.value
  stock.value={} as StockListItem
  try {
    const data=await fetchStock(symbol)
    if(code.value===symbol)stock.value=data
  } catch {
    if(code.value===symbol)stock.value = { code: symbol, name: '' } as StockListItem
  }
}

let request=0
async function loadBars() {
  const id=++request
  pause()
  loading.value = true
  error.value = ''
  try {
    const data = await fetchBars(code.value, '1d', startDate.value, endDate.value)
    if(id!==request)return
    bars.value = data
    if(data.length)custom.value=false
    store.setBars(data)
    currentIndex.value = data.length > 0 ? data.length - 1 : 0
  } catch (err: any) {
    if(id===request)error.value = err?.response?.data?.detail || err.message || '加载失败'
  } finally {
    if(id===request)loading.value = false
  }
}

async function forceSync() {
  const id=++request
  loading.value = true
  error.value = ''
  try {
    await syncBars(code.value, '1d', startDate.value, endDate.value)
    if(id===request)await loadBars()
  } catch (err: any) {
    if(id===request)error.value = err?.response?.data?.detail || err.message || '同步失败'
  } finally {
    if(id===request)loading.value = false
  }
}

function togglePlay() {
  if (isPlaying.value) pause()
  else play()
}

function play() {
  if (bars.value.length === 0) return
  if (currentIndex.value >= bars.value.length - 1) currentIndex.value = 0
  isPlaying.value = true
  timer.value = setInterval(() => {
    if (currentIndex.value < bars.value.length - 1) currentIndex.value++
    else pause()
  }, 1000 / speed.value)
}

function pause() {
  isPlaying.value = false
  if (timer.value) {
    clearInterval(timer.value)
    timer.value = null
  }
}

function stepForward() {
  pause()
  if (currentIndex.value < bars.value.length - 1) currentIndex.value++
}

function stepBack() {
  pause()
  if (currentIndex.value > 0) currentIndex.value--
}

function formatChange(value?: number): string {
  if (value == null) return ''
  const sign = value > 0 ? '+' : ''
  return `${sign}${value.toFixed(2)}%`
}

function formatAmount(amount: number): string {
  const absAmount = Math.abs(amount)
  if (absAmount >= 1e12) {
    return (absAmount / 1e12).toFixed(2) + '万亿'
  }
  if (absAmount >= 1e8) {
    return (absAmount / 1e8).toFixed(2) + '亿'
  }
  if (absAmount >= 1e4) {
    return (absAmount / 1e4).toFixed(2) + '万'
  }
  return absAmount.toFixed(0)
}

watch(speed, () => {
  if (isPlaying.value) {
    pause()
    play()
  }
})

watch(code, () => {
  pause()
  bars.value=[]
  currentIndex.value=0
  loadStockInfo()
  loadBars()
})

onUnmounted(()=>{pause();request++;journalLoader.dispose()})

onMounted(() => {
  loadStockInfo()
  loadBars()
  if(!auth.isGuest)recordRecentView(code.value).catch((err) => {
    console.error('Failed to record recent view', err)
  })
})
</script>

<style scoped>
.stock-detail {
  display: flex;
  flex-direction: column;
  height: 100%;
  overflow-y: auto;
}
.journal-section { flex:none; }
.mobile-tools,.range-note { display:none; }
.chart-note { font-size:12px; color:#94a3b8; line-height:1.8; }

.detail-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 16px 24px;
  border-bottom: 1px solid #1f2937;
  gap: 16px;
  flex-wrap: wrap;
}

.title {
  display: flex;
  align-items: baseline;
  gap: 12px;
  flex-wrap: wrap;
}

.title h1 {
  font-size: 20px;
  font-weight: 600;
}

.stock-name {
  font-size: 14px;
  color: #9ca3af;
}

.change-pct {
  font-size: 14px;
  font-weight: 500;
}

.change-pct.up {
  color: #ef4444;
}

.change-pct.down {
  color: #22c55e;
}

.controls {
  display: flex;
  align-items: center;
  gap: 8px;
}

.controls input,
.controls select {
  padding: 6px 10px;
  border-radius: 4px;
  border: 1px solid #374151;
  background: #1f2937;
  color: #fff;
  font-size: 13px;
}

.info-panel {
  display: flex;
  flex-wrap: wrap;
  gap: 16px;
  padding: 12px 24px;
  border-bottom: 1px solid #1f2937;
  background: #111827;
}

.info-item {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 80px;
}

.info-item .label {
  font-size: 11px;
  color: #6b7280;
}

.info-item .value {
  font-size: 13px;
  color: #e5e7eb;
}

.detail-body {
  display: flex;
  flex: 1;
  min-height: 420px;
  padding: 16px;
  gap: 16px;
}

.replay-panel {
  width: 240px;
  flex-shrink: 0;
  background: #1f2937;
  border-radius: 8px;
  padding: 16px;
  overflow-y: auto;
}

.replay-panel h3 {
  font-size: 14px;
  font-weight: 600;
  margin-bottom: 16px;
}

.replay-buttons {
  display: flex;
  gap: 8px;
  margin-bottom: 16px;
}

.speed-control {
  margin-bottom: 20px;
}

.speed-control label {
  display: block;
  font-size: 13px;
  color: #9ca3af;
  margin-bottom: 6px;
}

.current-bar h4 {
  font-size: 13px;
  color: #9ca3af;
  margin-bottom: 10px;
}

.info-row {
  margin-top: 8px;
  font-size: 13px;
  color: #94a3b8;
}

.chart-wrapper {
  flex: 1;
  min-width: 0;
  background: #1f2937;
  border-radius: 8px;
  padding: 12px;
  display: flex;
  flex-direction: column;
}

.error {
  background: #7f1d1d;
  color: #fecaca;
  padding: 10px 24px;
  margin: 0;
}

.btn-primary,
.btn-secondary {
  padding: 6px 12px;
  border-radius: 4px;
  border: 1px solid #374151;
  background: #2563eb;
  color: #fff;
  cursor: pointer;
  font-size: 13px;
}

.btn-secondary {
  background: #1f2937;
}

button:hover:not(:disabled) {
  opacity: 0.9;
}

button:disabled {
  opacity: 0.6;
  cursor: not-allowed;
}
@media (max-width:820px), (max-width:960px) and (max-height:500px) {
  .stock-detail { height:auto; overflow:visible; }
  .detail-header { padding:12px; gap:10px; }
  .title { width:100%; align-items:baseline; gap:5px 10px; }
  .title h1 { order:1; color:#94a9c6; font-size:13px; font-weight:400; }
  .stock-name { order:0; font-size:19px; font-weight:650; color:#ecf3fb; }
  .change-pct { order:2; margin-left:auto; font-size:17px; font-weight:600; }
  .change-pct.up { color:#ff858b; }
  .change-pct.down { color:#45d9a4; }
  .mobile-tools { display:flex; width:100%; gap:4px; }
  .mobile-tools button { flex:1; min-width:0; padding:5px 0; font-size:13px; border:1px solid #243950; background:#132034; color:#b6c9e4; white-space:nowrap; }
  .mobile-tools button[aria-pressed=true],.mobile-tools button[aria-expanded=true] { color:#a4d1ff; background:#213e60; border-color:#4077a8; }
  .mobile-tools button.jump { color:#75d7d2; flex:1.2; }
  .chart-note,.controls:not(.custom) { display:none; }
  .range-note { display:flex; justify-content:space-between; gap:6px; padding:9px 12px 0; font-size:12px; color:#a8bdd7; }
  .controls { display:grid; width:100%; grid-template-columns:repeat(2,minmax(0,1fr)) auto auto; gap:6px; }
  .controls input { width:100%; padding:6px; }
  .stock-detail>p { padding:8px 12px; }
  .info-panel { display:grid; grid-template-columns:repeat(4,minmax(0,1fr)); gap:10px 6px; padding:12px; order:1; }
  .journal-section { order:2; margin-top:10px; }
  .info-item { min-width:0; }
  .info-item .label { color:#99a9bd; font-size:12px; }
  .detail-body { flex:none; min-height:0; flex-direction:column-reverse; padding:10px; gap:10px; }
  .chart-wrapper { flex:none; height:clamp(270px,42vh,420px); padding:4px; }
  .replay-panel { width:100%; padding:12px; display:grid; gap:10px; grid-template-columns:1fr 1fr; align-items:center; }
  .replay-panel h3 { display:none; }
  .replay-buttons,.speed-control { margin:0; }
  .replay-buttons { gap:4px; }
  .replay-buttons button { min-width:44px; flex:auto; }
  .speed-control input { width:100%; padding:0; display:block; height:26px; }
  .current-bar { grid-column:1/-1; display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:7px; }
  .current-bar h4 { display:none; }
  .info-row { margin:0; min-width:0; color:#bdd1e8; font-variant-numeric:tabular-nums; }
  .info-row:last-of-type { grid-area:1/2; }
  .info-row:first-of-type,.info-row:last-of-type { color:#91a8c5; font-size:12px; }
}
@media(max-width:960px) and (max-height:500px){
  .detail-header { display:grid; grid-template-columns:minmax(0,1fr) minmax(322px,1.3fr); padding:5px 10px; }
  .controls { grid-column:1/-1; }
  /* Leave the time axis above the tab bar and home indicator in landscape. */
  .chart-wrapper {
    height:calc(var(--screen-height,100vh) - 135px - var(--safe-bottom) - var(--safe-top));
    height:calc(100dvh - 135px - var(--safe-bottom) - var(--safe-top));
    min-height:194px;
  }
  .range-note { padding-top:4px; }
}
@media (max-width:580px) {
  .controls { grid-template-columns:repeat(2,minmax(0,1fr)); }
  .controls button:nth-child(3):last-child { grid-column:1/-1; }
  .info-item .value { font-size:12px; }
}
</style>
