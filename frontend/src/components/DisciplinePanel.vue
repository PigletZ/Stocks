<template>
  <div class="desk">
    <details @toggle="open" :open="!!focusId">
      <summary>交易纪律 · 计划内外对照</summary>
      <p v-if="error" role="alert">暂时无法核对 <button @click="load">重试</button></p>
      <p v-else-if="!report">核对中…</p>
      <template v-else>
        <p>最近 200 笔成交中的买入，按成交前的计划版本核对。成交后持股按台账还原，仓位按成交前已记录的前一交易日总资产估算。</p>
        <p v-if="!report.items.length">暂无买入记录。保存计划后，可在这里回看成交时的执行情况。</p>
        <template v-else>
          <div class="groups">
            <article v-for="g in report.groups" :key="g.label">
              <strong>{{g.label}} · {{g.total}} 笔</strong>
              <p>5 日均值 {{mean(g.after)}} · 已结批次净收益均值 {{mean(g.net)}}</p>
            </article>
          </div>
          <p>5 日表现按买入至第五个交易日复权收盘计算。净收益仅含费用已核算的完整已卖批次。有效样本少于 10 笔仅供回看。</p>
        </template>
        <p>按已核算卖出统计持有时长 · 盈利 {{mean(report.durations[0],' 天')}} / 亏损 {{mean(report.durations[1],' 天')}}</p>
        <details v-if="report.items.length" :open="!!focusId" ref="list">
          <summary>逐笔复查 · {{report.items.length}}</summary>
          <RouterLink v-if="focusId" to="/review/journal?tab=analysis">查看全部成交</RouterLink>
          <label v-else class="filter"><input type="checkbox" v-model="onlyIssues" />只看偏差及待复核</label>
          <p>文字条件需自行复核。盘中仅显示成交前已记录的触价，收盘价可随后补录。除权日请核对价格口径。</p>
          <p v-if="!rows.length">{{focusId?'最近 200 笔成交中未找到该笔买入，可能已被修改或移除。':'没有符合筛选条件的买入。'}}</p>
          <article v-for="r in rows" :key="r.id">
            <div class="line">
              <RouterLink :to="'/stock/'+r.code">{{r.name||r.code}}</RouterLink>
              <span>{{clock(r.traded_at)}}</span>
            </div>
            <strong>买入 {{r.quantity}} 股 × {{r.price}} 元</strong>
            <p>成交后 {{r.held ?? '—'}} 股 · 估算仓位 {{pct(r.weight)}}</p>
            <p class="risk" v-if="r.flags.length">{{r.flags.join(' · ')}}</p>
            <p class="warn" v-if="r.gaps.length">{{r.gaps.join(' · ')}}</p>
            <p v-if="!r.flags.length && !r.gaps.length">未发现数值偏差</p>
            <details v-if="r.basis" :open="!!focusId">
              <summary>成交前版本 #{{r.basis.id}} · {{r.basis.retired?'已结束':r.day>r.basis.until?'当时已到期':'查看原计划'}}</summary>
              <p>{{clock(r.basis.saved)}} {{r.basis.retired?'结束':'保存'}} · 复核日 {{r.basis.until}}</p>
              <p>理由 · {{r.basis.thesis}}</p>
              <p>成立 · {{r.basis.trigger}}</p>
              <p>失效 · {{r.basis.invalidation}}</p>
              <PlanComparison v-if="!r.basis.retired && r.day<=r.basis.until" :plan="r.basis" :evidence="r"
                :price="r.price" :weight="r.weight" :held="r.held" buying />
              <p v-else>该版当时已失效，未用其阈值核对这笔买入。</p>
            </details>
            <RouterLink :to="'/review/journal?tab=plans&code='+r.code">{{r.basis?'查看当前计划':'为后续交易制定计划'}} →</RouterLink>
          </article>
        </details>
      </template>
    </details>
  </div>
</template>
<script setup lang="ts">
import { computed, nextTick, onMounted, ref } from 'vue'
import { api } from '../api/client'
import PlanComparison from './PlanComparison.vue'
import { clock, pct, type Evidence, type Plan } from './decision'
type Measure = {count:number;mean:number|null}
type Purchase = Evidence & {
  id:number;day:string;code:string;name:string;basis:Plan|null;flags:string[];gaps:string[]
  traded_at:string;price:number;quantity:number;held:number|null;weight:number|null
}
type Report = {groups:{label:string;total:number;after:Measure;net:Measure}[];durations:Measure[];items:Purchase[]}
const report=ref<Report>(), error=ref(false), onlyIssues=ref(false), loading=ref(false)
const props=defineProps<{focusId?:number}>()
const list=ref<HTMLDetailsElement>()
const rows=computed(()=>report.value?.items.filter(r=>props.focusId ? r.id===props.focusId :
  !onlyIssues.value||r.flags.length||r.gaps.length)??[])
function mean(r:Measure,u='%'){return r.mean===null?'—':r.mean.toFixed(2)+u+'（'+r.count+' 笔）'}
async function load(){
  if(loading.value)return
  loading.value=true
  error.value=false
  try{
    report.value=(await api.get<Report>('/journal/discipline')).data
    if(props.focusId)await nextTick(()=>list.value?.scrollIntoView({block:'start'}))
  }
  catch{error.value=true}
  finally{loading.value=false}
}
function open(e:Event){if((e.target as HTMLDetailsElement).open&&!report.value)load()}
onMounted(()=>{if(props.focusId)load()})
</script>
<style scoped src="../styles/decision.css"></style>
<style scoped>
.desk .filter {display:flex; gap:8px; min-height:40px; align-items:center; cursor:pointer}
.desk .filter input {width:17px; min-height:17px; accent-color:#63daca}
@media(min-width:840px) {.groups {display:grid; grid-template-columns:1fr 1fr; gap:0 24px}}
</style>
