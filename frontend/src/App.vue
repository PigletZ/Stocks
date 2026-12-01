<template>
  <!-- 登录等公开页面：独立全屏布局，不显示侧边栏 -->
  <router-view v-if="isPublic" />
  <div v-else class="app">
    <Sidebar />
    <main class="main-content">
      <p v-if="auth.isGuest" class="guest-notice">访客只读 · 使用已有公共行情缓存；个人记录与管理操作不开放。</p>
      <router-view />
    </main>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useRoute } from 'vue-router'
import Sidebar from './components/layout/Sidebar.vue'
import {useAuthStore} from './stores/auth'
const auth=useAuthStore()

const route = useRoute()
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
</style>
