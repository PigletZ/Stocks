<template>
  <section class="panel">
    <h2>交易台账 · A 股费率</h2>
    <p>按单笔成交估算，每项四舍五入到分。分笔成交可能合并计佣，历史费率也可能不同，请以交割单为准。修改只影响后续预估。</p>
    <form v-if="rates" @submit.prevent="save">
      <fieldset :disabled="saving">
        <div class="preference-grid">
          <label v-for="f in fields" :key="f.key"><span>{{ f.label }}{{ f.key==='minimum'?'':'（万分之）' }}</span>
            <div class="number-input"><input v-model.number="rates[f.key]" required type="number" min="0" :max="f.max"
              :step="f.key==='minimum' ? 0.01 : 0.0001" inputmode="decimal" @input="message=''" />
              <span v-if="f.key==='minimum'">元</span></div>
          </label>
        </div>
        <div class="form-actions"><button class="button primary">{{ saving ? '保存中…' : '保存费率' }}</button>
          <small>费率填 5 代表万分之五，已包含在佣金中的费用可填 0。</small>
        </div>
      </fieldset>
    </form>
    <p role="status">{{ message }}</p>
  </section>
</template>
<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { fetchRates, saveRates, type Rates } from '../../api/client'
const fields = [
  {key:'buy',label:'买入佣金',max:30},{key:'sell',label:'卖出佣金',max:30},
  {key:'minimum',label:'每笔最低佣金',max:100},{key:'transfer',label:'过户费（双向）',max:30},
  {key:'stamp',label:'印花税（仅卖出）',max:100}
] as const
const rates=ref<Rates>(), saving=ref(false), message=ref('')
onMounted(async()=>{ try { rates.value=await fetchRates() } catch { message.value='费率读取失败，请刷新。' } })
async function save() {
  if (!rates.value || saving.value) return
  saving.value=true
  try { rates.value=await saveRates(rates.value); message.value='费率已保存。已有交易保持原值。' }
  catch { message.value='保存失败，请检查费率后重试。' }
  finally { saving.value=false }
}
</script>
<style scoped>
fieldset{padding:0;margin:0;border:0;min-width:0}
.preference-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,180px),1fr));gap:12px}
label,small,p{font-size:13px;line-height:1.75;color:#afc4de}
.number-input{display:flex;align-items:center;border:1px solid #3d5571;background:#0b1424;padding:0 10px;border-radius:7px}
input{width:100%;min-width:0;background:none;border:0;padding:10px 0;color:#fff;font-size:16px}
span{white-space:nowrap}
.form-actions{display:flex;gap:12px;align-items:center;flex-wrap:wrap;margin-top:18px}
button{background:#2563eb;color:white;padding:10px 16px;border:0;border-radius:8px;cursor:pointer}
h2{font-size:16px;margin:0}
</style>
