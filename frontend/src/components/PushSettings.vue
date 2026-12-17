<template>
  <div class="desk">
    <details @toggle="opened">
      <summary>设备提醒 · {{enabled?'本机已订阅':'持仓风险推送'}}</summary>
      <p>仅推送已采样的持仓风险触发、升级或解除，同轮合并。锁屏只提示有变化，详情需登录。退出登录后本机仍会收到通用提醒，共用设备请先停用。</p>
      <p>iPhone 请使用 iOS 16.4 或更高版本，先在 Safari 分享菜单选择“添加到主屏幕”，从主屏幕打开并登录。需允许系统通知，送达受网络和设备限制。</p>
      <p v-if="message" role="status">{{message}}</p>
      <button v-if="supported" :disabled="busy" @click="toggle">{{busy?'正在核对…':enabled?'停用本机推送':'订阅本机持仓风险提醒'}}</button>
    </details>
  </div>
</template>
<script setup lang="ts">
import {ref} from 'vue'
import {api} from '../api/client'
const supported=window.isSecureContext && 'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window
const message=ref(supported?'':'当前浏览环境不支持推送，站内提醒可正常使用。'),enabled=ref(false),busy=ref(false)
async function device(sub:PushSubscription,action:string){
  const {data}=await api.post('/notifications/push-device',{endpoint:sub.endpoint,action})
  enabled.value=data.enabled
  message.value=data.retrying?'最近推送失败，服务会对新近的事件重试。':''
}
async function opened(e:Event){
  if(!supported||!(e.target as HTMLDetailsElement).open||busy.value)return
  busy.value=true
  try{
    const registration=await navigator.serviceWorker.getRegistration('/')
    const sub=await registration?.pushManager.getSubscription()
    if(sub)await device(sub,'status')
    else enabled.value=false
  }catch{message.value='未能核对本机状态，请重试。'}
  finally{busy.value=false}
}
async function toggle(){
  busy.value=true
  try{
    if(enabled.value){
      const registration=await navigator.serviceWorker.getRegistration('/')
      const sub=await registration?.pushManager.getSubscription()
      if(sub){await device(sub,'disable');await sub.unsubscribe()}
      enabled.value=false;message.value='已停用本机推送。'
      return
    }
    if(await Notification.requestPermission()!=='granted'){message.value='未取得通知权限，可在系统设置中检查。';return}
    const {data}=await api.get<{key:string}>('/notifications/push-key')
    await navigator.serviceWorker.register('/risk-worker.js',{scope:'/'})
    const registration=await navigator.serviceWorker.ready
    const key=Uint8Array.from(atob(data.key.replace(/-/g,'+').replace(/_/g,'/')),c=>c.charCodeAt(0))
    const sub=await registration.pushManager.subscribe({userVisibleOnly:true,applicationServerKey:key})
    try{await device(sub,'enable')}
    catch(err){await sub.unsubscribe();throw err}
    message.value='本机已订阅，后续新变化会合并推送。'
  }catch(e:any){const msg=e.response?.data?.detail;message.value=typeof msg==='string'?msg:'设备设置未完成，请检查通知权限和网络后重试。'}
  finally{busy.value=false}
}
</script>
<style scoped src="../styles/decision.css"></style>
<style scoped>.desk details{padding:8px 12px}</style>
