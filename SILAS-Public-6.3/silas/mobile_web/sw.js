const cacheName = 'silas-shell-__SHELL_VERSION__';
const shell = ['/', '/app.css', '/app.js', '/manifest.webmanifest', '/icon.png', '/icon-192.png'];

self.addEventListener('install', event => {
  event.waitUntil(caches.open(cacheName).then(cache => cache.addAll(
    shell.map(path => new Request(path, {cache: 'reload'})))));
});
self.addEventListener('message', event => {
  if (event.data === 'apply-update') self.skipWaiting();
});
self.addEventListener('activate', event => {
  event.waitUntil(caches.keys().then(keys => Promise.all(
    keys.filter(key => key.startsWith('silas-shell-') && key !== cacheName)
      .map(key => caches.delete(key)))).then(() => self.clients.claim()));
});
self.addEventListener('fetch', event => {
  const url = new URL(event.request.url);
  if (event.request.method !== 'GET' || url.origin !== self.location.origin) return;
  const path = event.request.mode === 'navigate' && url.pathname === '/' ? '/' : url.pathname;
  if (!shell.includes(path)) return;
  event.respondWith(caches.open(cacheName).then(async cache =>
    (await cache.match(path)) || fetch(event.request)));
});
