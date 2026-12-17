<template>
  <section ref="box" class="plan-editor">
    <div class="line">
      <h3 v-if="draft">{{name}} · {{draft.code}}</h3>
      <h3 v-else>选择股票</h3>
      <button type="button" :disabled="saving" @click="cancel">返回</button>
    </div>
    <template v-if="!draft">
      <label>股票代码或名称
        <input v-model.trim="keyword" type="search" placeholder="输入简称或六位代码" maxlength="25" />
      </label>
      <p v-if="!keyword">{{positions.length?'从持仓选择':'输入股票简称或代码查找'}}</p>
      <p v-else-if="catalogFailed">股票目录未加载，可直接输入六位代码。</p>
      <p v-else-if="!catalog">正在查询股票目录…</p>
      <p v-else-if="!choices.length">没有匹配的股票，请核对名称或代码。</p>
      <div class="choices">
        <button v-for="c in choices" :key="c.code" @click="select(c.code)">
          {{c.name}} · {{c.code}} <span>{{history.some(p=>p.code===c.code)?'查看已有计划':'新建计划'}}</span>
        </button>
      </div>
    </template>
    <form v-else @submit.prevent="save(false)">
      <p v-if="last">#{{last.id}} · {{planStatus(last,today)}} · {{clock(last.saved)}} 保存</p>
      <p v-if="last?.retired" class="warn">上一版已结束。请核对沿用的条件，保存后才会重新生效。</p>
      <p v-if="held">现持 {{held.quantity}} 股
        <button v-if="held.reason && !draft.thesis" type="button" @click="draft.thesis=held.reason.slice(0,400)">带入买入备注</button>
      </p>
      <fieldset :disabled="saving">
        <label>复核日（含当日）
          <input v-model="draft.until" type="date" required :min="today" />
        </label>
        <label>关注理由与预期<textarea v-model="draft.thesis" required maxlength="400" rows="2" placeholder="为什么关注，预期出现什么变化" /></label>
        <label>成立条件<input v-model="draft.trigger" required maxlength="200" placeholder="哪些事实可以验证判断" /></label>
        <label>失效条件<input v-model="draft.invalidation" required maxlength="200" placeholder="出现什么情况需要重新评估" /></label>
        <h4>数值条件 · 选填</h4>
        <div class="fields">
          <label v-for="[key,label,unit] in limits" :key="key">{{label}}（{{unit}}）
            <input v-model.number="draft[key]" type="number" :inputmode="key==='max_shares'?'numeric':'decimal'"
              :min="key==='max_shares'?1:0.001" :max="key==='max_weight'?100:key==='max_shares'?1000000000:1000000" :step="key==='max_shares'?1:0.001" />
          </label>
        </div>
        <p v-if="!hasLimits" class="warn">仅填写文字时，成交会归入待人工复核。</p>
        <p>按未复权价核对，除权后请复核。纳入监控的持仓采样价或收盘价不高于失效价时触发提醒。系统不会下单。</p>
        <p v-if="error" role="alert">{{error}}</p>
        <div class="line">
          <button class="primary">{{saving?'提交中…':'保存新版本'}}</button>
          <button type="button" v-if="last && !last.retired" @click="save(true)">结束计划</button>
          <button type="button" @click="cancel">取消</button>
        </div>
      </fieldset>
    </form>
    <details v-if="versions.length">
      <summary>历史版本 · {{versions.length}}</summary>
      <article v-for="p in versions" :key="p.id">
        <strong>#{{p.id}} · {{clock(p.saved)}} · {{p.retired?'结束':'复核日 '+p.until}}</strong>
        <p>{{p.thesis}}</p><p>成立 · {{p.trigger}}</p><p>失效 · {{p.invalidation}}</p>
        <p><span v-for="[key,label,unit] in limits" :key="key">{{label}} {{p[key] == null ? '—' : p[key]+unit}}　</span></p>
      </article>
    </details>
  </section>
</template>

<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref } from 'vue'
import { onBeforeRouteLeave, onBeforeRouteUpdate } from 'vue-router'
import { api, fetchHoldingStockCatalog } from '../api/client'
import { clock, limits, planStatus, type Plan, type Position } from './decision'

