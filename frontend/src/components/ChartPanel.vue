<template>
  <div class="chart-panel" :class="{ small: !detailed }">
    <div v-if="selected" class="readout">
      <div class="values">
        <time :datetime="selected.time" :class="{ inspecting: pointed }">{{ selected.time }}</time>
        <div class="ohlc">
          <span v-for="field in fields" :key="field.id">{{ field.label }}
            <b :class="tone(selected.bar[field.id])">{{ priceText(selected.bar[field.id]) }}</b>
          </span>
        </div>
        <b class="change" :class="change==null?'':change>0?'rise':change<0?'fall':''"
          :title="extra?.change_pct==null?'相对上一根日线收盘价，未复权':'当日涨跌幅'">{{ changeText(change) }}</b>
        <span v-if="extra?.amount!=null">额 <b>{{compactNumber(extra.amount)}}</b></span>
        <span v-if="extra?.turnover_rate!=null">换手 <b>{{priceText(extra.turnover_rate)}}%</b></span>
      </div>
      <div class="lines" aria-label="叠加指标">
        <component v-for="line in overlays" :key="line.id" :is="detailed?'button':'span'"
          :type="detailed?'button':undefined" :aria-pressed="detailed?enabled[line.id]:undefined"
          :class="{muted:!enabled[line.id]}" :style="{'--ink':line.color}"
          :title="detailed?(enabled[line.id]?'隐藏':'显示')+line.label:undefined"
          @click="detailed && toggle(line.id)">
          <i aria-hidden="true"></i>{{ line.label }}
          <b v-if="line.id!=='open'">{{priceText(selected.lines[line.id])}}</b>
        </component>
      </div>
    </div>
    <div ref="container" class="plot" aria-label="日 K 线与成交量">
      <div v-if="selected" class="volume" :style="axisSize"><span>成交量</span>
        {{ selected.bar.volume_basis==='unknown'?'单位待核对':compactNumber(selected.bar.volume)+(selected.bar.volume_basis?' 股':'') }}
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import { createChart, CrosshairMode, LineStyle } from 'lightweight-charts'
import type { ISeriesApi, IChartApi, MouseEventParams, SeriesMarker } from 'lightweight-charts'
import type { Bar } from '../api/client'
import { candleRows, changeText, closeChange, compactNumber, overlays, priceText, visibleRows, type OverlayId } from '../utils/candleSeries'

export interface ChartTooltipExtra {
  amount?: number
  change_pct?: number
  turnover_rate?: number
}

const props = defineProps<{
  bars: Bar[]
  currentIndex: number
  extraData?: Record<string, ChartTooltipExtra>
  displayStartIndex?: number
  displayEndIndex?: number
  markers?: SeriesMarker<string>[]
  detailed?: boolean
}>()
const fields = [
  {id:'open',label:'开'}, {id:'high',label:'高'}, {id:'low',label:'低'}, {id:'close',label:'收'}
] as const
const container = ref<HTMLDivElement>()
const axisSize = ref<Record<string,string>>({})
const enabled = reactive<Record<OverlayId,boolean>>({ma5:true, ma10:true, ma20:true, open:!props.detailed})
const rows = computed(()=>candleRows(props.bars))
const visible = computed(()=>visibleRows(rows.value,props.currentIndex,props.displayStartIndex,props.displayEndIndex))
const byDate = computed(()=>new Map(visible.value.map(r=>[r.time,r])))
const pointed = ref('')
const selected = computed(()=>byDate.value.get(pointed.value) ?? visible.value[visible.value.length-1])
const extra = computed(()=>selected.value && props.extraData?.[selected.value.time])
const change = computed(()=>selected.value && closeChange(selected.value.bar, selected.value.previous, extra.value?.change_pct))
const series = new Map<OverlayId, ISeriesApi<'Line'>>()
let chart:IChartApi | undefined
let candles:ISeriesApi<'Candlestick'> | undefined
let volume:ISeriesApi<'Histogram'> | undefined
let resize:ResizeObserver | undefined

