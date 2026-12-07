<template>
  <section class="diagnosis" aria-labelledby="value-diagnosis">
    <h2 id="value-diagnosis">价值单股诊断</h2>
    <form class="controls" @submit.prevent="search">
      <label for="value-diagnosis-code">股票代码</label>
      <input id="value-diagnosis-code" v-model.trim="input" maxlength="6" inputmode="numeric"
        pattern="[0-9]{6}" placeholder="输入 6 位代码" required />
      <button :disabled="loading">核对筛选条件</button>
    </form>
    <p v-if="loading" role="status">正在读取当期财务和估值证据…</p>
    <p v-else-if="error" role="alert" class="fail">{{ error }}</p>
    <p v-else-if="data?.status === 'snapshot_missing'">该日期暂无完整价值快照。</p>
    <template v-else-if="data?.status === 'ready'">
      <p class="conclusion"><strong>{{ data.stock.name }} {{ data.stock.code }} · {{ reasons[data.reason] ?? '核对各项筛选条件' }}</strong>
        <small>{{ data.date }} 收盘 · 财报期 {{ data.report_period }}<template v-if="data.rank"> · 第 {{ data.rank }} 名</template></small>
      </p>
      <p v-if="!data.exact">根据已保存估值和可核对的同期财报列示。缺失的条件标为待核对。</p>
      <div class="metrics">
        <div>正常化市盈率 <strong>{{ multiple(data.metrics.normalized_pe) }}</strong></div>
        <div>同行中位数 <strong>{{ multiple(data.metrics.peer_pe) }}</strong></div>
        <div>近 12 月经营现金流 <strong>{{ format(data.metrics.operating_cash_ttm, 'yuan') }}</strong></div>
      </div>
      <div class="table-wrap">
        <table>
          <thead><tr><th scope="col">筛选条件</th><th scope="col">实际</th><th scope="col">阈值</th><th scope="col">结果</th></tr></thead>
          <tbody><tr v-for="check in data.checks" :key="check.label">
            <th scope="row">{{ check.label }}</th>
            <td>{{ format(check.actual, check.unit) }}</td>
            <td>{{ comparison[check.operation] }} {{ format(check.limit, check.unit) }}</td>
            <td :class="{ pass: check.passed === true, fail: check.passed === false }">{{ check.passed == null ? '待核对' : check.passed ? '通过' : '未通过' }}</td>
          </tr></tbody>
        </table>
      </div>
    </template>
  </section>
</template>

<script setup lang="ts">
import { onUnmounted, ref, watch } from 'vue'
import { fetchValueDiagnosis, type ValueDiagnosis as Diagnosis } from '../api/client'
import { createLatestLoader } from '../utils/latestLoader'
import { yuan } from '../utils/strategyDisplay'

const props = defineProps<{ date?: string; code?: string }>()
const input = ref(props.code ?? '')
const submitted = ref('')
const loading = ref(false)
const error = ref('')
const data = ref<Diagnosis | null>(null)
const comparison = { gt: '>', min: '≥', max: '≤' }
const reasons: Record<string, string> = {
  qualified: '已入榜', cash: '经营现金流未通过', profit: '扣非利润未通过', debt: '资产负债未通过',
  earnings_quality: '盈利质量未通过', discount: '同行折价未达到要求', peers_missing: '同行样本不足',
  adjusted_missing: '扣非利润资料不足', statements_missing: '财报资料不足',
  not_screened: '当期无有效估值筛选记录', archived_excluded: '当期未入榜',
}
const loader = createLatestLoader<Diagnosis>({
  pending: state => loading.value = state,
  resolve: value => data.value = value,
  reject: reason => {
    const detail = (reason as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail
    error.value = typeof detail === 'string' ? detail : '诊断暂时无法读取，请重试。'
  },
})

function format(value: number | null, unit: string) {
  if (value === null) return '—'
  if (unit === 'ratio') return `${(value * 100).toFixed(1)}%`
  if (unit === 'yuan') return value === 0 ? '0 元' : `${value < 0 ? '−' : ''}${yuan(Math.abs(value))}元`
  return String(value)
}
function multiple(value: number | null) { return value === null ? '—' : `${value.toFixed(2)} 倍` }
function load(code: string) {
  error.value = ''
  data.value = null
  return loader.load(signal => fetchValueDiagnosis(code, props.date, signal))
}
function search() {
  if (!/^\d{6}$/.test(input.value)) return
  submitted.value = input.value
  load(submitted.value)
}
watch(() => props.code, code => {
  if (code && /^\d{6}$/.test(code)) {
    input.value = code
    search()
  }
}, { immediate: true })
watch(() => props.date, () => { if (submitted.value) load(submitted.value) })
onUnmounted(loader.dispose)
</script>

<style scoped>
.diagnosis { margin: 14px 0; padding: 16px; background: #111c2c; border: 1px solid #2d405a; border-radius: 10px; }
h2 { margin: 0 0 10px; font-size: 17px; }
.controls { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; font-size: 13px; }
input, button { color: #e4ebf6; background: #132036; border: 1px solid #405471; border-radius: 6px; padding: 6px 9px; }
button { cursor: pointer; }
small, p { color: #a9bad1; font-size: 13px; }
small { display: block; }
.metrics { display: flex; flex-wrap: wrap; gap: 10px 18px; font-size: 13px; margin: 10px 0; }
.table-wrap { overflow-x: auto; }
table { border-collapse: collapse; width: 100%; font-size: 13px; }
th, td { border-bottom: 1px solid #2d405a; padding: 7px; text-align: left; }
.pass { color: #93d8ab; } .fail { color: #f7aaaa; }
</style>
