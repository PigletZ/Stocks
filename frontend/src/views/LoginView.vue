<template>
  <div class="login-page">
    <form class="login-card" @submit.prevent="onSubmit">
      <div class="brand">Stocks</div>
      <div class="subtitle">股票复盘 · 登录</div>

      <label class="field">
        <span class="field-label">账号</span>
        <input
          v-model="username"
          type="text"
          autocomplete="username"
          placeholder="请输入账号"
          :disabled="loading"
        />
      </label>

      <label class="field">
        <span class="field-label">密码</span>
        <input
          v-model="password"
          type="password"
          autocomplete="current-password"
          placeholder="请输入密码"
          :disabled="loading"
        />
      </label>

      <div v-if="error" class="error">{{ error }}</div>

      <button class="submit" type="submit" :disabled="loading">
        {{ loading ? '登录中...' : '登 录' }}
      </button>
      <button v-if="guestEnabled" class="guest-entry" type="button" :disabled="loading" @click="visit">访客浏览 · 公共行情只读</button>
      <small v-if="guestEnabled">访客不显示个人记录，也不能修改数据或调用 AI。</small>
    </form>
  </div>
</template>

<script setup lang="ts">
import { ref,onMounted } from 'vue'
import { api } from '../api/client'
import { useRouter, useRoute } from 'vue-router'
import { useAuthStore } from '../stores/auth'

const router = useRouter()
const route = useRoute()
const auth = useAuthStore()

const username = ref('')
const password = ref('')
const loading = ref(false)
const error = ref('')
const guestEnabled=ref(false)
onMounted(async()=>{try{guestEnabled.value=(await api.get('/auth/options')).data.guest_enabled}catch{guestEnabled.value=false}})
async function visit(){if(loading.value)return;loading.value=true;error.value='';try{await auth.visit();router.replace('/')}catch(e:any){error.value=e?.response?.data?.detail||'访客入口暂不可用'}finally{loading.value=false}}

async function onSubmit() {
  if (loading.value) return
  error.value = ''
  if (!username.value || !password.value) {
    error.value = '请输入账号和密码'
    return
  }
  loading.value = true
  try {
    await auth.login(username.value, password.value)
    const redirect = (route.query.redirect as string) || '/'
    router.replace(redirect)
  } catch (err: any) {
    error.value = err?.response?.data?.detail || '登录失败，请稍后重试'
  } finally {
    loading.value = false
  }
}
</script>

<style scoped>
.guest-entry{padding:10px;border:1px solid #475569;border-radius:6px;background:#172338;color:#bfdbfe;cursor:pointer}small{color:#94a3b8;font-size:11px;line-height:1.8}
.login-page {
  display: flex;
  align-items: center;
  justify-content: center;
  height: 100vh;
  width: 100vw;
  background: #0b0f19;
}

.login-card {
  width: 340px;
  display: flex;
  flex-direction: column;
  gap: 16px;
  background: #1f2937;
  border: 1px solid #374151;
  border-radius: 10px;
  padding: 32px 28px;
}

.brand {
  font-size: 26px;
  font-weight: 700;
  color: #60a5fa;
  text-align: center;
}

.subtitle {
  font-size: 13px;
  color: #9ca3af;
  text-align: center;
  margin-bottom: 6px;
}

.field {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.field-label {
  font-size: 13px;
  color: #9ca3af;
}

.field input {
  width: 100%;
  padding: 10px 12px;
  border-radius: 6px;
  border: 1px solid #374151;
  background: #111827;
  color: #e5e7eb;
  font-size: 14px;
}

.field input:focus {
  outline: none;
  border-color: #2563eb;
}

.error {
  font-size: 13px;
  color: #ef4444;
  text-align: center;
}

.submit {
  margin-top: 6px;
  padding: 11px;
  border-radius: 6px;
  border: none;
  background: #2563eb;
  color: #fff;
  font-size: 15px;
  font-weight: 600;
  cursor: pointer;
  transition: background 0.2s;
}

.submit:hover:not(:disabled) {
  background: #1d4ed8;
}

.submit:disabled {
  opacity: 0.6;
  cursor: not-allowed;
}
@media (max-width:820px), (max-width:960px) and (max-height:500px) {
  .login-page {
    width:100%; height:auto; min-height:var(--screen-height, 100vh); min-height:100dvh;
    padding:calc(18px + var(--safe-top)) calc(16px + var(--safe-right)) calc(18px + var(--safe-bottom)) calc(16px + var(--safe-left));
  }
  .login-card { max-width:100%; padding:24px; }
}
</style>
