/**
 * The web app registers a service worker for its offline shell. The Android app must not have one: CapacitorHttp
 * turns every API GET into a same-origin `/_capacitor_http_interceptor_` request, which a service worker answers
 * from its cache, so the app kept showing API data from before it changed (and the APK bundles its files anyway).
 */
export async function setUpServiceWorker(native: boolean, reload: () => void = () => location.reload()): Promise<void> {
  if (!('serviceWorker' in navigator)) return;
  if (!native) {
    await navigator.serviceWorker.register('/sw.js');
    return;
  }
  const registrations = await navigator.serviceWorker.getRegistrations();
  await Promise.all(registrations.map((r) => r.unregister()));
  if ('caches' in globalThis) {
    await Promise.all((await caches.keys()).map((key) => caches.delete(key)));
  }
  // A worker installed by an older build still controls this page until it reloads; reload once without it.
  if (navigator.serviceWorker.controller) reload();
}
