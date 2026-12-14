<template>
  <!-- 登录等公开页面：独立全屏布局，不显示侧边栏 -->
  <router-view v-if="isPublic" />
  <div v-else class="app" :class="{ 'journal-page': route.name === 'journal' }" @keydown.esc="menu = false">
    <Sidebar :class="{ 'nav-open': menu }" @click="closeLink" />
    <button v-if="menu" type="button" class="nav-shade" aria-label="收起导航" @click="menu = false"></button>
    <main class="main-content">
      <button v-if="route.name === 'journal'" type="button" class="nav-toggle" :aria-expanded="menu" @click="menu = true">☰ 导航</button>
      <p v-if="auth.isGuest" class="guest-notice">访客只读 · 使用已有公共行情缓存；个人记录与管理操作不开放。</p>
      <router-view />
    </main>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import Sidebar from './components/layout/Sidebar.vue'
import {useAuthStore} from './stores/auth'
const auth=useAuthStore()

const route = useRoute()
const menu = ref(false)
watch(() => route.fullPath, () => { menu.value = false })
function closeLink(event: MouseEvent) {
  if ((event.target as HTMLElement).closest('a')) menu.value = false
}
const isPublic = computed(() => route.meta.public === true)
</script>

<style>
.guest-notice{margin:0;padding:9px 24px;color:#bfdbfe;background:#14243a;border-bottom:1px solid #30435c;font-size:12px}
.app {
  display: flex;
  height: 100vh;
  width: 100vw;
  background: #0b0f19;
}

.main-content {
  flex: 1;
  min-width: 0;
  overflow-y: auto;
  height: 100vh;
}
.nav-toggle, .nav-shade { display: none; }
@media (max-width: 760px) {
  .journal-page .sidebar { display: none; }
  .journal-page .sidebar.nav-open { display: flex; position: fixed; inset: 0 auto 0 0; z-index: 110; overflow: auto; }
  .journal-page .nav-shade { display: block; position: fixed; inset: 0; border: 0; background: #040a16ab; z-index: 109; }
  .journal-page .nav-toggle { display: block; background: #15263d; border: 1px solid #334966; color: #bad7ff; margin: 12px 12px 0; padding: 7px 14px; border-radius: 6px; }
}
</style>
