self.addEventListener('push', event => {
  let payload = {};
  try {
    payload = event.data ? event.data.json() : {};
  } catch (_error) {
    payload = {body: event.data ? event.data.text() : 'A wind asset alert is available.'};
  }
  const title = payload.title || 'Wind Resource Assessment System alert';
  event.waitUntil(self.registration.showNotification(title, {
    body: payload.body || 'A wind asset status changed.',
    icon: payload.icon || '/zesa-logo.png',
    badge: payload.badge || '/zesa-logo.png',
    tag: payload.tag || 'zetdc-wind-alert',
    requireInteraction: true,
    data: {url: payload.url || '/admin'},
  }));
});

self.addEventListener('notificationclick', event => {
  event.notification.close();
  const target = new URL(event.notification.data?.url || '/admin', self.location.origin).href;
  event.waitUntil(clients.matchAll({type: 'window', includeUncontrolled: true}).then(windows => {
    const existing = windows.find(windowClient => windowClient.url.startsWith(self.location.origin));
    if (existing) {
      existing.navigate(target);
      return existing.focus();
    }
    return clients.openWindow(target);
  }));
});
