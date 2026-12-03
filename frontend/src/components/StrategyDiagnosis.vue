<template>
  <section class="diagnosis" aria-labelledby="diagnosis-title">
    <header>
      <div>
        <h2 id="diagnosis-title">单股诊断</h2>
        <p>逐条核对筛选条件，可切换查看近 10 个交易日。</p>
      </div>
      <form class="diagnosis-search" @submit.prevent="submit">
        <label for="strategy-code">股票代码</label>
        <input id="strategy-code" v-model.trim="input" type="text" inputmode="numeric" maxlength="6"
          pattern="[0-9]{6}" placeholder="6 位代码" required />
        <button :disabled="loading" type="submit">{{ loading ? '核对中…' : '诊断' }}</button>
      </form>
    </header>
    <p v-if="error" class="notice" role="alert">{{ error }}</p>
    <div v-if="result && !loading" class="diagnosis-result">
      <header>
        <h3><router-link :to="{ name: 'stock-detail', params: { code: result.stock.code } }">
          {{ result.stock.name }} {{ result.stock.code }}
        </router-link></h3>
        <strong v-if="day">{{ day.date }} · {{ labels[day.state] }} · 规则 v{{ day.rule_version }}</strong>
      </header>
      <p v-if="result.status !== 'ready'" class="notice">{{ unavailable[result.status] }}</p>
      <template v-else-if="day">
        <p v-if="day.scope_issue" class="notice">{{ day.scope_issue }}。</p>
        <p v-if="!day.metrics" class="notice">这一日缺少筛选所需的日线、成交额或复权因子。</p>
        <div v-if="checklist.length" class="checks" aria-label="单股条件明细">
          <article v-for="check in checklist" :key="check.label">
            <small>{{ check.label }}</small>
            <strong>{{ check.actual }}</strong>
            <small>{{ check.limit }}</small>
            <span :class="check.pass ? 'pass' : 'miss'">{{ check.pass ? '达标' : check.gap || '未达标' }}</span>
          </article>
        </div>
        <p v-if="day.date === result.date && result.index_confirmation" class="index-line">
          {{ result.index_confirmation.name }} {{ signed(result.index_confirmation.change_pct, '%') }}
          · {{ indexLabels[result.index_confirmation.status] }}
          · 个股相对指数 {{ signed(result.index_confirmation.excess_pct, ' 个百分点') }}
        </p>
        <div class="history" aria-label="近十日状态">
          <button v-for="previous in result.history" :key="previous.date" type="button"
            :aria-pressed="previous.date === day.date" @click="selectedDay = previous.date">
            <span>{{ previous.date.slice(5) }}</span><small>{{ labels[previous.state] }}</small>
          </button>
        </div>
      </template>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onUnmounted, ref, watch } from 'vue'
import { fetchStrategyDiagnosis, type StrategyDiagnosis, type StrategyCheck } from '../api/client'
import { createLatestLoader } from '../utils/latestLoader'
import { signed, strategyViewLabels, yuan } from '../utils/strategyDisplay'

