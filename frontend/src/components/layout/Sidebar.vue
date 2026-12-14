<template>
  <aside class="sidebar">
    <div class="logo">Stocks<button type="button" class="drawer-close" aria-label="关闭导航" @click="$emit('dismiss')">×</button></div>
    <nav class="nav">
      <router-link v-if="!auth.isGuest" to="/notifications" class="nav-item" :class="{active:$route.name==='notifications'}">
        <span class="icon">🔔</span><span>提醒中心</span>
        <span v-if="notifications.unknown" class="notification-count" title="提醒数量暂未确认">?</span>
        <span v-else-if="notifications.unread" class="notification-count" :title="`${notifications.recent?'最近3个已确认交易日行情':'近30个自然日行情'}及当前复盘待办：${notifications.unread} 项，涵盖 ${notifications.rawUnread} 条；完整窗口另有 ${notifications.olderUnread} 条旧记录`">{{ notifications.unread>99?'99+':notifications.unread }}</span>
      </router-link>
      <router-link to="/" class="nav-item" :class="{ active: $route.name === 'overview' }">
        <span class="icon">📊</span>
        <span>概览</span>
      </router-link>

      <router-link to="/financial" class="nav-item" :class="{ active: $route.name === 'financial' }">
        <span class="icon">💰</span>
        <span>财务分析</span>
      </router-link>
      <router-link v-if="!auth.isGuest" to="/strategies" class="nav-item" :class="{ active: $route.name === 'strategy-discovery' }">
        <span class="icon">🔎</span><span>策略发现</span>
      </router-link>

      <div class="nav-group">
        <button type="button" class="nav-group-title" :aria-expanded="aSharesExpanded" @click="aSharesExpanded = !aSharesExpanded">
          <span>A 股</span>
          <span class="arrow" :class="{ expanded: aSharesExpanded }">▶</span>
        </button>
        <div v-show="aSharesExpanded" class="nav-sub">
          <router-link to="/stocks" class="nav-item" :class="{ active: $route.name === 'stock-list' }">
            全市场股票
          </router-link>
          <router-link v-if="!auth.isGuest" to="/watchlist" class="nav-item" :class="{ active: $route.name === 'watchlist' }">
            自选股票
          </router-link>
        </div>
      </div>

      <div v-if="!auth.isGuest" class="nav-group">
        <button type="button" class="nav-group-title" :aria-expanded="reviewExpanded" @click="reviewExpanded = !reviewExpanded">
          <span>复盘</span>
          <span class="arrow" :class="{ expanded: reviewExpanded }">▶</span>
        </button>
        <div v-show="reviewExpanded" class="nav-sub">
          <router-link to="/review" class="nav-item" :class="{ active: $route.name === 'review-workbench' }">复盘工作台</router-link>

          <router-link to="/review/journal" class="nav-item" :class="{ active: $route.name === 'journal' }">
            复盘日志
          </router-link>
        </div>
      </div>

      <div class="nav-group">
        <button type="button" class="nav-group-title" :aria-expanded="etfExpanded" @click="etfExpanded = !etfExpanded">
          <span>ETF</span>
          <span class="arrow" :class="{ expanded: etfExpanded }">▶</span>
        </button>
        <div v-show="etfExpanded" class="nav-sub">
          <router-link to="/etfs" class="nav-item" :class="{ active: $route.name === 'etf-list' }">
            ETF 观察台
          </router-link>

        </div>
      </div>
      <router-link v-if="!auth.isGuest" to="/system" class="nav-item" :class="{ active: $route.name === 'system' }">
        <span class="icon">⚙️</span>
        <span>系统管理</span>
      </router-link>
    </nav>

    <div class="sidebar-footer">
      <span class="user">👤 {{ auth.isGuest?'访客 · 仅公共行情只读':auth.username || '管理员' }}</span>
      <button class="logout" @click="onLogout">退出登录</button>
    </div>
  </aside>
</template>

<script setup lang="ts">
import { ref,onMounted,onUnmounted } from 'vue'
import { useRouter } from 'vue-router'
import { useAuthStore } from '../../stores/auth'
import {useNotificationsStore} from '../../stores/notifications'

defineEmits<{ dismiss: [] }>()
const aSharesExpanded = ref(true)
const etfExpanded = ref(true)
const reviewExpanded = ref(true)
const router = useRouter()
const auth = useAuthStore()
const notifications=useNotificationsStore()
let notificationTimer:ReturnType<typeof setInterval>|undefined
function refreshNotifications(){if(!document.hidden && auth.isAuthenticated && !auth.isGuest)notifications.refresh()}
onMounted(()=>{refreshNotifications();notificationTimer=setInterval(refreshNotifications,60000);window.addEventListener('focus',refreshNotifications);window.addEventListener('stocks:notifications-changed',refreshNotifications);document.addEventListener('visibilitychange',refreshNotifications)})
onUnmounted(()=>{if(notificationTimer)clearInterval(notificationTimer);window.removeEventListener('focus',refreshNotifications);window.removeEventListener('stocks:notifications-changed',refreshNotifications);document.removeEventListener('visibilitychange',refreshNotifications);notifications.stop()})

function onLogout() {
  auth.logout()
  router.replace({ name: 'login' })
}
</script>

<style scoped>
.notification-count{margin-left:auto;min-width:18px;text-align:center;border-radius:12px;background:#c77a13;color:#fff;font-size:11px;padding:2px 5px;font-variant-numeric:tabular-nums}
.sidebar {
  overflow-y: auto;
  width: 220px;
  flex-shrink: 0;
  background: #111827;
  border-right: 1px solid #1f2937;
  display: flex;
  flex-direction: column;
  padding: 16px 0;
}

.logo {
  font-size: 20px;
  font-weight: 700;
  color: #60a5fa;
  padding: 0 20px 20px;
  border-bottom: 1px solid #1f2937;
  margin-bottom: 12px;
}

.nav {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 0 12px;
}

.sidebar-footer {
  margin-top: auto;
  padding: 12px;
  border-top: 1px solid #1f2937;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.sidebar-footer .user {
  font-size: 13px;
  color: #9ca3af;
  padding: 0 4px;
}

.logout {
  padding: 8px 12px;
  border-radius: 6px;
  border: 1px solid #374151;
  background: #1f2937;
  color: #d1d5db;
  font-size: 13px;
  cursor: pointer;
  transition: all 0.2s;
}

.logout:hover {
  background: #ef4444;
  border-color: #ef4444;
  color: #fff;
}

.nav-item {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px 12px;
  border-radius: 6px;
  color: #d1d5db;
  text-decoration: none;
  font-size: 14px;
  transition: all 0.2s;
}

.nav-item:hover {
  background: #1f2937;
  color: #fff;
}

.nav-item.active {
  background: #2563eb;
  color: #fff;
}

.icon {
  font-size: 16px;
}

.nav-group {
  display: flex;
  flex-direction: column;
}

.nav-group-title {
  border: none;
  background: transparent;
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 10px 12px;
  color: #9ca3af;
  font-size: 12px;
  font-weight: 600;
  text-transform: uppercase;
  cursor: pointer;
  user-select: none;
}

.nav-group-title:hover {
  color: #d1d5db;
}

.arrow {
  font-size: 10px;
  transition: transform 0.2s;
}

.arrow.expanded {
  transform: rotate(90deg);
}

.nav-sub {
  display: flex;
  flex-direction: column;
  padding-left: 8px;
}

.nav-sub .nav-item {
  font-size: 13px;
  padding: 8px 12px;
}
</style>
