const CACHE = "smartmed-shell-v1";
const SHELL = ["/", "/static/css/app.css", "/static/js/app.js", "/manifest.json", "/static/icon.svg"];

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE).then((cache) => cache.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k)))).then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.pathname.startsWith("/api/")) {
    // Network only for API. Never invent an error response here: let the real network result or error reach the app.
    event.respondWith(fetch(req));
    return;
  }
  event.respondWith(
    caches.match(req).then((cached) => cached || fetch(req).then((resp) => {
      if (resp.ok && url.origin === self.location.origin) {
        const clone = resp.clone();
        caches.open(CACHE).then((cache) => cache.put(req, clone));
      }
      return resp;
    }).catch(() => caches.match("/")))
  );
});
