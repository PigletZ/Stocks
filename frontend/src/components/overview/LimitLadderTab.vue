<template>
  <div class="ladder-tab">
    <div class="tab-header">
      <div><h2>连板天梯</h2><p class="description">按连板高度查看所选日期的涨停结构，日期与概览顶部一致。</p></div>
      <div class="actions">
        <button v-if="!auth.isGuest" class="btn-secondary" @click="onSync" :disabled="syncing || loading">
          {{ syncing ? '同步中...' : '同步所选日数据' }}
        </button>
      </div>
    </div>

    <div v-if="error" class="error-message" role="alert">{{ error }} <button class="btn-secondary" @click="loadAll">重试</button></div>
    <div v-if="loading" class="loading-text">加载中...</div>

    <template v-else-if="loaded">
      <p v-if="perf.ready === false" class="loading-text">当日或对比日明细尚未齐备，延续率不计算；缺失报价标为未知。</p>
      <!-- 昨日涨停表现统计 -->
      <div v-if="perf.stats.total" class="stats-row">
        <div class="stat-card">
          <div class="stat-label">{{ perf.prev_date }} 涨停</div>
          <div class="stat-value">{{ perf.stats.total }} 家</div>
        </div>
        <div class="stat-card">
          <div class="stat-label">继续涨停率</div>
          <div class="stat-value" :class="(perf.stats.promote_rate ?? 0) >= 30 ? 'up' : ''">
            {{ perf.stats.promote_rate == null ? '—' : perf.stats.promote_rate + '%' }}
          </div>
        </div>
        <div class="stat-card">
          <div class="stat-label">平均涨幅</div>
          <div class="stat-value" :class="changeClass(perf.stats.avg_pct)">
            {{ perf.stats.avg_pct !== null ? perf.stats.avg_pct + '%' : '-' }}
          </div>
        </div>
        <div class="stat-card">
          <div class="stat-label">继续涨停 / 炸板 / 跌停</div>
          <div class="stat-value">
            <span class="up">{{ perf.stats.promoted ?? '—' }}</span> /
            <span class="warn">{{ perf.stats.opened ?? '—' }}</span> /
            <span class="down">{{ perf.stats.limit_down ?? '—' }}</span>
          </div>
        </div>
      </div>

      <!-- 梯队图 -->
      <div class="panel">
        <div class="panel-title">
          {{ ladder.trade_date }} 连板天梯（共 {{ ladder.total }} 家）
        </div>
        <div v-if="!ladder.ladder.length" class="empty">暂无数据</div>
        <div v-else class="ladder">
          <div v-for="group in ladder.ladder" :key="group.boards" class="ladder-col">
            <div class="ladder-head" :class="{ high: group.boards >= 3 }">
              {{ group.boards }} 板 <span class="count">x{{ group.count }}</span>
            </div>
            <button
              v-for="s in group.stocks"
              :key="s.code"
              class="stock-chip"
              @click="openDetail(s.code, s.name)"
            >
              <span class="chip-name">{{ s.name }}</span>
              <span class="chip-meta">
                <span v-if="s.first_time" class="time">{{ formatTime(s.first_time) }}</span>
                <span v-if="s.open_times" class="open-times">开{{ s.open_times }}</span>
              </span>
            </button>
          </div>
        </div>
      </div>

      <!-- 昨日涨停今日表现明细 -->
      <div v-if="perf.items.length" class="panel">
        <div class="panel-title">{{ perf.prev_date }} 涨停股在 {{ perf.trade_date }} 的表现</div>
        <div class="table-wrap"><table class="result-table">
          <thead>
            <tr>
              <th>代码</th>
              <th>名称</th>
              <th>对比日连板</th>
              <th>所选日涨幅</th>
              <th>所选日状态</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="item in perf.items" :key="item.code" @click="openDetail(item.code, item.name)">
              <td class="code">{{ item.code }}</td>
              <td>{{ item.name }}</td>
              <td>{{ item.prev_boards }} 板</td>
              <td :class="changeClass(item.today_pct)">
                {{ item.today_pct !== null ? item.today_pct + '%' : '-' }}
              </td>
              <td>
                <span class="status-tag" :class="statusClass(item.status)">
                  {{ item.status }}<template v-if="item.status === '晋级' && item.today_boards">{{ item.today_boards }}板</template>
                </span>
              </td>
            </tr>
          </tbody>
        </table></div>
      </div>
    </template>

    <PigletStockDetailPopup
      :visible="detail.visible"
      :code="detail.code"
      :name="detail.name"
      :as-of="tradeDate"
      @close="detail.visible = false"
    />
  </div>
