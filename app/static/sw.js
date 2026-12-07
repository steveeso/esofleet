/* The Whiteboard as a home-screen app. Deliberately minimal: everything
   comes from the server as usual (nothing private is stored on the phone).
   The one job here: if a page can't load because there's no connection,
   show a friendly "no connection" page that tries again by itself instead
   of the browser's error page. */
var CACHE = 'wb-offline-v1';
var OFFLINE = '/static/offline.html';

self.addEventListener('install', function (e) {
  e.waitUntil(caches.open(CACHE).then(function (c) { return c.add(OFFLINE); }).then(function () { return self.skipWaiting(); }));
});

self.addEventListener('activate', function (e) {
  e.waitUntil(caches.keys().then(function (keys) {
    return Promise.all(keys.filter(function (k) { return k !== CACHE; }).map(function (k) { return caches.delete(k); }));
  }).then(function () { return self.clients.claim(); }));
});

self.addEventListener('fetch', function (e) {
  if (e.request.mode !== 'navigate') return;   // the browser handles everything else as normal
  e.respondWith(fetch(e.request).catch(function () {
    return caches.match(OFFLINE);
  }));
});
