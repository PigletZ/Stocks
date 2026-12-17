<template>
  <div class="desk">
    <details @toggle="open">
      <summary>交易纪律 · 计划内外对照</summary>
      <p v-if="error" role="alert">暂时无法核对 <button @click="load">重试</button></p>
      <p v-else-if="!report">核对中…</p>
      <template v-else>
        <p>最近 200 笔成交中的买入按成交前版本核对，股数按台账还原，仓位用当时已记录的前日总资产估算。文字条件、盘中未记录的触价和主观动机需自行复核。</p>
        <p>5 日表现按买入至第五个交易日复权收盘计算。净收益只含费用已核算的完整已卖批次。有效样本少于 10 笔仅供回看。</p>
        <article v-for="g in report.groups" :key="g.label">
          <strong>{{g.label}} · {{g.total}} 笔</strong>
          <p>5 日均值 {{mean(g.after)}} · 已结批次平均净收益 {{mean(g.net)}}</p>
        </article>
        <p>按已核算卖出统计持有时长 · 盈利 {{mean(report.durations[0],' 天')}} / 亏损 {{mean(report.durations[1],' 天')}}</p>
        <details v-if="report.items.length">
          <summary>逐笔复查 · {{report.items.length}}</summary>
          <article v-for="r in report.items" :key="r.id">
            {{r.day}}　<RouterLink :to="'/stock/'+r.code">{{r.name||r.code}}</RouterLink>
            <RouterLink v-if="r.plan" :to="'/review/journal?tab=plans&code='+r.code">计划 #{{r.plan}}</RouterLink>
            <p :class="{warn:r.flags.length||r.gaps.length}">{{[...r.flags,...r.gaps].join(' · ')||'未发现数值偏差'}}</p>
          </article>
        </details>
      </template>
    </details>
  </div>
</template>
<script setup lang="ts">
import { ref } from 'vue'
import { api } from '../api/client'
type Measure={count:number;mean:number|null}
type Report={groups:{label:string;total:number;after:Measure;net:Measure}[];durations:Measure[];items:{id:number;day:string;code:string;name:string;plan:number|null;flags:string[];gaps:string[]}[]}
const report=ref<Report>(),error=ref(false)
function mean(r:Measure,u='%'){return r.mean===null?'—':r.mean.toFixed(2)+u+'（'+r.count+' 笔）'}
async function load(){error.value=false;try{report.value=(await api.get<Report>('/journal/discipline')).data}catch{error.value=true}}
function open(e:Event){if((e.target as HTMLDetailsElement).open&&!report.value)load()}
</script>
<style scoped src="../styles/decision.css"></style>