const props = defineProps<{ date?: string }>()
const input = ref('')
const code = ref('')
const selectedDay = ref('')
const result = ref<StrategyDiagnosis | null>(null)
const error = ref('')
const loading = ref(false)
const labels = { ...strategyViewLabels, not_matched: '未达条件', data_missing: '资料不足', out_of_universe: '范围外' }
const indexLabels = { aligned: '指数共振', inactive: '指数未达共振', unknown: '指数待核对' }
const unavailable = {
  calendar_missing: '所选日期缺少官方交易日历。',
  window_missing: '已确认的交易日不足以覆盖筛选窗口。',
  session_open: '所选交易日尚未收盘。',
  non_trading_day: '所选日期为休市日。',
}
const day = computed(() => result.value?.history.find(row => row.date === selectedDay.value) || result.value?.history[0])
const loader = createLatestLoader<StrategyDiagnosis>({
  pending: value => loading.value = value,
  resolve: value => { result.value = value; selectedDay.value = value.history[0]?.date || '' },
  reject: reason => {
    const detail = (reason as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail
    error.value = typeof detail === 'string' ? detail : '单股诊断读取失败，请重试。'
  },
})

function load() {
  result.value = null
  error.value = ''
  return loader.load(signal => fetchStrategyDiagnosis(code.value, props.date, signal))
}

function submit() {
  if (!/^\d{6}$/.test(input.value)) {
    error.value = '请输入 6 位股票代码。'
    return
  }
  code.value = input.value
  load()
}

const checklist = computed(() => {
  const rules = day.value?.rules
  const metrics = day.value?.metrics
  const checks = day.value?.checks
  if (!rules || !metrics || !checks) return []
  const row = (key: StrategyCheck, label: string, actual: string, limit: string, gap = '') => ({
    label, actual, limit, gap, pass: checks[key],
  })
  const dailyGap = metrics.daily_change_pct < rules.min_change_pct
    ? `距下限 ${(rules.min_change_pct - metrics.daily_change_pct).toFixed(2)} 个百分点`
    : `高出上限 ${(metrics.daily_change_pct - rules.max_change_pct).toFixed(2)} 个百分点`
  return [
    row('daily_change', '复权日涨幅', signed(metrics.daily_change_pct, '%'), `${rules.min_change_pct}%–${rules.max_change_pct}%`, dailyGap),
    row('breakout', '收盘突破', `${metrics.close.toFixed(2)} 元`, `高于前 ${rules.breakout_days} 日最高收盘 ${metrics.breakout_level.toFixed(2)} 元`),
    row('amount', '当日成交额', yuan(metrics.amount), `至少 ${yuan(rules.min_amount)}元`),
    row('relative_amount', '相对成交额', `${metrics.amount_multiple.toFixed(2)} 倍`, `至少 ${rules.min_amount_multiple} 倍 · 基准 ${yuan(metrics.typical_amount)}元`),
    row('average_distance', `距前 ${rules.history_days} 日均价`, signed(metrics.average_distance_pct, '%'),
      `0%–${rules.max_average_distance_pct}%`, metrics.average_distance_pct > rules.max_average_distance_pct
        ? `高出上限 ${(metrics.average_distance_pct - rules.max_average_distance_pct).toFixed(2)} 个百分点` : ''),
  ]
})

watch(() => props.date, () => { if (code.value) load() })
onUnmounted(() => loader.dispose())
</script>

<style scoped>
.diagnosis { padding: 16px 18px; margin: 18px 0; background: #111c2c; border: 1px solid #2d405a; border-radius: 10px; }
header, form, .history { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; }
header { justify-content: space-between; }
h2, h3, p { margin: 0; }
h2 { font-size: 17px; }
h3 { font-size: 15px; }
header p, .notice, .index-line, small { font-size: 12px; line-height: 1.7; color: #a9bad1; }
header p { margin-top: 4px; }
label, header strong { font-size: 13px; }
input, button { color: #e5edf9; font: inherit; font-size: 12px; border: 1px solid #405471; border-radius: 6px; background: #132036; padding: 7px 9px; }
input { width: 106px; }
button { cursor: pointer; }
button:disabled { opacity: .5; }
a { color: #9ac9fc; text-decoration: none; }
.diagnosis-result { margin-top: 14px; padding-top: 14px; border-top: 1px solid #2d405a; }
.notice, .index-line { margin-top: 9px; }
.checks { display: grid; grid-template-columns: repeat(auto-fit, minmax(140px, 1fr)); gap: 8px; margin: 10px 0; }
.checks article { display: grid; align-content: start; gap: 3px; min-width: 0; padding: 9px; background: #15263c; border-radius: 6px; }
.checks strong { font-size: 15px; }
.checks span { font-size: 12px; }
.pass { color: #b2eadb; }
.miss { color: #f4cf8b; }
.history { margin-top: 10px; }
.history button { text-align: left; }
.history button[aria-pressed=true] { border-color: #78a5d1; background: #24446a; }
.history small { display: block; }
</style>
