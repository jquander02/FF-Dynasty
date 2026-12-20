// The app moved to https://ff-dynasty.pages.dev/. This replaces the old offline worker: it clears
// the old app's saved copy, removes itself and reloads open pages, which then redirect.
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (e) => {
  e.waitUntil((async () => {
    for (const k of await caches.keys()) await caches.delete(k);
    await self.registration.unregister();
    for (const c of await self.clients.matchAll({ type: "window" })) c.navigate(c.url);
  })());
});
