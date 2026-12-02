// Minimal service worker: caches the static app shell so Sage is installable and loads offline-shell; API calls are never cached.
const V = "sage-v1";
const SHELL = ["/", "/static/style.css", "/static/app.js", "/static/manifest.webmanifest", "/static/vendor/marked.umd.js", "/static/vendor/purify.min.js", "/static/vendor/highlight.min.js", "/static/vendor/katex.min.js", "/static/vendor/katex.min.css", "/static/vendor/hljs.css"];
self.addEventListener("install", e => { e.waitUntil(caches.open(V).then(c => c.addAll(SHELL)).then(() => self.skipWaiting())); });
self.addEventListener("activate", e => { e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k !== V).map(k => caches.delete(k)))).then(() => self.clients.claim())); });
self.addEventListener("fetch", e => {
  const u = new URL(e.request.url);
  if (e.request.method !== "GET" || u.pathname.startsWith("/api/")) return;
  e.respondWith(fetch(e.request).then(r => { const c = r.clone(); caches.open(V).then(ch => ch.put(e.request, c)); return r; }).catch(() => caches.match(e.request)));
});