function tone(price:number) {
  const base = selected.value?.previous?.close
  return base == null || base===price ? '' : price>base?'rise':'fall'
}
function toggle(id:OverlayId) {
  enabled[id]=!enabled[id]
  series.get(id)?.applyOptions({visible:enabled[id]})
}
function inspect(event:MouseEventParams) {
  // Logical indices are local to this displayed slice. All series share candle dates.
  const i=event.logical
  pointed.value=event.point && i!=null ? visible.value[Number(i)]?.time ?? '' : ''
}
function clearPointer(){ pointed.value='' }
function updateMarkers(){
  candles?.setMarkers((props.markers||[]).filter(m=>byDate.value.has(m.time)))
}
function measureAxes(){
  if(!chart)return
  axisSize.value={'--axis':chart.priceScale('right').width()+'px','--dates':chart.timeScale().height()+'px'}
}
function resetView(){
  if(!chart || !visible.value.length)return
  const count=visible.value.length
  // Leave space for the first date and the last wick, even with a dense series.
  const margin=Math.max(1, count*16/Math.max(180,chart.timeScale().width()))
  chart.timeScale().setVisibleLogicalRange({from:Math.min(-margin,count-12),to:count+margin-.5})
  candles?.priceScale().applyOptions({autoScale:true})
}
defineExpose({resetView})

function draw() {
  if(!chart || !candles || !volume)return
  clearPointer()
  const slice=visible.value
  candles.setMarkers([])
  candles.setData(slice.map(({time,bar})=>({time,open:bar.open,high:bar.high,low:bar.low,close:bar.close})))
  volume.setData(slice.map(({time,bar})=>bar.volume_basis==='unknown'?{time}:({
    time,value:bar.volume,color:bar.close>=bar.open?'rgba(255,101,116,.65)':'rgba(49,203,158,.65)'
  })))
  for(const [id,line] of series){
    line.setData(slice.flatMap(({time,lines})=>{
      const value=lines[id]
      return value==null?[]:[{time,value}]
    }))
  }
  updateMarkers()
  resetView()
}

onMounted(()=>{
  if(!container.value)return
  chart=createChart(container.value,{
    autoSize:true,
    layout:{background:{color:'#0e1828'},textColor:'#90a5bf',fontSize:11,
      fontFamily:'-apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif'},
    grid:{vertLines:{color:'#172538'},horzLines:{color:'#1e2d41',style:LineStyle.Dotted}},
    rightPriceScale:{borderVisible:false,entireTextOnly:true,scaleMargins:{top:.085,bottom:.325}},
    timeScale:{borderColor:'#243347',ticksVisible:false,minBarSpacing:0.05},
    localization:{locale:'zh-CN',dateFormat:'yyyy-MM-dd'},
    crosshair:{mode:CrosshairMode.Magnet,
      vertLine:{color:'#69869c',labelBackgroundColor:'#35546a',style:LineStyle.Dashed},
      horzLine:{color:'#69869c',labelBackgroundColor:'#35546a',style:LineStyle.Dashed}},
    handleScroll:{vertTouchDrag:false}
  })
  const up='#ff6574',down='#2acb9b'
  candles=chart.addCandlestickSeries({
    upColor:up,downColor:down,borderVisible:false,wickUpColor:up,wickDownColor:down,
    priceLineColor:'#60758e',priceLineStyle:LineStyle.Dotted,priceLineWidth:1
  })
  volume=chart.addHistogramSeries({priceFormat:{type:'volume'},priceScaleId:'volume',
    lastValueVisible:false,priceLineVisible:false})
  volume.priceScale().applyOptions({scaleMargins:{top:.805,bottom:.01}})
  for(const {id,color} of overlays){
    series.set(id,chart.addLineSeries({
      color,lineWidth:1,priceLineVisible:false,lastValueVisible:false,visible:enabled[id],
      crosshairMarkerVisible:false,lineStyle:id==='open'?LineStyle.Dashed:LineStyle.Solid
    }))
  }
  chart.subscribeCrosshairMove(inspect)
  chart.subscribeClick(inspect)
  chart.timeScale().subscribeSizeChange(measureAxes)
  draw()
  measureAxes()
  resize=new ResizeObserver(()=>resetView())
  resize.observe(container.value)
})
onUnmounted(()=>{
  resize?.disconnect()
  chart?.remove()
  series.clear()
  chart=undefined
})
watch(visible,draw)
watch(()=>props.markers,updateMarkers)
</script>

