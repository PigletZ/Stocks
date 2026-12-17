<template>
  <div class="desk">
    <details>
      <summary>我的复盘 · {{day}}
        <span v-if="data">　成交 {{data.trades.length}} 笔 · 持仓提醒 {{data.triggers.length}} 条</span>
        <span v-else>　{{error?'待核对':'正在汇总'}}</span>
      </summary>
      <p v-if="error" role="alert">{{error}} <button @click="load">重试</button></p>
      <template v-if="data">
        <div class="metrics">
          <div><small>账户日盈亏</small><b>{{fmt(data.account,' 元')}}</b></div>
          <div><small>市场涨 / 跌</small><b>{{data.market?data.market.up+' / '+data.market.down:'—'}}</b></div>
          <div><small>涨停 / 跌停</small><b>{{data.market?data.market.limit_up+' / '+data.market.limit_down:'—'}}</b></div>
        </div>
        <p v-if="data.account==null">账户缺相邻收盘资产或净转入。<RouterLink to="/review/journal?tab=returns">核对账户收益</RouterLink></p>
        <p v-else>日收益 {{fmt(data.change,'%')}}</p>
        <p v-if="data.industry?.length">行业涨幅前列　<span v-for="r in data.industry" :key="r.name">{{r.name}} {{fmt(r.move,'%')}}　</span></p>
        <article v-if="data.contributions.length">
          <h3>个股盈亏变化</h3>
          <p>用台账累计盈亏较上一个交易日的变化估算，未自动核对分红及股本变动。</p>
          <div class="line" v-for="r in data.contributions" :key="r.code">
            <RouterLink :to="'/stock/'+r.code">{{r.name||r.code}}</RouterLink>
            <span>{{fmt(r.pnl,' 元')}} {{r.estimated?' · 含估算或历史费用':''}}</span>
          </div>
        </article>
        <article>
          <h3>操作与风险</h3>
          <p v-if="!data.trades.length">最近 200 笔成交中无当日记录。</p>
          <div class="line" v-for="(r,i) in data.trades" :key="i">
            <RouterLink :to="'/stock/'+r.code">{{r.name||r.code}}</RouterLink>
            <span>{{timeOfDay(r.traded_at)}} · {{r.side==='buy'?'买入':'卖出'}}</span>
            <span v-if="r.side==='buy'" :class="{warn:r.flags.length||r.gaps.length}">{{[...r.flags,...r.gaps].join(' · ')||'未发现数值偏差'}}</span>
            <RouterLink v-if="r.side==='buy' && r.id" :to="'/review/journal?tab=analysis&trade='+r.id">复查这笔 →</RouterLink>
          </div>
          <p v-if="data.invalid.length" class="warn">台账股数异常 · {{data.invalid.join('、')}}</p>
          <p class="risk" v-for="(item,i) in data.triggers.slice(0,6)" :key="i">{{item}}</p>
          <RouterLink to="/notifications">查看提醒中心</RouterLink>
        </article>
        <article v-if="data.disclosures?.length">
          <h3>自选与持仓 · 当日财报披露</h3>
          <p v-for="r in data.disclosures" :key="r.code+r.period"><RouterLink :to="'/stock/'+r.code">{{r.code}}</RouterLink> {{r.period}} · {{r.tables.join('、')}}</p>
        </article>
        <article>
          <h3>前一交易日短线前 5 · 当日涨跌</h3>
          <p>按当日日行情涨跌幅展示，未扣交易费用。</p>
          <div class="line" v-for="r in data.prior" :key="r.code">
            <RouterLink :to="'/stock/'+r.code">{{r.name}}</RouterLink><span>{{fmt(r.move,'%')}}</span>
          </div>
          <p v-if="!data.prior?.length">{{empty(data.prior)}}</p>
        </article>
        <article>
          <h3>收盘后关注 · 各列前 5</h3>
          <p>短线正式榜　<RouterLink v-for="r in data.short" :key="r.code" :to="'/stock/'+r.code">{{r.name}}　</RouterLink>{{empty(data.short)}}</p>
          <p>价值修复启动或确认{{data.recovered?'（补跑）':''}}　<RouterLink v-for="r in data.value" :key="r.code" :to="'/stock/'+r.code">{{r.name}}　</RouterLink>{{empty(data.value)}}</p>
        </article>
        <article>
          <h3>下个交易日优先核对</h3>
          <p v-if="!data.follow.length">未找到当日台账持仓或有效计划。</p>
          <p v-for="r in data.follow" :key="r.code">
            <RouterLink :to="'/stock/'+r.code">{{r.code}}</RouterLink>
            {{r.held?'持仓':'计划'}}　<span class="warn">{{r.reasons.join(' · ')}}</span>
            <span v-if="r.watch">　失效条件 · {{r.watch}}</span>
          </p>
          <RouterLink to="/review/journal?tab=plans">查看当前风险与计划 →</RouterLink>
        </article>
        <p>按本地记录自动汇总，包含后来补录的交易及行情修订。计划仅取当日结束前的版本，短线与价值各用当日首次归档。</p>
      </template>
    </details>
  </div>
</template>
<script setup lang="ts">
import { ref,onMounted,onUnmounted } from 'vue'
import { api } from '../api/client'
import { timeOfDay } from './decision'
type SymbolRow={code:string;name:string}
type Brief={
  disclosures:{code:string;period:string;tables:string[]}[];prior:(SymbolRow&{move:number|null})[]|null;industry:{name:string;move:number}[]
  market:{up:number;down:number;limit_up:number;limit_down:number}|null; account:number|null;change:number|null
  contributions:(SymbolRow&{estimated:boolean;pnl:number|null})[];triggers:string[];invalid:string[]
  trades:(SymbolRow&{id:number;traded_at:string;side:string;flags:string[];gaps:string[]})[];short:SymbolRow[]|null;value:SymbolRow[]|null;recovered:boolean
  follow:{code:string;held:boolean;watch:string|null;reasons:string[]}[]
}
const props=defineProps<{day:string}>()
const data=ref<Brief>(),error=ref(''),request=new AbortController()
const empty=(r:SymbolRow[]|null)=>!r?'资料未齐':r.length?'':'无新增'
const fmt=(x:number|null,u:string)=>x==null?'—':(x>0?'+':'')+x.toFixed(2)+u
async function load(){
  error.value=''
  try{data.value=(await api.get<Brief>('/journal/briefing/'+props.day,{signal:request.signal})).data}
  catch(e:any){error.value=typeof e.response?.data?.detail==='string'?e.response.data.detail:'复盘加载失败'}
}
onMounted(load)
onUnmounted(()=>request.abort())
</script>
<style scoped src="../styles/decision.css"></style>
<style scoped>
.desk details{padding:8px 12px;margin:0 0 10px}
.desk a,.desk article span{display:inline-block}
summary span{color:#8eaccd;font-size:12px;font-weight:400}
</style>
