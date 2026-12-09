<template>
  <section class="review" aria-label="Kimi 估值审阅">
    <div class="review-heading">
      <strong>Kimi 审阅</strong>
      <small v-if="advice?.selected_model && !advice.result">{{ advice.selected_model }}</small>
      <span v-if="advice?.result" class="decision" :class="advice.priority">
        {{ verdicts[advice.result.verdict] }} · {{ advice.priority ? priorities[advice.priority] : '待复核' }}
      </span>
      <button v-if="advice?.configured && !advice.result" :disabled="loading" @click="load(true)">请 Kimi 审阅</button>
      <button v-if="error && !loading" @click="load(false)">刷新意见</button>
    </div>
    <p v-if="loading" role="status">{{ generating ? 'Kimi 正在核对这只股票的收盘与财报证据…' : '读取已保存意见…' }}</p>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <p v-else-if="advice && !advice.configured && !advice.result">服务端尚未配置 Kimi，收盘信号可继续查看。</p>
    <p v-else-if="advice && !advice.result && !loading">发送这一只股票的当日公开数据，同一份证据复用已保存意见。</p>
    <template v-if="advice?.result">
      <div class="opinion-grid">
        <div v-for="[key, title] in sections" :key="key">
          <template v-if="advice.result[key].length">
            <b>{{ title }}</b>
            <ul>
              <li v-for="(item, index) in advice.result[key]" :key="index">
                {{ item.text }}
                <small>{{ item.evidence_ids.map(id => evidenceLabels[id] ?? id).join(' · ') }}</small>
              </li>
            </ul>
          </template>
        </div>
      </div>
      <small>{{ advice.model }} · {{ formatTime(advice.created_at) }} · 依据 {{ date }} 快照 v{{ advice.version }}</small>
    </template>
  </section>
</template>

<script setup lang="ts">
import { onUnmounted, ref, watch } from 'vue'
import { fetchValueStrategyAdvice, generateValueStrategyAdvice, type ValueStrategyAdvice } from '../api/client'
import { createLatestLoader } from '../utils/latestLoader'

const props = defineProps<{ code: string; date: string; version?: number }>()
const advice = ref<ValueStrategyAdvice | null>(null)
const error = ref('')
const loading = ref(false)
const generating = ref(false)
const verdicts = { support: '支持修复', caution: '谨慎', uncertain: '证据不足' }
const priorities = { risk: '优先核对风险', review: '优先复核', watch: '继续观察' }
const sections = [
  ['supporting_evidence', '支持依据'], ['counter_evidence', '反向证据'],
  ['uncertainties', '待补证据'], ['next_checks', '下一步核对'],
] as const
const evidenceLabels: Record<string, string> = {
  company: '公司与报告期', valuation: '估值', fundamentals: '盈利与现金流',
  repair: '规则状态', price_and_peers: '股价与同行', fixed_peers: '固定同行折价贡献',
}

function formatTime(value: string | null) {
  return value ? new Date(value).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false }) : ''
}

const loader = createLatestLoader<ValueStrategyAdvice>({
  pending: value => loading.value = value,
  resolve: value => advice.value = value,
  reject: reason => {
    const detail = (reason as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail
    error.value = typeof detail === 'string' ? detail : 'Kimi 意见读取失败，请稍后重试。'
  },
})

function load(generate: boolean) {
  generating.value = generate
  error.value = ''
  const fetch = generate ? generateValueStrategyAdvice : fetchValueStrategyAdvice
  return loader.load(signal => fetch(props.code, props.date, signal, props.version))
}

watch(() => [props.code, props.date, props.version], () => { advice.value = null; load(false) }, { immediate: true })
onUnmounted(loader.dispose)
</script>

<style scoped>
.review { margin-top: 14px; padding: 12px; border: 1px solid #2d405a; border-radius: 8px; color: #e4ebf6; }
.review-heading { display: flex; align-items: center; flex-wrap: wrap; gap: 9px; }
button, .decision { padding: 5px 8px; border: 1px solid #405471; background: #132036; color: #e4ebf6; border-radius: 6px; font: inherit; }
button { cursor: pointer; }
button:disabled { opacity: .55; cursor: default; }
.decision.review { color: #a2e5cb; margin: 0; }
.decision.risk, .error { color: #fecaca; }
p, li, small { font-size: 12px; line-height: 1.5; color: #a9bad1; }
.opinion-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(175px, 1fr)); gap: 10px; margin: 9px 0; }
.opinion-grid div:empty { display: none; }
ul { margin: 4px 0 0; padding-left: 18px; }
li { margin-bottom: 3px; }
small { display: block; }
</style>