<style scoped>
.chart-panel {
  --label:#91a7c3;
  display:flex; flex-direction:column; flex:1; min-width:0; min-height:0; width:100%;
  background:#0e1828; color:#dce9f7; font-variant-numeric:tabular-nums;
}
.plot { flex:1; position:relative; min-height:0; min-width:0; overflow:hidden; }
.volume {
  position:absolute; z-index:2; pointer-events:none; bottom:var(--dates,28px);
  height:calc((100% - var(--dates,28px)) * .21 + 17px);
  left:0; right:0; padding:5px 16px 0; border-top:1px solid #243347;
  font-weight:600; font-size:12px; line-height:1.2; color:#c6d8eb;
}
/* The volume series has its own scale. Keep price ticks out of the volume pane. */
.volume::after {
  content:""; position:absolute; right:0; top:-18px; bottom:0; width:var(--axis,0);
  background:linear-gradient(transparent,#0e1828 14px);
}
.volume span { font-weight:400; color:var(--label); margin-right:4px; }
.readout,.values,.ohlc,.lines,.lines>* { display:flex; align-items:center; }
.readout { padding:10px 16px; flex-wrap:wrap; justify-content:space-between; gap:5px 14px; font-size:13px; }
.values { gap:5px 15px; flex-wrap:wrap; color:var(--label); }
.ohlc { gap:inherit; flex-wrap:wrap; }
.values>* { white-space:nowrap; }
.values time { color:#d3e2f3; font-weight:500; }
.values .inspecting { color:#65dfd5; }
.values b { color:#e1e9f4; font-weight:550; }
.values .rise { color:#ff7c87; }
.values .fall { color:#44d7ac; }
.lines { gap:12px; }
.lines>* { gap:5px; color:var(--ink); white-space:nowrap; }
.lines button { background:none; font-size:12px; border:none; border-radius:6px; padding:5px 3px; }
.lines button:hover { background:#19283b; }
.lines i { width:12px; height:2px; background:currentColor; border-radius:2px; }
.lines .muted { color:#8294aa; text-decoration:line-through; }
.lines b { font-weight:500; }
.small .readout { padding:5px 6px 7px; font-size:11px; gap:6px; }
.small .lines,.small .values { flex-wrap:wrap; gap:3px 8px; }
.small .lines>* { gap:3px; }
.small .lines i { display:none; }
.small .volume { font-size:10px; padding:2px 7px 0; }
@media(max-width:1050px){
  .readout { padding:9px 12px 2px; font-size:12px; }
  .values { gap:4px 10px; }
  .lines { justify-content:space-between; gap:4px; flex-wrap:wrap; }
  .lines button { padding:3px; font-size:12px; gap:4px; }
  .lines i { width:8px; }
}
@media(max-width:680px){
  .chart-panel:not(.small) .values { width:100%; justify-content:space-between; gap:5px; }
  .chart-panel:not(.small) .ohlc { order:1; width:100%; justify-content:space-between; font-size:13px; }
  .chart-panel:not(.small) .change::before { content:"涨跌幅"; margin-right:6px; color:var(--label); font-weight:400; }
  .chart-panel:not(.small) .lines { width:100%; }
  .lines i { display:none; }
  .lines button { min-height:39px; padding:0; gap:3px; }
  .volume { padding:3px 10px 0; font-size:11px; }
}
@media(max-width:960px) and (max-height:500px) {
  .readout { flex-wrap:nowrap; gap:5px; padding:0 8px; font-size:11px; }
  .values { gap:4px 7px; }
  .lines button { min-height:36px; font-size:11px; padding:0 3px; }
  .lines i { display:none; }
  .volume { font-size:10px; padding:1px 8px 0; }
  .small .readout { flex-wrap:wrap; }
}
</style>
