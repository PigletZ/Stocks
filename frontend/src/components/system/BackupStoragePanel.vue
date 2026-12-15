<template>
  <section class="panel local-backups" aria-labelledby="local-backup-title">
    <header>
      <h2 id="local-backup-title">本机备份占用</h2>
      <span class="state" :class="storage.state">{{ description[storage.state] }}</span>
    </header>
    <p v-if="storage.state==='unknown'">未能读取备份目录或校验记录，请核对权限和最近演练状态。</p>
    <template v-else>
      <div class="metrics">
        <div><small>备份文件合计</small><strong>{{ size(storage.total_bytes) }}</strong></div>
        <div><small>压缩已节省约</small><strong class="saving">{{ size(storage.saved_bytes) }}</strong></div>
        <div><small>备份盘可用</small><strong>{{ size(storage.free_bytes) }}</strong></div>
        <div><small>下次备份及演练需预留</small><strong>{{ size(storage.required_bytes) }}</strong></div>
      </div>
      <div class="bar" aria-hidden="true">
        <span v-for="g in groups" :key="g.key" :class="g.key" :style="{flexGrow:g.size_bytes}" />
      </div>
      <ul>
        <li v-for="g in groups" :key="g.key">
          <div><i :class="g.key" />{{ g.label }}<small>{{ g.count }} {{ g.key==='other' ? '个' : '份' }}</small></div>
          <b>{{ size(g.size_bytes) }}</b>
        </li>
      </ul>
      <p v-if="storage.state==='blocked'" class="warn">空间不足，已暂停创建新副本。请扩容或整理无关文件，已有备份保持不变。</p>
      <p v-else-if="storage.state==='warning'" class="warn">可用空间偏低，请提前安排扩容或检查其他文件占用。</p>
      <p>手工备份保留全部时间点。最近 {{ storage.keep_count }} 份、近 {{ storage.keep_days }} 天的副本和受保护的演练文件保持原格式。每次新建自动备份后最多无损压缩 1 份旧副本。</p>
      <div class="foot">
        <span v-if="storage.eligible != null">{{ storage.eligible ? '等待压缩 '+storage.eligible+' 份' : '暂无待压缩副本' }}</span>
        <span v-if="storage.last_archive_at">最近压缩 {{ localTime(storage.last_archive_at) }}</span>
        <details>
          <summary>统计与恢复说明</summary>
          <p>统计备份根目录和 automatic 目录中的普通文件。预留空间按数据库大小的两倍再加 2 GiB 计算。节省量按 gzip 文件尾估算，单份原文件达到 4 GiB 时可能低估。</p>
          <p>归档在替换前会完整解压并校验 SHA-256。可用服务器归档工具导出到新路径，同时执行 SQLite 一致性检查。每周演练仍核验最近的原格式备份。</p>
        </details>
      </div>
    </template>
  </section>
</template>
<script setup lang="ts">
import { computed } from 'vue'
import type { BackupGroup, BackupStorage } from '../../api/client'
const props=defineProps<{storage:BackupStorage}>()
const description={ok:'空间充足',warning:'空间偏低',blocked:'容量不足',unknown:'占用待核对'}
const labels: Record<BackupGroup,string> = {
  automatic:'自动备份', manual:'手工原件', compressed:'手工压缩包', other:'其他文件',
}
const groups=computed(()=>{
  const info=props.storage
  if (info.state==='unknown') return []
  return (Object.keys(labels) as BackupGroup[])
    .map(key=>({key,label:labels[key],...info.groups[key]}))
    .filter(g=>g.count>0 || g.key!=='other')
})
function size(n:number|null) {
  if (n===null) return '—'
  if (!n) return '0 B'
  return n>=2**30 ? (n/2**30).toFixed(2)+' GiB' : n>=2**20 ? (n/2**20).toFixed(1)+' MiB' : Math.ceil(n/1024)+' KiB'
}
function localTime(value:string){
  return new Intl.DateTimeFormat('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false,timeZone:'Asia/Shanghai'}).format(new Date(value))
}
</script>
<style scoped>
.local-backups {font-variant-numeric:tabular-nums}
header,.foot,li,li div {display:flex;gap:9px;align-items:center;flex-wrap:wrap}
header,li {justify-content:space-between}
h2{font-size:16px;margin:0}
.state{font-size:12px;padding:4px 10px;border-radius:6px;background:#382f22;color:#ffd27c}
.state.ok{color:#74e1c1;background:#10372f}
.state.blocked{color:#ffaaaa;background:#452431}
.metrics,ul{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:16px;padding:0;margin:20px 0}
.metrics div{display:flex;flex-direction:column;justify-content:space-between;gap:7px}
strong{font-size:22px;font-weight:600}
.saving{color:#65dfbd}
.bar{display:flex;overflow:hidden;height:10px;border-radius:6px;background:#21334c}
.bar span{flex-basis:0}
.automatic{background:#60a5fa}
.manual{background:#c4aaef}
.compressed{background:#47cdac}
.other{background:#d7a45e}
ul{grid-template-columns:repeat(auto-fit,minmax(min(205px,100%),1fr));margin-top:14px}
i{height:9px;width:9px;border-radius:3px}
li{font-size:13px;line-height:1.7}
b{font-weight:500}
p,small,.foot{font-size:12px;color:#a7bbd5;line-height:1.75}
p{margin:8px 0}
.warn{color:#ffd17a}
.foot{column-gap:20px}
summary{cursor:pointer;color:#91caff}
@media(max-width:720px){
  .metrics{grid-template-columns:repeat(2,minmax(0,1fr))}
  strong{font-size:18px}
  ul{gap:5px}
}
</style>
