<template>
  <details v-if="items?.length" class="scenario">
    <summary>{{ estimated?'按采样估算':'按快照测算' }} · 单股波动对账户的影响 · {{ name }}</summary>
    <p>{{ estimated?'按全部持仓同一时点的采样市值和估算总资产':'按截图时市值和总资产' }}测算，其他资产保持不变，不计新交易。仅作情景演算。</p>
    <div class="grid">
      <div v-for="s in items" :key="s.shock" :class="s.shock>0?'up':'down'">
        <span>股价 {{ signed(s.shock,0) }}%</span>
        <b>{{ signed(s.pnl) }} 元</b>
        <span>账户 {{ signed(s.impact) }}%</span>
      </div>
    </div>
  </details>
</template>
<script setup lang="ts">
import type { Scenario } from '../api/client'
defineProps<{items?:Scenario[],name:string,estimated?:boolean}>()
const signed=(v:number,n=2)=>(v>0?'+':'')+v.toFixed(n)
</script>
<style scoped>
.scenario{margin:10px 0;color:#bdd4ec;font-size:13px}
summary{cursor:pointer;line-height:2;padding:4px 0;color:#91caff}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(126px,1fr));gap:7px}
.grid div{display:grid;gap:4px;background:#0b1523;padding:10px;border-radius:7px;font-variant-numeric:tabular-nums}
.down b{color:#54dab1}.up b{color:#ff8986}span,p{font-size:12px;line-height:1.6}
</style>