</template>

<script setup lang="ts">
import {useAuthStore} from "../../stores/auth"
const auth=useAuthStore()

import { onUnmounted, reactive, ref, watch } from 'vue'
import {
  fetchLimitLadder,
  fetchLimitPerformance,
  syncReviewData,
  type LimitLadderResponse,
  type LimitPerfResponse,
} from '../../api/client'
import PigletStockDetailPopup from '../strategy/PigletStockDetailPopup.vue'

const props = defineProps<{ tradeDate: string }>()
const emit = defineEmits<{ synced: [date: string] }>()
const loading = ref(false)
const loaded = ref(false)
const syncing = ref(false)
const error = ref('')
const ladder = ref<LimitLadderResponse>({ trade_date: null, ladder: [], total: 0 })
const perf = ref<LimitPerfResponse>({ trade_date: null, prev_date: null, stats: { total: 0, promoted: 0, promote_rate: 0, opened: 0, limit_down: 0, avg_pct: null }, items: [] })
const detail = reactive({ visible: false, code: '', name: '' })
let controller: AbortController | null = null
let disposed = false

function changeClass(n: number | null | undefined) {
  if (n === null || n === undefined) return ''
  return n > 0 ? 'up' : n < 0 ? 'down' : ''
}

function statusClass(s: string) {
  return { 'tag-up': s === '晋级', 'tag-warn': s === '炸板', 'tag-down': s === '跌停', 'tag-flat': s === '红盘' || s === '绿盘' }
}

function formatTime(t: string) {
  const s = t.padStart(6, '0')
  return `${s.slice(0, 2)}:${s.slice(2, 4)}`
}

function openDetail(code: string, name: string) {
  detail.code = code
  detail.name = name
  detail.visible = true
}

async function loadAll() {
  controller?.abort()
  detail.visible = false
  loaded.value = false
  if (!props.tradeDate || disposed) return
  const date = props.tradeDate
  const request = new AbortController()
  controller = request
  loading.value = true
  error.value = ''
  try {
    const [l, p] = await Promise.all([fetchLimitLadder(date, request.signal), fetchLimitPerformance(date, request.signal)])
    if (request.signal.aborted || disposed || props.tradeDate !== date) return
    if (l.trade_date !== date || p.trade_date !== date) throw new Error('返回数据日期与所选日期不一致，请重试。')
    ladder.value = l
    perf.value = p
    loaded.value = true
  } catch (err: any) {
    if (!request.signal.aborted && !disposed) error.value = err?.response?.data?.detail || err?.message || '加载失败'
  } finally {
    if (controller === request) loading.value = false
  }
}

async function onSync() {
  const date = props.tradeDate
  if (!date || syncing.value) return
  syncing.value = true
  error.value = ''
  try {
    await syncReviewData(date)
    if (!disposed && props.tradeDate === date) emit('synced', date)
  } catch (err: any) {
    if (!disposed && props.tradeDate === date) error.value = err?.response?.data?.detail || '同步失败'
  } finally {
    syncing.value = false
  }
}

watch(() => props.tradeDate, loadAll, { immediate: true })
onUnmounted(() => { disposed = true; controller?.abort() })
</script>

<style scoped>
.tab-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 16px;
  gap: 12px;
  flex-wrap: wrap;
}

