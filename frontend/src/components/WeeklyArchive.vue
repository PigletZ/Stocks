<template>
  <section class="weekly-archive">
    <button :aria-expanded="open" @click="toggle">{{ open ? '收起周报归档' : '查看周报归档' }}</button>
    <div v-if="open">
      <p v-if="loading">正在读取归档…</p>
      <p v-else-if="error" role="alert">{{ error }} <button @click="load(data?.page ?? 1)">重试</button></p>
      <template v-else-if="data">
        <p v-if="!data.total">已结束的周保存定稿后会出现在这里。</p>
        <article v-for="item in data.items" :key="item.id">
          <div>
            <strong>{{ item.week_start }} 至 {{ item.week_end }}</strong>
            <small>第 {{ item.version }} 版 · 共 {{ item.versions }} 份定稿 · {{ time(item.created_at) }}</small>
          </div>
          <button :disabled="disabled" @click="select(item.week_start, item.id)">查看定稿</button>
        </article>
        <nav v-if="data.pages > 1" aria-label="归档分页">
          <button :disabled="data.page <= 1" @click="load(data.page - 1)">上一页</button>
          <span>{{ data.page }} / {{ data.pages }}</span>
          <button :disabled="data.page >= data.pages" @click="load(data.page + 1)">下一页</button>
        </nav>
      </template>
    </div>
  </section>
</template>

<script setup lang="ts">
import { onUnmounted, ref, watch } from 'vue'
import { fetchWeeklyArchive, type WeeklyArchive } from '../api/client'
import { createLatestLoader } from '../utils/latestLoader'

const props = defineProps<{ revision: number; disabled: boolean }>()
const emit = defineEmits<{ select: [week: string, id: number] }>()
const open = ref(false)
const loading = ref(false)
const error = ref('')
const data = ref<WeeklyArchive | null>(null)
const loader = createLatestLoader<WeeklyArchive>({
  pending: value => loading.value = value,
  resolve: value => data.value = value,
  reject: () => error.value = '周报归档读取失败。',
})

function load(page = 1) {
  error.value = ''
  return loader.load(signal => fetchWeeklyArchive(page, signal))
}

function toggle() {
  open.value = !open.value
  if (open.value) load()
  else loader.cancel()
}

function select(week: string, id: number) {
  open.value = false
  emit('select', week, id)
}

function time(value: string) {
  return new Intl.DateTimeFormat('zh-CN', {
    timeZone: 'Asia/Shanghai', dateStyle: 'medium', timeStyle: 'short',
  }).format(new Date(value))
}

watch(() => props.revision, () => { if (open.value) load() })
onUnmounted(() => loader.dispose())
</script>

<style scoped>
.weekly-archive { margin: 16px 0; }
article, nav { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 10px; }
article { margin-top: 8px; padding: 12px; background: #111d2d; border: 1px solid #2b3b53; border-radius: 7px; }
small { display: block; color: #95a5bc; margin-top: 6px; }
p, article, nav { font-size: 13px; }
nav { justify-content: flex-start; margin: 10px 0; }
button { padding: 8px 11px; background: #172338; color: #d5dfed; border: 1px solid #384c68; border-radius: 6px; cursor: pointer; }
button:disabled { opacity: .45; cursor: default; }
</style>
