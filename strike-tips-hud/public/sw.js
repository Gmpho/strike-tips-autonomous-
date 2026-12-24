// v2.22.1 — Fix SW badge cache handling (preserve image cache, defensive match/fetch).
// (keeps offline football API cache + badge cache from v2.20.0).
const CACHE_VERSION = 'v2.22.1';
const STATIC_CACHE = `strike-static-${CACHE_VERSION}`;
const DYNAMIC_CACHE = `strike-dynamic-${CACHE_VERSION}`;
const IMAGE_CACHE = `strike-images-${CACHE_VERSION}`;

// User-scoped endpoints must NEVER be written to Cache Storage.
//
// Cache Storage is keyed by URL only — it ignores the Authorization header.
// Before v2.10.0 every /api/* GET was cached, so account A's picks stayed in
// `strike-dynamic-*` and account B was served them on the same browser even
// though the backend had correctly scoped the response to A (Nov-2026 bug:
// "I must see their picks, not someone else's picks on my picks").
// Anything that can vary per account is network-only: no cache, no fallback.
const USER_SCOPED_PATHS = [
  '/api/league/me',
  '/api/betting',
  '/api/agent',
  '/api/telegram',
  '/api/monitoring',
];

function isUserScoped(request, url) {
  if (request.headers.has('Authorization')) return true;
  return USER_SCOPED_PATHS.some(
    (p) => url.pathname === p || url.pathname.startsWith(`${p}/`)
  );
}

// Keyless direct-origin APIs (mirrors src/lib/backend-origin.ts). Football
// fixtures/standings/results/match-center go straight to Modal, and racing
// reads go to the Cloudflare Worker, so they never hit the same-origin branch
// below. User-scoped and Authorization-bearing reads stay network-only.
const KEYLESS_API_ORIGINS = [
  'https://gmpho--strike-tips-racing-serve-api.modal.run',
  'https://striketips-mcp.gmphorg379.workers.dev',
];

// Club crests come from ESPN's CDN and league badges from API-Football's
// media CDN. Browsers request them as no-cors <img> loads, so responses are
// opaque (status 0) and must be cached with a dedicated image strategy.
const BADGE_IMAGE_HOSTS = [
  'a.espncdn.com',
  'media.api-sports.io',
];

function isBadgeImageRequest(url) {
  if (!BADGE_IMAGE_HOSTS.some((host) => url.hostname === host || url.hostname.endsWith(`.${host}`))) {
    return false;
  }
  return /\.(png|jpe?g|webp|svg|gif|avif)$/i.test(url.pathname);
}

// League badges used in the static LEAGUES map. Pre-cache them at install so
// the league tabs/detail headers still show crests on a first offline launch.
const LEAGUE_BADGE_URLS = [
  'https://media.api-sports.io/football/leagues/288.png', // PSL
  'https://media.api-sports.io/football/leagues/39.png',  // EPL
  'https://media.api-sports.io/football/leagues/2.png',   // UCL
  'https://media.api-sports.io/football/leagues/140.png', // La Liga
  'https://media.api-sports.io/football/leagues/135.png', // Serie A
  'https://media.api-sports.io/football/leagues/78.png',  // Bundesliga
];

// Core assets to pre-cache immediately on SW installation (App Shell)
const APP_SHELL = [
  '/',
  '/index.html',
  '/offline.html',
  '/manifest.json',
  '/favicon.svg',
  '/assets/icons/icon-192x192.png',
  '/assets/icons/icon-512x512.png',
  '/logo-128.png',
  '/logo.webp'
];

// Install Event: Open static cache and store the App Shell.
//
// Deliberately NOT calling skipWaiting() here.
//
// v2.10.0 did, and it broke the update prompt: a worker that activates
// immediately never enters the `waiting` state, so usePWA's `reg.waiting`
// check was always null and `<UpdateToast>` never rendered — users sat on a
// stale bundle with no way to refresh (Nov-2026: "I don't see the update
// refresh button"). It also made the Refresh button inert, because by the
// time you clicked it the `controllerchange` event had already fired.
//
// Now the new worker waits, the app shows the prompt, and the click posts
// SKIP_WAITING (see the message handler below). A first install still takes
// over immediately — there is no active worker to wait behind.
self.addEventListener('install', (event) => {
  console.log('[SW] Installing Strike Tips service worker...');
  event.waitUntil(
    caches.open(STATIC_CACHE).then((cache) => {
      console.log('[SW] Pre-caching application shell');
      return cache.addAll(APP_SHELL).catch((err) => {
        console.error('[SW] Failed to pre-cache some shell assets:', err);
      });
    })
  );
  event.waitUntil(precacheBadgeImages());
});

