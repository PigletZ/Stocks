<template>
  <details class="archive-outcomes" @toggle="opened">
    <summary>榜单跟踪效果</summary>
    <p v-if="loading" role="status">正在核对已冻结的榜单…</p>
    <p v-else-if="error" role="alert">{{ error }} <button @click="load">重试</button></p>
    <p v-else-if="report && !report.archive_days">完整收盘数据到齐后，自动保存当天榜单。到期后可查看前排和全榜表现。</p>
    <template v-else-if="report">
      <p>{{ report.from }} 至 {{ report.through }} · {{ report.archive_days }} 期榜单。次日开盘至第 {{ report.horizon }} 个交易日收盘，扣除 {{ report.cost_pct }}% 双边费用。</p>
      <div class="controls" aria-label="效果分组">
        <button :aria-pressed="!byEvidence" @click="byEvidence = false">榜单排名</button>
        <button :aria-pressed="byEvidence" @click="byEvidence = true">指数与同行</button>
      </div>
      <div class="table-wrap">
        <table>
          <thead><tr><th scope="col">组别</th><th scope="col">模拟覆盖</th><th scope="col">净超额</th><th scope="col">平均最大回撤</th></tr></thead>
          <tbody><tr v-for="row in rows" :key="row.key">
            <th scope="row">{{ labels[row.key] }}</th>
            <td>{{ row.data.simulated }}/{{ row.data.total }} 条 · {{ row.data.days }} 日
              <small>待到期 {{ row.data.pending }} · 买入受限 {{ row.data.locked }} · 卖出受限 {{ row.data.exit_locked }} · 资料不足 {{ row.data.unavailable }}</small>
            </td>
            <td>{{ signed(row.data.net_excess_pct, ' 个百分点') }}
              <small v-if="row.data.days">{{ row.data.better_days }}/{{ row.data.days }} 日跑赢指数</small>
            </td>
            <td>{{ signed(row.data.drawdown_pct, '%') }}</td>
          </tr></tbody>
        </table>
      </div>
      <p v-if="byEvidence">同行对照使用当日创业板、科创板和北交所已保存的行业佐证。</p>
    </template>
  </details>
</template>

<script setup lang="ts">
import { computed, onUnmounted, ref, watch } from 'vue'
import { fetchShortArchiveOutcomes, type ShortArchiveCohort, type ShortArchiveMetrics, type ShortArchiveReport } from '../api/client'
import { createLatestLoader } from '../utils/latestLoader'
import { signed } from '../utils/strategyDisplay'

const props = defineProps<{ date?: string }>()
const report = ref<ShortArchiveReport | null>(null)
const loading = ref(false)
const error = ref('')
const byEvidence = ref(false)
const open = ref(false)
const ranks: ShortArchiveCohort[] = ['top5', 'top10', 'all']
const evidence: ShortArchiveCohort[] = ['index_aligned', 'index_inactive', 'index_unknown', 'peer_confirmed', 'peer_unconfirmed', 'peer_unknown']
const labels: Record<ShortArchiveCohort, string> = {
  top5: '前 5', top10: '前 10', all: '全榜', index_aligned: '指数共振', index_inactive: '指数未共振',
  index_unknown: '指数资料不足', peer_confirmed: '有三板同行佐证', peer_unconfirmed: '未见三板同行佐证', peer_unknown: '同行资料不足',
}
const rows = computed(() => (byEvidence.value ? evidence : ranks)
  .map(key => ({ key, data: report.value?.groups[key] }))
  .filter((row): row is { key: ShortArchiveCohort; data: ShortArchiveMetrics } => !!row.data))
const loader = createLatestLoader<ShortArchiveReport>({
  pending: state => loading.value = state,
  resolve: value => report.value = value,
  reject: () => error.value = '榜单效果读取失败。',
})
function load() {
  error.value = ''
  return loader.load(signal => fetchShortArchiveOutcomes(props.date, signal))
}
function opened(event: Event) {
  open.value = (event.currentTarget as HTMLDetailsElement).open
  if (open.value && !report.value) load()
}
watch(() => props.date, () => {
  loader.cancel()
  report.value = null
  if (open.value) load()
})
onUnmounted(loader.dispose)
</script>

<style scoped>
.archive-outcomes { margin: 14px 0; padding: 14px 16px; background: #111c2c; border: 1px solid #2d405a; border-radius: 10px; }
summary { cursor: pointer; color: #e4edf9; font-weight: 600; }
p, small { color: #a9bad1; font-size: 12px; line-height: 1.55; }
small { display: block; }
.controls { display: flex; flex-wrap: wrap; gap: 8px; margin: 10px 0; }
button { background: #132036; border: 1px solid #405471; color: #e4ebf6; border-radius: 6px; padding: 5px 9px; cursor: pointer; }
button[aria-pressed=true] { background: #244366; }
.table-wrap { overflow-x: auto; }
table { width: 100%; border-collapse: collapse; font-size: 13px; }
th, td { text-align: left; padding: 8px; border-bottom: 1px solid #2d405a; }
</style>
