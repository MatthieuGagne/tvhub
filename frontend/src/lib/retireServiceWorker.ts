/**
 * tvhub no longer has a service worker. Older builds registered one that served cached API responses forever
 * (CapacitorHttp sends API GETs to a same-origin `/_capacitor_http_interceptor_` URL the worker did not skip).
 * Remove any installed worker and its caches, then reload once if it still controls this page.
 */
export async function retireServiceWorker(reload: () => void = () => location.reload()): Promise<void> {
  if (!('serviceWorker' in navigator)) return;
  const registrations = await navigator.serviceWorker.getRegistrations();
  await Promise.all(registrations.map((r) => r.unregister()));
  if ('caches' in globalThis) {
    await Promise.all((await caches.keys()).map((key) => caches.delete(key)));
  }
  if (navigator.serviceWorker.controller) reload();
}
