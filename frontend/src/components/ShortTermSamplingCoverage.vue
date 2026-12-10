<template>
  <section id="sampling-coverage" class="sampling" aria-labelledby="sampling-heading">
    <header>
      <h3 id="sampling-heading">今日采样覆盖</h3>
      <span :class="{ warning: coverage.state === 'interrupted' }">{{ headline }}</span>
    </header>
    <p v-if="coverage.planned" class="counts">
      计划 <b>{{ coverage.planned }}</b> 轮 · 完整 <b>{{ coverage.complete }}</b> 轮 · 部分覆盖 {{ coverage.partial }} 轮
      · 请求失败 {{ coverage.failed }} 轮 · 暂停未请求 {{ coverage.not_requested }} 轮 · 缺执行记录 {{ coverage.missed }} 轮
    </p>
    <p v-if="coverage.reason === 'provider_quota'">上游报告日额度耗尽。本系统今日预留 {{ reservedToday ?? '—' }} 次，上游用量仍需按账号核对。</p>
    <details v-if="coverage.rounds.length">
      <summary>查看各轮结果</summary>
      <div class="rounds">
        <div v-for="round in coverage.rounds" :key="round.window_at" class="round" :class="{ warning: failures[round.status] }">
          <b>{{ clock(round.window_at) }}</b>
          <span>{{ failures[round.status] ?? results[round.status] ?? '待核对' }}</span>
          <small v-if="round.attempted === false">未发起请求</small>
          <small v-else-if="round.received !== null">收到 {{ round.received }}/{{ round.expected }} 只</small>
        </div>
      </div>
    </details>
    <small v-if="coverage.watchdog_checked_at">巡检于 {{ stamp(coverage.watchdog_checked_at) }}</small>
    <small v-else>等待首次巡检。启用前缺少执行记录的轮次标为未核验。</small>
  </section>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import type { SamplingCoverage } from '../api/client'

const props = defineProps<{ coverage: SamplingCoverage; reservedToday?: number }>()
const failures: Record<string, string> = {
  provider_quota: '上游日额度耗尽', local_quota: '本地额度不足', source_limit: '上游限流或退避',
  source_error: '行情请求失败', empty: '未取得当期行情', missed: '计划窗口无执行记录',
  budget_unknown: '额度记录待核验', scope: '监测范围超出额度',
}
const results: Record<string, string> = {
  complete: '完整', partial: '部分覆盖', pending: '等待采样', paused: '因额度暂停', unverified: '未核验',
}
const states = {
  pending: '等待可核验结果', healthy: '最近一轮完整', partial: '最近一轮部分覆盖', interrupted: '监测中断',
  disabled: '监控已关闭', idle: '当前无监测股票', holiday: '休市', calendar_unknown: '交易日历待核验',
}
const headline = computed(() => props.coverage.reason ? failures[props.coverage.reason] : states[props.coverage.state])
const clock = (value: string) => new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', hour: '2-digit', minute: '2-digit', hour12: false }).format(new Date(value))
const stamp = (value: string) => new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false }).format(new Date(value))
</script>

<style scoped>
.sampling { margin: 14px 0; padding: 14px; background: #152237; border: 1px solid #374f6d; border-radius: 8px; scroll-margin-top: 16px; }
header { display: flex; gap: 10px; flex-wrap: wrap; align-items: baseline; }
h3 { margin: 0; font-size: 14px; }
span, small, p { color: #a9bbd2; font-size: 13px; }
.warning, .warning span { color: #ffd28c; }
.counts b, .round b { color: #eef4fc; }
summary { cursor: pointer; font-size: 13px; color: #afcffc; }
.rounds { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(150px, 100%), 1fr)); gap: 6px; margin: 10px 0; }
.round { display: grid; gap: 3px; padding: 8px; background: #101b2b; border-radius: 6px; font-size: 13px; }
small { display: block; margin-top: 7px; }
</style>
