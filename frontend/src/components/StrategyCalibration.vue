<template>
  <details class="calibration" @toggle="opened">
    <summary>策略学习与参数版本</summary>
    <p>工作日 07:00 校准。通过验证的调整从下一个已确认交易日起自动生效。</p>
    <div class="controls">
      <button :disabled="!!working" @click="run">{{ working === 'run' ? '正在校准…' : '校准最近样本' }}</button>
      <button :disabled="!!working" @click="refresh">刷新结果</button>
    </div>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <p v-if="notice" class="notice" role="status">{{ notice }}</p>
    <template v-if="data">
      <section class="version">
        <strong>今日生效规则 v{{ data.active.version }}</strong>
        <span v-for="key in keys" :key="key">{{ labels[key] }} {{ format(key, data.active.parameters[key]) }}</span>
        <p v-if="data.latest.id !== data.active.id">
          v{{ data.latest.version }} 已排期于 {{ data.latest.effective_on }} 生效。
        </p>
      </section>
      <template v-if="data.report">
        <p class="outcome"><strong>{{ data.report.scheduled_version ? `已记录自动调整 v${data.report.scheduled_version}` : statuses[data.report.status] }}</strong>
          <small v-if="data.report.analysis_date"> 数据截至 {{ data.report.analysis_date }} · {{ data.report.basis === 'next_open_net' ? '次日开盘扣费' : '信号日收盘' }} · {{ data.report.horizon }} 日相对指数表现</small>
        </p>
        <p v-if="data.report.used_until">等待完整的 5 个新验证日。上次调整使用的验证样本截至 {{ data.report.used_until }}。</p>
        <p v-if="data.report.history_coverage" class="history-coverage">
          当日股票池 {{ data.report.history_coverage.pool_days }}/{{ data.report.history_coverage.required_pool_days }} 日
          · 实际限价 {{ data.report.history_coverage.limit_days }}/{{ data.report.history_coverage.required_limit_days }} 日
          · 双端限价齐备 {{ data.report.history_coverage.verified_limits }}/{{ data.report.history_coverage.attempted }} 条
        </p>
        <div class="periods">
          <p v-if="data.report.training?.covered_days != null">训练 {{ data.report.training.start }} 至 {{ data.report.training.end }} · 个股 {{ data.report.training.covered_days }}/{{ data.report.training.days }} 日 · 指数 {{ data.report.training.index_days }}/{{ data.report.training.days }} 日</p>
          <p v-if="data.report.holdout?.covered_days != null">验证 {{ data.report.holdout.start }} 至 {{ data.report.holdout.end }} · 个股 {{ data.report.holdout.covered_days }}/{{ data.report.holdout.days }} 日 · 指数 {{ data.report.holdout.index_days }}/{{ data.report.holdout.days }} 日</p>
        </div>
        <section v-if="data.report.execution" class="execution">
          <strong>同一批候选的次日开盘模拟</strong>
          <p>可比 {{ data.report.execution.simulated }}/{{ data.report.execution.picked }} 条 · 费用假设双边合计 {{ data.report.execution.cost_pct }}%。
            买入受限 {{ data.report.execution.locked }} 条 · 卖出受限 {{ data.report.execution.exit_locked ?? 0 }} 条 · 资料不足 {{ data.report.execution.unavailable }} 条。</p>
          <p v-if="data.report.execution.net_open_excess_pct != null && data.report.execution.gross_close_excess_pct != null">
            信号日收盘起算 {{ signed(data.report.execution.gross_close_excess_pct, ' 个百分点') }}，
            次日开盘扣费后 {{ signed(data.report.execution.net_open_excess_pct, ' 个百分点') }} ·
            涵盖 {{ data.report.execution.days }} 个信号日。同一持有终点，均相对对应指数。</p>
        </section>
        <div v-if="data.report.selected" class="recommendation">
          <strong>{{ difference(data.report.base_parameters, data.report.selected.parameters) }}</strong>
          <p v-if="data.report.selected.training">训练期提升 {{ signed(data.report.selected.training.improvement_pct, ' 个百分点') }}。</p>
          <p v-if="data.report.selected.validation">
            验证期提升 {{ signed(data.report.selected.validation.improvement_pct, ' 个百分点') }}，
            {{ data.report.selected.validation.better_days }}/{{ data.report.selected.validation.days }} 日优于现行规则。
            原规则 {{ data.report.selected.validation.baseline_samples }} 个样本，备选 {{ data.report.selected.validation.challenger_samples }} 个。
          </p>
          <p v-if="data.report.selected.validation?.challenger_drawdown_pct != null">
            平均最大回撤 {{ signed(data.report.selected.validation.baseline_drawdown_pct ?? null, '%') }}
            → {{ signed(data.report.selected.validation.challenger_drawdown_pct, '%') }}。
          </p>
          <p v-if="data.report.selected.validation_top5">
            前 5 验证变化 {{ signed(data.report.selected.validation_top5.improvement_pct, ' 个百分点') }}
            · {{ data.report.selected.validation_top5.days }} 个可比日。前 5 表现下降或回撤超限时保留现行参数。
          </p>
          <p v-else-if="data.report.history_coverage">前 5 验证样本不足。</p>
          <p v-if="data.report.schedule_issue">{{ data.report.schedule_issue }}</p>
        </div>
        <details v-if="data.report.trials.length" class="trial-list">
          <summary>各备选阈值的训练对照</summary>
          <ul>
            <li v-for="(trial, i) in data.report.trials" :key="i">
              {{ difference(data.report.base_parameters, trial.parameters) }} ·
              {{ trial.training ? signed(trial.training.improvement_pct, ' 个百分点') + ' · ' + trial.training.days + ' 个共同日期' : '对照样本不足' }}
              <small v-if="data.report?.history_coverage">前 5 {{ trial.training_top5 ? signed(trial.training_top5.improvement_pct, ' 个百分点') : '样本不足' }}</small>
            </li>
          </ul>
        </details>
      </template>
      <p v-else>尚无校准记录。</p>
      <details class="history">
        <summary>版本记录</summary>
        <ul>
          <li v-for="version in data.versions" :key="version.id">
            v{{ version.version }} · {{ version.effective_on || '初始规则' }} · {{ actions[version.action] }}
            <small>{{ keys.map(key => `${labels[key]} ${format(key, version.parameters[key])}`).join(' · ') }}</small>
            <small v-if="version.evidence?.selected?.validation">
              数据截至 {{ version.evidence.analysis_date }} · 验证提升
              {{ signed(version.evidence.selected.validation.improvement_pct, ' 个百分点') }}
            </small>
            <small v-if="version.evidence?.restored_version">恢复自 v{{ version.evidence.restored_version }}</small>
          </li>
        </ul>
        <button v-if="data.latest.id && data.effective_on" :disabled="!!working" @click="restore">
          恢复上一版参数 · {{ data.effective_on }} 生效
        </button>
      </details>
    </template>
  </details>
