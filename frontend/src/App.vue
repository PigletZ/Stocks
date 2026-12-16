<template>
  <router-view v-if="route.meta.public" />
  <div v-else class="app" @keydown.esc="closeMenu">
    <Sidebar id="site-nav" :class="{ 'nav-open': menu }" @click="closeLink" @dismiss="closeMenu" />
    <button v-if="menu" class="nav-shade" aria-label="收起导航" tabindex="-1" @click="closeMenu"></button>
    <main ref="main" class="main-content" :inert="menu || undefined">
      <p v-if="auth.isGuest" class="guest-notice">访客只读 · 仅开放公共行情，个人记录与管理操作不开放。</p>
      <router-view />
    </main>
    <nav class="mobile-tabs" :inert="menu || undefined" aria-label="常用页面">
      <RouterLink v-for="item in items" :key="item.path" :to="navTarget(item.path)"
        :class="{ current: current === item.path }" @click="toTop(item.path)">
        <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="item.icon" /></svg>{{ item.text }}
      </RouterLink>
      <button ref="toggle" :aria-expanded="menu" aria-controls="site-nav" :class="{ current: !current }" @click="openMenu">
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 6h16M4 12h16M4 18h16" /></svg>更多
        <span v-if="!auth.isGuest && (notifications.unread || notifications.unknown)" class="unread">{{ notifications.unknown ? '?' : (notifications.unread ?? 0) > 99 ? '99+' : notifications.unread }}</span>
      </button>
    </nav>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, watch, nextTick, onUnmounted } from 'vue'
import { useRoute } from 'vue-router'
import Sidebar from './components/layout/Sidebar.vue'
import { useAuthStore } from './stores/auth'
import { useNotificationsStore } from './stores/notifications'
const auth = useAuthStore()
const notifications = useNotificationsStore()
const route = useRoute()
const menu = ref(false)
const main = ref<HTMLElement>()
const toggle = ref<HTMLButtonElement>()
const home = { path: '/', text: '概览', icon: 'M3 3h7v8H3zM14 3h7v5h-7zM3 15h7v6H3zM14 12h7v9h-7z' }
const items = computed(() => auth.isGuest ? [
  home,
  { path: '/stocks', text: '行情', icon: 'M3 3v18h18M6 15l5-6 4 3 6-7' },
  { path: '/etfs', text: 'ETF', icon: 'M3 7l9-4 9 4-9 4zM3 12l9 4 9-4M3 17l9 4 9-4' },
  { path: '/financial', text: '财务', icon: 'M4 20v-7h3v7zM11 20V4h3v16zM18 20V9h3v11z' },
] : [
  home,
  { path: '/watchlist', text: '自选', icon: 'M12 2l3 6.4 7 1-5 5 1.2 7L12 18l-6.2 3.4 1.2-7-5-5 7-1z' },
  { path: '/strategies', text: '策略', icon: 'M12 2a10 10 0 1 0 0 20 10 10 0 1 0 0-20M16.5 7.5l-3 6-6 3 3-6z' },
  { path: '/review/journal', text: '台账', icon: 'M5 3h14v18H5zM3 7h4M3 12h4M3 17h4M10 8h6M10 12h6M10 16h4' },
])
const current = computed(() => items.value.find(item => item.path === route.path)?.path)
function navTarget(path:string){
  if(path===route.path)return route.fullPath
  return path==='/review/journal'?{path,query:{tab:'trades'}}:path
}
function toTop(path: string) {
  if (path === route.path) main.value?.scrollTo({ top: 0 })
}
async function openMenu() {
  menu.value = true
  await nextTick()
  document.querySelector<HTMLButtonElement>('#site-nav .drawer-close')?.focus()
}
function closeMenu() {
  if (!menu.value) return
  menu.value = false
  nextTick(() => toggle.value?.focus({ preventScroll: true }))
}
function closeLink(event: MouseEvent) {
  if ((event.target as HTMLElement).closest('a')) closeMenu()
}
watch(() => route.fullPath, closeMenu)
watch([() => route.path, () => route.query.tab], ([path],[oldPath]) => {
  if (!route.hash && (path!==oldPath || viewport.matches)) main.value?.scrollTo({top:0})
})