type Stock = {code:string; name:string}
type Draft = Omit<Plan,'id'|'saved'|'retired'|'name'> & {previous:number}
const props = defineProps<{code:string; history:Plan[]; today:string; positions:Position[]}>()
const emit = defineEmits<{close:[message:string]}>()
const draft=ref<Draft>(), baseline=ref(''), saving=ref(false), error=ref(''), box=ref<HTMLElement>()
const keyword=ref(''), catalog=ref<Stock[]>(), catalogFailed=ref(false)
const controller=new AbortController()
const choices=computed<Stock[]>(()=>{
  const search=keyword.value.toUpperCase()
  if(!search)return props.positions
  if(!catalog.value)return catalogFailed.value && /^\d{6}$/.test(search)?[{code:search,name:'按代码填写'}]:[]
  return catalog.value.filter(s=>s.code.includes(search)||s.name.toUpperCase().includes(search)).slice(0,8)
})
const versions=computed(()=>props.history.filter(p=>p.code===draft.value?.code))
const last=computed(()=>versions.value[0])
const held=computed(()=>props.positions.find(p=>p.code===draft.value?.code))
const name=computed(()=>held.value?.name || last.value?.name || catalog.value?.find(s=>s.code===draft.value?.code)?.name || '交易计划')
const hasLimits=computed(()=>limits.some(([key])=>!!draft.value?.[key]))
const dirty=computed(()=>draft.value && JSON.stringify(draft.value)!==baseline.value)
function select(code:string){
  const p=props.history.find(p=>p.code===code)
  draft.value={code,previous:p?.id||0,until:p && !p.retired && p.until>=props.today?p.until:'',
    thesis:p?.thesis||'',trigger:p?.trigger||'',invalidation:p?.invalidation||'',
    ceiling:p?.ceiling??null,floor:p?.floor??null,max_shares:p?.max_shares??null,max_weight:p?.max_weight??null}
  baseline.value=JSON.stringify(draft.value)
  nextTick(()=>box.value?.scrollIntoView({block:'start'}))
}
function mayLeave(){
  return !saving.value && (!dirty.value || confirm('还有未保存的修改，确认离开并放弃修改？'))
}
function cancel(){if(mayLeave())emit('close','')}
function guard(e:BeforeUnloadEvent){if(dirty.value){e.preventDefault(); e.returnValue=true}}
onBeforeRouteLeave(mayLeave)
onBeforeRouteUpdate((to,from)=> (to.query.tab===from.query.tab && to.query.code===from.query.code) || mayLeave())
onMounted(async()=>{
  window.addEventListener('beforeunload',guard)
  if(props.code)select(props.code)
  else box.value?.scrollIntoView({block:'start'})
  if(held.value || last.value)return
  try{catalog.value=await fetchHoldingStockCatalog(controller.signal)}
  catch{catalogFailed.value=true}
})
onUnmounted(()=>{controller.abort(); window.removeEventListener('beforeunload',guard)})
async function save(retire:boolean){
  const p=draft.value
  if(!p||saving.value)return
  if(retire && !confirm('结束已保存的计划？未保存的修改会丢弃，历史版本保留。'))return
  const data={...p}
  for(const [key] of limits)data[key]=p[key]==null||String(p[key])===''?null:Number(p[key])
  if(!retire && data.floor && data.ceiling && data.floor>=data.ceiling){
    error.value='失效价应低于买入上限'
    return
  }
  saving.value=true
  error.value=''
  try{
    if(retire)await api.post('/journal/plans/retire',{previous:p.previous,code:p.code})
    else await api.post('/journal/plans',data)
    baseline.value=JSON.stringify(p)
    saving.value=false
    emit('close',retire?'计划已结束':'新版本已保存')
  }catch(e:any){
    const msg=e.response?.data?.detail
    error.value=typeof msg==='string'?msg:'保存未成功，请核对文字、日期和数值'
  }finally{saving.value=false}
}
</script>
<style scoped src="../styles/decision.css"></style>
<style scoped>
.plan-editor {max-width:750px; margin-inline:auto}
.plan-editor h3 {margin-right:auto}
.plan-editor h4 {margin:14px 0 2px}
.plan-editor fieldset {min-width:0; margin:0; padding:0; border:0}
.choices {display:grid; gap:6px}
.choices button {text-align:left; min-height:44px}
.choices span {float:right; color:#72dccb}
@media(max-width:680px){
  .plan-editor input,.plan-editor textarea {font-size:16px; min-height:44px; box-sizing:border-box}
  .plan-editor button {min-height:44px}
  .plan-editor input[type=date] {display:block; appearance:none; text-align:left}
}
</style>
