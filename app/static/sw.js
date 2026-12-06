const CACHE_NAME = 'okonebo-static-v28';
const STATIC_ASSETS = [
  '/',
  '/index.html',
  '/css/style.css?v=20',
  '/js/alerts-core.js?v=4',
  '/js/storm-tracks-core.js?v=3',
  '/js/app.js?v=28',
  '/okonebo-icon.svg',
  '/okonebo-icon-192.svg',
  '/okonebo-icon-512.svg',
  '/manifest.json'
];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(STATIC_ASSETS))
  );
  self.skipWaiting();
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(
        keys
          .filter((key) => key !== CACHE_NAME)
          .map((key) => caches.delete(key))
      )
    )
  );
  self.clients.claim();
});

self.addEventListener('fetch', (event) => {
  const req = event.request;
  const url = new URL(req.url);

  // API responses remain network-driven; backend cache handles weather data.
  if (url.pathname.startsWith('/api/')) {
    return;
  }

  // Only cache same-origin static navigation/assets.
  if (url.origin !== self.location.origin) {
    return;
  }

  event.respondWith(
    caches.match(req).then((cached) => {
      const fetchPromise = fetch(req)
        .then((res) => {
          if (res && res.status === 200 && req.method === 'GET') {
            const copy = res.clone();
            caches.open(CACHE_NAME).then((cache) => {
              cache.put(req, copy);
              self.clients.matchAll({ type: 'window' }).then((clients) => {
                clients.forEach((c) => c.postMessage({ type: 'SW_UPDATE' }));
              });
            });
          }
          return res;
        })
        .catch(() => cached);

      return cached || fetchPromise;
    })
  );
});

self.addEventListener('push', (event) => {
  let payload = {};
  try {
    payload = event.data ? event.data.json() : {};
  } catch (_) {
    payload = {};
  }

  const title = payload.title || 'OkoNebo Alert';
  const options = {
    body: payload.body || 'A severe weather alert transition was detected.',
    icon: '/okonebo-icon-192.svg',
    badge: '/okonebo-icon-192.svg',
    tag: payload.tag || 'okonebo-alert',
    data: payload.data || { url: '/' },
    requireInteraction: true,
  };

  event.waitUntil(self.registration.showNotification(title, options));
});

self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  const targetUrl = event.notification.data?.url || '/';
  event.waitUntil(
    clients.matchAll({ type: 'window', includeUncontrolled: true }).then((clientList) => {
      for (const client of clientList) {
        if (client.url.includes(targetUrl) && 'focus' in client) {
          return client.focus();
        }
      }
      if (clients.openWindow) {
        return clients.openWindow(targetUrl);
      }
      return undefined;
    })
  );
});
