<template>
  <section class="dossier">
    <header class="journal-head">
      <h2>个股交易档案</h2>
      <button type="button" class="back-chart" @click="emit('chart')">K 线 ↑</button>
      <RouterLink to="/review/journal?tab=trades">交易台账</RouterLink>
      <RouterLink to="/review/journal?tab=returns">账户收益</RouterLink>
    </header>
    <p v-if="data.invalid" class="warn">成交顺序或数量异常，已暂停成本和持仓周期计算。请先核对台账。</p>
    <p v-if="!timeline.length">尚无这只股票的成交、持仓截图、风险提醒或复核记录。</p>
    <template v-else>
      <div v-for="(p,index) in data.periods.slice(0,expanded?undefined:1)" :key="index" class="period">
        <header>
          <h3>{{ p.start }} 至 {{ p.end || '持仓中' }}</h3>
          <span>{{ p.end ? '已清仓' : '尚未清仓' }} {{ p.pending ? '· 费用待补' : p.estimated ? '· 含预估费用' : p.legacy ? '· 沿用历史费用' : '' }}</span>
        </header>
        <div class="metrics">
          <div>{{ p.end?'最终净盈亏':'已实现盈亏' }}<b :class="tone(p.realized)">{{ money(p.realized) }}</b></div>
          <div>收盘浮盈亏最高<b :class="tone(p.high)">{{ money(p.high) }}</b><small>{{p.high_day}}</small></div>
          <div>收盘浮盈亏最低<b :class="tone(p.low)">{{ money(p.low) }}</b><small>{{p.low_day}}</small></div>
        </div>
        <p>按每日收盘时剩余股数和成本计算，已覆盖 {{p.samples}} / {{p.expected}} 个持仓收盘日。清仓当天按实际卖出核算。</p>
        <p v-if="p.factor_change" class="warn">检测到复权因子变化，浮盈亏截至变动前，台账未自动补分红或股本变动。</p>
        <p v-else-if="p.incomplete || p.samples!==p.expected" class="warn">日历、行情、复权因子或费用不全，极值仅供核对已知样本。</p>
      </div>
      <button v-if="data.periods.length>1" @click="expanded=!expanded">{{expanded?'只看最近一轮':'查看全部 '+data.periods.length+' 轮持仓'}}</button>
      <header class="filters">
        <button v-for="f in filters" :key="f.id" :aria-pressed="filter===f.id" @click="filter=f.id;limit=12">
          {{f.title}} {{f.id==='all'? timeline.length : timeline.filter(t=>t.kind===f.id).length}}
        </button>
      </header>
      <p>按北京时间倒序。点日期可回放至当日，K 线标记买入、卖出和风险触发或升级。策略只看买入前已发布的上一交易日榜单。</p>
      <p v-if="!filtered.length">没有此类记录。</p>
      <article v-for="item in filtered.slice(0,limit)" :key="item.key">
        <button :disabled="!available.has(item.day)" :title="available.has(item.day)?'定位到这一天':'当前范围无当日 K 线'" @click="emit('locate',item.day)">
          {{ item.day }} <small>{{ item.clock || '按日' }}</small>
        </button>
        <div v-if="item.kind==='trade'">
          <strong :class="item.row.direction==='buy'?'gain':'loss'">{{item.row.direction==='buy'?'买入':'卖出'}} {{item.row.quantity}} 股 × {{item.row.price.toFixed(3)}} 元</strong>
          <span v-if="item.row.remaining!=null"> · 余 {{ item.row.remaining }} 股 {{ item.row.remaining ? '· 成本 '+(item.row.cost?.toFixed(3)??'待核对')+(item.row.estimated?'（估）':'') : '· 清仓' }}</span>
          <p>费用 {{ item.row.fee_mode==='pending'?'待补':item.row.fee.toFixed(2)+' 元' }} {{ item.row.fee_mode==='estimated'?'（估）':item.row.fee_mode==='legacy'?'（原记录）':'' }}
            <template v-if="item.row.direction==='sell'"> · 本笔净盈亏 {{ money(item.row.pnl) }} {{item.row.settlement==='estimated'?'（估）':''}}</template>
            · 成交后 5 日 {{ pct(item.row.after[2]) }}</p>
          <p v-if="item.row.direction==='buy'">{{item.row.signal_day || '前一交易日'}} · 短线{{membership(item.row.short)}} · 价值{{membership(item.row.value)}}</p>
          <p v-if="item.row.note">{{item.row.note}}</p>
        </div>
        <div v-else-if="item.kind==='risk'">
          <strong :class="{warn:item.row.active}">{{item.row.action}} · {{item.row.title}}</strong>
          <span> · {{item.row.mode==='close'?'收盘':'盘中'}} {{item.row.active?(item.row.level>1?'重点':'关注'):''}}</span>
          <p>{{item.row.actual!=null?item.row.actual+(item.row.unit||'')+' · ':''}}{{item.row.rule}}</p>
          <p v-if="item.day!==item.detected">记录于 {{item.detected}} {{item.detectedClock}}</p>
        </div>
        <div v-else-if="item.kind==='snapshot'">
          <strong>持仓截图 · {{ item.row.quantity }} 股</strong>
          <span> · 仓位 {{item.row.weight==null?'待核对':item.row.weight.toFixed(2)+'%'}}</span>
        </div>
        <div v-else>
          <strong>Kimi 复核 · {{item.row.model}}</strong>
          <p>{{item.row.reason}}</p>
          <p>基准收盘 {{item.row.base || '待核对'}} · 之后 5 个交易日 {{pct(item.row.after)}} {{item.row.target?'（至 '+item.row.target+'）':''}}</p>
          <details>
            <summary>查看当时的复核意见</summary>
            <template v-for="section in sections" :key="section.key">
              <p v-for="(line,i) in item.row.result[section.key]" :key="i"><b>{{section.label}}</b> · {{line.text}}</p>
            </template>
          </details>
        </div>
      </article>
      <button v-if="limit<filtered.length" @click="limit+=12">再看 12 条</button>
      <p>成交后表现以实际成交价为起点，复核以当日或之后首个交易日收盘为起点，按复权口径计算。缺记录或未到期显示“—”。</p>
    </template>
  </section>
