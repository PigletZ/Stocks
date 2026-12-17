<template>
  <div class="desk">
    <details @toggle="opened">
      <summary>个股研究 · 量价、估值与财报风险</summary>
      <p>只读现有缓存，各项使用最近可用日期，与上方 K 线回放日期独立。</p>
      <p v-if="loading">核对中…</p>
      <template v-else>
        <article>
          <h3>短线量价 · {{short?.date||'待补'}}</h3>
          <p>{{day?states[day.state]:'暂无诊断'}} {{day?.scope_issue}}</p>
          <p v-if="passed.length" class="good">符合 · {{passed.join('、')}}</p>
          <p v-if="failed.length" class="warn">未通过 · {{failed.join('、')}}</p>
          <p v-if="short?.index_confirmation">{{short.index_confirmation.name}} · {{short.index_confirmation.status==='aligned'?'指数共振':short.index_confirmation.status==='inactive'?'未共振':'资料不齐'}}</p>
        </article>
        <article>
          <h3>价值观察 · {{value?.date||'待补'}}</h3>
          <template v-if="value?.status==='ready'">
            <p>{{value.listed?'入榜 · 第 '+value.rank+' 名':'未入榜'}} · {{value.reason}}</p>
            <p v-if="value.metrics.discount!=null">同业折价 {{(value.metrics.discount*100).toFixed(2)}}%</p>
            <p class="warn" v-for="c in value.checks.filter(c=>c.passed!==true)" :key="c.label">{{c.label}} · {{c.passed===false?'未通过':'资料待补'}}</p>
          </template>
          <p v-else>暂无估值快照</p>
        </article>
        <article v-if="fin">
          <h3>财报披露与反例 · {{fin.period||'待补'}}</h3>
          <p v-if="fin.positive.length" class="good">{{fin.positive.join(' · ')}}</p>
          <p v-for="m in fin.negative" :key="m" class="risk">{{m}}</p>
          <p v-for="m in fin.missing" :key="m" class="warn">{{m}}</p>
          <p v-for="r in fin.events" :key="r.day+r.period">{{r.day}} 披露 · {{r.period}} 财报</p>
          <p>仅含本地财报的实际公告日期。财务指标采用累计值，银行等特殊行业需另行核对。</p>
        </article>
        <p v-if="error" role="alert">部分资料加载失败 <button @click="load">重试</button></p>
      </template>
      <div class="line">
        <RouterLink :to="'/review/journal?tab=plans&code='+code">查看或制定计划 →</RouterLink>
        <RouterLink to="/strategies">策略验证 →</RouterLink>
      </div>
    </details>
  </div>
</template>
<script setup lang="ts">
import { computed,ref,onUnmounted } from 'vue'
import {api,fetchStrategyDiagnosis,fetchValueDiagnosis,type ValueDiagnosis,type StrategyDiagnosis,type StrategyCheck} from '../api/client'
const props=defineProps<{code:string}>()
const states={candidate:'符合正式规则',near:'临界观察',extended:'高位延续',not_matched:'未达标',data_missing:'资料不齐',out_of_universe:'范围之外'}
const checks:Record<StrategyCheck,string>={daily_change:'涨幅',breakout:'突破',amount:'成交额',relative_amount:'放量',average_distance:'均线距离'}
const short=ref<StrategyDiagnosis>(),value=ref<ValueDiagnosis>()
const fin=ref<{period:string|null;positive:string[];negative:string[];missing:string[];events:{day:string;period:string}[]}>()
const loading=ref(false),error=ref(false),request=new AbortController()
const day=computed(()=>short.value?.history.find(r=>r.date===short.value?.date))
function list(flag:boolean){return (Object.keys(checks) as StrategyCheck[]).filter(k=>day.value?.checks?.[k]===flag).map(k=>checks[k])}
const passed=computed(()=>list(true)),failed=computed(()=>list(false))
function opened(e:Event){if((e.target as HTMLDetailsElement).open&&!loading.value&&!fin.value)load()}
async function load(){
  loading.value=true;error.value=false
  const signal=request.signal
  const results=await Promise.allSettled([
    fetchStrategyDiagnosis(props.code,undefined,signal).then(r=>short.value=r),
    fetchValueDiagnosis(props.code,undefined,signal).then(r=>value.value=r),
    api.get('/journal/research/'+props.code,{signal}).then(r=>fin.value=r.data)
  ])
  error.value=results.some(r=>r.status==='rejected');loading.value=false
}
onUnmounted(()=>request.abort())
</script>
<style scoped src="../styles/decision.css"></style>
<style scoped>
@media(max-width:820px){.desk{margin:10px}}
</style>
