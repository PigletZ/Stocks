<template>
  <section class="revisions">
    <header><div><h2>数据修订对比</h2><p>查看哪些源字段变了，再决定是否重查原来的判断。</p></div><button :disabled="loading" @click="load(page)">{{ loading ? '读取中…' : '刷新修订记录' }}</button></header>
    <p class="scope">仅记录本功能启用后已入库记录的更新；首次入库、同值重复采集不算修订，未保存的旧版本无法倒推。ETF 日线以后台核对入库版本为准；游资和宽基披露仍在各自模块查看原始批次。</p>
    <form @submit.prevent="load(1)" class="filters">
      <label>截至日期<input type="date" v-model="asOf" :max="today" required @change="load(1)" /></label>
      <label>发现窗口<select v-model.number="days" @change="load(1)"><option :value="7">近 7 天</option><option :value="30">近 30 天</option><option :value="90">近 90 天</option><option :value="365">近一年</option></select></label>
      <label>数据类型<select v-model="source" @change="load(1)"><option value="">全部类型</option><option v-for="item in data?.sources || []" :key="item.key" :value="item.key">{{ item.label }}</option></select></label>
      <label>证券／对象<input v-model.trim="subject" maxlength="20" placeholder="如 600519；市场填 market" /></label>
      <label>数据所属日期<input type="date" v-model="businessDate" :max="asOf" @change="load(1)" /></label>
      <button type="submit" :disabled="loading">筛选</button>
    </form>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <p v-if="data" class="count">截至 {{ data.as_of }}，近 {{ data.days }} 天发现 {{ data.total }} 次修订。日期筛选按发现时间计算，数据所属日期另列。</p>
    <p v-if="data && !data.items.length" class="empty">此范围内尚无修订记录。没有记录不代表源数据从未更正。</p>
    <div v-if="data?.items.length" class="table-scroll"><table><thead><tr><th>发现时间 / 数据日期</th><th>数据与对象</th><th>变化概览</th><th>操作</th></tr></thead><tbody><tr v-for="row in data.items" :key="row.id" :class="{selected:selectedId===row.id}"><td>{{ time(row.captured_at) }}<small>所属 {{ row.business_date }}</small></td><td>{{ row.source_label }}<small>{{ row.subject }}</small></td><td><b>{{ row.changed_fields }} 个字段</b><small v-for="change in row.changes" :key="change.field">{{ change.label }}：{{ value(change.before) }} → {{ value(change.after) }}</small><small v-if="row.changed_fields>row.changes.length">其余字段见详情</small></td><td><button :aria-expanded="selectedId===row.id" @click="open(row.id)">查看变化与关联</button></td></tr></tbody></table></div>
    <div v-if="data?.total" class="pagination"><button :disabled="loading || page<=1" @click="load(page-1)">上一页</button><span>{{ page }} / {{ Math.max(1,Math.ceil(data.total/data.page_size)) }}</span><button :disabled="loading || page*data.page_size>=data.total" @click="load(page+1)">下一页</button></div>
    <p v-if="detailLoading" role="status">正在读取原始修订及关联记录…</p><p v-if="detailError" class="error" role="alert">{{ detailError }}</p>
    <section v-if="detail" ref="detailPanel" class="revision-detail">
      <header><div><h3>{{ detail.source_label }} · {{ detail.subject }} · {{ detail.business_date }}</h3><p>发现于 {{ time(detail.captured_at) }}；这是本地发现时间，不冒充上游公告或更正时间。</p></div><button @click="close">收起详情</button></header>
      <p class="impact">{{ detail.impact }}</p>
      <div class="table-scroll"><table><thead><tr><th>字段</th><th>原值</th><th>新值</th></tr></thead><tbody><tr v-for="change in detail.changes" :key="change.field"><td>{{ change.label }}<small>{{ change.field }} · {{ change.kind==='added'?'新增字段':change.kind==='removed'?'移除字段':'字段更改' }}</small></td><td>{{ value(change.before) }}</td><td>{{ value(change.after) }}</td></tr></tbody></table></div>
      <h3>可能需要重新核对</h3><p>{{ detail.related.note }}</p>
      <ul><li v-for="item in detail.related.observations" :key="'observation'+item.id"><router-link :to="{path:'/review',query:{date:asOf,observation:item.id}}">{{ item.date }} 的关注 · {{ item.reason }}</router-link></li><li v-for="item in detail.related.events" :key="'event'+item.id"><router-link :to="{path:'/',query:{tab:'short-term',date:item.date,event:item.id,mode:item.mode}}">{{ item.date }} 的原始触发 · {{ item.title }}</router-link></li></ul>
      <p v-if="!detail.related.observations.length && !detail.related.events.length">未找到可直接关联的关注或触发；仍可按上方影响范围核对指标。</p><p v-if="detail.related.truncated">关联记录仅展示各类最近 20 条。</p>
    </section>
  </section>
