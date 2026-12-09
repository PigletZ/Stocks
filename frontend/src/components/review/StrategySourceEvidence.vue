<template>
  <section class="source-evidence">
    <div>
      <strong>{{ strategySourceLabels[source.kind] }}</strong>
      <span>{{ source.date }}<template v-if="source.snapshot_version"> · 快照 v{{ source.snapshot_version }}</template>
        · 规则 v{{ source.rule_version }}<template v-if="source.rank"> · 第 {{ source.rank }} 名</template></span>
      <RouterLink :to="sourceStrategyLink(source.kind, source.code, source.date, source.snapshot_version)">查看该日策略页</RouterLink>
    </div>
    <div v-if="source.first_signal">
      <span>首次触发 {{ source.first_signal }}<template v-if="source.confirmed_on"> · 确认 {{ source.confirmed_on }}</template></span>
    </div>
    <dl>
      <div v-for="field in details[source.kind]" :key="field.key">
        <dt>{{ field.label }}</dt><dd>{{ value(source.metrics[field.key], field.scale, field.unit) }}</dd>
      </div>
    </dl>
  </section>
</template>

<script setup lang="ts">
import type { ReviewStrategySource } from '../../api/client'
import { sourceStrategyLink, strategySourceLabels } from '../../utils/strategyDisplay'

defineProps<{ source: ReviewStrategySource }>()
const details = {
  short: [
    { key: 'daily_change_pct', label: '复权涨幅', scale: 1, unit: '%' },
    { key: 'amount_multiple', label: '放量倍数', scale: 1, unit: ' 倍' },
    { key: 'breakout_level', label: '突破位', scale: 1, unit: ' 元' },
  ],
  value: [
    { key: 'normalized_pe', label: '正常化市盈率', scale: 1, unit: ' 倍' },
    { key: 'peer_pe', label: '同行中位数', scale: 1, unit: ' 倍' },
    { key: 'discount', label: '同行折价', scale: 100, unit: '%' },
    { key: 'cash_coverage', label: '经营现金流覆盖', scale: 1, unit: ' 倍' },
  ],
  repair: [
    { key: 'relative_return', label: '相对同行涨幅', scale: 100, unit: ' 个百分点' },
    { key: 'discount_now', label: '当前折价', scale: 100, unit: '%' },
    { key: 'price_contribution', label: '股价对折价收窄的贡献', scale: 100, unit: ' 个百分点' },
  ],
}
function value(raw: number | null | undefined, scale: number, unit: string) {
  return raw == null ? '待核对' : (raw * scale).toFixed(2) + unit
}
</script>

<style scoped>
.source-evidence { padding: 12px; margin: 0 0 14px; background: #142238; border: 1px solid #304662; border-radius: 8px; font-size: 12px; }
.source-evidence > div { display: flex; flex-wrap: wrap; align-items: center; gap: 7px 12px; color: #b7c8dd; }
.source-evidence strong { color: #e5effb; }
a { color: #9bc8ff; }
dl { display: flex; flex-wrap: wrap; gap: 8px 18px; margin: 8px 0 0; }
dl div { display: flex; gap: 6px; }
dt { color: #b7c8dd; }
dd { margin: 0; color: #e5effb; }
</style>
