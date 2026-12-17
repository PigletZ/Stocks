<template>
  <section class="repair-panel" aria-labelledby="value-repair-title">
    <div class="heading">
      <h2 id="value-repair-title">估值修复跟踪</h2>
      <span v-if="ready">{{ triggered }} 只首次触发 · {{ evaluated }}/{{ pool }} 只有可比证据</span>
    </div>
    <p v-if="policy">提醒门槛领先同行 {{ (policy.threshold * 100).toFixed(1) }} 个百分点
      <template v-if="policy.effective_on"> · {{ policy.effective_on }} 生效</template>
      <template v-else> · 等待独立到期样本验证</template>
    </p>
    <p v-if="version > 1">这里显示修订版复核结果，正式触发、提醒和效果统计使用首版。</p>
    <p v-if="!ready" role="status">需要 4 个连续交易日的价值快照，才能核对折价与同行走势。</p>
    <p v-else-if="pool && !evaluated" role="status">当前同行或复权数据覆盖不足。</p>
    <nav v-if="closed.length" class="repair-filters" aria-label="修复跟踪状态">
      <button :aria-pressed="!showClosed" @click="switchStatus(false)">跟踪中 {{ items.length }}</button>
      <button :aria-pressed="showClosed" @click="switchStatus(true)">已结束 {{ closed.length }}</button>
    </nav>
    <p v-if="ready && !rows.length" role="status">本日暂无跟踪中的修复提醒。</p>
    <div v-if="rows.length" class="table-wrap">
      <table class="candidate-list">
        <thead>
          <tr><th scope="col">股票</th><th scope="col">修复状态</th><th scope="col">近 3 日迹象</th><th scope="col">依据</th></tr>
        </thead>
        <tbody>
          <template v-for="row in visible" :key="rowKey(row)">
            <tr>
              <td><router-link :to="{ name: 'stock-detail', params: { code: row.code } }">{{ row.name }}</router-link>
                <small>{{ row.code }} · {{ row.industry }}<template v-if="!row.in_value_list"> · 已离开价值榜</template></small></td>
              <td data-label="修复状态"><strong :class="row.status">{{ row.end_reason ? ending[row.end_reason] : labels[row.status] }}</strong>
                <small v-if="row.ended_on">结束 {{ row.ended_on }}</small>
                <small v-if="row.first_signal && row.notify_eligible === false">低于当前提醒门槛</small>
                <small v-if="row.first_signal">首次 {{ row.first_signal }}<template v-if="row.confirmed_on"> · 确认 {{ row.confirmed_on }}</template></small></td>
              <td data-label="近 3 日迹象">
                <strong v-if="row.evidence">相对同行 {{ signed(row.evidence.relative_return * 100, ' 个百分点') }}</strong>
                <small v-if="row.fixed_peers">同组折价 {{ discount(row.fixed_peers.start_discount) }} → {{ discount(row.fixed_peers.current_discount) }}</small>
                <small v-else-if="row.entry_basis || row.discount != null">
                  基准折价 {{ row.entry_basis ? discount(row.entry_basis.discount) : '—' }} · {{ row.ended_on ? '结束' : '当前' }}折价 {{ row.discount != null ? discount(row.discount) : '—' }}
                </small>
                <small v-else-if="row.evidence">折价 {{ discount(row.evidence.discount_before) }} → {{ discount(row.evidence.discount_now) }}</small>
                <small v-else>待核对</small>
              </td>
              <td><button :aria-expanded="expanded === rowKey(row)" @click="expanded = expanded === rowKey(row) ? '' : rowKey(row)">
                {{ expanded === rowKey(row) ? '收起' : '展开' }}
              </button><router-link v-if="date && row.first_signal && !row.ended_on" class="review-link"
                :to="strategyReviewLink('repair', row.code, date, version)">加入复盘观察</router-link></td>
            </tr>
            <tr v-if="expanded === rowKey(row)" class="detail">
              <td colspan="4">
                <p v-if="row.entered_on">本轮入榜 {{ row.entered_on }}</p>
                <p v-if="row.entry_basis">折价基准日期 {{ row.entry_basis.date }}</p>
                <p v-if="row.fixed_peers">
                  固定同行 {{ row.fixed_peers.matched }}/{{ row.fixed_peers.total }} 只 · 折价收窄贡献
                  市值 {{ signed(row.fixed_peers.price_effect * 100, ' 个百分点') }} ·
                  盈利 {{ signed(row.fixed_peers.profit_effect * 100, ' 个百分点') }} ·
                  同行倍数 {{ signed(row.fixed_peers.peer_effect * 100, ' 个百分点') }}
                </p>
                <p v-else-if="row.entry_basis && !row.ended_on">固定同行覆盖待确认。</p>
                <p v-if="row.risk">{{ row.financial_failure ? financialRisks[row.financial_failure] : risks[row.risk] }}</p>
                <template v-if="row.evidence">
                  <p>复权股价 {{ signed(row.evidence.stock_return * 100, '%') }} · 同行 {{ signed(row.evidence.peer_return * 100, '%') }} · 同行样本 {{ row.evidence.peer_count }} 只</p>
                  <p v-if="row.evidence.peer_pe_before != null && row.evidence.peer_pe_now != null">
                    可比同行正常化市盈率 {{ row.evidence.peer_pe_before.toFixed(2) }} → {{ row.evidence.peer_pe_now.toFixed(2) }} 倍
                  </p>
                  <p>股价对折价收窄的贡献 {{ signed(row.evidence.price_contribution * 100, ' 个百分点') }} · 同行估值 {{ signed(row.evidence.peer_pe_change * 100, '%') }} · 盈利基准 {{ signed(row.evidence.profit_change * 100, '%') }}</p>
                </template>
                <ValueEvidenceReview :key="rowKey(row) + date + version" :code="row.code" :date="row.ended_on || date"
                  :version="row.ended_on && row.ended_on !== date ? 1 : version" />
              </td>
            </tr>
          </template>
        </tbody>
      </table>
    </div>
    <nav v-if="pages > 1" aria-label="估值修复分页">
      <button :disabled="page === 1" @click="turnPage(-1)">上一页</button>
      <span>{{ page }} / {{ pages }} 页</span>
      <button :disabled="page === pages" @click="turnPage(1)">下一页</button>
    </nav>
    <details class="outcomes" @toggle="loadOutcomes">
      <summary>提醒效果</summary>
      <p v-if="loading" role="status">正在读取已到期的提醒…</p>
      <p v-else-if="error" role="alert">提醒效果读取失败，请收起后重试。</p>
      <template v-else-if="outcomes">
        <p>以首次提醒日的收盘为起点，与当时同样低估的同行比较。</p>
        <div class="outcome-grid">
          <div v-for="result in outcomes" :key="result.horizon">
            <strong>{{ result.horizon }} 个交易日</strong>
            <p>{{ result.samples }} 只可比 · {{ result.pending }} 只待到期 · {{ result.unavailable }} 只资料不足</p>
            <p v-if="result.days<20">仅 {{result.days}} 个可比信号日，暂不判断修复效果和 AI 优劣。</p>
            <p v-else-if="result.average_excess!=null && result.average_excess<0">首次触发组平均表现落后同业对照，请复查估值依据。</p>
            <p v-if="result.average_excess != null && result.average_drawdown != null">
              相对表现 {{ signed(result.average_excess * 100, ' 个百分点') }} · 未跑赢 {{ result.underperformed }} 只
              · 平均最大回撤 {{ signed(result.average_drawdown * 100, '%') }}
            </p>
            <p>确认日对照 {{ result.confirmed.samples }} 条可比 · {{ result.confirmed.pending }} 条待到期
              <template v-if="result.confirmed.average_excess != null"> · {{ signed(result.confirmed.average_excess * 100, ' 个百分点') }}</template>
            </p>
            <div v-if="result.execution" class="study executable">
              <b>次日开盘模拟 · 双边费率 {{ result.execution.started.cost_pct }}%</b>
              <p v-for="(item, phase) in result.execution" :key="phase">
                {{ phase === 'started' ? '首次提醒' : '确认日' }} · {{ item.filled }} 笔完成 · {{ item.ready }} 笔有同行可比 · {{ item.pending }} 笔待到期
                <template v-if="item.average_matched_return != null && item.average_peer_return != null && item.average_excess != null">
                  · 可比净收益 {{ signed(item.average_matched_return * 100, '%') }} · 同行净收益 {{ signed(item.average_peer_return * 100, '%') }}
                  · 净超额 {{ signed(item.average_excess * 100, ' 个百分点') }}</template>
                <template v-else-if="item.average_net_return != null"> · 已成交净收益 {{ signed(item.average_net_return * 100, '%') }}</template>
                <small>买入受限 {{ item.locked }} · 卖出受限 {{ item.exit_locked }} · 限价缺失 {{ item.limit_missing }}
                  · 行情缺失 {{ item.unavailable }} · 同行不足 {{ item.peer_missing }}</small>
              </p>
            </div>
            <div v-if="result.study.length" class="study">
              <b>首次触发日 Kimi 样本</b>
              <p v-for="group in result.study" :key="group.verdict + group.model">
                {{ studyLabels[group.verdict] }}<template v-if="group.model"> · {{ group.model }}</template>
                · {{ group.samples }} 条可比 · {{ group.pending }} 条待到期 · {{ group.unavailable }} 条资料不足
                <template v-if="group.average_excess != null"> · {{ signed(group.average_excess * 100, ' 个百分点') }}</template>
                <template v-if="group.average_drawdown != null"> · 平均最大回撤 {{ signed(group.average_drawdown * 100, '%') }}</template>
              </p>
            </div>
          </div>
        </div>
      </template>
    </details>
  </section>
