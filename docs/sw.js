// El lector funciona sin Internet: el aula puede tener solo red local.
// Red primero (con límite) para que una versión nueva llegue sola.
const CACHE = 'vigia-movil';
const ARCHIVOS = ['./', 'app.css', 'app.js', 'manifest.webmanifest', 'icon-192.png', 'vendor/jsqr.min.js', 'vendor/geist-latin-wght-normal.woff2'];

self.addEventListener('install', e => e.waitUntil(
  caches.open(CACHE).then(c => c.addAll(ARCHIVOS)).then(() => self.skipWaiting())));
self.addEventListener('activate', e => e.waitUntil(self.clients.claim()));
self.addEventListener('fetch', e => {
  if (e.request.method !== 'GET' || new URL(e.request.url).origin !== location.origin) return;
  e.respondWith((async () => {
    const cache = await caches.open(CACHE);
    try {
      const r = await fetch(e.request, { signal: AbortSignal.timeout(4000) });
      if (r.ok) e.waitUntil(cache.put(e.request, r.clone()));
      return r;
    } catch (error) {
      const guardada = await cache.match(e.request, { ignoreSearch: true });
      if (guardada) return guardada;
      throw error;
    }
  })());
});
