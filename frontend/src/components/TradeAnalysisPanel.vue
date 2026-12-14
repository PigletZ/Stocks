<template>
  <section class="analysis">
    <header><h2>我的交易分析</h2><button :disabled="loading" @click="load">重新计算</button></header>
    <p v-if="loading">正在核对逐笔成交与收盘行情…</p>
    <p v-else-if="error" role="alert">{{ error }}</p>
    <p v-else-if="!report?.items.length">暂无成交记录。请先在交易台账导入历史成交或手工录入。</p>
    <template v-else>
      <p>最近 {{ report.items.length }} 笔 / 共 {{ report.total }} 笔 · {{ report.closed }} 笔卖出可核对成本。少于 10 个有效样本时只看明细，暂不判断习惯。</p>
      <div class="metrics">
        <div><span>盈利 / 亏损卖出</span><b>{{ report.wins }} / {{ report.losses }} 笔</b></div>
        <div><span>平均盈利 ÷ 平均亏损</span><b>{{ fmt(report.payoff, ' 倍') }}</b></div>
        <div><span>已实现盈亏最大回撤</span><b>{{ fmt(report.max_drawdown, ' 元') }}</b></div>
        <div><span>最大浮盈回吐</span><b>{{ fmt(report.max_giveback, ' 个百分点') }}</b></div>
      </div>
      <p>回撤按扣费后的已实现盈亏累计金额计算。回吐按卖出匹配的买入批次，从盈利期最高收盘涨幅减去卖出时涨幅，排除卖出当天收盘和缺数据的区间。</p>
      <p v-if="report.missing_years.length" class="warning">{{ report.missing_years.join('、') }} 年交易日历不全，对应区间不推算。</p>
      <div class="panels">
        <section>
          <h3>买卖之后，价格怎么走？</h3>
          <p>成交价到第 N 个交易日收盘的平均复权涨跌幅。卖出后为正表示后续上涨。下方为有效笔数 / 总笔数。</p>
          <table><thead><tr><th>交易日</th><th>买入后</th><th>卖出后</th></tr></thead>
            <tbody><tr v-for="row in report.horizons" :key="row.days">
              <td>+{{ row.days }} 日</td>
              <td v-for="s in [row.buy,row.sell]" :key="s===row.buy ? 'buy' : 'sell'">
                <b :class="tone(s.mean)">{{ fmt(s.mean) }}</b><small>{{ s.count }} / {{ s.total }}</small>
              </td>
            </tr></tbody>
          </table>
        </section>
        <section>
          <h3>持有多久，实际赚了多少？</h3>
          <p>逐笔卖出按先进先出拆分，按自然日分组，收益率以含买入费用的匹配成本为分母。</p>
          <table><thead><tr><th>持有天数</th><th>批次</th><th>净盈亏</th><th>收益率</th></tr></thead>
            <tbody><tr v-for="g in report.holding_groups" :key="g.key">
              <td>{{ buckets[g.key] }}</td><td>{{ g.count }}</td><td :class="tone(g.pnl)">{{ g.count ? fmt(g.pnl,' 元') : '—' }}</td>
              <td :class="tone(g.return_pct)">{{ fmt(g.return_pct) }}</td>
            </tr></tbody>
          </table>
        </section>
      </div>
      <section>
        <h3>哪类买入，后续表现更好？</h3>
        <p>买入后第 5 个交易日收盘相对成交价的涨跌，不扣费用。追高暂按买价较前收盘复权上涨至少 5% 分组。策略仅用买入前已发布的上一交易日首次正式榜，两套榜单分别比较。</p>
        <div class="scroll"><table>
          <thead><tr><th>买入分组</th><th>有效 / 总笔数</th><th>上涨占比</th><th>平均涨跌</th><th>样本</th></tr></thead>
          <tbody><tr v-for="g in report.groups.filter(g=>g.flag != null || g.total)" :key="g.key + String(g.flag)">
            <td>{{ labels[g.key] }} · {{ groupName(g.key, g.flag) }}</td>
            <td>{{ g.count }} / {{ g.total }}</td><td>{{ g.count ? fmt(100*g.positive/g.count) : '—' }}</td>
            <td :class="tone(g.mean)">{{ fmt(g.mean) }}</td>
            <td><button v-if="g.total" @click="filter = g; details?.scrollIntoView({block:'start'})">看明细</button><span v-if="g.count < 10"> 样本少</span></td>
          </tr></tbody>
        </table></div>
      </section>
      <section ref="details">
        <header><h3>逐笔核对 {{ filter ? labels[filter.key] + ' · ' + groupName(filter.key, filter.flag) : '' }}</h3>
          <button v-if="filter" @click="filter = null">查看全部</button>
        </header>
        <p>未到观察日、缺少交易日历、报价、复权因子或归档时显示 —。卖出明细的持有天数按匹配股数加权。</p>
        <div class="scroll"><table>
          <thead><tr><th>成交</th><th>价格 × 股数</th><th>相对昨收</th><th>前日短线 / 价值</th>
            <th v-for="n in [1,3,5,10]" :key="n">+{{ n }} 日</th><th>持有</th><th>盈亏</th><th>回吐</th></tr></thead>
          <tbody><tr v-for="r in visible" :key="r.id">
            <td>{{ r.name || r.code }} · {{ r.direction==='buy'?'买入':'卖出' }}<small>{{ time(r.traded_at) }}</small></td>
            <td>{{ r.price }} × {{ r.quantity }}</td>
            <td>{{ fmt(r.entry_move) }}</td>
            <td>{{ status(r.short) }} / {{ status(r.value) }}<small v-if="r.direction==='buy'">{{ r.signal_day }}</small></td>
            <td v-for="(change,i) in r.after" :key="i" :class="tone(change)">{{ fmt(change) }}</td>
            <td>{{ fmt(r.days,' 天') }}</td><td :class="tone(r.pnl)">{{ fmt(r.pnl,' 元') }}</td>
            <td>{{ fmt(r.giveback,' 个百分点') }}</td>
          </tr></tbody>
        </table></div>
      </section>
    </template>
  </section>