</template>

<script setup lang="ts">
import { computed, onUnmounted, ref, watch } from 'vue'
import { fetchValueRepairOutcomes, type ValueRepairOutcome, type ValueRepairPolicy, type ValueRepairRow } from '../api/client'
import { createLatestLoader } from '../utils/latestLoader'
import { signed, strategyReviewLink } from '../utils/strategyDisplay'
import ValueEvidenceReview from './ValueEvidenceReview.vue'

const props = defineProps<{ date: string; version: number; ready: boolean; evaluated: number; pool: number; items: ValueRepairRow[];
  closed: ValueRepairRow[]; policy?: ValueRepairPolicy; selectedCode?: string }>()
const labels = { started: '首次信号', confirmed: '修复确认', tracking: '继续跟踪', risk: '口径风险', insufficient: '证据不足' }
const risks = { fundamentals: '正常化盈利基准下降。', peer_decline: '同期同行估值回落，需要核对折价收窄的来源。' }
const financialRisks = { profit: '扣非盈利转弱。', cash: '经营现金流覆盖未达标。',
  debt: '负债或权益未达到财务要求。', earnings_quality: '盈利质量未达标。' }
const ending = { completed: '折价明显收窄', interrupted: '修复中断', financial: '财务依据转弱', expired: '跟踪到期' }
const order = { confirmed: 0, started: 1, risk: 2, tracking: 3, insufficient: 4 }
const studyLabels = { support: '支持', caution: '谨慎', uncertain: '证据不足', unreviewed: '未取得审阅' }
const pageSize = 10
const page = ref(1)
const expanded = ref('')
const showClosed = ref(false)
const rows = computed(() => showClosed.value
  ? [...props.closed].sort((left, right) => (right.ended_on || '').localeCompare(left.ended_on || ''))
  : [...props.items].sort((left, right) => order[left.status] - order[right.status]
    || (right.evidence?.relative_return ?? 0) - (left.evidence?.relative_return ?? 0)))
