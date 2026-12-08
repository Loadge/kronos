/*
 * Kronos service worker — the app shell is network-first, static assets are
 * stale-while-revalidate. API calls (/api/*) are always network-only; never cached.
 *
 * `__BUILD__` is filled in by the server (GET /sw.js) with the build id: a hash of
 * every file the browser loads. A deploy that changes any of them gives this worker a new
 * cache name, so the browser installs it, the old cache is pruned, and nobody has to
 * remember to bump anything. The page's own check (the "Update ready" pill) covers the
 * rest: it tells an open tab that the server has a newer build.
 */

const CACHE_NAME = 'kronos-__BUILD__';

/** Assets to pre-cache on install so the app shell is available offline. The two files that
 *  change with every build are linked with their build id (`?v=`), exactly as index.html does. */
const PRECACHE_URLS = [
  '/manifest.json',
  '/static/styles.css?v=__BUILD__',
  '/static/app.js?v=__BUILD__',
  '/static/dial.js?v=__BUILD__',
  '/static/tape.js?v=__BUILD__',
  '/static/favicon-32.png',
  '/static/icon-96.png',
  '/static/icon-192.png',
  '/static/vendor/pico.min.css',
  '/static/vendor/alpine.min.js',
];

// ── Install: fill the cache ─────────────────────────────────────────────────
self.addEventListener('install', event => {
  event.waitUntil(
    caches.open(CACHE_NAME)
      .then(cache => Promise.all([cache.addAll(PRECACHE_URLS), cacheShell(cache)]))
      .then(() => self.skipWaiting())  // activate immediately, don't wait for old SW to die
  );
});

// The page itself is kept only when the server really gave the page: with the sign-in on, a
// signed-out visit is redirected to /login, and that must never be stored as the app.
async function cacheShell(cache) {
  try {
    const response = await fetch('/', { credentials: 'same-origin' });
    if (isShell(response)) await cache.put('/', response);
  } catch { /* offline while installing: the next visit fills it */ }
}

function isShell(response) {
  return response && response.ok && !response.redirected && response.type === 'basic';
}

// ── Activate: prune stale caches ────────────────────────────────────────────
self.addEventListener('activate', event => {
  event.waitUntil(
    caches.keys()
      .then(keys => Promise.all(
        keys.filter(k => k !== CACHE_NAME).map(k => caches.delete(k))
      ))
      .then(() => self.clients.claim())  // take control of all open tabs immediately
  );
});

// ── Fetch: network-first for the shell; stale-while-revalidate for static; network-only for API ──
self.addEventListener('fetch', event => {
  const { request } = event;
  const url = new URL(request.url);

  // Only intercept same-origin GETs
  if (request.method !== 'GET' || url.origin !== self.location.origin) return;

  // API, exports, healthz, and the timesheet (a report must never be stale) → always
  // go to network; never cache
  if (url.pathname.startsWith('/api/') || url.pathname === '/healthz'
      || url.pathname === '/timesheet' || url.pathname.startsWith('/timesheet/')) return;

  // The sign-in pages (when the sign-in is on) always come from the server, never from the cache
  if (url.pathname === '/login' || url.pathname === '/setup') return;

  // The page itself: the network decides, so a reload shows the newest version.
  // The cache is only for being offline.
  if (request.mode === 'navigate' || url.pathname === '/') {
    event.respondWith(networkFirst(request));
    return;
  }

  // Everything else is safe to serve from the cache first: styles.css and app.js are linked
  // with the build id, so a new build asks for new URLs.
  event.respondWith(staleWhileRevalidate(request));
});

async function networkFirst(request) {
  const cache = await caches.open(CACHE_NAME);
  try {
    const response = await fetch(request);
    // only the shell itself: any other page (a report, a sign-in page) is never kept, so
    // nothing private outlives a sign-out in the cache
    if (isShell(response) && new URL(request.url).pathname === '/') {
      cache.put(request, response.clone());
    }
    return response;
  } catch (err) {
    const cached = await cache.match(request, { ignoreSearch: true });
    if (cached) return cached;
    throw err;
  }
}

async function staleWhileRevalidate(request) {
  const cache = await caches.open(CACHE_NAME);
  const cached = await cache.match(request);

  // Kick off a background network fetch regardless
  const networkPromise = fetch(request)
    .then(response => {
      if (response && response.ok) {
        cache.put(request, response.clone());
      }
      return response;
    })
    .catch(() => null);

  // Return cached version immediately if available; otherwise wait for network
  return cached ?? await networkPromise;
}