</template>

<script setup lang="ts">
import { ref } from 'vue'
import {
  fetchStrategyCalibration, restoreStrategyCalibration, runStrategyCalibration,
  type StrategyCalibration, type StrategyParameter, type StrategyParameters,
} from '../api/client'
import { signed } from '../utils/strategyDisplay'

const data = ref<StrategyCalibration | null>(null)
const error = ref('')
const notice = ref('')
const working = ref('')
const labels = { min_change_pct: '日涨幅下限', min_amount_multiple: '放量倍数下限', max_average_distance_pct: '距均价上限' }
const keys = Object.keys(labels) as StrategyParameter[]
const statuses = {
  coverage_missing: '历史数据覆盖不足',
  index_missing: '参考指数缺少可比区间',
  stale_data: '行情或参考指数落后超过 3 个交易日',
  waiting_new_samples: '等待新样本成熟',
  training_weak: '训练样本未支持调整',
  validation_missing: '较晚样本暂不足以验证调整',
  validation_weak: '建议未通过较晚样本验证',
  top5_weak: '前 5 未通过独立验证，保留现行规则',
  observing_negative: '两套规则验证期均未跑赢指数，继续观察',
  recommended: '有一项建议通过验证',
}
const actions = { baseline: '初始版本', adopt: '自动调整', rollback: '回退' }

function format(key: StrategyParameter, value: number) {
  return key === 'min_amount_multiple' ? `${value} 倍` : `${value}%`
}

function difference(base: StrategyParameters, next: StrategyParameters) {
  return keys.filter(key => base[key] !== next[key])
    .map(key => `${labels[key]} ${format(key, base[key])} → ${format(key, next[key])}`).join(' · ')
}

async function perform(name: string, work: () => Promise<void>) {
  if (working.value) return
  working.value = name
  error.value = ''
  notice.value = ''
  try {
    await work()
  } catch (reason) {
    const detail = (reason as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail
    error.value = typeof detail === 'string' ? detail : '操作未确认，请刷新结果后重试。'
  } finally {
    working.value = ''
  }
}

function opened(event: Event) {
  if ((event.target as HTMLDetailsElement).open && !data.value) refresh()
}

function refresh() {
  return perform('refresh', async () => { data.value = await fetchStrategyCalibration() })
}

function run() {
  return perform('run', async () => { data.value = await runStrategyCalibration() })
}

function restore() {
  const state = data.value
  if (!state?.latest.id) return
  return perform('restore', async () => {
    const version = await restoreStrategyCalibration(state.latest.id)
    data.value = await fetchStrategyCalibration()
    notice.value = `已保存回退规则 v${version.version}，于 ${version.effective_on} 生效。`
  })
}
</script>

<style scoped>
.calibration { padding: 16px 18px; margin: 18px 0; background: #111c2c; border: 1px solid #2d405a; border-radius: 10px; font-size: 13px; }
summary { cursor: pointer; }
.controls, .version, .periods { display: flex; gap: 9px; flex-wrap: wrap; align-items: center; }
.controls { margin: 12px 0; }
.version, .recommendation { padding: 11px 13px; background: #15263c; border-radius: 6px; }
.version span, small, p, li { color: #a9bad1; line-height: 1.7; }
.version p, .periods p { margin: 0; }
.periods { margin: 8px 0; }
button { color: #e5edf9; font: inherit; font-size: 12px; border: 1px solid #405471; border-radius: 6px; background: #132036; padding: 7px 9px; cursor: pointer; }
button:disabled { opacity: .5; cursor: default; }
.notice { color: #b2eadb; }
.error { color: #fecaca; }
.history, .trial-list { margin-top: 12px; }
.history small { display: block; }
ul { padding-left: 19px; }
</style>