const pages = computed(() => Math.max(1, Math.ceil(rows.value.length / pageSize)))
const visible = computed(() => rows.value.slice((page.value - 1) * pageSize, page.value * pageSize))
const triggered = computed(() => props.items.filter(row => row.first_signal === props.date).length)
const outcomes = ref<ValueRepairOutcome[] | null>(null)
const loading = ref(false)
const error = ref(false)
const loader = createLatestLoader<ValueRepairOutcome[]>({
  pending: value => loading.value = value,
  resolve: value => outcomes.value = value,
  reject: () => error.value = true,
})

function discount(value: number) { return `${(value * 100).toFixed(1)}%` }
function rowKey(row: ValueRepairRow) { return `${row.code}|${row.first_signal || ''}` }

function loadOutcomes(event: Event) {
  if (!(event.currentTarget as HTMLDetailsElement).open || outcomes.value) return
  error.value = false
  return loader.load(signal => fetchValueRepairOutcomes(props.date, signal))
}

function turnPage(offset: number) {
  page.value += offset
  expanded.value = ''
}
function switchStatus(closed: boolean) {
  showClosed.value = closed
  page.value = 1
  expanded.value = ''
}

watch([() => props.items, () => props.closed, () => props.selectedCode], () => {
  if (props.selectedCode) {
    const active = props.items.find(row => row.code === props.selectedCode)
    const closed = props.closed.find(row => row.code === props.selectedCode)
    if (active || closed) {
      showClosed.value = !active
      const index = rows.value.findIndex(row => row.code === props.selectedCode)
      page.value = Math.floor(index / pageSize) + 1
      expanded.value = rowKey(rows.value[index])
      return
    }
  }
  page.value = Math.min(page.value, pages.value)
}, { immediate: true })
onUnmounted(loader.dispose)
</script>

<style scoped>
.repair-panel { padding: 16px; margin: 16px 0; background: #111c2c; border: 1px solid #2d405a; border-radius: 10px; }
.heading, nav { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; }
.review-link { display: block; margin-top: 6px; color: #9ac9fc; white-space: nowrap; }
.heading { justify-content: space-between; }
h2 { margin: 0; font-size: 17px; color: #eaf1fb; }
p, span, small { color: #a9bad1; font-size: 12px; line-height: 1.55; }
.table-wrap { overflow-x: auto; margin: 8px 0; }
table { width: 100%; border-collapse: collapse; font-size: 13px; }
th, td { padding: 9px; text-align: left; border-bottom: 1px solid #2d405a; }
td small { display: block; }
td strong.confirmed, td strong.started { color: #a2e5cb; }
td strong.risk { color: #f5cb8f; }
.detail { background: #101a2a; }
.detail p { margin: 3px 0; }
a { color: #a9d1ff; text-decoration: none; }
a:hover { text-decoration: underline; }
button { background: #132036; border: 1px solid #405471; border-radius: 6px; padding: 5px 8px; color: #e4ebf6; font: inherit; cursor: pointer; white-space: nowrap; }
button:disabled { opacity: .55; cursor: default; }
nav { justify-content: center; }
.repair-filters { justify-content: flex-start; margin-top: 10px; }
.repair-filters button[aria-pressed=true] { background: #244366; }
.outcomes { margin-top: 12px; font-size: 13px; }
summary { cursor: pointer; }
.outcome-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(205px, 1fr)); gap: 10px; }
.outcome-grid div { padding: 10px; background: #15263c; border-radius: 6px; }
.outcome-grid p { margin: 4px 0 0; }
.outcome-grid .study { padding: 8px 0 0; margin-top: 8px; border-top: 1px solid #34455d; }
</style>
