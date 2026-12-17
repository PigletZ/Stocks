<template>
  <div class="desk" ref="desk">
    <PlanEditor v-if="editing!==null && board" :key="editing" :code="editing" :today="board.date"
      :history="board.history" :positions="board.items" @close="close" />
    <template v-else>
      <header>
        <div>
          <h2>持仓风险与计划</h2>
          <p v-if="board">{{board.date}} · {{board.as_of && timeOfDay(board.as_of)}} 核对 · {{board.period?board.period+' 分钟采样':'频率待核对'}}</p>
        </div>
        <div class="line">
          <button @click="load(true)" :disabled="busy">刷新</button>
          <button class="primary" @click="edit('')" :disabled="!board">新建计划</button>
        </div>
      </header>
      <p v-if="error" role="alert">{{error}}</p>
      <p v-if="busy" role="status">正在核对…</p>
      <p v-if="success" class="good" role="status">{{success}}</p>
      <template v-if="board && risk">
        <p v-if="!board.enabled || !board.include_holdings" class="warn">
          {{!board.enabled?'后台监控已关闭':'持仓监控未开启'}} · <RouterLink to="/notifications">检查监控设置</RouterLink>
        </p>
        <section class="priority">
          <div class="line">
            <h3>持仓核对</h3>
            <span>{{board.items.length}} 只</span>
            <button v-if="due" class="warn" @click="plansBox?.scrollIntoView()">到期或今日复核 {{due}} 份 ↓</button>
          </div>
          <p v-if="board.invalid.length || board.unmatched.length" role="alert">股数或台账待查 · {{[...board.invalid,...board.unmatched].join('、')}}</p>
          <div v-if="risk.reason" class="missing">
            <strong>仓位和压力测试待核对</strong>
            <p>{{risk.reason}}</p>
            <p>最近完整快照 · {{board.snapshot||'暂无'}} {{board.captured_time}}</p>
            <RouterLink v-if="board.items.length || board.unmatched.length" to="/review/journal?tab=trades&panel=snapshot">更新持仓截图 →</RouterLink>
            <RouterLink v-if="board.invalid.length || !board.items.length" to="/review/journal?tab=trades">核对交易台账 →</RouterLink>
          </div>
          <template v-else>
            <div class="metrics">
              <div><small>总仓位{{risk.estimated?' · 估算':''}}</small><b>{{pct(risk.total)}}</b></div>
              <div><small>最大持仓 · {{risk.largest}}</small><b>{{pct(risk.weight)}}</b></div>
              <div><small>最大已知行业 · {{risk.industry||'待核对'}}</small><b>{{pct(risk.industry_weight)}}</b></div>
            </div>
            <p>完整快照 {{board.snapshot}} {{board.captured_time}} {{risk.estimated?' · 按同步采样估算':''}}</p>
            <p v-if="risk.industry_missing">行业未识别的仓位 {{pct(risk.industry_missing)}}</p>
            <details>
              <summary>全仓压力测试</summary>
              <p>假设所有股票同时下跌，其他资产不变，不计费用。</p>
              <div class="metrics stress"><div v-for="v in risk.scenarios" :key="v.shock"><small>下跌 {{-v.shock}}%</small><b>账户 {{pct(v.impact)}}</b></div></div>
            </details>
          </template>
          <article v-for="{row:r,plan,signals} in positions" :key="r.code">
            <div class="line">
              <RouterLink :to="'/stock/'+r.code">{{r.name}} · {{r.code}}</RouterLink>
              <span>{{r.quantity}} 股</span>
              <button @click="edit(r.code)">{{r.plan?'查看计划':'制定计划'}}</button>
            </div>
            <p class="risk" v-if="r.deviations.length">{{r.deviations.join(' · ')}}</p>
            <p class="warn" v-if="r.gaps.length">{{r.gaps.join(' · ')}}</p>
            <p v-if="plan && plan.until>=board.date">#{{plan.id}} · {{planStatus(plan,board.date)}} · 失效条件 {{plan.invalidation}}</p>
            <p>{{r.state}}<template v-if="r.quote"> · {{clock(r.quote.time)}} {{r.quote.source}} {{r.quote.price}} 元</template>
              <template v-else-if="r.sample_time"> · 最近采样 {{timeOfDay(r.sample_time)}} {{r.price}} 元</template>
              <template v-else-if="r.closed"> · {{r.closed}} 收盘 {{r.close}} 元</template>
            </p>
            <p v-if="!risk.reason">{{r.estimate?'采样估算':'截图仓位'}} {{pct(r.estimate?.weight??r.weight)}}</p>
            <PlanComparison v-if="plan && plan.until>=board.date" :plan="plan" :price="r.quote?.price??null"
              :held="r.quantity" :weight="r.plan_weight" :evidence="r" />
            <details v-if="signals.length">
              <summary class="risk">其他风险 {{signals.length}} 项 · {{signals[0].name}}</summary>
              <p v-for="c in signals" :key="c.id">{{c.name}} · {{c.rule}} · {{clock(c.time)}}</p>
            </details>
          </article>
        </section>
        <section ref="plansBox">
          <h3>我的计划 · {{current.length}} 只</h3>
          <p>复核日当天仍有效。修订保留旧版，后补成交按实际成交时间核对。</p>
          <article v-for="p in current" :key="p.id">
            <div class="line">
              <RouterLink :to="'/stock/'+p.code">{{p.name||p.code}}</RouterLink>
              <span :class="{warn:!p.retired && p.until<=board.date}">{{planStatus(p,board.date)}}</span>
              <button @click="edit(p.code)">{{p.retired?'查看历史':'查看与修订'}}</button>
            </div>
            <p v-if="!p.retired">成立 · {{p.trigger}}</p>
          </article>
          <p v-if="!current.length">可从持仓、自选股或个股研究页开始记录第一份计划。</p>
        </section>
      </template>
      <DisciplinePanel :key="revision" />
    </template>
  </div>
