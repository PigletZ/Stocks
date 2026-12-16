<template>
  <div class="mobile-section" :class="{expanded:open}">
    <button type="button" class="switch" :aria-expanded="open" @click="open=!open">
      <span>{{ title }}</span>
      <small v-if="hint">{{ hint }}</small>
      <svg viewBox="0 0 16 16" aria-hidden="true"><path d="m3 6 5 5 5-5" /></svg>
    </button>
    <div class="content"><slot /></div>
  </div>
</template>

<script setup lang="ts">
import { ref,watch } from 'vue'
const props=defineProps<{title:string;hint?:string;reveal?:string|number|boolean}>()
const open=ref(!!props.reveal)
watch(()=>props.reveal,value=>{if(value)open.value=true})
defineExpose({show(){open.value=true}})
</script>

<style scoped>
.mobile-section,.content { display:contents; }
.switch { display:none; }
@media(max-width:680px),(max-width:960px) and (max-height:500px){
  .mobile-section { display:block; min-width:0; margin:8px 0; }
  .switch { display:flex; align-items:center; gap:8px; width:100%; min-height:44px; padding:8px 12px; text-align:left;
    border-radius:9px; background:#142237; border:1px solid #304560; color:#dceaff; font-size:14px; font-weight:600; }
  .switch small { font-weight:400; color:#a7bdd7; font-size:12px; margin-left:auto; }
  svg { width:16px; height:16px; flex-shrink:0; fill:none; stroke:#a6c8ed; stroke-width:1.8; }
  .switch span { margin-right:auto; }
  .expanded svg { transform:rotate(180deg); }
  .expanded .switch { color:#91c7ff; border-color:#4675a7; }
  .mobile-section:not(.expanded) .content { display:none; }
}
</style>
