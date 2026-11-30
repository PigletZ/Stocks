import {defineStore} from 'pinia'
import {ref} from 'vue'
import {fetchNotificationSummary} from '../api/client'
import {createLatestLoader} from '../utils/latestLoader'

export const useNotificationsStore=defineStore('notifications',()=>{
  const unread=ref<number|null>(null),unknown=ref(false),date=ref('')
  const loader=createLatestLoader<Awaited<ReturnType<typeof fetchNotificationSummary>>>({
    resolve:result=>{unread.value=result.counts.unread;date.value=result.date;unknown.value=false},
    reject:()=>{unknown.value=true},
  })
  function refresh(){return loader.load(signal=>fetchNotificationSummary(signal))}
  function stop(){loader.cancel();unread.value=null;unknown.value=false}
  return {unread,unknown,date,refresh,stop}
})
