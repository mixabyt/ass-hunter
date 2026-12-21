// Service worker: network first, so a new version shows up at once; the saved copy is used
// only without internet (single player then still works).
const CACHE = "asshunter";
const FILES = ["./", "swfdraw.js", "game.js", "manifest.json", "icons/icon-192.png", "assets/assets.json",
  "fonts/ComicRelief-Regular.ttf", "fonts/ComicRelief-Bold.ttf",
  ...[10, 90, 106, 113, 114, 118, 133, 162].map((n) => `assets/snd_${n}.mp3`)];

// saved without the query (?v=..., ?room=..., ?solo=1)
const key = (url) => { const u = new URL(url, self.location); return u.origin + u.pathname; };

self.addEventListener("install", (e) => {
  self.skipWaiting();
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(FILES)));
});
self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));
self.addEventListener("fetch", (e) => {
  const r = e.request;
  if (r.method !== "GET" || new URL(r.url).origin !== self.location.origin) return;
  e.respondWith(fetch(r).then((res) => {
    if (res.ok) {
      const copy = res.clone();
      e.waitUntil(caches.open(CACHE).then((c) => c.put(key(r.url), copy)));
    }
    return res;
  }).catch(() => caches.match(key(r.url)).then((res) => res || Response.error())));
});