// Restore desktop navigation on rotation. Older iOS releases lack dvh.
const viewport = window.matchMedia('(max-width:820px), (max-width:960px) and (max-height:500px)')
function resize() {
  if (!viewport.matches) menu.value = false
  if (!CSS.supports('height', '100dvh')) document.documentElement.style.setProperty('--screen-height', window.innerHeight + 'px')
}
resize()
window.addEventListener('resize', resize)
onUnmounted(() => window.removeEventListener('resize', resize))
</script>

<style>
.guest-notice { margin:0; padding:9px 24px; color:#bfdbfe; background:#14243a; border-bottom:1px solid #30435c; font-size:12px; }
.app { display:flex; height:100vh; width:100%; background:#0b0f19; }
.main-content { flex:1; min-width:0; overflow-y:auto; height:100%; }
.mobile-tabs,.nav-shade,.sidebar .drawer-close { display:none; }
@media (max-width:820px), (max-width:960px) and (max-height:500px) {
  .app {
    flex-direction:column;
    height:var(--screen-height, 100vh);
    height:100dvh;
    padding:var(--safe-top) var(--safe-right) 0 var(--safe-left);
  }
  .app .main-content { min-height:0; height:auto; overscroll-behavior-y:contain; scroll-padding-block:12px 24px; }
  .app .main-content:has(>.discovery,>.page .tab-nav) { scroll-padding-top:62px; }
  .guest-notice { padding:8px 14px; line-height:1.5; }
  .app .sidebar { display:none; }
  .app .sidebar.nav-open {
    display:flex; position:fixed; inset:0 0 0 auto; z-index:110; width:min(86vw,350px);
    padding:calc(var(--safe-top) + 12px) var(--safe-right) var(--safe-bottom) 0;
    overflow:auto; overscroll-behavior:contain; border-left:1px solid #29384e; box-shadow:-15px 0 55px #0006;
  }
  .sidebar.nav-open .logo { display:flex; align-items:center; justify-content:space-between; padding-bottom:10px; margin-bottom:6px; }
  .sidebar.nav-open .drawer-close { display:block; min-width:44px; min-height:44px; font-size:22px; background:transparent; border:0; }
  .sidebar.nav-open :is(.nav-item,.nav-group-title) { min-height:44px; font-size:15px; }
  .sidebar.nav-open .sidebar-footer { flex-shrink:0; }
  .nav-shade { display:block; position:fixed; inset:0; border:0; background:#040a16ab; z-index:109; }
  .mobile-tabs {
    display:grid; grid-template-columns:repeat(5,minmax(0,1fr)); flex:none;
    padding:4px 4px calc(4px + var(--safe-bottom)); border-top:1px solid #293951; background:#101927;
  }
  .mobile-tabs :is(a,button) {
    position:relative; display:flex; flex-direction:column; justify-content:center; align-items:center;
    gap:3px; min-height:50px; color:#bbcae0; font-size:12px; padding:0; border:0;
    background:none; border-radius:9px; text-decoration:none; font-weight:500;
  }
  .mobile-tabs svg { width:21px; height:21px; stroke:currentColor; fill:none; stroke-width:1.8; stroke-linejoin:round; stroke-linecap:round; }
  .mobile-tabs .current { background:#182e49; color:#87bfff; }
  .mobile-tabs .unread { position:absolute; left:calc(50% + 7px); top:0; font-size:10px; color:white; background:#ba432e; padding:1px 5px; border-radius:9px; }
}
@media (max-height:500px) and (max-width:960px) {
  .mobile-tabs { padding-block:0 var(--safe-bottom); }
  .mobile-tabs :is(a,button) { flex-direction:row; min-height:44px; gap:7px; }
}
</style>
