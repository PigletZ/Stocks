<template>
  <div class="desk">
    <header>
      <div><h2>持仓风险与计划</h2>
        <p v-if="board">{{ board.date }} · {{ !board.enabled?'监控已关闭':board.period?board.period+' 分钟采样':'频率待核对' }} · 最近完整快照 {{board.snapshot||'缺失'}}</p>
      </div>
      <div class="line"><button @click="load" :disabled="busy">刷新</button>
      <button class="primary" @click="edit('')" :disabled="!board || busy">新建计划</button></div>
    </header>
    <p v-if="error" role="alert">{{error}}</p>
    <p v-if="busy" role="status">正在核对…</p>
    <template v-if="board && risk">
      <section>
        <div class="metrics">
          <div><small>总仓位{{risk.estimated?' · 估算':''}}</small><b>{{pct(risk.total)}}</b></div>
          <div><small>最大持仓 · {{risk.largest||'待核对'}}</small><b>{{pct(risk.weight)}}</b></div>
          <div><small>最大已知行业 · {{risk.industry||'待核对'}}</small><b>{{pct(risk.industry_weight)}}</b></div>
        </div>
        <p v-if="risk.industry_missing">行业未识别的仓位 {{pct(risk.industry_missing)}}</p>
        <p v-if="risk.reason">{{risk.reason}}。<RouterLink to="/review/journal?tab=positions">核对持仓</RouterLink></p>
        <template v-else>
          <p>全仓压力测试 · 其他资产不变，按{{risk.estimated?'同一时点采样估算':'当日快照'}}，不计费用。</p>
          <div class="metrics stress"><div v-for="v in risk.scenarios" :key="v.shock"><small>股票一起下跌 {{-v.shock}}%</small><b>账户 {{pct(v.impact)}}</b></div></div>
        </template>
        <p role="alert" v-if="board.invalid.length || board.unmatched.length">股数或台账待查 · {{[...board.invalid,...board.unmatched].join('、')}}</p>
        <article v-for="r in board.items" :key="r.code">
          <div class="line">
            <RouterLink :to="'/stock/'+r.code">{{r.name}} · {{r.code}}</RouterLink>
            <span>{{r.quantity}} 股 · {{r.estimate?'估算':''}}{{pct(r.estimate?.weight??r.weight)}}</span>
            <button @click="edit(r.code)">{{r.plan?'查看计划':'制定计划'}}</button>
          </div>
          <p>{{r.state}}<template v-if="r.sample_time"> · {{clock(r.sample_time)}} · {{r.age}} 分钟前 · {{r.price}} 元</template><template v-else-if="r.closed"> · {{r.closed}} 收盘 {{r.close}} 元</template></p>
          <p class="warn" v-if="r.deviations.length">{{r.deviations.join(' · ')}}</p>
          <p v-for="c in r.checks.filter(c=>c.active)" :key="c.id" class="risk">{{c.name}} · {{c.rule}} · {{clock(c.time)}}</p>
        </article>
        <p v-if="!board.items.length">暂未查到有效持仓，仍可为关注股制定计划。</p>
      </section>
      <section>
        <h3>我的计划</h3>
        <p>保存后生效，修改会保留旧版本。补录的历史买入只关联成交前的版本。仅已纳入持仓监控的股票会按采样和收盘价检查失效价。</p>
        <div class="line" v-for="p in current" :key="p.id">
          <RouterLink :to="'/stock/'+p.code">{{p.code}}</RouterLink>
          <span>{{p.retired?'已结束':p.until<board.date?'已到期':'复核 '+p.until}}</span>
          <button @click="edit(p.code)">查看与修订</button>
        </div>
        <p v-if="!current.length">从上方持仓或个股研究页开始记录第一份计划。</p>
      </section>
      <section v-if="draft" ref="editor">
        <h3>{{draft.previous?'修订或重新制定':'新建'}}计划</h3>
        <form @submit.prevent="save(false)">
          <div class="fields">
            <label>股票代码<input v-model.trim="draft.code" required inputmode="numeric" maxlength="6" pattern="[0-9]{6}" :readonly="locked" placeholder="六位代码" /></label>
            <label>复核日（含当日）<input v-model="draft.until" type="date" required :min="board.date" /></label>
          </div>
          <label>关注理由与预期<textarea v-model.trim="draft.thesis" required maxlength="400" rows="2" /></label>
          <label>成立条件<input v-model.trim="draft.trigger" required maxlength="200" /></label>
          <label>失效条件<input v-model.trim="draft.invalidation" required maxlength="200" /></label>
          <p>以下数值选填，价格为未复权价。失效价按小于或等于判断，除权后请复核。文字由本人复核，系统不会下单。</p>
          <div class="fields">
            <label v-for="[key,label] in limits" :key="key">{{label}}<input v-model.number="draft[key]" type="number" :inputmode="key==='max_shares'?'numeric':'decimal'" :min="key==='max_shares'?1:0.001" :max="key==='max_weight'?100:undefined" :step="key==='max_shares'?1:0.001" /></label>
          </div>
          <p v-if="editError" role="alert">{{editError}}</p>
          <div class="line">
            <button class="primary" :disabled="busy">保存新版本</button>
            <button type="button" v-if="draft.previous && !versions[0]?.retired" :disabled="busy" @click="save(true)">结束计划</button>
            <button type="button" @click="draft=null" :disabled="busy">取消</button>
          </div>
        </form>
        <details v-if="versions.length">
          <summary>历史版本 · {{versions.length}}</summary>
          <article v-for="p in versions" :key="p.id">
            <strong>#{{p.id}} · {{clock(p.saved)}} · {{p.retired?'结束':'复核日 '+p.until}}</strong>
            <p>{{p.thesis}}</p><p>成立 · {{p.trigger}}</p><p>失效 · {{p.invalidation}}</p>
            <p><span v-for="[key,label] in limits" :key="key">{{label}} {{p[key]??'—'}}　</span></p>
          </article>
        </details>
      </section>
    </template>
    <p role="status" v-if="success">{{success}}</p>
    <DisciplinePanel :key="revision" />
  </div>