</template>

<script setup lang="ts">
import {computed,ref} from 'vue'
import type {Bar,StockDossier} from '../api/client'
const props=defineProps<{data:StockDossier;bars:Bar[]}>()
const emit=defineEmits<{locate:[day:string];chart:[]}>()
const filters=[{id:'all',title:'全部'},{id:'trade',title:'成交'},{id:'risk',title:'风险'},{id:'snapshot',title:'仓位'},{id:'audit',title:'复核'}] as const
const sections=[{key:'counter_evidence',label:'反证'},{key:'supporting_evidence',label:'支持'},{key:'uncertainties',label:'不确定性'},{key:'next_checks',label:'后续核对'}] as const
const filter=ref<string>('all'), limit=ref(12), expanded=ref(false)
const available=computed(()=>new Set(props.bars.map(r=>r.timestamp.slice(0,10))))
function local(stamp:string){
  const text=new Date(Date.parse(stamp)+8*3600000).toISOString()
  return {day:text.slice(0,10),clock:text.slice(11,19)}
}
function tone(v:number|null){return !v?'':v>0?'gain':'loss'}
function money(v:number|null){return v==null?'—':(v>0?'+':'')+v.toFixed(2)+' 元'}
function pct(v?:number|null){return v==null?'—':(v>0?'+':'')+v.toFixed(2)+'%'}
function membership(v:boolean|null){return v==null?'缺存档':v?'入选':'未入选'}
const timeline=computed(()=>[
  ...props.data.trades.map(row=>({kind:'trade' as const,key:'t'+row.id,row,...local(row.traded_at)})),
  ...props.data.audits.map(row=>({kind:'audit' as const,key:'a'+row.id,row,...local(row.created_at)})),
  ...props.data.snapshots.map(row=>({kind:'snapshot' as const,key:'s'+row.id,row,day:row.day,clock:row.clock})),
  ...props.data.risks.map(row=>{
    const {day,clock}=local(row.detected_at)
    return {kind:'risk' as const,key:'r'+row.id,row,day:row.day,detected:day,detectedClock:clock,clock:row.day===day?clock:null}
  })
].sort((a,b)=>b.day.localeCompare(a.day) || (b.clock||'').localeCompare(a.clock||'') || b.row.id-a.row.id))
const filtered=computed(()=>timeline.value.filter(t=>filter.value==='all'||t.kind===filter.value))
</script>

<style scoped>
.dossier{flex:none;margin:0 16px 22px;padding:18px;background:#121e30;color:#d5e5f8;border-radius:12px;border:1px solid #2d405a;font-size:14px;line-height:1.7;overflow-wrap:anywhere;font-variant-numeric:tabular-nums}
header{display:flex;align-items:center;gap:14px;flex-wrap:wrap}h2,h3{margin:0 auto 0 0;font-size:17px}h3{font-size:15px}
a,summary{color:#81cafb;cursor:pointer}p,small{font-size:13px;color:#9fb6d1;margin:3px 0}.warn{color:#fac579}
.period{margin-top:14px;background:#1a2a40;padding:14px;border-radius:10px}
.metrics{display:grid;grid-template-columns:repeat(3,1fr);gap:10px;margin:10px 0;color:#a9bfd6;font-size:13px}
.metrics b{display:block;font-size:18px;color:#fff}.dossier .gain{color:#ff9097}.dossier .loss{color:#53daa7}
.filters{gap:6px;margin:14px 0 7px}
button{color:#cbdff3;background:#192a40;border:1px solid #334a66;cursor:pointer;padding:8px 12px;border-radius:7px;min-height:40px}
button[aria-pressed=true],button:hover{color:#8ad9ff;background:#1e3b53;border-color:#559abe}button:disabled{border-color:transparent;color:#b3c2d7;background:none;cursor:default}
article{display:grid;grid-template-columns:125px minmax(0,1fr);gap:16px;padding:14px 0;align-items:start;border-top:1px solid #283b53}
article small{display:block}article>div{min-width:0}
.back-chart{display:none}
@media(max-width:820px),(max-width:960px) and (max-height:500px){
  .back-chart{display:block;min-width:56px;color:#7fdbd1}
  .journal-head { display:grid; grid-template-columns:1fr 1fr; gap:0 12px; }
  .journal-head button { justify-self:end; }
  .journal-head a { display:flex; align-items:center; min-height:42px; }
}
@media(max-width:700px){
  .dossier{margin:0 10px 24px;padding:12px}.period{padding:10px}header{gap:8px}
  .metrics{grid-template-columns:1fr 1fr;gap:6px;font-size:12px}.metrics>div:first-child{grid-column:1/-1}.metrics b{font-size:15px}
  article{grid-template-columns:1fr;gap:6px}article small{display:inline}article button{justify-self:start}
  button{padding:7px;font-size:12px}.filters{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:4px}
  .filters button{padding:6px 1px;min-height:44px}
}
</style>