</template>
<script setup lang="ts">
import { nextTick,onMounted,onUnmounted,ref } from 'vue'
import { useRoute } from 'vue-router'
import { fetchDataRevisions,fetchDataRevision,type DataRevisionList,type DataRevisionDetail } from '../../api/client'
import { createLatestLoader } from '../../utils/latestLoader'
const route=useRoute(),today=new Date().toLocaleDateString('sv-SE',{timeZone:'Asia/Shanghai'})
const asOf=ref(typeof route.query.as_of==='string'?route.query.as_of:today),days=ref(30),source=ref(typeof route.query.source==='string'?route.query.source:''),subject=ref(typeof route.query.subject==='string'?route.query.subject:''),businessDate=ref(''),page=ref(1)
const data=ref<DataRevisionList|null>(null),detail=ref<DataRevisionDetail|null>(null),selectedId=ref(0),loading=ref(false),detailLoading=ref(false),error=ref(''),detailError=ref('')
const detailPanel=ref<HTMLElement|null>(null)
const message=(e:any)=>typeof e?.response?.data?.detail==='string'?e.response.data.detail:'暂未读取成功，请重试。'
const listLoader=createLatestLoader<DataRevisionList>({pending:value=>loading.value=value,resolve:value=>{data.value=value;page.value=value.page},reject:e=>{data.value=null;error.value=message(e)}})
const detailLoader=createLatestLoader<DataRevisionDetail>({pending:value=>detailLoading.value=value,resolve:value=>{detail.value=value;nextTick(()=>detailPanel.value?.scrollIntoView({block:'start'}))},reject:e=>detailError.value=message(e)})
function close(){detailLoader.cancel();detail.value=null;selectedId.value=0;detailError.value=''}
async function load(next=1){close();error.value='';await listLoader.load(signal=>fetchDataRevisions({as_of:asOf.value,days:days.value,source:source.value||undefined,subject:subject.value||undefined,business_date:businessDate.value||undefined,page:next},signal))}
async function open(id:number){close();selectedId.value=id;await detailLoader.load(signal=>fetchDataRevision(id,asOf.value,signal))}
function time(input:string){return new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit',hour12:false}).format(new Date(input))}
function value(input:unknown):string{if(input==null)return '—';if(typeof input==='number')return input.toLocaleString('zh-CN',{maximumFractionDigits:10});return typeof input==='object'?JSON.stringify(input):String(input)}
onMounted(async()=>{await load();const id=Number(route.query.revision);if(Number.isInteger(id)&&id>0)open(id)})
onUnmounted(()=>{listLoader.dispose();detailLoader.dispose()})
</script>
<style scoped>
.revisions { min-width:0; padding:22px; background:#111827; border:1px solid #29364a; border-radius:12px; }header { display:flex; flex-wrap:wrap; justify-content:space-between; align-items:flex-start; gap:14px; }h2,h3 { color:#e2e8f0; font-size:16px; margin:0 0 10px; }h3 { margin-top:18px; font-size:14px; }p,small { color:#9cacc2; font-size:12px; line-height:1.8; }.scope,.impact { padding:12px; background:#17253c; color:#bed2ed; border-radius:8px; }.filters { display:flex; flex-wrap:wrap; align-items:end; gap:12px; margin:18px 0; }label { display:flex; flex-direction:column; gap:7px; font-size:12px; color:#b3c1d6; }input,select,button { color:#e2e8f0; background:#1d2a3d; border:1px solid #3c4d65; border-radius:6px; padding:8px 10px; font-size:12px; }button { cursor:pointer; }button:disabled { opacity:.45; cursor:default; }.table-scroll { min-width:0; overflow-x:auto; }table { width:100%; border-collapse:collapse; font-size:12px; }th,td { text-align:left; border-bottom:1px solid #29364a; padding:12px 10px; color:#c9d4e4; vertical-align:top; font-variant-numeric:tabular-nums; overflow-wrap:anywhere; }th { font-weight:400; color:#9cacc2; }.revisions> .table-scroll td:first-child { min-width:160px; }.selected { background:#16243a; }small { display:block; }td button { white-space:nowrap; }.pagination { display:flex; align-items:center; justify-content:flex-end; gap:12px; margin:18px 0; font-size:12px; color:#a4b3c9; }.revision-detail { border-top:1px solid #364c6b; margin-top:20px; padding-top:20px; }.revision-detail table { table-layout:fixed; }.revision-detail td { white-space:pre-wrap; }.error { color:#fca5a5; }li { font-size:12px; line-height:2; }a { color:#93c5fd; }.empty { padding:28px 0; text-align:center; }
</style>
