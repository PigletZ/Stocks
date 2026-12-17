<template>
  <div class="comparison">
    <div v-for="row in rows" :key="row.label" :class="{risk:row.hit}">
      <span>{{row.label}} {{row.target}}{{row.unit}}</span>
      <strong>{{row.actual == null ? '待核对' : row.actual+row.unit}}</strong>
      <small>{{row.note}}</small>
    </div>
    <p class="warn" v-if="evidence.sample_hit">盘中曾触价 · {{clock(evidence.sample_hit.time)}} · {{evidence.sample_hit.price}} 元</p>
    <p class="warn" v-if="evidence.close_hit">收盘曾触价 · {{evidence.close_hit.day}} · {{evidence.close_hit.price}} 元</p>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { clock, limits, type Evidence, type Plan } from './decision'
const props = defineProps<{
  plan:Plan; evidence:Evidence; price:number|null; held:number|null; weight:number|null; buying?:boolean
}>()
const rows = computed(() => limits.flatMap(([key,label,unit]) => {
  const target = props.plan[key]
  if (target == null || (!props.buying && key === 'ceiling')) return []
  const actual = key === 'max_shares' ? props.held : key === 'max_weight' ? props.weight : props.price
  const floor = key === 'floor'
  const hit = actual != null && (floor ? actual <= target : actual > target)
  const difference = actual == null ? null : Number(Math.abs(actual - target).toFixed(4))
  const delta = difference + (key === 'max_weight' ? ' 个百分点' : unit)
  const note = actual == null ? '缺数据' : difference === 0 ? (floor ? '已触价' : '达到上限') :
    floor ? (hit ? '低于 ' : '高于 ') + delta : (hit ? '超出 ' : '低于 ') + delta
  return [{label,target,unit,actual,hit,note}]
}))
</script>

<style scoped>
.comparison>div {display:grid; grid-template-columns:1.3fr .85fr 1.15fr; align-items:center; gap:5px; padding:8px 0; border-top:1px solid #25374b; font-size:13px}
.comparison small {color:inherit; text-align:right; font-size:12px}
.comparison>div.risk {color:#ff9a9e}
.comparison p {color:#f7c371; font-size:13px}
@media(max-width:430px) { .comparison>div {font-size:12px} }
</style>
