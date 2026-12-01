<template>
  <section class="peer-panel">
    <header><h2>同行参照 · {{ basis === 'quarter' ? '单季' : '累计' }}</h2><p>同一报告期、同一口径，仅使用当前同业缓存；排除本股，有效同行不足 5 家时不展示中位数。</p></header>
    <div class="peer-grid">
      <article v-for="stock in stocks" :key="stock.code">
        <h3>{{ stock.name }} <small>{{ stock.industry || '行业未知' }}</small></h3>
        <template v-if="context(stock)">
          <p class="coverage">{{ period }} 报表缓存 {{ context(stock)!.cached }} / {{ context(stock)!.pool }} 家同行 · 有效样本数按指标分别计算</p>
          <div class="table-scroll"><table><thead><tr><th>指标</th><th>本股</th><th>样本中位数</th><th>有效同行</th></tr></thead><tbody><tr v-for="metric in metrics" :key="metric.key"><th>{{ metric.label }}</th><td>{{ pct(stock.card[metric.key]) }}</td><td>{{ pct(context(stock)?.metrics[metric.key]?.median) }}</td><td>{{ context(stock)?.metrics[metric.key]?.samples ?? 0 }} 家</td></tr></tbody></table></div>
        </template>
        <p v-else>尚无可比较的同行缓存。</p>
      </article>
    </div>
    <p>行业与股票池来自当前本地股票列表，剔除报告期后上市的公司；非历史成分回放。覆盖不足时仅供样本参照，不提供全行业排名。</p>
  </section>
</template>
<script setup lang="ts">
import type { FinStockCompare } from '../../api/client'
const props = defineProps<{ stocks: FinStockCompare[]; period: string; basis: 'quarter' | 'cumulative' }>()
const metrics = [{ key: 'revenue_yoy', label: '营收同比' }, { key: 'net_profit_yoy', label: '归母净利同比' }, { key: 'net_margin', label: '净利率' }] as const
function context(stock: FinStockCompare) { return (props.basis === 'quarter' ? stock.quarter_peers_by_period : stock.peers_by_period)?.[props.period] }
function pct(value?: number | null) { return value == null ? '—' : `${(value * 100).toFixed(1)}%` }
</script>
<style scoped>
.peer-panel { min-width:0; padding:20px; border:1px solid #253045; border-radius:12px; background:#111827; }h2 { margin:0; font-size:16px; color:#f1f5f9; }h3 { margin:0 0 8px; font-size:14px; color:#e2e8f0; }p,small { color:#94a3b8; font-size:12px; line-height:1.8; }small { margin-left:8px; font-weight:400; }.peer-grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(min(100%,360px),1fr)); gap:12px; }article { min-width:0; background:#0b1220; padding:16px; border-radius:8px; }.coverage { color:#93c5fd; }.table-scroll { overflow-x:auto; }table { width:100%; border-collapse:collapse; font-size:12px; font-variant-numeric:tabular-nums; }th,td { text-align:right; padding:10px 6px; white-space:nowrap; border-bottom:1px solid #253045; color:#d1d5db; }th { font-weight:400; color:#94a3b8; }th:first-child { text-align:left; }
</style>
