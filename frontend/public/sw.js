/*
 * Service worker: shows the push notifications arpent-worker sends
 * (arpent/worker/push.py) and opens the page they point to.
 * A tap only ever opens a page of this site.
 */
self.addEventListener('push', (event) => {
  const read = () => {
    try {
      return event.data ? event.data.json() : {}
    } catch {
      return { body: event.data ? event.data.text() : '' }
    }
  }
  const data = read()
  event.waitUntil(
    self.registration.showNotification(data.title || 'Arpent', {
      body: data.body || '',
      tag: data.tag,
      icon: '/favicon.svg',
      badge: '/favicon.svg',
      data: { url: data.url },
    }),
  )
})

self.addEventListener('notificationclick', (event) => {
  event.notification.close()
  let url = new URL('/notifications', self.location.origin)
  try {
    const wanted = new URL(event.notification.data?.url || '', self.location.origin)
    if (wanted.origin === self.location.origin) url = wanted
  } catch {
    // A malformed address keeps the notifications page.
  }
  event.waitUntil(
    self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then((windows) => {
      const open = windows.find((w) => new URL(w.url).origin === self.location.origin)
      if (open) return open.navigate(url.href).then((w) => (w || open).focus())
      return self.clients.openWindow(url.href)
    }),
  )
})