</template>
<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { api, type HoldingRiskRow } from '../api/client'
import DisciplinePanel from './DisciplinePanel.vue'
const limits=[['ceiling','买入上限（元）'],['floor','失效价（元）'],['max_shares','最多持有（股）'],['max_weight','最高仓位（%）']] as const
type Plan={id:number;saved:string;retired:boolean;code:string;thesis:string;trigger:string;invalidation:string;until:string}
  & Record<typeof limits[number][0],number|null>
type Draft=Omit<Plan,'id'|'saved'|'retired'> & {previous:number}
type Board={date:string;enabled:boolean;period:number|null;snapshot:string|null;history:Plan[];invalid:string[];unmatched:string[]
  items:(HoldingRiskRow & {age?:number;plan:number|null;deviations:string[]})[]
  exposure:{reason?:string;estimated?:boolean;total?:number;largest?:string;weight?:number;industry?:string;industry_weight?:number;industry_missing?:number;scenarios:{shock:number;impact:number}[]}}
const route=useRoute(),board=ref<Board>(),busy=ref(false),error=ref(''),success=ref(''),editError=ref('')
const draft=ref<Draft|null>(null),locked=ref(false),editor=ref<HTMLElement>(),revision=ref(0)
const risk=computed(()=>board.value?.exposure)
const current=computed(()=>board.value?.history.filter((p,i,a)=>a.findIndex(v=>v.code===p.code)===i)??[])
const versions=computed(()=>board.value?.history.filter(p=>p.code===draft.value?.code)??[])
const pct=(v?:number|null)=>v==null?'—':v.toFixed(2)+'%'
const clock=(v:string)=>new Date(v).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false})
function edit(code:string){
  if(!board.value)return
  const p=current.value.find(p=>p.code===code)
  locked.value=!!code
  success.value=editError.value=''
  draft.value={code,previous:p?.id||0,until:p?.until||'',thesis:p?.thesis||'',trigger:p?.trigger||'',invalidation:p?.invalidation||'',
    ceiling:p?.ceiling??null,floor:p?.floor??null,max_shares:p?.max_shares??null,max_weight:p?.max_weight??null}
  nextTick(()=>editor.value?.scrollIntoView({block:'start'}))
}
async function load(){
  busy.value=true;error.value=''
  try{board.value=(await api.get<Board>('/journal/cockpit')).data;revision.value++}
  catch{error.value='更新失败，请重试。已显示的数据可能已过期。'}
  finally{busy.value=false}
}
async function save(retire:boolean){
  const p=draft.value
  if(!p||busy.value)return
  if(!p.previous && versions.value.length){editError.value='已有同股计划，请从我的计划打开最新版本。';return}
  if(retire&&!confirm('结束这份计划？历史版本保留。'))return
  busy.value=true;editError.value=''
  const data={...p}
  for(const [key] of limits)data[key]=p[key]==null||String(p[key])===''?null:Number(p[key])
  try{
    if(retire)await api.post('/journal/plans/retire',{previous:p.previous,code:p.code})
    else await api.post('/journal/plans',data)
    draft.value=null;success.value=retire?'计划已结束':'新版本已保存'
    await load()
  }catch(e:any){const msg=e.response?.data?.detail;editError.value=typeof msg==='string'?msg:'保存未成功，请核对日期和数值'}
  finally{busy.value=false}
}
function openCode(){if(typeof route.query.code==='string' && /^\d{6}$/.test(route.query.code))edit(route.query.code)}
onMounted(async()=>{await load();openCode()})
watch(()=>route.query.code,openCode)
</script>
<style scoped src="../styles/decision.css"></style>
