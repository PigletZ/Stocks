<template>
  <div v-if="portfolio.comparison" class="comparison">
    <p>基准为起始日各占一半的上证指数与深证成指收盘净值。两个模拟组合使用相同仓位、费率和成交条件。</p>
    <div ref="container" class="chart" role="img" aria-label="前 5、第 6–10 名和沪深指数参考净值"></div>
    <div class="table-wrap">
      <table>
        <thead><tr><th scope="col">组合</th><th scope="col">累计净收益</th><th scope="col">最大回撤</th><th scope="col">期末资金占用</th></tr></thead>
        <tbody><tr v-for="row in metrics" :key="row.name">
          <th scope="row">{{ row.name }}</th>
          <td>{{ signed(row.net_return_pct, '%') }}</td><td>{{ signed(row.max_drawdown_pct, '%') }}</td>
          <td>{{ row.invested == null ? '—' : row.invested.toFixed(1) + '%' }}</td>
        </tr></tbody>
      </table>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import type { ShortPortfolio } from '../api/client'
import * as echarts from '../utils/charts'
import { signed } from '../utils/strategyDisplay'

const props = defineProps<{ portfolio: ShortPortfolio }>()
const container = ref<HTMLDivElement | null>(null)
const labels = ['前 5', '第 6–10 名', '沪深指数参考']
const metrics = computed(() => {
  const top = props.portfolio
  const comparison = top.comparison
  if (!comparison) return []
  return [top, comparison.rank6_10, comparison.benchmark].map((row, i) => ({
    name: labels[i], net_return_pct: row.net_return_pct, max_drawdown_pct: row.max_drawdown_pct,
    invested: i === 2 ? null : (i === 0 ? top.days : comparison.rank6_10.days).slice(-1)[0]?.invested_pct,
  }))
})
let chart: echarts.ECharts | undefined
let observer: ResizeObserver | undefined

function render() {
  const { comparison, days } = props.portfolio
  if (!chart || !comparison) return
  const rank = new Map(comparison.rank6_10.days.map(row => [row.date, row.equity]))
  const baseline = new Map(comparison.benchmark.days.map(row => [row.date, row.equity]))
  const series = [days.map(row => row.equity), days.map(row => rank.get(row.date) ?? null),
    days.map(row => baseline.get(row.date) ?? null)]
  chart.setOption({
    animation: false,
    color: ['#69aeff', '#58d1ab', '#f1bf73'],
    grid: { top: 14, left: 55, right: 16, bottom: 62 },
    legend: { bottom: 4, textStyle: { color: '#bac9dc' } },
    tooltip: { trigger: 'axis', valueFormatter: (value: unknown) => typeof value === 'number' ? value.toFixed(4) : '—' },
    xAxis: { type: 'category', data: days.map(row => row.date), axisLabel: { color: '#a9bad1', formatter: (date: string) => date.slice(5) } },
    yAxis: { type: 'value', scale: true, axisLabel: { color: '#a9bad1' }, splitLine: { lineStyle: { color: '#2d405a' } } },
    series: series.map((data, index) => ({ name: labels[index], type: 'line', data,
      showSymbol: days.length < 5, connectNulls: false, lineStyle: { type: index === 2 ? 'dashed' : 'solid' } })),
  })
}
onMounted(() => {
  if (!container.value) return
  chart = echarts.init(container.value)
  observer = new ResizeObserver(() => {
    if (container.value?.clientWidth) chart?.resize()
  })
  observer.observe(container.value)
  render()
})
watch(() => props.portfolio, render)
onUnmounted(() => { observer?.disconnect(); chart?.dispose() })
</script>

<style scoped>
.chart { width: 100%; height: 220px; }
p { font-size: 12px; color: #a9bad1; line-height: 1.55; }
.table-wrap { overflow-x: auto; }
table { width: 100%; border-collapse: collapse; font-size: 13px; }
th, td { text-align: left; padding: 8px; border-bottom: 1px solid #2d405a; }
</style>
