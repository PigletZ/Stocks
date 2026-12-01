import { defineStore } from 'pinia'
import { ref, computed } from 'vue'
import { api } from '../api/client'

const TOKEN_KEY = 'stocks_auth_token'
const EXP_KEY = 'stocks_auth_exp'
const USER_KEY = 'stocks_auth_user'

export const useAuthStore = defineStore('auth', () => {
  const token = ref<string>(localStorage.getItem(TOKEN_KEY) || '')
  const expiresAt = ref<number>(Number(localStorage.getItem(EXP_KEY) || 0))
  const username = ref<string>(localStorage.getItem(USER_KEY) || '')
  const isGuest=computed(()=>{try{const raw=token.value.split('.')[0].replace(/-/g,'+').replace(/_/g,'/');return JSON.parse(atob(raw)).r==='guest'}catch{return false}})

  // token 存在且未过期（expiresAt 为 Unix 秒）
  const isAuthenticated = computed(
    () => !!token.value && expiresAt.value * 1000 > Date.now()
  )

  async function login(user: string, password: string) {
    const res = await api.post('/auth/login', { username: user, password })
    applySession(res.data)
  }

  function applySession(data:{token:string;expires_at:number;username:string}) {
    token.value = data.token
    expiresAt.value = data.expires_at
    username.value = data.username
    localStorage.setItem(TOKEN_KEY, token.value)
    localStorage.setItem(EXP_KEY, String(expiresAt.value))
    localStorage.setItem(USER_KEY, username.value)
  }

  async function visit(){applySession((await api.post('/auth/guest')).data)}

  function logout() {
    token.value = ''
    expiresAt.value = 0
    username.value = ''
    localStorage.removeItem(TOKEN_KEY)
    localStorage.removeItem(EXP_KEY)
    localStorage.removeItem(USER_KEY)
  }

  return { token, expiresAt, username, isAuthenticated, isGuest, login, visit, logout }
})