async function precacheBadgeImages() {
  try {
    const cache = await caches.open(IMAGE_CACHE);
    await Promise.allSettled(LEAGUE_BADGE_URLS.map(async (url) => {
      const req = new Request(url, { mode: 'no-cors' });
      try {
        const existing = await cache.match(req);
        if (existing) return;
      } catch {
        // ignore match errors
      }
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), 8000);
      try {
        const response = await fetch(req, { signal: controller.signal });
        if (response && (response.ok || response.type === 'opaque')) {
          await cache.put(req, response);
        }
      } catch {
        // ignore individual badge fetch failures
      } finally {
        clearTimeout(timer);
      }
    }));
  } catch (err) {
    console.warn('[SW] Badge pre-cache skipped:', err);
  }
}

// Limit total cache storage to 30 MB — evict oldest entries when exceeded
const MAX_CACHE_SIZE = 30 * 1024 * 1024; // 30 MB

async function enforceCacheLimit() {
  const cacheNames = await caches.keys();
  const targetCaches = cacheNames.filter((n) => n === STATIC_CACHE || n === DYNAMIC_CACHE);
  const entries = [];

  for (const name of targetCaches) {
    const cache = await caches.open(name);
    const keys = await cache.keys();
    for (const req of keys) {
      const resp = await cache.match(req);
      const size = resp ? parseInt(resp.headers.get('content-length') || '0', 10) || 0 : 0;
      entries.push({ cache, request: req, size });
    }
  }

  const total = entries.reduce((s, e) => s + e.size, 0);
  if (total <= MAX_CACHE_SIZE) return;

  // Sort oldest-first (by Storage API estimate — not perfect, but works)
  entries.sort((a, b) => (a.size - b.size));
  let toFree = total - MAX_CACHE_SIZE;
  for (const entry of entries) {
    if (toFree <= 0) break;
    await entry.cache.delete(entry.request);
    toFree -= entry.size;
  }
}

// Listen for clear-cache commands from the app
self.addEventListener('message', (event) => {
  if (event.data?.type === 'SKIP_WAITING') {
    self.skipWaiting();
  }
  if (event.data?.type === 'CLEAR_CACHE') {
    caches.keys().then((names) =>
      Promise.all(names.filter((n) => n.startsWith('strike-')).map((n) => caches.delete(n)))
    ).then(() => {
      self.clients.matchAll().then((clients) =>
        clients.forEach((client) => client.postMessage({ type: 'CACHE_CLEARED' }))
      );
    });
  }
});

// Activate Event: Clean up old caches, enforce storage limit
self.addEventListener('activate', (event) => {
  console.log('[SW] Activating service worker...');
  event.waitUntil(
    caches.keys().then((cacheNames) => {
      return Promise.all(
        cacheNames
          .filter(
            (name) =>
              name.startsWith('strike-') &&
              name !== STATIC_CACHE &&
              name !== DYNAMIC_CACHE &&
              name !== IMAGE_CACHE
          )
          .map((name) => {
            console.log('[SW] Deleting deprecated cache:', name);
            return caches.delete(name);
          })
      );
    }).then(() => enforceCacheLimit())
  );
  // Claim clients immediately to manage pages under its scope
  self.clients.claim();
});

// Fetch Event: Apply cache/network strategy based on URL pattern
self.addEventListener('fetch', (event) => {
  const { request } = event;
  const url = new URL(request.url);

  // 1. Only intercept GET requests
  if (request.method !== 'GET') return;

  // 2. Ignore Chrome extensions, dev-server HMR websockets, or Ollama requests
  if (url.origin !== location.origin) {
    // Club/league badge images (ESPN + API-Football CDNs): cache them so the
    // crests still render offline instead of falling back to initials.
    if (isBadgeImageRequest(url)) {
      event.respondWith(badgeImageFirst(request));
      return;
    }
    // Keyless backend API reads (e.g. direct Modal /api/football/*): cache
    // network-first with offline fallback so the last feed still renders.
    // Never cache the user-scoped paths or requests carrying Authorization.
    if (
      url.pathname.startsWith('/api/') &&
      KEYLESS_API_ORIGINS.includes(url.origin) &&
      !isUserScoped(request, url)
    ) {
      event.respondWith(networkFirst(request));
      return;
    }
    // For external static assets (e.g., Telegram scripts or Web Fonts), we can cache them dynamically
    if (url.pathname.endsWith('.js') || url.hostname.includes('telegram.org') || url.hostname.includes('fonts.')) {
      event.respondWith(staleWhileRevalidate(request));
    }
    return;
  }

  // Local development HMR websocket (Vite)
  if (url.pathname.startsWith('/@vite') || url.pathname.startsWith('/src/')) {
    return;
  }

  // 3. Skip caching for Ollama local endpoints or FastAPI docs/openapi
  if (
    url.pathname.startsWith('/ollama') ||
    url.pathname.startsWith('/docs') ||
    url.pathname.startsWith('/openapi.json')
  ) {
    return;
  }

  // 4. User-scoped reads (signed-in): straight to network, never cached.
  //    Serving a cached one would leak another account's data on this device.
  if (isUserScoped(request, url)) {
    event.respondWith(fetch(request));
    return;
  }

  // 5. API Requests Strategy: Network First with offline fallback
  if (url.pathname.startsWith('/api/')) {
    event.respondWith(networkFirst(request));
    return;
  }

  // 6. Skip caching large lazy-loaded Three.js chunk (dashboard needs internet anyway)
  if (url.pathname.match(/\/assets\/vendor-three-/)) {
    return;
  }

  // 7. Small static assets (CSS, JS, Images, Fonts) Strategy: Cache First
  if (url.pathname.match(/\.(css|js|png|jpg|jpeg|svg|webp|woff2?)$/) || url.pathname.includes('/assets/')) {
    event.respondWith(cacheFirst(request));
    return;
  }

  // 8. Page navigation requests (HTML): Network First, falling back to cache or offline.html
  if (request.headers.get('Accept')?.includes('text/html')) {
    event.respondWith(networkFirst(request));
    return;
  }
});

