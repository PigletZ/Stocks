// Notifications never contain security names, prices, account data or links supplied by a server.
self.addEventListener('push', event => {
  event.waitUntil(self.registration.showNotification('Stocks · 风险变化', {
    body: '持仓监控有新变化，打开提醒中心核对。',
    icon: '/assets/stocks-icon.svg',
    tag: 'stocks-holding-risk',
    renotify: true
  }))
})
self.addEventListener('notificationclick', event => {
  event.notification.close()
  event.waitUntil(self.clients.openWindow('/notifications'))
})
