<template>
  <p class="period-evidence">区间 {{ clock(period.from) }}–{{ clock(period.to) }} · 开盘 {{ period.open }} 元 · 收盘 {{ period.close }} 元</p>
</template>

<script setup lang="ts">
import type { ShortTermPeriodEvidence } from '../api/client'

defineProps<{ period: ShortTermPeriodEvidence }>()
const formatter = new Intl.DateTimeFormat('zh-CN', {
  timeZone: 'Asia/Shanghai', hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
})
function clock(value: string) {
  return formatter.format(new Date(value))
}
</script>

<style scoped>
.period-evidence { color: #bfd1e8; }
</style>