.tab-header h2 {
  font-size: 20px;
  color: #e5e7eb;
}
.description { color: #9ca3af; font-size: 12px; line-height: 1.8; }
.table-wrap { overflow-x: auto; }

.actions {
  display: flex;
  gap: 10px;
  align-items: center;
}

.stats-row {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
  gap: 12px;
  margin-bottom: 16px;
}

.stat-card {
  background: #1f2937;
  border-radius: 10px;
  padding: 14px 18px;
}

.stat-label {
  font-size: 12px;
  color: #9ca3af;
  margin-bottom: 6px;
}

.stat-value {
  font-size: 20px;
  font-weight: 600;
  color: #e5e7eb;
}

.up { color: #ef4444; }
.down { color: #22c55e; }
.warn { color: #f59e0b; }

.panel {
  background: #1f2937;
  border-radius: 10px;
  padding: 18px;
  margin-bottom: 16px;
}

.panel-title {
  font-size: 14px;
  font-weight: 600;
  color: #d1d5db;
  margin-bottom: 14px;
}

.ladder {
  display: flex;
  gap: 12px;
  align-items: flex-start;
  overflow-x: auto;
  padding-bottom: 4px;
}

.ladder-col {
  min-width: 140px;
  flex-shrink: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.ladder-head {
  font-size: 13px;
  font-weight: 600;
  color: #9ca3af;
  padding: 6px 10px;
  background: #111827;
  border-radius: 6px;
  text-align: center;
}

.ladder-head.high {
  color: #ef4444;
}

.ladder-head .count {
  color: #6b7280;
  font-weight: 400;
}

.stock-chip {
  background: #111827;
  border: 1px solid #374151;
  border-radius: 6px;
  padding: 8px 10px;
  cursor: pointer;
  transition: border-color 0.2s;
  text-align: left;
  width: 100%;
}

.stock-chip:hover {
  border-color: #60a5fa;
}

.chip-name {
  display: block;
  font-size: 13px;
  color: #e5e7eb;
  margin-bottom: 4px;
}

.chip-meta {
  display: flex;
  gap: 8px;
  font-size: 11px;
  color: #6b7280;
}

.chip-meta .open-times {
  color: #f59e0b;
}

.result-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 13px;
}

.result-table th {
  text-align: left;
  padding: 8px 10px;
  color: #9ca3af;
  font-weight: 500;
  border-bottom: 1px solid #374151;
}

.result-table td {
  padding: 8px 10px;
  color: #e5e7eb;
  border-bottom: 1px solid #1f2937;
}

.result-table tbody tr {
  cursor: pointer;
}

.result-table tbody tr:hover {
  background: #111827;
}

.result-table .code {
  color: #9ca3af;
}

.status-tag {
  padding: 2px 8px;
  border-radius: 4px;
  font-size: 12px;
}

.tag-up { background: rgba(239, 68, 68, 0.15); color: #ef4444; }
.tag-warn { background: rgba(245, 158, 11, 0.15); color: #f59e0b; }
.tag-down { background: rgba(34, 197, 94, 0.15); color: #22c55e; }
.tag-flat { background: #374151; color: #9ca3af; }

.loading-text {
  color: #9ca3af;
  padding: 40px;
  text-align: center;
}

.empty {
  color: #6b7280;
  padding: 24px;
  text-align: center;
}

.error-message {
  background: rgba(239, 68, 68, 0.1);
  border: 1px solid rgba(239, 68, 68, 0.4);
  color: #ef4444;
  border-radius: 8px;
  padding: 10px 14px;
  margin-bottom: 16px;
}

.btn-secondary {
  padding: 8px 14px;
  border-radius: 6px;
  border: 1px solid #374151;
  background: #1f2937;
  color: #d1d5db;
  font-size: 13px;
  cursor: pointer;
  transition: all 0.2s;
}

.btn-secondary:hover:not(:disabled) {
  border-color: #60a5fa;
  color: #60a5fa;
}

.btn-secondary:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}
</style>
