// Offline support: the app shell is cached; data is network-first, falling back to the last copy.
const SHELL = "dynasty-shell-v39";
const DATA = "dynasty-data-v3";
const SHELL_FILES = ["./", "index.html", "styles.css", "app.js", "manifest.webmanifest",
  "fonts/BigShouldersDisplay.woff", "icons/icon-192.png", "icons/icon-512.png", "icons/apple-touch-icon.png"];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(SHELL).then((c) => c.addAll(SHELL_FILES)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (e) => {
  e.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== SHELL && k !== DATA).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.origin !== location.origin) return;

  if (url.pathname.includes("/data/")) {
    // store under the path without the cache-busting query so offline can find it
    const key = new Request(url.origin + url.pathname);
    e.respondWith(
      fetch(e.request)
        .then((res) => {
          const ct = res.headers.get("content-type") || "";
          if (res.ok && !res.redirected && ct.includes("application/json")) {
            const copy = res.clone();
            caches.open(DATA).then((c) => c.put(key, copy));
            return res;
          }
          // a server error (e.g. a Pages hiccup): the last good copy beats nothing
          return res.status >= 500 ? caches.match(key).then((r) => r || res) : res;
        })
        .catch(() => caches.match(key))
    );
    return;
  }
  // revalidate with the server so new app code arrives together with new data
  e.respondWith(
    fetch(e.request, { cache: "no-cache" })
      .then((res) => {
        if (res.ok) {
          const copy = res.clone();
          caches.open(SHELL).then((c) => c.put(e.request, copy));
          return res;
        }
        return res.status >= 500 ? caches.match(e.request).then((r) => r || res) : res;
      })
      .catch(() => caches.match(e.request).then((r) => r || caches.match("index.html")))
  );
});