// ─── Strategy Implementations ──────────────────────────────────────────────

// Strategy: Cache First, fallback to Network, then Cache write
async function cacheFirst(request) {
  const cached = await caches.match(request);
  if (cached) return cached;
  try {
    const response = await fetch(request);
    const contentType = (response.headers.get('content-type') || '').toLowerCase();
    const isScriptOrStyle = /\.(css|js|mjs|woff2?)(\?|$)/i.test(new URL(request.url).pathname);
    const looksLikeHtmlFallback = contentType.includes('text/html') && isScriptOrStyle;
    // Never cache SPA HTML fallbacks as JS/CSS assets (causes MIME module errors).
    if (response && response.status === 200 && !looksLikeHtmlFallback) {
      const cache = await caches.open(STATIC_CACHE);
      cache.put(request, response.clone());
    }
    return response;
  } catch (err) {
    return new Response('Asset unavailable offline', { status: 503 });
  }
}

// Strategy: Cache First for remote badge/crest images. Opaque no-cors image
// responses have status 0, so accept them alongside normal 2xx responses.
// Defensive: never reject (a rejected respondWith makes the <img> fail with
// net::ERR_FAILED). Brave/strict browsers can throw from cache.match() for
// cross-origin no-cors requests, so always fall back to a plain network fetch.
async function badgeImageFirst(request) {
  try {
    const cache = await caches.open(IMAGE_CACHE);
    try {
      const cached = await cache.match(request);
      if (cached) return cached;
    } catch {
      // ignore cache.match errors (Brave/privacy modes can throw here)
    }
    const response = await fetch(request);
    if (response && (response.ok || response.type === 'opaque')) {
      try {
        await cache.put(request, response.clone());
      } catch {
        // Cache quota / opaque-response edge case — still return the image.
      }
    }
    return response;
  } catch {
    // Final fallback: try network without cache interception semantics.
    try {
      return await fetch(request);
    } catch {
      return new Response('', { status: 504, statusText: 'Badge unavailable offline' });
    }
  }
}

// Strategy: Network First, fallback to Cache, then fallback to offline.html
async function networkFirst(request) {
  // Hard guard: an authenticated response must never enter Cache Storage,
  // because cache lookups match on URL and would hand it to the next account
  // that signs in on this device.
  const cacheable = !request.headers.has('Authorization');
  try {
    const response = await fetch(request);
    // Only cache successful standard responses
    if (cacheable && response && response.status === 200) {
      const cache = await caches.open(DYNAMIC_CACHE);
      cache.put(request, response.clone());
    }
    return response;
  } catch (err) {
    if (!cacheable) {
      return new Response('Offline — reconnect to load your account', { status: 503 });
    }
    const cached = await caches.match(request);
    if (cached) return cached;

    // If it's a page navigation request, fall back to the cached app shell
    // first so unvisited SPA routes (/football-stats, etc.) still boot offline,
    // then to the dedicated offline page.
    if (request.headers.get('Accept')?.includes('text/html')) {
      const shell = (await caches.match('/index.html')) || (await caches.match('/'));
      if (shell) return shell;
      const fallback = await caches.match('/offline.html');
      if (fallback) return fallback;
    }

    return new Response('Offline connection failed', { status: 503 });
  }
}

// Strategy: Stale While Revalidate
async function staleWhileRevalidate(request) {
  const cache = await caches.open(DYNAMIC_CACHE);
  const cacheable = !request.headers.has('Authorization');
  const cached = cacheable ? await cache.match(request) : undefined;
  const fetchPromise = fetch(request).then((response) => {
    if (cacheable && response && response.status === 200) {
      cache.put(request, response.clone());
    }
    return response;
  }).catch(() => null);

  return cached || fetchPromise;
}

// Open or focus the relevant app route when a user taps a football notification.
self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  const targetUrl = (event.notification.data && event.notification.data.url) || '/football';
  event.waitUntil(
    self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then((clientList) => {
      for (const client of clientList) {
        if ('focus' in client) {
          client.focus();
          if ('navigate' in client && typeof client.navigate === 'function') {
            return client.navigate(targetUrl).catch(() => client);
          }
          return client;
        }
      }
      if (self.clients.openWindow) {
        return self.clients.openWindow(targetUrl);
      }
      return undefined;
    })
  );
});
