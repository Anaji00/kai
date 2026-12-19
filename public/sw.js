// KAI Sanctuary & Travel Concierge - Offline Service Worker
const CACHE_NAME = "kai-sanctuary-v3";
const OFFLINE_URL = "/offline";

const PRECACHE_ASSETS = [
  "/offline",
  "/manifest.webmanifest",
  "/globe.svg"
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => {
      return cache.addAll(PRECACHE_ASSETS).catch((err) => {
        console.warn("[KAI PWA] Pre-caching warning:", err);
      });
    }).then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) => {
      return Promise.all(
        keys.map((key) => {
          if (key !== CACHE_NAME) {
            return caches.delete(key);
          }
        })
      );
    }).then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const { request } = event;
  const url = new URL(request.url);
  const { pathname } = url;

  // Only handle same-origin GET requests; never cache APIs, private portals,
  // Next.js RSC/prefetch payloads, or images (so new deploys & photos appear immediately)
  if (
    request.method !== "GET" ||
    url.origin !== self.location.origin ||
    pathname.startsWith("/api/") ||
    pathname.startsWith("/portal") ||
    pathname.startsWith("/my-retreat") ||
    pathname.startsWith("/_next/image") ||
    pathname.startsWith("/_next/data/") ||
    pathname.startsWith("/images/") ||
    pathname === "/sw.js" ||
    url.searchParams.has("_rsc") ||
    request.headers.has("RSC") ||
    request.headers.has("Next-Router-Prefetch")
  ) {
    return;
  }

  // Network-first for HTML page navigations with fallback to offline page
  if (request.mode === "navigate") {
    event.respondWith(
      fetch(request)
        .then((response) => {
          if (response && response.status === 200) {
            const clone = response.clone();
            caches.open(CACHE_NAME).then((cache) => cache.put(request, clone));
          }
          return response;
        })
        .catch(async () => {
          const cached = await caches.match(request);
          if (cached) return cached;
          const offlinePage = await caches.match(OFFLINE_URL);
          if (offlinePage) return offlinePage;
          return new Response("Offline Standby Active", {
            headers: { "Content-Type": "text/html" }
          });
        })
    );
    return;
  }

  // Only cache versioned immutable Next.js static bundles and icons
  if (
    pathname.startsWith("/_next/static/") ||
    pathname === "/manifest.webmanifest" ||
    pathname === "/globe.svg"
  ) {
    event.respondWith(
      caches.match(request).then((cachedResponse) => {
        const fetchPromise = fetch(request)
          .then((networkResponse) => {
            if (networkResponse && networkResponse.status === 200) {
              const clone = networkResponse.clone();
              caches.open(CACHE_NAME).then((cache) => cache.put(request, clone));
            }
            return networkResponse;
          })
          .catch(() => cachedResponse);

        return cachedResponse || fetchPromise;
      })
    );
  }
});
