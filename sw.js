const SCOPE = self.registration.scope;
const CACHE_PREFIX = 'gunluk-cache-' + new URL(SCOPE).pathname + '-';
const CACHE_NAME = CACHE_PREFIX + 'v25';
const INDEX = new URL('./index.html', SCOPE).href;
const PRECACHE_URLS = [
  './manifest.json',
  './universiteler.js',
  './icons/logo-defter-192.png',
  './icons/logo-defter-512.png',
  './icons/logo-defter-maskable-512.png',
  './icons/logo-defter-apple-180.png',
  './icons/logo-maskot-192.png',
  './icons/logo-maskot-512.png',
  './icons/logo-maskot-maskable-512.png',
  './icons/logo-maskot-apple-180.png',
  './icons/logo-sade-192.png',
  './icons/logo-sade-512.png',
  './icons/logo-sade-maskable-512.png',
  './icons/logo-sade-apple-180.png',
  './fonts/bricolage-grotesque-600-latin-ext.woff2',
  './fonts/bricolage-grotesque-600-latin.woff2',
  './fonts/bricolage-grotesque-700-latin-ext.woff2',
  './fonts/bricolage-grotesque-700-latin.woff2',
  './fonts/public-sans-400-latin-ext.woff2',
  './fonts/public-sans-400-latin.woff2',
  './fonts/public-sans-600-latin-ext.woff2',
  './fonts/public-sans-600-latin.woff2',
  './fonts/times.ttf'
];

const STATIC_URLS = new Set(PRECACHE_URLS.map(path => new URL(path, SCOPE).href));

self.addEventListener('install', event => {
  // Ana sayfa ve katalog gelmeden çalışan çevrimdışı sürümü değiştirme.
  event.waitUntil((async () => {
    const cache = await caches.open(CACHE_NAME);
    const required = [INDEX, new URL('./universiteler.js', SCOPE).href];
    await cache.addAll(required.map(url => new Request(url, { cache: 'reload' })));
    await Promise.allSettled([...STATIC_URLS].filter(url => !required.includes(url))
      .map(url => cache.add(new Request(url, { cache: 'reload' }))));
  })());
});

self.addEventListener('activate', event => {
  event.waitUntil((async () => {
    const keys = await caches.keys();
    await Promise.all(keys.map(async key => {
      if (key === CACHE_NAME) return;
      const legacy = /^gunluk-cache-v[0-9]+$/.test(key);
      if (key.startsWith(CACHE_PREFIX) || (legacy && await (await caches.open(key)).match(INDEX))) {
        await caches.delete(key);
      }
    }));
    await self.clients.claim();
  })());
});

self.addEventListener('message', event => {
  if (event.data && event.data.type === 'SKIP_WAITING') {
    event.waitUntil(self.skipWaiting());
  }
});

// Mobil & Masaüstü Bildirim Tıklama Yönetimi (Android Chrome & iOS PWA)
self.addEventListener('notificationclick', event => {
  event.notification.close();
  const targetUrl = SCOPE;
  event.waitUntil(
    self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then(clientList => {
      for (const client of clientList) {
        if (client.url.startsWith(SCOPE) && 'focus' in client) {
          return client.focus();
        }
      }
      if (self.clients.openWindow) {
        return self.clients.openWindow(targetUrl);
      }
    })
  );
});

self.addEventListener('push', event => {
  let payload = { title: 'Gelişim Günlüğü', body: 'Bugünkü çalışma ve alışkanlıklarını kontrol et!' };
  try {
    if (event.data) payload = { ...payload, ...event.data.json() };
  } catch (_) {
    if (event.data) payload.body = event.data.text();
  }
  event.waitUntil(
    self.registration.showNotification(payload.title, {
      body: payload.body,
      icon: './icons/logo-maskot-192.png',
      badge: './icons/logo-maskot-192.png',
      vibrate: [200, 100, 200],
      renotify: true,
      tag: payload.tag || 'gunluk-push',
      data: { url: './' }
    })
  );
});

// Yalnızca bu uygulamanın sabit dosyalarını sakla. Diğer istekleri tarayıcı yönetir.
self.addEventListener('fetch', event => {
  const req = event.request;
  if (req.method !== 'GET' || req.headers.has('range')) return;
  const url = new URL(req.url);
  const path = url.origin + url.pathname;
  const page = req.mode === 'navigate' && (path === INDEX || path === SCOPE);
  if (!page && !STATIC_URLS.has(req.url)) return;

  event.respondWith((async () => {
    const cache = await caches.open(CACHE_NAME).catch(() => null);
    const key = page ? INDEX : req.url;
    if (!page && cache) {
      const cached = await cache.match(key);
      if (cached) return cached;
    }
    let response;
    try {
      response = await fetch(req);
    } catch (error) {
      const fallback = page && cache && await cache.match(INDEX);
      if (fallback) return fallback;
      throw error;
    }
    if (cache && response.ok && !response.redirected && !url.search &&
        !/no-store|private/i.test(response.headers.get('Cache-Control') || '') &&
        (!page || response.headers.get('Content-Type')?.includes('text/html'))) {
      event.waitUntil(cache.put(key, response.clone()).catch(() => {}));
    }
    return response;
  })());
});