</template>
<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api } from '../api/client'
import { clock, pct, planStatus, timeOfDay, type Plan, type Position } from './decision'
import DisciplinePanel from './DisciplinePanel.vue'
import PlanComparison from './PlanComparison.vue'
import PlanEditor from './PlanEditor.vue'

type Board = {
  date:string; as_of:string; enabled:boolean; include_holdings:boolean; period:number|null
  snapshot:string|null; captured_time:string|null; history:Plan[]; invalid:string[]; unmatched:string[]; items:Position[]
  exposure:{reason?:string;estimated?:boolean;total?:number;largest?:string;weight?:number
    industry?:string;industry_weight?:number;industry_missing?:number;scenarios:{shock:number;impact:number}[]}
}
const route=useRoute(), router=useRouter(), board=ref<Board>()
const busy=ref(false), error=ref(''), success=ref(''), editing=ref<string|null>(null), revision=ref(0)
const desk=ref<HTMLElement>(), plansBox=ref<HTMLElement>()
const risk=computed(()=>board.value?.exposure)
const latest=computed(()=>{
  const result = new Map<string,Plan>()
  for(const p of board.value?.history??[])if(!result.has(p.code))result.set(p.code,p)
  return result
})
const current=computed(()=>Array.from(latest.value.values()).sort((a,b)=>
  Number(a.retired)-Number(b.retired) || a.until.localeCompare(b.until)))
const due=computed(()=>current.value.filter(p=>!p.retired && p.until<=board.value!.date).length)
const positions=computed(()=>board.value?.items.map(row=>{
  const plan=row.plan?latest.value.get(row.code):undefined
  const signals=row.checks.filter(c=>c.active && !c.id.endsWith('-risk_plan_floor'))
  const priority=row.deviations.length || signals.length ? 3 : row.close_hit || row.sample_hit ? 2 : row.gaps.length ? 1 : 0
  return {row,plan,signals,priority}
}).sort((a,b)=>b.priority-a.priority)??[])

let timer:number, request:AbortController|undefined
function edit(code:string){
  request?.abort()
  busy.value=false
  success.value=''
  editing.value=code
}
async function close(message:string){
  editing.value=null
  success.value=message
  if(route.query.code)await router.replace({query:{...route.query,code:undefined}})
  await nextTick()
  desk.value?.scrollIntoView({block:'start'})
  if(message)await load(true)
}
async function load(manual=false){
  if(editing.value!==null || (request && !manual))return
  request?.abort()
  const controller=new AbortController()
  request=controller
  busy.value=manual
  try{
    const {data}=await api.get<Board>('/journal/cockpit',{signal:controller.signal})
    if(controller.signal.aborted)return
    board.value=data
    error.value=''
    if(manual)revision.value++
    if(route.query.code)openCode()
  }catch{
    if(!controller.signal.aborted)error.value='更新失败，请重试。已显示的数据可能已过期。'
  }finally{
    if(request===controller){request=undefined;busy.value=false}
  }
}
function openCode(){
  const code=route.query.code
  if(board.value && typeof code==='string' && /^\d{6}$/.test(code))edit(code)
  else editing.value=null
}
function refreshVisible(){if(!document.hidden)load()}
onMounted(()=>{
  load(true)
  timer=window.setInterval(refreshVisible,60000)
  document.addEventListener('visibilitychange',refreshVisible)
})
onUnmounted(()=>{
  request?.abort()
  window.clearInterval(timer)
  document.removeEventListener('visibilitychange',refreshVisible)
})
watch(()=>route.query.code,openCode)
</script>
<style scoped src="../styles/decision.css"></style>
<style scoped>
.desk {scroll-margin-top:110px}
.desk .missing {background:#162337; border-left:3px solid #edbc74; padding:10px 12px; border-radius:6px; margin-top:10px}
.desk .priority details {padding:6px 10px; background:#111f32}
.desk .priority article>.line a {font-weight:600}
.desk button {min-height:40px; cursor:pointer}
@media(max-width:680px){
  .desk button {min-height:44px; padding:6px 10px}
  .desk .line {gap:4px 8px}
  .desk header {gap:0 10px}
}
</style>
