import {defineStore} from 'pinia'
import {ref} from 'vue'
import {fetchNotificationSummary} from '../api/client'
import {createLatestLoader} from '../utils/latestLoader'

export const useNotificationsStore=defineStore('notifications',()=>{
  const unread=ref<number|null>(null),rawUnread=ref<number|null>(null),unknown=ref(false),date=ref(''),recent=ref(false),olderUnread=ref(0)
  const loader=createLatestLoader<Awaited<ReturnType<typeof fetchNotificationSummary>>>({
    resolve:result=>{unread.value=result.counts.groups_unread??result.counts.unread;rawUnread.value=result.counts.unread;date.value=result.date;unknown.value=false;recent.value=result.focus?.applied||false;olderUnread.value=result.focus?.older_unread||0},
    reject:()=>{unknown.value=true},
  })
  function refresh(){return loader.load(signal=>fetchNotificationSummary(signal))}
  function stop(){loader.cancel();unread.value=null;rawUnread.value=null;unknown.value=false;recent.value=false;olderUnread.value=0}
  return {unread,rawUnread,unknown,date,recent,olderUnread,refresh,stop}
})
