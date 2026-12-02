<template>
  <section class="verification-history">
    <button @click="toggle">{{ open?'收起验证历史':'查看验证修改历史' }}</button>
    <template v-if="open">
      <p>升级起保留每次保存。升级前仅有当时仍留存的版本，更早被覆盖的内容无法还原；按所选日期限制查看。</p>
      <p v-if="loading">正在读取…</p><p v-if="error" role="alert">{{ error }}</p>
      <template v-if="data&&!loading">
        <article v-for="row in data.items" :key="row.id"><strong>{{ row.verdict }}</strong> · 验证所属 {{ row.date }}<small>实际保存 {{ time(row.updated_at) }}{{ row.legacy?' · 升级时留存版本':'' }}</small><p>{{ row.explanation }}</p></article>
        <p v-if="!data.items.length">所选日期前暂无已留存版本。</p>
        <div v-if="data.pages>1"><button :disabled="data.page<=1" @click="load(data.page-1)">上一页</button><span> {{ data.page }} / {{ data.pages }} · {{ data.total }} 条 </span><button :disabled="data.page>=data.pages" @click="load(data.page+1)">下一页</button></div>
      </template>
    </template>
  </section>
</template>
<script setup lang="ts">
import {onUnmounted,ref,watch} from 'vue'
import {fetchVerificationHistory,type VerificationVersion} from '../../api/client'
import {createLatestLoader} from '../../utils/latestLoader'
const props=defineProps<{id:number;date:string}>()
const open=ref(false),loading=ref(false),error=ref(''),data=ref<{items:VerificationVersion[];page:number;pages:number;total:number}|null>(null)
const loader=createLatestLoader<NonNullable<typeof data.value>>({pending:v=>loading.value=v,resolve:v=>data.value=v,reject:()=>{data.value=null;error.value='验证历史读取失败，请收起后重试。'}})
function load(page=1){error.value='';loader.load(signal=>fetchVerificationHistory(props.id,props.date,page,signal))}
function toggle(){open.value=!open.value;if(open.value)load();else loader.cancel()}
function time(value:string){return new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Shanghai',dateStyle:'medium',timeStyle:'medium'}).format(new Date(value))}
watch(()=>[props.id,props.date],()=>{loader.cancel();open.value=false;data.value=null;error.value=''})
onUnmounted(()=>loader.dispose())
</script>
<style scoped>
.verification-history{margin:14px 0}p,small{color:#a5b4c8;font-size:12px;line-height:1.8;overflow-wrap:anywhere}small{display:block}article{padding:12px;margin-top:10px;background:#102137;border:1px solid #30425b;border-radius:6px}button{padding:7px 10px;background:#172338;color:#d5dfed;border:1px solid #384c68;border-radius:6px;cursor:pointer}button:disabled{opacity:.45}
</style>
