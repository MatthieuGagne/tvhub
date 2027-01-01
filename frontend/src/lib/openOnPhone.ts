import { AppLauncher } from '@capacitor/app-launcher';

/** Open the service's own URL; Android resolves it to the app via App Links, else the browser. */
export async function openOnPhone(url: string): Promise<void> {
  // Capacitor's openUrl does not reject when nothing can open the URL; it resolves `{ completed }`.
  const { completed } = await AppLauncher.openUrl({ url });
  if (!completed) throw new Error('Nothing on this phone could open the link.');
}
