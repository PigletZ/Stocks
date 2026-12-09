<template>
  <details class="version-comparison" @toggle="opened">
    <summary>比较快照版本</summary>
    <form class="compare-controls" @submit.prevent="load">
      <label>原版本 <select v-model.number="from">
        <option v-for="item in versions" :key="item.version" :value="item.version">v{{ item.version }} · {{ stamp(item.generated_at) }}</option>
      </select></label>
      <label>对比版本 <select v-model.number="to">
        <option v-for="item in versions" :key="item.version" :value="item.version">v{{ item.version }} · {{ stamp(item.generated_at) }}</option>
      </select></label>
      <label>个股 <input v-model.trim="code" maxlength="6" inputmode="numeric" pattern="[0-9]{6}" placeholder="股票代码（选填）" /></label>
      <button :disabled="loading || from === to">对比</button>
    </form>
    <p v-if="from === to">请选择两个不同版本。</p>
    <p v-if="loading" role="status">正在比较已保存的证据…</p>
    <p v-else-if="error" role="alert">{{ error }}</p>
    <template v-else-if="data">
      <p><strong>v{{ data.from_version }} → v{{ data.to_version }}</strong> · 候选 {{ data.before.total }} → {{ data.after.total }} 只
        · 新入榜 {{ data.entered }} 只 · 移出 {{ data.left }} 只 · 名次变化 {{ data.rank_changed }} 只</p>
      <p>财报期 {{ data.before.report_period }} → {{ data.after.report_period }}</p>
      <p v-if="data.entered_examples.length">入榜{{ data.entered > data.entered_examples.length ? '示例' : '' }}
        <button v-for="stock in data.entered_examples" :key="stock.code" class="example" @click="selectCode(stock.code)">{{ stock.name }} {{ stock.code }}</button>
      </p>
      <p v-if="data.left_examples.length">移出{{ data.left > data.left_examples.length ? '示例' : '' }}
        <button v-for="stock in data.left_examples" :key="stock.code" class="example" @click="selectCode(stock.code)">{{ stock.name }} {{ stock.code }}</button>
      </p>
      <template v-if="data.company">
        <p><strong>{{ data.company.code }}</strong> · {{ position(data.company.before) }} → {{ position(data.company.after) }}</p>
        <p v-if="repair(data.company.before.repair) !== repair(data.company.after.repair)">
          修复状态 {{ repair(data.company.before.repair) }} → {{ repair(data.company.after.repair) }}
        </p>
        <div v-if="data.company.fields.length" class="table-wrap">
          <table>
            <thead><tr><th scope="col">变化字段</th><th scope="col">v{{ data.from_version }}</th><th scope="col">v{{ data.to_version }}</th></tr></thead>
            <tbody><tr v-for="field in data.company.fields" :key="field.label">
              <th scope="row">{{ field.label }}</th><td>{{ display(field.before, field.unit) }}</td><td>{{ display(field.after, field.unit) }}</td>
            </tr></tbody>
          </table>
        </div>
        <p v-else>两版已保存的个股财务与估值字段无可列示的变化。</p>
      </template>
    </template>
  </details>
</template>

<script setup lang="ts">
import { onUnmounted, ref } from 'vue'
import { compareValueVersions, type ValueSnapshotVersion, type ValueVersionComparison } from '../api/client'
import { createLatestLoader } from '../utils/latestLoader'
import { valueDiagnosticReasons, yuan } from '../utils/strategyDisplay'

const props = defineProps<{ date: string; versions: ValueSnapshotVersion[]; initialCode?: string }>()
type ComparedCompany = NonNullable<ValueVersionComparison['company']>['before']
const from = ref(props.versions[1].version)
const to = ref(props.versions[0].version)
const code = ref(props.initialCode ?? '')
const data = ref<ValueVersionComparison | null>(null)
const loading = ref(false)
const error = ref('')
const states = { started: '首次信号', confirmed: '修复确认', tracking: '继续跟踪', risk: '口径风险', insufficient: '证据不足' }
const ends = { completed: '折价明显收窄', interrupted: '修复中断', financial: '财务依据转弱', expired: '跟踪到期' }
const risks = { fundamentals: '财务依据转弱', peer_decline: '同行估值回落' }
const loader = createLatestLoader<ValueVersionComparison>({
  pending: state => loading.value = state,
  resolve: value => data.value = value,
  reject: () => error.value = '版本对比读取失败，请重试。',
})

function load() {
  if (from.value === to.value) return
  error.value = ''
  return loader.load(signal => compareValueVersions(props.date, from.value, to.value, code.value || undefined, signal))
}
function opened(event: Event) {
  if ((event.currentTarget as HTMLDetailsElement).open && !data.value) load()
}
function selectCode(value: string) {
  code.value = value
  load()
}
function stamp(value: string) {
  return new Date(value).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false })
}
function position(value: ComparedCompany) {
  return value.rank ? `第 ${value.rank} 名` : valueDiagnosticReasons[value.reason] ?? value.reason
}
function repair(value: ComparedCompany['repair']) {
  return [value.end_reason ? ends[value.end_reason] : value.status ? states[value.status] : '无修复记录',
    value.first_signal ? `首次 ${value.first_signal}` : '', value.confirmed_on ? `确认 ${value.confirmed_on}` : '',
    value.risk ? risks[value.risk] : ''].filter(Boolean).join(' · ')
}
function display(value: number | string | null, unit: string) {
  if (value === null) return '未存档'
  if (typeof value === 'string') return value
  if (unit === 'money') return `${value < 0 ? '−' : ''}${yuan(Math.abs(value))}元`
  if (unit === 'percent') return `${(value * 100).toFixed(2)}%`
  if (unit === 'multiple') return `${value.toFixed(2)} 倍`
  if (unit === 'price') return `${value.toFixed(2)} 元`
  return String(value)
}
onUnmounted(loader.dispose)
</script>

<style scoped>
.version-comparison { padding: 14px 16px; margin: 14px 0; border: 1px solid #2d405a; border-radius: 9px; background: #111c2c; }
summary { cursor: pointer; font-size: 14px; font-weight: 600; }
.compare-controls { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin: 12px 0; font-size: 13px; }
input, select, button { background: #132036; color: #e4ebf6; border: 1px solid #405471; border-radius: 6px; padding: 6px 8px; }
button { cursor: pointer; }
button:disabled { opacity: .5; }
p { color: #a9bad1; font-size: 13px; line-height: 1.6; }
.example { margin: 3px; color: #a9d1ff; }
.table-wrap { overflow-x: auto; }
table { border-collapse: collapse; width: 100%; font-size: 13px; }
th, td { text-align: left; padding: 8px; border-bottom: 1px solid #2d405a; }
</style>
