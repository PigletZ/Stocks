<template>
  <div class="impact">
    <div v-for="step in steps" :key="step.key">
      <small>{{ step.label }}</small>
      <b>{{ impact[step.key] ? impact[step.key]!.quantity + ' 股' : '待核对' }}</b>
      <small>{{ impact[step.key]?.provisional ? '暂估成本' : '成本' }} {{ impact[step.key]?.cost_price?.toFixed(3) ?? '—' }}</small>
    </div>
  </div>
  <small class="fee">{{ deferred ? '暂存' : '新增' }}费用 {{ impact.fee.toFixed(2) }} 元
    <template v-if="impact.estimated"> · 含 {{ impact.estimated }} 笔预估</template>
    <template v-if="impact.pending"> · 另有 {{ impact.pending }} 笔待补</template>
  </small>
</template>
<script setup lang="ts">
import type { FillImpact } from '../api/client'
defineProps<{impact:FillImpact; deferred?:boolean}>()
const steps = [{key:'before',label:'当前持仓'},{key:'after',label:'入账后持仓'}] as const
</script>
<style scoped>
.impact { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); margin:9px 0; gap:8px; max-width:500px; }
.impact div { padding:10px; background:#0e1a2b; border-radius:6px; overflow-wrap:anywhere; }
small { font-size:12px; color:#aec4dd; }
b { display:block; margin:4px 0; font-size:16px; color:#e1eeff; font-variant-numeric:tabular-nums; }
.fee { display:block; line-height:1.6; }
</style>
