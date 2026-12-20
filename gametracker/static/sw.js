/* Game Tracker service worker. Served from /sw.js; the version below is filled in by the server.
   - App shell (page, script, styles, icons): network first, cached copy when offline.
   - Covers (/covers/*): cache first, they rarely change.
   - API (/api/*), feeds and everything else: never cached, always straight to the network. */
const VERSION = "gt-__APP_VERSION__";
const SHELL_CACHE = `${VERSION}-shell`;
const COVER_CACHE = "gt-covers-1";
const SHELL = ["/", "/static/app.js", "/static/style.css", "/static/favicon.svg", "/static/placeholder.svg",
  "/static/manifest.webmanifest", "/static/icons/icon-192.png", "/static/icons/icon-512.png",
  "/static/icons/apple-touch-icon.png"];

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(SHELL_CACHE).then((c) => c.addAll(SHELL)).catch(() => {}).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(caches.keys()
    .then((keys) => Promise.all(keys.filter((k) => k !== SHELL_CACHE && k !== COVER_CACHE).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});

function isShell(url) {
  return url.pathname === "/" || url.pathname === "/index.html" || url.pathname.startsWith("/static/");
}

async function networkFirst(request) {
  const cache = await caches.open(SHELL_CACHE);
  try {
    const resp = await fetch(request);
    if (resp.ok && resp.type === "basic") cache.put(request, resp.clone());
    return resp;
  } catch (err) {
    const hit = await cache.match(request, { ignoreSearch: true }) || (request.mode === "navigate" && await cache.match("/"));
    if (hit) return hit;
    throw err;
  }
}

async function cacheFirst(request) {
  const cache = await caches.open(COVER_CACHE);
  const hit = await cache.match(request);
  if (hit) return hit;
  const resp = await fetch(request);
  if (resp.ok && resp.type === "basic") cache.put(request, resp.clone());
  return resp;
}

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;
  if (url.pathname.startsWith("/api/") || url.pathname === "/sw.js" || url.pathname === "/calendar.ics") return;
  if (url.pathname.startsWith("/covers/")) { event.respondWith(cacheFirst(req)); return; }
  if (req.mode === "navigate" || isShell(url)) event.respondWith(networkFirst(req));
});