</template>
<script setup lang="ts">
import { computed, ref, watch, onUnmounted } from 'vue'
import { fetchTradeAnalysis, type TradeAnalysis } from '../api/client'
import { createLatestLoader } from '../utils/latestLoader'
const props = defineProps<{journalVersion:number}>()
type Group = TradeAnalysis['groups'][number]
const details = ref<HTMLElement>(), filter = ref<Group | null>(null)
const labels = { entry_move:'买入位置', short:'短线', value:'价值' }
const buckets = { short:'0–3 天', medium:'4–10 天', long:'11 天以上' }
const report = ref<TradeAnalysis | null>(null), error = ref(''), loading = ref(false)
const loader = createLatestLoader<TradeAnalysis>({
  resolve: data => { report.value = data; filter.value = null },
  pending: value => loading.value = value,
  reject: () => error.value = '读取交易分析失败，请重新计算。',
})
function load() { error.value = ''; return loader.load(fetchTradeAnalysis) }
watch(() => props.journalVersion, load, {immediate:true})
onUnmounted(() => loader.dispose())
function status(v: boolean | null) { return v == null ? '—' : v ? '在榜' : '未在榜' }
function groupName(key: Group['key'], flag: boolean | null) {
  return flag == null ? '待核实' : key === 'entry_move' ? (flag ? '追高' : '低于 5%') : status(flag)
}
const visible = computed(() => report.value?.items.filter(row => {
  const g = filter.value
  if (!g) return true
  const value = row[g.key]
  return row.direction === 'buy' && (typeof value === 'number' ? value >= 5 : value) === g.flag
}) || [])
function fmt(n: number | null, unit = '%') {
  return n == null ? '—' : n.toLocaleString('zh-CN',{maximumFractionDigits:2}) + unit
}
function tone(n: number | null) { return n ? n>0?'pos':'neg':'' }
function time(iso: string) { return new Date(iso).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false}) }
</script>
<style scoped>
.analysis { background: #111b2b; color: #dbe9fd; border: 1px solid #30435b; border-radius: 10px; padding: 18px; font-size: 13px; font-variant-numeric: tabular-nums; }
header { display: flex; align-items: center; justify-content: space-between; }
h2,h3 { margin: 0; font-size: 16px; }
section section { margin-top: 20px; border-top: 1px solid #30435b; padding-top: 16px; min-width: 0; }
p,small,span { color: #a7bcd6; line-height: 1.65; font-size: 12px; }
small { display: block; }
.metrics,.panels { display: grid; grid-template-columns: repeat(auto-fit,minmax(min(100%,175px),1fr)); gap: 10px; }
.panels { grid-template-columns: repeat(auto-fit,minmax(min(100%,355px),1fr)); gap: 20px; }
.metrics div { padding: 14px; background: #1a2b42; border-radius: 7px; }
.metrics b { display: block; font-size: 19px; margin-top: 5px; }
.metrics { grid-template-columns: repeat(4, minmax(0, 1fr)); }
.analysis p { margin: 9px 0; }
@media (max-width: 1100px) {
  .metrics { grid-template-columns: repeat(2, minmax(0,1fr)); }
}
@media (max-width: 760px) {
  .analysis { padding: 12px; }
  .metrics div { padding: 9px; }
  .metrics b { font-size: 16px; }
  .panels section { overflow-x: auto; }
}
.scroll { overflow-x: auto; }
table { border-collapse: collapse; font-size: 13px; width: 100%; text-align: right; }
.scroll table { white-space: nowrap; }
th, td { padding: 9px 6px; border-bottom: 1px solid #2b3b50; }
th { color: #a0b5ce; }
th:first-child,td:first-child { text-align: left; }
.pos { color: #ff918a; } .neg { color: #66d7ae; } .warning { color: #ffcd89; }
button { background: #192b44; border: 1px solid #38597d; border-radius: 6px; padding: 6px 11px; color: #aad1ff; cursor: pointer; }
</style>
