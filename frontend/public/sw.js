// Photo Cleaner does not use a service worker.
//
// This file replaces one left in the browser by another app that used the same
// address (e.g. a vite-plugin-pwa app on localhost:3000). That worker keeps
// serving its cached page (errors about index.tsx, pwa-entry-point-loaded or
// manifest.webmanifest) instead of Photo Cleaner. When the browser checks it
// for updates it downloads this file, which deletes the caches, unregisters
// itself and reloads the open tabs.
self.addEventListener('install', () => self.skipWaiting());

self.addEventListener('activate', (event) => {
  event.waitUntil((async () => {
    for (const key of await caches.keys()) {
      await caches.delete(key);
    }
    await self.registration.unregister();
    const tabs = await self.clients.matchAll({ type: 'window' });
    tabs.forEach((tab) => tab.navigate(tab.url));
  })());
});
