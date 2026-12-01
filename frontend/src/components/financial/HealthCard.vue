<template>
  <article class="card">
    <header><div><h2>{{ stock.name }} <small>{{ stock.code }}</small></h2><span>{{ stock.industry || '行业未知' }} · {{ stock.card.period }}</span></div></header>
    <div class="story"><p v-for="line in story" :key="line">{{ line }}</p></div>
    <section class="quarter-change"><span>报告期对应单季 · {{ stock.card.period }}</span><p>收入 {{ money(quarter?.revenue) }} · 同比 {{ pct(quarter?.revenue_yoy, true) }} · 环比 {{ pct(quarter?.revenue_qoq, true) }}</p><p>归母净利 {{ money(quarter?.net_profit) }} · 同比 {{ pct(quarter?.net_profit_yoy, true) }} · 环比 {{ pct(quarter?.net_profit_qoq, true) }}<small v-if="quarter?.net_profit_qoq == null">（{{ quarter?.net_profit_qoq_state || '缺少前季数据' }}）</small></p><small>环比受季节性影响；基期非正时不计算增长率。</small></section>
    <ul v-if="c.data_notes?.length" class="data-notes"><li v-for="note in c.data_notes" :key="note">{{ note }}</li></ul>
    <div class="grid">
      <section><span>01 / 盈利表现</span><strong>{{ money(c.net_profit) }}</strong><p>归母净利润 · {{ c.net_profit_state || '缺少同期数据' }}</p><small>净利率 {{ pct(c.net_margin) }} · 毛利率 {{ pct(c.gross_margin) }}</small></section>
      <section><span>02 / 增长变化</span><strong>{{ pct(c.revenue_yoy,true) }}</strong><p>营业总收入同比 · 收入 {{ money(c.revenue) }}</p><small>净利润同比 {{ pct(c.net_profit_yoy,true) }}<template v-if="c.net_profit_yoy == null">（{{ c.net_profit_state || '不可比' }}）</template></small></section>
      <section><span>03 / 现金支撑</span><strong>{{ money(c.ncf) }}</strong><p>经营活动现金流净额</p><small>净现比 {{ ratio(c.ncf_ratio) }}<template v-if="c.net_profit == null || c.net_profit <= 0"> · 净利润非正或缺失时不计算</template></small></section>
      <section><span>04 / 负债状况</span><strong>{{ pct(c.debt_ratio) }}</strong><p>资产负债率 · 流动比率 {{ ratio(c.current_ratio) }}</p><small>需结合行业、债务结构判断，低负债不等于低风险</small></section>
    </div>
    <div class="tags"><span v-for="tag in stock.tags" :key="tag.label" :class="tag.type">{{ tag.type === 'risk' ? '关注' : '特征' }} · {{ tag.label }}</span></div>
    <footer v-if="basis === 'quarter'">单季口径 · ROE 不年化；周转率使用季度期初、期末平均余额，缺少期初时留空。</footer>
    <footer v-else>ROE 简单年化 {{ pct(c.roe_annualized) }} · 按期末净资产计算，非业绩预测</footer>
  </article>
</template>
<script setup lang="ts">
import { computed } from 'vue'
import type { FinStockCompare, FinMetrics } from '../../api/client'
const props = defineProps<{ stock: FinStockCompare; basis: 'quarter' | 'cumulative'; quarter?: FinMetrics }>()
const c = computed(() => props.stock.card)
function money(v?:number|null) { return v == null ? '—' : Math.abs(v) >= 1e8 ? `${(v/1e8).toFixed(2)} 亿` : `${(v/1e4).toFixed(1)} 万` }
function pct(v?:number|null, signed=false) { return v == null ? '—' : `${signed && v>0 ? '+' : ''}${(v*100).toFixed(1)}%` }
function ratio(v?:number|null) { return v == null ? '—' : `${v.toFixed(2)} 倍` }
const story = computed(() => {
  const m = c.value
  if (m.net_profit == null && m.revenue == null && m.ncf == null) return [props.basis === 'quarter' ? '该季度经营数据无法完整拆分，原因见下方；期末负债指标仍可查看。' : '该报告期经营数据缺失，请核对下方原因或选择其他报告期。']
  const lines = []
  if (m.revenue_yoy != null && m.net_profit_yoy != null) lines.push(m.revenue_yoy>0 && m.net_profit_yoy>0 ? '营收与净利润同比均增长。' : m.revenue_yoy>0 && m.net_profit_yoy<0 ? '营收增长，但净利润下降。' : `营收同比 ${pct(m.revenue_yoy,true)}，净利润同比 ${pct(m.net_profit_yoy,true)}。`)
  else lines.push(`利润变化：${m.net_profit_state || '缺少同期数据'}。`)
  if (m.ncf != null) lines.push(m.ncf<0 ? '经营现金流为负，本期经营活动净流出现金。' : m.net_profit != null && m.net_profit>0 ? `经营现金流为正，约为归母净利润的 ${ratio(m.ncf_ratio)}。` : '经营现金流非负，利润非正或缺失时不以净现比评价。')
  return lines
})
</script>
<style scoped>
.quarter-change { margin:0 0 14px; border:1px solid #29436a; padding:12px; border-radius:8px; background:#101d32; }.quarter-change>span { color:#93c5fd; font-size:12px; }.quarter-change p { margin:6px 0; }.data-notes { color:#fbbf24; padding-left:18px; font-size:12px; line-height:1.8; }
.card { background:#111827; border:1px solid #253045; border-radius:12px; padding:22px; min-width:0; font-variant-numeric:tabular-nums; }h2 { color:#fff; font-size:18px; margin:0 0 8px; }small,header span { color:#9ca3af; font-size:12px; font-weight:400; }header small { margin-left:8px; }.story { border-left:3px solid #60a5fa; padding:6px 12px; margin:18px 0; background:#152239; }.story p { line-height:1.8; margin:4px 0; }.grid { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:12px; }section { padding:14px; background:#0b1220; border-radius:8px; }section>span { color:#93c5fd; font-size:12px; }strong { display:block; font-size:24px; color:#fff; margin:12px 0; }p { color:#d1d5db; font-size:13px; line-height:1.7; }small { line-height:1.7; }.tags { display:flex; gap:6px; flex-wrap:wrap; margin:16px 0; }.tags span { padding:4px 8px; border-radius:4px; font-size:12px; }.good { background:#172554; color:#93c5fd; }.risk { background:#422006; color:#fbbf24; }footer { color:#9ca3af; font-size:12px; line-height:1.7; }@media(max-width:550px){.grid{grid-template-columns:1fr}.card{padding:16px}}
</style>
